"""Procedural animated fruit characters for the original Surreal Mini-Story lane.

This renderer intentionally does not depend on stock footage or a particular
image-generation vendor. It draws a small, coherent cartoon world from the
story contract: a recognisable fruit protagonist (one per archetype), a
setting hint that matches that archetype, beat-driven colour/motion changes,
and captions that always fit inside the vertical frame.

Every asset is generated procedurally with Pillow/numpy, so the renderer works
offline and produces original output rather than a copy of a known series.
"""

from __future__ import annotations

import hashlib
import math
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


DEFAULT_SIZE = (540, 960)
DEFAULT_FPS = 30

# Caption safety contract for a 1080x1920 Short.
CAPTION_SIDE_MARGIN_MIN = 80
CAPTION_BOTTOM_UI_ZONE = 250
CAPTION_MAX_LINES = 3

RGB = tuple[int, int, int]


def _stable_seed(value: str) -> int:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
    return int(digest[:12], 16)


@lru_cache(maxsize=128)
def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a portable sans font, with a Pillow fallback for minimal installs."""
    candidates = (
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size=max(6, int(size)))
        except OSError:
            continue
    return ImageFont.load_default()


def _mix(a: Sequence[float], b: Sequence[float], t: float) -> tuple[float, ...]:
    t = max(0.0, min(1.0, float(t)))
    return tuple(float(x) * (1.0 - t) + float(y) * t for x, y in zip(a, b))


def _rgb(value: Sequence[float]) -> RGB:
    return tuple(int(max(0, min(255, round(component)))) for component in value)  # type: ignore[return-value]


def _arc_points(cx: float, cy: float, radius: float, start_deg: float, end_deg: float, steps: int = 28) -> list[tuple[float, float]]:
    return [
        (cx + radius * math.cos(math.radians(angle)), cy + radius * math.sin(math.radians(angle)))
        for angle in np.linspace(start_deg, end_deg, steps)
    ]


# --------------------------------------------------------------------------
# Narrative beats
# --------------------------------------------------------------------------


def _visual_beats(
    story: Any,
    duration: float,
    audio_timeline: Any | None = None,
) -> list[tuple[float, float, str]]:
    """Resolve story directions into a contiguous renderer-safe timeline.

    Once narration has been measured, its segment intervals are authoritative.
    This prevents a 15-second estimate from driving visuals after TTS produces
    a 20-second track, and fills pauses instead of falling through to the last
    beat.
    """
    raw_directions: list[str] = []
    for source in (
        getattr(story, "visual_beats", ()) or (),
        getattr(getattr(story, "performance_plan", None), "visual_beats", ()) or (),
    ):
        for item in source:
            if not isinstance(item, dict):
                continue
            text = " ".join(
                str(item.get("direction", item.get("visual", ""))).split()
            ).strip()
            if text:
                raw_directions.append(text)

    timeline_segments = tuple(getattr(audio_timeline, "segments", ()) or ())
    if timeline_segments:
        segment_beats: list[tuple[float, float, str]] = []
        for index, segment in enumerate(timeline_segments):
            direction = raw_directions[index] if index < len(raw_directions) else ""
            if not direction:
                direction = str(getattr(segment, "beat_role", "story beat"))
            start = max(0.0, min(duration, float(segment.start)))
            end = max(start, min(duration, float(segment.end)))
            if end > start:
                segment_beats.append((start, end, direction))

        if segment_beats:
            filled: list[tuple[float, float, str]] = []
            cursor = 0.0
            for start, end, direction in segment_beats:
                if start > cursor:
                    filler = filled[-1][2] if filled else direction
                    filled.append((cursor, start, filler))
                filled.append((max(cursor, start), end, direction))
                cursor = max(cursor, end)
            if cursor < duration:
                filled.append((cursor, duration, filled[-1][2]))
            return filled

    beats: list[tuple[float, float, str]] = []
    for item in getattr(story, "visual_beats", []) or []:
        if not isinstance(item, dict):
            continue
        text = " ".join(str(item.get("direction", "")).split()).strip()
        if not text:
            continue
        try:
            start = max(0.0, min(duration, float(item.get("start", 0.0))))
            end = max(start, min(duration, float(item.get("end", duration))))
        except (TypeError, ValueError):
            continue
        if end > start:
            beats.append((start, end, text))

    if not beats:
        blueprint = getattr(story, "blueprint", None)
        if blueprint is not None:
            stages = [(name, text) for name, text in blueprint.to_stage_list() if str(text).strip()]
            if stages:
                segment = duration / len(stages)
                beats = [
                    (index * segment, (index + 1) * segment, text)
                    for index, (_name, text) in enumerate(stages)
                ]

    if not beats:
        subtitles = getattr(story, "subtitle_script", []) or []
        beats = [
            (max(0.0, float(start)), min(duration, float(end)), str(text))
            for text, start, end in subtitles
            if float(end) > float(start)
        ]

    return beats or [(0.0, duration, getattr(story, "voice_script", "surreal story"))]


# --------------------------------------------------------------------------
# Archetype / fruit identity
# --------------------------------------------------------------------------

FRUITS = ("apple", "banana", "orange", "grape", "lemon", "pineapple", "strawberry", "watermelon")

# Fruit order used by the six animated-fruit archetypes.
_ARCHETYPE_FRUITS = ("banana", "orange", "apple", "grape", "lemon", "pineapple")

_FRUIT_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("pineapple", "pineapple"),
    ("banana", "banana"),
    ("orange", "orange"),
    ("apple", "apple"),
    ("grape", "grape"),
    ("bunch", "grape"),
    ("berry", "grape"),
    ("lemon", "lemon"),
    ("lime", "lemon"),
    ("citrus", "lemon"),
    ("strawberry", "strawberry"),
    ("watermelon", "watermelon"),
    ("melon", "watermelon"),
)

_SETTING_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("office", ("office", "hr", "desk", "memo", "meeting", "manager", "promotion", "paperwork", "rule")),
    ("dmv", ("dmv", "counter", "clerk", "queue", "form", "stamp", "number", "licence", "license", "id")),
    ("gym", ("gym", "treadmill", "workout", "exercise", "smoothie", "weights", "reps", "juice")),
    ("union", ("union", "picket", "strike", "strikes", "rebel", "labour", "labor", "demand", "protest")),
    ("weather", ("weather", "forecast", "rain", "storm", "cloud", "raincoat", "sunny", "snow", "temperature")),
    ("club", ("bouncer", "club", "velvet", "rope", "guest", "vip", "door", "list")),
)

# Fruit from the archetype name wins; directions are only a fallback for the
# legacy free-form "Surreal Mini-Story" lane. Longest names come first so that
# "pineapple" is not swallowed by the substring "apple".
_ARCHETYPE_HINTS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("pineapple",), "pineapple"),
    (("watermelon",), "watermelon"),
    (("strawberry",), "strawberry"),
    (("banana",), "banana"),
    (("orange",), "orange"),
    (("grape",), "grape"),
    (("lemon",), "lemon"),
    (("apple",), "apple"),
)


def _fruit_for_direction(text: str) -> str:
    """Map a narrative direction keyword to a fruit character (fallback path)."""
    lowered = text.lower()
    for keyword, fruit in _FRUIT_KEYWORDS:
        if keyword in lowered:
            return fruit
    return "apple"


def _setting_for_text(text: str) -> str | None:
    lowered = text.lower()
    for setting, keywords in _SETTING_KEYWORDS:
        if any(keyword in lowered for keyword in keywords):
            return setting
    return None


def _story_archetype_name(story: Any) -> str:
    blueprint = getattr(story, "blueprint", None)
    name = str(getattr(blueprint, "archetype_name", "") or "").strip()
    if name:
        return name
    return str(getattr(story, "archetype_name", "") or "").strip()


def _archetype_identity(story: Any, directions: Iterable[str]) -> tuple[str, str]:
    """Return ``(fruit, setting)`` for the whole video.

    The archetype name (e.g. "Banana HR") is authoritative so every frame of a
    video shows the same, correct fruit. Direction text and descriptors from
    the story are used only as a fallback and to pick a setting hint.
    """
    archetype_name = _story_archetype_name(story)
    haystack = " ".join(
        (
            archetype_name,
            str(getattr(story, "visual_style", "") or ""),
            str(getattr(story, "concept", "") or ""),
            str(getattr(story, "hook_line", "") or ""),
            " ".join(directions),
        )
    )

    def _match_fruit(text: str) -> str:
        lowered = text.lower()
        for keywords, candidate in _ARCHETYPE_HINTS:
            if any(keyword in lowered for keyword in keywords):
                return candidate
        return ""

    fruit = _match_fruit(archetype_name) or _match_fruit(haystack)
    if not fruit:
        fruit = _fruit_for_direction(haystack)

    # The archetype name is the most reliable setting hint ("Banana HR" ->
    # office even when a direction mentions a counter).
    setting = _setting_for_text(archetype_name) or _setting_for_text(haystack)
    if setting is None:
        setting = {
            "banana": "office",
            "orange": "dmv",
            "apple": "gym",
            "grape": "union",
            "lemon": "weather",
            "pineapple": "club",
        }.get(fruit, "office")

    # Pineapple is the bouncer even if the text mentions a door, and the
    # setting keyword scan already handles the rest.
    return fruit, setting


def _fruit_colors(fruit: str) -> tuple[RGB, RGB, RGB, RGB]:
    """Body / accent / detail / seed colours for each fruit character.

    The returned tuple is ``(body, accent, detail, seed)``. ``body`` is the
    dominant silhouette colour used by the per-archetype colour tests.
    """
    table: dict[str, tuple[RGB, RGB, RGB, RGB]] = {
        "apple": ((222, 46, 60), (170, 28, 42), (74, 172, 74), (42, 32, 26)),
        "banana": ((250, 214, 58), (206, 162, 26), (122, 88, 28), (108, 76, 24)),
        "orange": ((250, 140, 38), (222, 108, 24), (74, 172, 74), (196, 104, 26)),
        "grape": ((142, 72, 198), (108, 46, 158), (86, 154, 88), (226, 198, 248)),
        "lemon": ((240, 236, 66), (204, 194, 30), (122, 156, 62), (176, 148, 30)),
        "pineapple": ((238, 186, 44), (200, 142, 26), (72, 168, 66), (196, 146, 38)),
        "strawberry": ((240, 64, 94), (206, 42, 74), (74, 172, 74), (250, 236, 148)),
        "watermelon": ((242, 70, 92), (34, 168, 110), (16, 108, 78), (36, 30, 26)),
    }
    return table.get(fruit, table["apple"])


# --------------------------------------------------------------------------
# Scene palettes per setting
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class _SceneColors:
    top: RGB
    bottom: RGB
    accent: RGB
    prop: RGB


_SCENE_VARIANTS: dict[str, tuple[_SceneColors, ...]] = {
    # Each setting has three clearly different lightings so the background
    # visibly changes as the story moves through its beats.
    "office": (
        _SceneColors((26, 32, 58), (54, 88, 132), (240, 196, 122), (58, 66, 92)),
        _SceneColors((48, 34, 44), (152, 104, 82), (255, 214, 150), (92, 66, 62)),
        _SceneColors((16, 46, 60), (58, 124, 132), (170, 232, 220), (44, 84, 92)),
    ),
    "dmv": (
        _SceneColors((36, 44, 44), (96, 122, 108), (238, 226, 170), (70, 84, 76)),
        _SceneColors((58, 50, 34), (168, 146, 104), (252, 240, 186), (104, 88, 58)),
        _SceneColors((28, 40, 54), (86, 116, 138), (208, 228, 244), (56, 74, 92)),
    ),
    "gym": (
        _SceneColors((14, 40, 52), (32, 104, 108), (196, 240, 96), (36, 62, 70)),
        _SceneColors((34, 54, 22), (118, 156, 58), (232, 255, 140), (74, 92, 40)),
        _SceneColors((52, 30, 22), (176, 108, 56), (255, 186, 120), (110, 70, 40)),
    ),
    "union": (
        _SceneColors((46, 20, 26), (152, 54, 44), (255, 206, 96), (86, 34, 34)),
        _SceneColors((58, 40, 16), (182, 128, 46), (255, 230, 150), (118, 82, 32)),
        _SceneColors((30, 14, 38), (112, 42, 78), (255, 170, 190), (72, 28, 58)),
    ),
    "weather": (
        _SceneColors((22, 40, 78), (86, 146, 200), (250, 244, 200), (58, 82, 118)),
        _SceneColors((56, 32, 82), (198, 122, 118), (255, 224, 170), (120, 78, 96)),
        _SceneColors((14, 52, 76), (92, 182, 178), (200, 250, 240), (46, 96, 106)),
    ),
    "club": (
        _SceneColors((28, 14, 40), (78, 26, 92), (240, 92, 128), (56, 24, 62)),
        _SceneColors((54, 16, 58), (158, 44, 110), (255, 150, 190), (92, 30, 78)),
        _SceneColors((14, 18, 54), (58, 44, 128), (150, 180, 255), (36, 34, 84)),
    ),
}

def _palette(seed: int) -> tuple[RGB, ...]:
    """Kept for backwards compatibility with older callers/tests."""
    variant = _SCENE_VARIANTS["office"][seed % len(_SCENE_VARIANTS["office"])]
    return (variant.top, variant.bottom, variant.accent, variant.prop)


# --------------------------------------------------------------------------
# Character faces and limbs
# --------------------------------------------------------------------------


def _expression_for(time_value: float, beat_index: int, direction: str) -> str:
    """Pick an expressive face for the current beat and moment.

    Explicit direction keywords win; otherwise expressions cycle per beat so a
    viewer sees the mood change between story stages.
    """
    lowered = direction.lower()
    if any(word in lowered for word in ("surprise", "wow", "shock", "gasp", "panic")):
        return "surprised"
    if any(word in lowered for word in ("sad", "cry", "frown", "defeat", "lose")):
        return "frown"
    if any(word in lowered for word in ("wink", "blink", "flirt", "sly")):
        return "wink"
    if any(word in lowered for word in ("angry", "demand", "strike", "no", "ban", "refuse")):
        return "frown"
    if any(word in lowered for word in ("happy", "cheer", "smile", "proud", "win", "celebrate")):
        return "smile"
    cycle = ("smile", "wink", "surprised", "frown", "smile", "wink")
    return cycle[(beat_index + int(time_value * 1.5)) % len(cycle)]


def _draw_eyes(draw: ImageDraw.ImageDraw, cx: float, cy: float, eye_y: float, eye_offset: float, sx: float, sy: float, expression: str) -> None:
    """Two eyes with pupils; open, wink, or surprised states."""
    rx = max(2, int(4 * sx))
    ry = max(2, int(5 * sy))
    left_box = (cx - eye_offset - rx, eye_y - ry, cx - eye_offset + rx, eye_y + ry)
    right_box = (cx + eye_offset - rx, eye_y - ry, cx + eye_offset + rx, eye_y + ry)
    if expression == "wink":
        draw.arc([int(v) for v in left_box], 180, 360, fill=(20, 20, 20), width=max(2, int(2 * sy)))
        draw.ellipse([int(v) for v in right_box], fill=(255, 255, 255))
    elif expression == "surprised":
        draw.ellipse([int(v) for v in left_box], fill=(255, 255, 255))
        draw.ellipse([int(v) for v in right_box], fill=(255, 255, 255))
    else:
        draw.ellipse([int(v) for v in left_box], fill=(255, 255, 255))
        draw.ellipse([int(v) for v in right_box], fill=(255, 255, 255))
    pr = max(1, int(2 * sx))
    if expression != "wink":
        draw.ellipse((cx - eye_offset - pr, eye_y - pr, cx - eye_offset + pr, eye_y + pr), fill=(15, 15, 15))
        draw.ellipse((cx + eye_offset - pr, eye_y - pr, cx + eye_offset + pr, eye_y + pr), fill=(15, 15, 15))


def _draw_mouth(draw: ImageDraw.ImageDraw, cx: float, mouth_y: float, mouth_w: float, mouth_h: float, sx: float, sy: float, expression: str) -> None:
    """Smile, frown, or surprised round mouth."""
    w = max(4, int(mouth_w * sx))
    h = max(4, int(mouth_h * sy))
    bbox = [cx - w, mouth_y - h, cx + w, mouth_y + h]
    color = (15, 15, 15)
    if expression == "surprised":
        draw.ellipse(bbox, fill=color)
    elif expression == "frown":
        draw.arc(bbox, 0, 180, fill=color, width=max(2, int(3 * sy)))
    else:
        draw.arc(bbox, 180, 360, fill=color, width=max(2, int(3 * sy)))


def _draw_limbs(draw: ImageDraw.ImageDraw, cx: float, cy: float, body_w: float, body_h: float, sx: float, sy: float, swing: float, color: RGB, outline: RGB) -> None:
    """Small arms and legs that swing gently as the fruit bounces."""
    thick = max(2, int(3 * sy))
    arm_l = max(5, int(13 * sx))
    arm_t = max(4, int(9 * sy))
    leg_l = max(5, int(10 * sx))
    leg_t = max(5, int(13 * sy))
    s = int(swing * 5 * sx)
    lift = int(swing * 3 * sy)
    # Left arm.
    draw.rounded_rectangle((cx - body_w - arm_l + s, cy - arm_t // 2, cx - body_w + s, cy + arm_t // 2), radius=thick, fill=color, outline=outline, width=1)
    # Right arm.
    draw.rounded_rectangle((cx + body_w - s, cy - arm_t // 2, cx + body_w + arm_l - s, cy + arm_t // 2), radius=thick, fill=color, outline=outline, width=1)
    # Left leg.
    draw.rounded_rectangle((cx - body_w * 0.45 - s, cy + body_h - lift, cx - body_w * 0.45 + leg_l - s, cy + body_h + leg_t - lift), radius=thick, fill=color, outline=outline, width=1)
    # Right leg.
    draw.rounded_rectangle((cx + body_w * 0.45 + s, cy + body_h - lift, cx + body_w * 0.45 + leg_l + s, cy + body_h + leg_t - lift), radius=thick, fill=color, outline=outline, width=1)


def _face(draw: ImageDraw.ImageDraw, cx: float, eye_y: float, eye_off: float, mouth_y: float, mouth_w: float, mouth_h: float, sx: float, sy: float, expression: str) -> None:
    _draw_eyes(draw, cx, cx, eye_y, eye_off, sx, sy, expression)
    _draw_mouth(draw, cx, mouth_y, mouth_w, mouth_h, sx, sy, expression)


# --------------------------------------------------------------------------
# Fruit characters
# --------------------------------------------------------------------------


def _draw_apple(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float, sx: float, sy: float, colors: tuple[RGB, ...], expression: str, swing: float) -> None:
    """Apple: round red body, shine, stem, leaf, face, limbs."""
    body, accent, leaf, _seed = colors
    bw = 58 * scale * sx
    bh = 64 * scale * sy
    # Classic two-lobe apple top.
    draw.ellipse((cx - bw, cy - bh, cx + bw, cy + bh), fill=body, outline=accent, width=max(2, int(3 * sy)))
    draw.ellipse((cx - bw * 0.42, cy - bh * 1.06, cx + bw * 0.42, cy - bh * 0.4), fill=body)
    draw.ellipse((cx - bw * 0.35, cy - bh * 0.5, cx - bw * 0.08, cy - bh * 0.22), fill=(255, 255, 255, 70))
    draw.rectangle((cx - 2, cy - bh - 12, cx + 2, cy - bh + 1), fill=(96, 72, 26))
    draw.ellipse((cx + 2, cy - bh - 18, cx + 16 * scale, cy - bh - 6), fill=leaf)
    _face(draw, cx, cy - bh * 0.2, bw * 0.42, cy + bh * 0.2, bw * 0.3, bh * 0.14, sx, sy, expression)
    _draw_limbs(draw, cx, cy, bw, bh, sx, sy, swing, body, accent)


def _draw_banana(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float, sx: float, sy: float, colors: tuple[RGB, ...], expression: str, swing: float) -> None:
    """Banana: yellow upward-opening crescent with brown tips, face, limbs."""
    body, accent, tip, _seed = colors
    outer_r = 84 * scale * sy
    inner_r = 40 * scale * sy
    band_cy = cy - 26 * scale * sy
    tilt = math.radians(-9.0)
    cos_t, sin_t = math.cos(tilt), math.sin(tilt)

    def _place(point: tuple[float, float]) -> tuple[float, float]:
        px, py = point[0] - cx, point[1] - band_cy
        return (cx + px * cos_t - py * sin_t, band_cy + px * sin_t + py * cos_t)

    outer = [_place(p) for p in _arc_points(cx, band_cy, outer_r, 18, 162)]
    inner = [_place(p) for p in _arc_points(cx, band_cy, inner_r, 162, 18)]
    polygon = outer + inner
    draw.polygon([(int(x), int(y)) for x, y in polygon], fill=body, outline=accent)
    draw.line([(int(x), int(y)) for x, y in outer], fill=accent, width=max(2, int(3 * sy)))
    draw.line([(int(x), int(y)) for x, y in inner], fill=accent, width=max(2, int(3 * sy)))
    # Peel seam down the middle of the band.
    seam = [_place(p) for p in _arc_points(cx, band_cy, (outer_r + inner_r) * 0.5, 30, 150)]
    draw.line([(int(x), int(y)) for x, y in seam], fill=accent, width=max(1, int(2 * sy)))
    # Brown tips at the two ends.
    for angle in (18, 162):
        tx, ty = _place((cx + outer_r * math.cos(math.radians(angle)), band_cy + outer_r * math.sin(math.radians(angle))))
        ix, iy = _place((cx + inner_r * math.cos(math.radians(angle)), band_cy + inner_r * math.sin(math.radians(angle))))
        draw.line((ix, iy, tx, ty), fill=tip, width=max(3, int(6 * sy)))
    band_mid = band_cy + (outer_r + inner_r) * 0.5
    fx, fy = _place((cx, band_mid))
    _face(draw, fx, fy - 10 * scale * sy, 20 * scale * sx, fy + 8 * scale * sy, 20 * scale * sx, 9 * scale * sy, sx, sy, expression)
    _draw_limbs(draw, fx, fy - 30 * scale * sy, inner_r * 0.9, outer_r * 0.5, sx, sy, swing, body, accent)


def _draw_orange(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float, sx: float, sy: float, colors: tuple[RGB, ...], expression: str, swing: float) -> None:
    """Orange: round orange body, texture dots, stem, leaf, face, limbs."""
    body, accent, leaf, texture = colors
    bw = 56 * scale * sx
    bh = 56 * scale * sy
    draw.ellipse((cx - bw, cy - bh, cx + bw, cy + bh), fill=body, outline=accent, width=max(2, int(3 * sy)))
    for dx, dy in ((-17, -11), (15, -8), (-10, 13), (17, 14), (-20, 5), (7, -17)):
        draw.ellipse((cx + dx * scale * sx - 2, cy + dy * scale * sy - 2, cx + dx * scale * sx + 2, cy + dy * scale * sy + 2), fill=texture)
    draw.rectangle((cx - 2, cy - bh - 8, cx + 2, cy - bh + 1), fill=(96, 72, 26))
    draw.ellipse((cx - 12 * scale, cy - bh - 16, cx + 3 * scale, cy - bh - 4), fill=leaf)
    _face(draw, cx, cy - bh * 0.12, bw * 0.4, cy + bh * 0.22, bw * 0.3, bh * 0.15, sx, sy, expression)
    _draw_limbs(draw, cx, cy, bw, bh, sx, sy, swing, body, accent)


def _draw_grape(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float, sx: float, sy: float, colors: tuple[RGB, ...], expression: str, swing: float) -> None:
    """Grapes: purple cluster of overlapping circles, stem, leaf, face, limbs."""
    body, accent, stem, highlight = colors
    gw = 15 * scale * sx
    gh = 15 * scale * sy
    rows = (
        (0, -19),
        (-13, -10), (13, -10),
        (-25, -1), (-0, -1), (25, -1),
        (-13, 8), (13, 8),
        (0, 17),
    )
    for dx, dy in rows:
        gx = cx + dx * scale * sx
        gy = cy + dy * scale * sy
        draw.ellipse((gx - gw, gy - gh, gx + gw, gy + gh), fill=body, outline=accent, width=max(2, int(2 * sy)))
        draw.ellipse((gx - gw * 0.4, gy - gh * 0.5, gx - gw * 0.05, gy - gh * 0.15), fill=(255, 255, 255, 60))
    draw.rectangle((cx - 2, cy - gh - 28, cx + 2, cy - gh + 2), fill=(104, 76, 30))
    draw.ellipse((cx - 14 * scale, cy - gh - 34, cx + 2 * scale, cy - gh - 22), fill=stem)
    _face(draw, cx, cy - gh * 0.4, gw * 1.6, cy + gh * 1.1, gw * 1.4, gh * 0.5, sx, sy, expression)
    _draw_limbs(draw, cx, cy + gh * 0.6, gw * 2.4, gh * 1.8, sx, sy, swing, body, accent)


def _draw_lemon(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float, sx: float, sy: float, colors: tuple[RGB, ...], expression: str, swing: float) -> None:
    """Lemon: yellow oval with pointed ends, leaf, face, limbs."""
    body, accent, leaf, _seed = colors
    rw = 62 * scale * sx
    rh = 44 * scale * sy
    draw.ellipse((cx - rw, cy - rh, cx + rw, cy + rh), fill=body, outline=accent, width=max(2, int(3 * sy)))
    # Pointed ends.
    for direction in (-1, 1):
        base_x = cx + direction * rw
        draw.polygon(
            [
                (base_x - direction * 2, cy - rh * 0.55),
                (base_x + direction * 16 * scale * sx, cy),
                (base_x - direction * 2, cy + rh * 0.55),
            ],
            fill=body,
            outline=accent,
        )
    draw.ellipse((cx - rw * 0.4, cy - rh * 0.5, cx - rw * 0.1, cy - rh * 0.15), fill=(255, 255, 255, 80))
    draw.rectangle((cx - 2, cy - rh - 8, cx + 2, cy - rh + 1), fill=(104, 118, 48))
    draw.ellipse((cx - 14 * scale, cy - rh - 16, cx + 2 * scale, cy - rh - 4), fill=leaf)
    _face(draw, cx, cy - rh * 0.1, rw * 0.34, cy + rh * 0.3, rw * 0.24, rh * 0.2, sx, sy, expression)
    _draw_limbs(draw, cx, cy, rw * 0.72, rh, sx, sy, swing, body, accent)


def _draw_pineapple(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float, sx: float, sy: float, colors: tuple[RGB, ...], expression: str, swing: float) -> None:
    """Pineapple: yellow body with cross-hatch and a spiky green crown."""
    body, accent, crown, _seed = colors
    bw = 46 * scale * sx
    bh = 62 * scale * sy
    top_y = cy - bh * 0.75
    bottom_y = cy + bh
    draw.rounded_rectangle((cx - bw, top_y, cx + bw, bottom_y), radius=int(22 * scale), fill=body, outline=accent, width=max(2, int(3 * sy)))
    # Diamond cross-hatch.
    for offset in np.linspace(-bw * 0.8, bw * 0.8, 5):
        draw.line((cx + offset - bw * 0.5, top_y + 4, cx + offset + bw * 0.5, bottom_y - 4), fill=accent, width=max(1, int(2 * sy)))
        draw.line((cx + offset + bw * 0.5, top_y + 4, cx + offset - bw * 0.5, bottom_y - 4), fill=accent, width=max(1, int(2 * sy)))
    # Spiky crown.
    for index, offset in enumerate((-0.7, -0.35, 0.0, 0.35, 0.7)):
        height = (46 - abs(offset) * 26) * scale * sy
        base = cx + offset * bw * 0.9
        draw.polygon(
            [
                (base - 7 * scale * sx, top_y + 4),
                (base, top_y - height),
                (base + 7 * scale * sx, top_y + 4),
            ],
            fill=crown,
        )
    _face(draw, cx, cy - bh * 0.18, bw * 0.42, cy + bh * 0.28, bw * 0.3, bh * 0.14, sx, sy, expression)
    _draw_limbs(draw, cx, cy, bw, bh, sx, sy, swing, body, accent)


def _draw_strawberry(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float, sx: float, sy: float, colors: tuple[RGB, ...], expression: str, swing: float) -> None:
    """Strawberry: tapered red body, seeds, leafy top, face, limbs."""
    body, accent, leaf, seed = colors
    bw = 50 * scale * sx
    bh = 60 * scale * sy
    draw.ellipse((cx - bw, cy - bh, cx + bw, cy + bh * 0.55), fill=body, outline=accent, width=max(2, int(3 * sy)))
    draw.polygon([(cx - bw * 0.5, cy + bh * 0.05), (cx, cy + bh), (cx + bw * 0.5, cy + bh * 0.05)], fill=body, outline=accent)
    for dx, dy in ((-14, -4), (12, -10), (-6, 10), (14, 6), (-16, 10), (8, -16), (0, 14), (-4, -18)):
        draw.ellipse((cx + dx * scale * sx - 1.5, cy + dy * scale * sy - 1.5, cx + dx * scale * sx + 1.5, cy + dy * scale * sy + 1.5), fill=seed)
    for ldx in (-10, 0, 10):
        draw.ellipse((cx + ldx * scale * sx - 8, cy - bh - 10, cx + ldx * scale * sx + 8, cy - bh + 2), fill=leaf)
    _face(draw, cx, cy - bh * 0.25, bw * 0.4, cy + bh * 0.12, bw * 0.28, bh * 0.12, sx, sy, expression)
    _draw_limbs(draw, cx, cy, bw, bh, sx, sy, swing, body, accent)


def _draw_watermelon(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float, sx: float, sy: float, colors: tuple[RGB, ...], expression: str, swing: float) -> None:
    """Watermelon: red flesh, dark rind, seeds, face, limbs."""
    flesh, rind_light, rind_dark, seed = colors
    bw = 62 * scale * sx
    bh = 60 * scale * sy
    draw.ellipse((cx - bw, cy - bh, cx + bw, cy + bh), fill=rind_dark)
    draw.ellipse((cx - bw * 0.84, cy - bh * 0.84, cx + bw * 0.84, cy + bh * 0.84), fill=flesh)
    for dx, dy in ((-14, -6), (12, -10), (-6, 12), (14, 4), (-18, 8), (6, -14), (0, 16)):
        draw.ellipse((cx + dx * scale * sx - 1.5, cy + dy * scale * sy - 1.5, cx + dx * scale * sx + 1.5, cy + dy * scale * sy + 1.5), fill=seed)
    _face(draw, cx, cy - bh * 0.1, bw * 0.42, cy + bh * 0.22, bw * 0.3, bh * 0.14, sx, sy, expression)
    _draw_limbs(draw, cx, cy, bw, bh, sx, sy, swing, flesh, rind_light)


_DRAWERS = {
    "apple": _draw_apple,
    "banana": _draw_banana,
    "orange": _draw_orange,
    "grape": _draw_grape,
    "lemon": _draw_lemon,
    "pineapple": _draw_pineapple,
    "strawberry": _draw_strawberry,
    "watermelon": _draw_watermelon,
}


def _draw_fruit(draw: ImageDraw.ImageDraw, fruit: str, cx: float, cy: float, scale: float, sx: float, sy: float, colors: tuple[RGB, ...], expression: str, swing: float) -> None:
    """Dispatch to the correct fruit drawing function."""
    _DRAWERS.get(fruit, _draw_apple)(draw, cx, cy, scale, sx, sy, colors, expression, swing)


# --------------------------------------------------------------------------
# Setting hints / props
# --------------------------------------------------------------------------


def _draw_setting(
    draw: ImageDraw.ImageDraw,
    setting: str,
    width: float,
    height: float,
    colors: _SceneColors,
    time_value: float,
    local: float,
    scale: float,
) -> None:
    """Simple procedural props that place the character in a recognisable world."""
    prop = colors.prop
    prop_light = _rgb(_mix(prop, (255, 255, 255), 0.28))
    prop_dark = _rgb(_mix(prop, (0, 0, 0), 0.32))
    depth = height * 0.80
    sway = math.sin(time_value * 1.2) * 6 * scale

    if setting == "office":
        draw.rectangle((width * 0.06, depth, width * 0.94, height), fill=prop)
        draw.rectangle((width * 0.06, depth, width * 0.94, depth + 6 * scale), fill=prop_light)
        # Monitor.
        draw.rectangle((width * 0.10, depth - 74 * scale, width * 0.32, depth - 12 * scale), fill=prop_dark)
        draw.rectangle((width * 0.115, depth - 68 * scale, width * 0.305, depth - 18 * scale), fill=_rgb(_mix(prop_light, (140, 200, 255), 0.6)))
        # Paper stack + mug.
        draw.rectangle((width * 0.70, depth - 16 * scale, width * 0.86, depth - 6 * scale), fill=(240, 240, 235))
        draw.rectangle((width * 0.72, depth - 24 * scale, width * 0.88, depth - 14 * scale), fill=(228, 228, 222))
        draw.rectangle((width * 0.44, depth - 26 * scale, width * 0.52, depth - 8 * scale), fill=(210, 120, 90))
        # Nameplate.
        draw.rectangle((width * 0.60, depth + 14 * scale, width * 0.86, depth + 34 * scale), fill=prop_dark)
        draw.line((width * 0.63, depth + 24 * scale, width * 0.83, depth + 24 * scale), fill=(240, 230, 190), width=max(1, int(2 * scale)))

    elif setting == "dmv":
        draw.rectangle((0, depth, width, height), fill=prop)
        draw.rectangle((0, depth, width, depth + 8 * scale), fill=prop_light)
        # Hanging "now serving" board.
        draw.rectangle((width * 0.62, height * 0.10, width * 0.94, height * 0.20), fill=prop_dark)
        for row in range(3):
            y = height * 0.13 + row * 7 * scale
            draw.line((width * 0.65, y, width * 0.91, y), fill=(240, 236, 210), width=max(1, int(2 * scale)))
        # A little queue behind a divider.
        for index in range(3):
            qx = width * (0.08 + index * 0.10)
            draw.ellipse((qx - 8 * scale, height * 0.70 - 8 * scale, qx + 8 * scale, height * 0.70 + 8 * scale), fill=prop_light)
            draw.rectangle((qx - 6 * scale, height * 0.70 + 6 * scale, qx + 6 * scale, height * 0.76), fill=prop_light)
        draw.line((width * 0.02, height * 0.70, width * 0.34, height * 0.70), fill=prop_dark, width=max(2, int(3 * scale)))

    elif setting == "gym":
        # Treadmill deck.
        deck_y = depth + 6
        draw.rounded_rectangle((width * 0.16, deck_y, width * 0.84, deck_y + 26 * scale), radius=int(10 * scale), fill=prop)
        for roller in (0.18, 0.80):
            draw.ellipse((width * roller, deck_y + 4, width * roller + 20 * scale, deck_y + 24 * scale), fill=prop_light)
        # Handle bar.
        draw.line((width * 0.16, deck_y + 6, width * 0.16, deck_y - 70 * scale), fill=prop_light, width=max(3, int(5 * scale)))
        draw.line((width * 0.16, deck_y - 70 * scale, width * 0.40, deck_y - 70 * scale), fill=prop_light, width=max(3, int(5 * scale)))
        # Dumbbell.
        draw.rectangle((width * 0.80, deck_y - 26 * scale, width * 0.92, deck_y - 16 * scale), fill=prop_dark)
        draw.rectangle((width * 0.78, deck_y - 34 * scale, width * 0.82, deck_y - 8 * scale), fill=prop_light)
        draw.rectangle((width * 0.90, deck_y - 34 * scale, width * 0.94, deck_y - 8 * scale), fill=prop_light)
        # Sweat drops.
        for index in range(3):
            drop_x = width * 0.32 + index * 14 * scale + sway
            drop_y = height * 0.30 + index * 12 * scale
            draw.ellipse((drop_x, drop_y, drop_x + 8 * scale, drop_y + 12 * scale), fill=(150, 220, 255))

    elif setting == "union":
        # Two small picketers with signs behind the hero.
        for index, base in enumerate((0.14, 0.84)):
            px = width * base
            py = height * 0.76
            draw.ellipse((px - 10 * scale, py - 10 * scale, px + 10 * scale, py + 10 * scale), fill=(126, 62, 176))
            draw.rectangle((px - 8 * scale, py + 8 * scale, px + 8 * scale, py + 30 * scale), fill=(126, 62, 176))
            sign_top = py - 60 * scale
            draw.line((px, py - 10 * scale, px, sign_top), fill=(120, 90, 50), width=max(2, int(3 * scale)))
            draw.rectangle((px - 26 * scale, sign_top, px + 26 * scale, sign_top + 26 * scale), fill=(238, 232, 214))
            draw.line((px - 18 * scale, sign_top + 9 * scale, px + 18 * scale, sign_top + 9 * scale), fill=(150, 40, 40), width=max(2, int(3 * scale)))
            draw.line((px - 18 * scale, sign_top + 18 * scale, px + 10 * scale, sign_top + 18 * scale), fill=(150, 40, 40), width=max(2, int(3 * scale)))
        draw.rectangle((0, depth + 20, width, height), fill=prop)

    elif setting == "weather":
        # Cloud.
        cloud_x = width * 0.30
        cloud_y = height * 0.16
        for dx, radius in ((-22, 22), (0, 30), (26, 20)):
            draw.ellipse((cloud_x + dx * scale - radius * scale, cloud_y - radius * scale, cloud_x + dx * scale + radius * scale, cloud_y + radius * scale), fill=(236, 240, 246))
        for index in range(5):
            drop_x = cloud_x - 26 * scale + index * 15 * scale + sway
            drop_y = cloud_y + 34 * scale + (index % 2) * 10 * scale
            draw.line((drop_x, drop_y, drop_x - 3 * scale, drop_y + 16 * scale), fill=(150, 210, 255), width=max(2, int(3 * scale)))
        # Sun pops in on alternating beats.
        if local < 0.5:
            sun_x = width * 0.82
            sun_y = height * 0.14
            draw.ellipse((sun_x - 22 * scale, sun_y - 22 * scale, sun_x + 22 * scale, sun_y + 22 * scale), fill=(255, 214, 92))
        # Puddle.
        draw.ellipse((width * 0.18, depth + 20, width * 0.82, depth + 46), fill=(90, 140, 190))

    elif setting == "club":
        # Door frame.
        draw.rounded_rectangle((width * 0.70, height * 0.30, width * 0.98, depth + 40), radius=int(14 * scale), fill=prop)
        draw.rounded_rectangle((width * 0.73, height * 0.33, width * 0.95, depth + 36), radius=int(12 * scale), fill=prop_dark)
        # Velvet rope between two gold posts.
        left_x, right_x = width * 0.08, width * 0.42
        post_top = height * 0.72
        for px in (left_x, right_x):
            draw.rectangle((px - 5 * scale, post_top, px + 5 * scale, depth + 20), fill=(150, 110, 40))
            draw.ellipse((px - 10 * scale, post_top - 12 * scale, px + 10 * scale, post_top + 8 * scale), fill=(226, 182, 70))
        # Catenary sag rope.
        mid_y = post_top + 30 * scale
        draw.line((left_x + 8 * scale, post_top, (left_x + right_x) / 2, mid_y), fill=(190, 40, 60), width=max(3, int(5 * scale)))
        draw.line(((left_x + right_x) / 2, mid_y, right_x - 8 * scale, post_top), fill=(190, 40, 60), width=max(3, int(5 * scale)))
        # Red carpet.
        draw.polygon(
            [
                (width * 0.10, height),
                (width * 0.90, height),
                (width * 0.70, depth + 30),
                (width * 0.30, depth + 30),
            ],
            fill=(120, 24, 40),
        )


# --------------------------------------------------------------------------
# Captions (always inside a 1080x1920 safe area)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class CaptionLayout:
    """A wrap/shrink decision plus the exact on-frame bounding box it occupies."""

    font: ImageFont.FreeTypeFont | ImageFont.ImageFont
    font_size: int
    lines: tuple[str, ...]
    line_height: int
    stroke_width: int
    center_x: float
    top: float
    bbox: tuple[int, int, int, int]
    margin_x: int
    bottom_zone: int


def _text_width(draw: ImageDraw.ImageDraw, text: str, font, stroke_width: int = 0) -> float:
    if not text:
        return 0.0
    box = draw.textbbox((0, 0), text, font=font, stroke_width=stroke_width)
    return float(box[2] - box[0])


def _wrap_lines(text: str, font, max_width: float, draw: ImageDraw.ImageDraw, stroke_width: int) -> list[str]:
    words = str(text).split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        trial = f"{current} {word}"
        if _text_width(draw, trial, font, stroke_width) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    lines.append(current)
    return lines


def layout_caption(text: str, size: tuple[int, int], *, max_lines: int = CAPTION_MAX_LINES) -> CaptionLayout:
    """Wrap and shrink ``text`` until it fits inside the frame safe area.

    The returned ``CaptionLayout.bbox`` is guaranteed to sit inside the frame
    with ``CAPTION_SIDE_MARGIN_MIN`` on each side and clear of the bottom
    ``CAPTION_BOTTOM_UI_ZONE`` (used by the platform's own UI chrome).
    """
    width, height = int(size[0]), int(size[1])
    margin_x = max(CAPTION_SIDE_MARGIN_MIN, int(round(width * 0.074)))
    bottom_zone = max(CAPTION_BOTTOM_UI_ZONE, int(round(height * 0.13)))
    top_limit = int(round(height * 0.09))
    bottom_limit = height - bottom_zone - int(round(height * 0.025))
    available_h = max(40, bottom_limit - top_limit)

    probe = ImageDraw.Draw(Image.new("L", (4, 4)))
    cleaned = " ".join(str(text).split())

    start_size = max(28, int(round(width * 0.115)))
    hard_floor = max(12, int(round(width * 0.026)))

    def candidate(font_size: int) -> CaptionLayout | None:
        stroke = max(2, int(round(font_size * 0.11)))
        max_text_width = width - 2 * margin_x - 2 * stroke
        font = _font(font_size)
        lines = _wrap_lines(cleaned, font, max_text_width, probe, stroke)
        if len(lines) > max_lines:
            return None
        line_height = max(1, int(round(font_size * 1.22)))
        block_h = line_height * len(lines) + 2 * stroke
        if block_h > available_h:
            return None
        line_widths = [_text_width(probe, line, font, stroke) for line in lines]
        block_w = max(line_widths) + 2 * stroke
        left = (width - block_w) / 2.0
        top = bottom_limit - block_h
        bbox = (
            int(math.floor(left)),
            int(math.floor(top)),
            int(math.ceil(left + block_w)),
            int(math.ceil(top + block_h)),
        )
        return CaptionLayout(
            font=font,
            font_size=font_size,
            lines=tuple(lines),
            line_height=line_height,
            stroke_width=stroke,
            center_x=width / 2.0,
            top=top,
            bbox=bbox,
            margin_x=margin_x,
            bottom_zone=bottom_zone,
        )

    chosen = None
    font_size = start_size
    while font_size >= hard_floor:
        chosen = candidate(font_size)
        if chosen is not None:
            break
        font_size -= 2

    if chosen is None:
        # Defensive last resort: cap to max_lines at the smallest legible size.
        font_size = hard_floor
        stroke = max(2, int(round(font_size * 0.11)))
        max_text_width = width - 2 * margin_x - 2 * stroke
        font = _font(font_size)
        lines = _wrap_lines(cleaned, font, max_text_width, probe, stroke)
        if len(lines) > max_lines:
            head = lines[: max_lines - 1]
            tail = " ".join(lines[max_lines - 1 :])
            lines = head + [tail]
        line_height = max(1, int(round(font_size * 1.22)))
        block_h = line_height * len(lines) + 2 * stroke
        block_w = max((_text_width(probe, line, font, stroke) for line in lines), default=0.0) + 2 * stroke
        left = (width - block_w) / 2.0
        top = bottom_limit - block_h
        chosen = CaptionLayout(
            font=font,
            font_size=font_size,
            lines=tuple(lines),
            line_height=line_height,
            stroke_width=stroke,
            center_x=width / 2.0,
            top=top,
            bbox=(
                int(math.floor(left)),
                int(math.floor(top)),
                int(math.ceil(left + block_w)),
                int(math.ceil(top + block_h)),
            ),
            margin_x=margin_x,
            bottom_zone=bottom_zone,
        )
    return chosen


def caption_bbox(text: str, size: tuple[int, int]) -> tuple[int, int, int, int]:
    """Public helper: the exact on-frame box a caption will occupy."""
    return layout_caption(text, size).bbox


def draw_caption(image: Image.Image, text: str, *, cache: dict[str, CaptionLayout] | None = None) -> CaptionLayout:
    """Draw a caption onto ``image`` with an outline and drop shadow."""
    key = " ".join(str(text).split())
    layout = (cache or {}).get(key) or layout_caption(key, image.size)
    if cache is not None:
        cache[key] = layout
    draw = ImageDraw.Draw(image, "RGBA")
    y = layout.top + layout.stroke_width
    for line in layout.lines:
        draw.text(
            (layout.center_x + 2, y + 3),
            line,
            font=layout.font,
            fill=(0, 0, 0, 150),
            anchor="ma",
            stroke_width=layout.stroke_width,
            stroke_fill=(0, 0, 0, 170),
        )
        draw.text(
            (layout.center_x, y),
            line,
            font=layout.font,
            fill=(250, 249, 244, 255),
            anchor="ma",
            stroke_width=layout.stroke_width,
            stroke_fill=(14, 14, 22, 255),
        )
        y += layout.line_height
    return layout


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def _render_scale_for(output_width: int) -> float:
    return min(1.0, 360.0 / max(1.0, float(output_width)))


def _build_frame_renderer(
    story: Any,
    *,
    size: tuple[int, int] = DEFAULT_SIZE,
    audio_timeline: Any | None = None,
    bake_captions: bool = True,
) -> tuple[Any, float, str, str]:
    """Build a ``make_frame(t)`` closure plus (duration, fruit, setting).

    Precomputing palettes/textures once keeps a 30fps 1080x1920 render fast and
    lets tests request a single frame without encoding a video.
    """
    output_width, output_height = size
    # Procedural drawing is intentionally authored at a mobile-friendly
    # working size and then upsampled once. This keeps a 30fps 1080x1920
    # production practical on CPU-only workstations. Captions and the beat
    # marker are drawn after the upscale so the text stays crisp.
    render_scale = _render_scale_for(output_width)
    width = max(96, int(round(output_width * render_scale)))
    height = max(171, int(round(output_height * render_scale)))
    duration = min(30.0, max(1.0, float(getattr(story, "duration_seconds", 15.0) or 15.0)))
    script = str(getattr(story, "voice_script", "surreal story") or "surreal story")
    seed = _stable_seed(script)
    beats = _visual_beats(story, duration, audio_timeline=audio_timeline)
    fruit, setting = _archetype_identity(story, [text for _s, _e, text in beats])
    body_colors = _fruit_colors(fruit)
    scene_variants = _SCENE_VARIANTS.get(setting, _SCENE_VARIANTS["office"])

    random_state = np.random.default_rng(seed)
    sparkle_count = 42
    sparkles = [
        (
            float(random_state.integers(0, width)),
            float(random_state.integers(int(height * 0.06), int(height * 0.72))),
            float(random_state.integers(1, 4)),
        )
        for _ in range(sparkle_count)
    ]

    texture_rng = np.random.default_rng(seed)
    texture = texture_rng.normal(0.0, 4.0, size=(height, width, 1))

    vignette = Image.new("L", (width, height), 0)
    ImageDraw.Draw(vignette).ellipse((width * -0.2, height * -0.1, width * 1.2, height * 1.1), fill=210)
    vignette = vignette.filter(ImageFilter.GaussianBlur(radius=max(12, width // 12)))
    vignette_alpha = Image.eval(vignette, lambda value: 190 - value)

    # Pre-render the caption layout per subtitle to avoid re-measuring fonts
    # on every one of up to 900 frames.
    caption_cache: dict[str, CaptionLayout] = {}

    def _captions() -> list[tuple[float, float, str]]:
        entries: list[tuple[float, float, str]] = []
        for item in getattr(story, "subtitle_script", ()) or ():
            try:
                text, start, end = item
            except (TypeError, ValueError):
                continue
            cleaned = " ".join(str(text).split())
            if not cleaned:
                continue
            start = max(0.0, min(duration, float(start)))
            end = max(start + 0.05, min(duration, float(end)))
            if end <= start:
                continue
            entries.append((start, end, cleaned))
        return entries

    captions = _captions()

    working_scale = width / 540.0

    def make_frame(t: float) -> np.ndarray:
        time_value = max(0.0, min(duration, float(t)))
        beat_index = min(
            len(beats) - 1,
            next((index for index, (start, end, _text) in enumerate(beats) if start <= time_value < end), len(beats) - 1),
        )
        start, end, direction = beats[beat_index]
        beat_length = max(0.05, end - start)
        local = max(0.0, min(1.0, (time_value - start) / beat_length))
        progress = time_value / duration

        # Per-beat scene colours sweep continuously through the palette so the
        # background visibly changes between story stages instead of sitting on
        # one frozen gradient.
        palette_pos = (beat_index + local) / len(scene_variants)
        palette_index = int(palette_pos)
        fade = palette_pos - palette_index
        current = scene_variants[palette_index % len(scene_variants)]
        upcoming = scene_variants[(palette_index + 1) % len(scene_variants)]
        colors = _SceneColors(
            _rgb(_mix(current.top, upcoming.top, fade)),
            _rgb(_mix(current.bottom, upcoming.bottom, fade)),
            _rgb(_mix(current.accent, upcoming.accent, fade)),
            _rgb(_mix(current.prop, upcoming.prop, fade)),
        )

        top = np.array(colors.top, dtype=np.float32)
        bottom = np.array(colors.bottom, dtype=np.float32)
        ratios = np.linspace(0.0, 1.0, height, dtype=np.float32)[:, None, None]
        row_colors = top[None, None, :] * (1.0 - ratios) + bottom[None, None, :] * ratios
        rgb = np.broadcast_to(row_colors, (height, width, 3)).copy()
        rgb = np.clip(rgb + texture, 0, 255).astype(np.uint8)
        gradient = np.empty((height, width, 4), dtype=np.uint8)
        gradient[:, :, :3] = rgb
        gradient[:, :, 3] = 255
        image = Image.fromarray(gradient, "RGBA")
        draw = ImageDraw.Draw(image, "RGBA")

        # Ambient sparkles drift so even a quiet sentence has life.
        for index, (x, y, radius) in enumerate(sparkles):
            drift_x = math.sin(time_value * 0.4 + index) * 9
            drift_y = math.cos(time_value * 0.3 + index * 0.7) * 11
            alpha = 70 + int(50 * (0.5 + 0.5 * math.sin(time_value * 1.4 + index)))
            draw.ellipse((x + drift_x - radius, y + drift_y - radius, x + drift_x + radius, y + drift_y + radius), fill=colors.accent + (alpha,))

        # Character path: a per-beat home position plus a lively wobble, kept
        # inside a comfortable safe band of the frame.
        home = (0.30, 0.52, 0.70, 0.44, 0.62, 0.38)[beat_index % 6]
        path_x = width * (home + 0.05 * math.sin(progress * math.tau * 1.3 + beat_index * 1.7))
        path_x += width * 0.02 * math.sin(time_value * 2.3)
        path_x = max(width * 0.24, min(width * 0.76, path_x))
        # The character sits in the upper third so the caption band (the
        # design system puts its block centre at 52% of the frame) never
        # lands on the face.
        path_y = height * 0.36 + math.sin(time_value * 2.0 + beat_index) * height * 0.03

        halo_radius = width * (0.24 + 0.03 * math.sin(local * math.pi))
        halo = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        ImageDraw.Draw(halo, "RGBA").ellipse(
            (path_x - halo_radius, path_y - halo_radius, path_x + halo_radius, path_y + halo_radius),
            fill=colors.accent + (36,),
        )
        image = Image.alpha_composite(image, halo)
        draw = ImageDraw.Draw(image, "RGBA")

        # Setting hint sits behind the character.
        _draw_setting(draw, setting, width, height, colors, time_value, local, working_scale)

        # Squash-and-stretch pop at each beat transition.
        bounce = math.sin(time_value * math.tau * 3.2)
        beat_pop = max(0.0, 1.0 - local * 4.0)
        sy = 1.0 - 0.16 * max(0.0, bounce) + 0.10 * beat_pop
        sx = 1.0 + 0.12 * max(0.0, bounce) - 0.06 * beat_pop
        swing = math.sin(time_value * math.tau * 2.0)
        char_scale = working_scale * (0.95 + 0.09 * math.sin(beat_index * 1.3))
        expression = _expression_for(time_value, beat_index, direction)
        _draw_fruit(draw, fruit, path_x, path_y, char_scale, sx, sy, body_colors, expression, swing)

        overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        overlay.putalpha(vignette_alpha)
        image = Image.alpha_composite(image, overlay)

        frame_image = image.convert("RGB")
        if (width, height) != (output_width, output_height):
            frame_image = frame_image.resize((output_width, output_height), Image.Resampling.LANCZOS)

        # Crisp full-resolution overlays.
        label = f"{fruit.upper()} · BEAT {beat_index + 1:02d}"
        label_font = _font(max(18, int(round(output_width * 0.030))))
        label_x = max(CAPTION_SIDE_MARGIN_MIN, int(round(output_width * 0.06)))
        label_y = max(int(round(output_height * 0.055)), CAPTION_SIDE_MARGIN_MIN // 2)
        ImageDraw.Draw(frame_image, "RGBA").text(
            (label_x, label_y), label, font=label_font, fill=colors.accent + (220,),
            stroke_width=2, stroke_fill=(0, 0, 0, 160),
        )

        if bake_captions:
            for cap_start, cap_end, cap_text in captions:
                if cap_start <= time_value < cap_end:
                    draw_caption(frame_image, cap_text, cache=caption_cache)
                    break

        return np.asarray(frame_image)

    return make_frame, duration, fruit, setting


def render_surreal_frame(
    story: Any,
    t: float,
    *,
    size: tuple[int, int] = DEFAULT_SIZE,
    audio_timeline: Any | None = None,
) -> np.ndarray:
    """Return a single RGB frame (uint8, HxWx3). Used by tests and previews."""
    make_frame, _duration, _fruit, _setting = _build_frame_renderer(
        story, size=size, audio_timeline=audio_timeline
    )
    return make_frame(float(t))


def render_surreal_video(
    story: Any,
    output_path: str | Path,
    *,
    size: tuple[int, int] = DEFAULT_SIZE,
    fps: int = DEFAULT_FPS,
    audio_timeline: Any | None = None,
    bake_captions: bool = True,
) -> str:
    """Render an original, beat-aware animated fruit video for a story.

    The video is intentionally silent. The normal audio pipeline remains the
    single source of truth for speech, timing, and loudness; captions are baked
    into the frames so their fit can be tested precisely. Pass
    ``bake_captions=False`` when a measured ASS track is burned in later by
    :func:`assemble_surreal_video`, so the two caption systems never stack.
    """
    from moviepy.editor import VideoClip

    make_frame, duration, _fruit, _setting = _build_frame_renderer(
        story, size=size, audio_timeline=audio_timeline, bake_captions=bake_captions
    )
    target = Path(output_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    clip = VideoClip(make_frame=make_frame, duration=duration)
    try:
        clip.write_videofile(
            str(target),
            fps=fps,
            codec="libx264",
            audio=False,
            preset="medium",
            ffmpeg_params=["-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            logger=None,
        )
    finally:
        clip.close()
    return str(target)


def _subtitle_timestamp(seconds: float) -> str:
    milliseconds = max(0, int(round(float(seconds) * 1000.0)))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds_value, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds_value:02d},{millis:03d}"


def _write_srt(story: Any, path: Path, duration: float) -> Path:
    captions = []
    for index, item in enumerate(getattr(story, "subtitle_script", ()) or (), start=1):
        try:
            text, start, end = item
            start = max(0.0, min(duration, float(start)))
            end = max(start + 0.05, min(duration, float(end)))
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        captions.append(
            f"{index}\n{_subtitle_timestamp(start)} --> {_subtitle_timestamp(end)}\n"
            f"{str(text).strip()}\n"
        )
    path.write_text("\n".join(captions), encoding="utf-8")
    return path


def _ffmpeg_binary() -> str:
    """Absolute ffmpeg when the renderer knows one, otherwise plain ``ffmpeg``."""
    try:
        from pipeline.render.ffmpeg_renderer import ffmpeg_bin

        return ffmpeg_bin()
    except Exception:  # noqa: BLE001 - PATH lookup is still a valid fallback
        return "ffmpeg"


def _stage_caption_track(ass_path: str | Path) -> tuple[Path, str]:
    """Copy an ASS track (and the project fonts) into a relative workdir.

    libass resolves ``fontsdir`` and the filter argument relative to the process
    working directory, so the files are staged together and ffmpeg is run with
    ``cwd`` set to that directory. That avoids Windows drive-colon escaping in
    the filtergraph.
    """
    source = Path(ass_path)
    if not source.is_file():
        raise FileNotFoundError(f"caption track not found: {source}")
    workdir = Path(tempfile.mkdtemp(prefix="surreal_ass_"))
    shutil.copyfile(source, workdir / "captions.ass")
    try:
        from pipeline.render.ffmpeg_renderer import _stage_fonts

        _stage_fonts(workdir)
    except Exception:  # noqa: BLE001 - missing fonts must not block assembly
        pass
    return workdir, "ass=captions.ass:fontsdir=."


def assemble_surreal_video(
    story: Any,
    visual_path: str | Path,
    audio_path: str | Path,
    output_path: str | Path,
    *,
    target_resolution: tuple[int, int] = (1080, 1920),
    target_fps: int = 30,
    ass_path: str | Path | None = None,
) -> str:
    """Mux the procedural world, measured audio, and captions in one pass.

    By default captions are already drawn into the visual bed by
    :func:`render_surreal_video`, so this step only normalises the frame size
    and swaps in the measured audio track. Pass ``ass_path`` when the bed was
    rendered with ``bake_captions=False``: the track is staged next to the
    project fonts and burned in by libass on the same pass.
    """
    output = Path(output_path).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    duration = max(1.0, float(getattr(story, "duration_seconds", 1.0) or 1.0))

    width, height = target_resolution
    vf = (
        f"scale={int(width)}:{int(height)}:force_original_aspect_ratio=decrease,"
        f"pad={int(width)}:{int(height)}:(ow-iw)/2:(oh-ih)/2:color=black"
    )
    workdir: Path | None = None
    if ass_path:
        workdir, ass_filter = _stage_caption_track(ass_path)
        vf = f"{vf},{ass_filter}"
    command = [
        _ffmpeg_binary(), "-y",
        "-i", str(Path(visual_path).expanduser().resolve()),
        "-i", str(Path(audio_path).expanduser().resolve()),
        "-t", f"{duration:.3f}",
        "-map", "0:v:0",
        "-map", "1:a:0",
        "-vf", vf,
        "-r", str(int(target_fps)),
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "192k",
        "-movflags", "+faststart",
        str(output),
    ]
    try:
        completed = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=900,
            cwd=str(workdir) if workdir is not None else None,
        )
    finally:
        if workdir is not None:
            shutil.rmtree(workdir, ignore_errors=True)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "FFmpeg failed")[-2000:]
        raise RuntimeError(f"Surreal FFmpeg assembly failed: {detail}")
    return str(output)
