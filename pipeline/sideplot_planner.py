"""Turn a finished Sideplot script into a structured scene plan.

Plain narration is the expected input. Optional annotations
(``[0:00-0:03]`` / ``VOICE:`` / ``VISUAL:`` / ``SFX:`` / ``TEXT:`` /
``MUSIC:`` / ``TRANSITION:`` / ``MOVE:``) refine the result but are never
required. The plan is the single source of truth the package writer turns
into a production package, and every decision it records is inspectable
before any money is spent.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping

from core.config import SIDELPLOT_PROFILE, SideplotProfile
from pipeline.artifacts import slugify
from pipeline.social_metadata import BRAND_TAGS, _fit, _is_tag_word, _tokens
from pipeline.title_ctr import MAX_TITLE_LEN, STRONG_HOOK_WORDS, select_best_title


_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+")
_CLAUSE_BREAK = re.compile(r"(?:,\s+(?:but|and|then|so|because|which|while)\s+|;\s+|\s+—\s+)")
_COMMA_BREAK = re.compile(r",\s+")
_WORD = re.compile(r"[A-Za-z0-9’'\-]+")
_TIMECODE = re.compile(
    r"^\[\s*(\d+):(\d{2}(?:[.,]\d+)?)\s*(?:[-–—~]\s*(\d+):(\d{2}(?:[.,]\d+)?))?\s*\]$"
)
_ANNOTATION_KEYS = {
    "voice": "narration",
    "narration": "narration",
    "say": "narration",
    "line": "narration",
    "visual": "visual",
    "visuals": "visual",
    "video": "visual",
    "broll": "visual",
    "footage": "visual",
    "sfx": "sfx",
    "sound": "sfx",
    "text": "text",
    "overlay": "text",
    "title": "text",
    "music": "music",
    "transition": "transition",
    "move": "motion",
    "motion": "motion",
    "camera": "motion",
    "emphasis": "emphasis",
    "duration": "duration",
}
_KEY_LINE = re.compile(r"^([A-Za-z]{3,12})\s*:\s*(.+)$")

# Concepts that deserve a concrete, real-world visual instead of stock mood.
CONCEPT_QUERIES: dict[str, tuple[str, ...]] = {
    "radio": ("shortwave radio receiver", "radio receiver close up", "radio broadcast studio"),
    "buzzing": ("radio static waveform", "signal on an oscilloscope screen"),
    "buzz": ("radio static waveform", "signal on an oscilloscope screen"),
    "humming": ("radio static waveform", "signal on an oscilloscope screen"),
    "talking": ("microphone close up", "radio studio microphone"),
    "voice": ("microphone close up", "vintage microphone"),
    "interrupted": ("radio equipment close up", "signal on an oscilloscope screen"),
    "broadcast": ("radio broadcast studio", "transmitter room", "broadcast antenna"),
    "broadcasting": ("radio broadcast studio", "transmitter room", "broadcast antenna"),
    "transmitter": ("radio transmitter equipment", "antenna transmitting"),
    "receiver": ("radio receiver close up", "communications receiver equipment"),
    "shortwave": ("shortwave radio antenna", "radio communications equipment"),
    "signal": ("oscilloscope waveform", "spectrum analyzer display"),
    "spectrum": ("radio spectrum waterfall display", "frequency analyzer screen"),
    "frequency": ("radio tuning dial close up", "frequency counter display"),
    "transmission": ("radio transmitter equipment", "antenna transmitting"),
    "transmitting": ("antenna transmitting", "radio transmitter equipment"),
    "microphone": ("vintage microphone close up", "studio microphone"),    "recording": ("tape recorder reels", "audio tape machine"),
    "map": ("world map close up", "political map"),
    "document": ("archival document scan", "typewritten page"),
    "screenshot": ("website screenshot page", "computer screen close up"),
    "waveform": ("audio waveform display", "sound wave screen"),
    "satellite": ("satellite in orbit", "satellite ground station dish"),
    "server": ("server room racks", "data center corridor"),
    "computer": ("vintage computer close up", "code on a screen"),
    "phone": ("old mobile phone close up", "landline telephone"),
    "archive": ("archive shelves documents", "archival filing cabinets"),
    "space": ("telescope observing night sky", "night sky stars"),
    "ocean": ("ocean waves surface", "underwater reef"),
    "city": ("city street at night", "city skyline"),
    "train": ("train passing tracks", "railway station platform"),
    "plane": ("aircraft in flight", "airport runway"),
    "war": ("military radar station", "military vehicle night"),
    "military": ("military radio station", "radar station at night"),
    "network": ("network operations center", "server room racks"),
    "station": ("radio station studio", "antenna tower"),
    "code": ("morse code key", "telegraph message"),
    "message": ("telegram printed message", "coded telegram document"),
    "letters": ("typewritten letter page", "telegraph tape"),
    "nuclear": ("nuclear power plant cooling towers", "reactor facility"),
    "always": ("city lights at night", "clock face close up"),
    "active": ("transmitter indicator lights", "equipment status lights"),
    "forest": ("dense forest fog", "forest path daylight"),
    "money": ("stack of banknotes close up", "currency printing"),
    "hospital": ("hospital corridor", "hospital ward"),
    "school": ("empty classroom", "school hallway"),
}

_MOOD_QUERIES: dict[str, str] = {
    "hook": "atmospheric close up detail",
    "setup": "everyday environment detail",
    "escalation": "dark atmospheric motion",
    "turn": "close up detail shallow focus",
    "reveal": "striking detail lighting",
    "payoff": "wide establishing shot",
}

# A shot whose whole visual direction is one of these will be filled with stock
# footage that could belong to any story, so the plan reports it instead.
_MOOD_QUERY_VALUES = {value.casefold() for value in _MOOD_QUERIES.values()}

_SFX_CUES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("radio", "static", "signal", "broadcast", "transmission", "hiss"), "radio_static"),
    (("click", "switch", "beep", "tone", "dialling", "dial"), "transmission_click"),
    (("thunder", "impact", "boom", "crash", "hit", "slam"), "subtle_impact"),
    (("tape", "cassette", "vintage", "old recording", "reel"), "tape_noise"),
    (("type", "typing", "keyboard", "clicking"), "ui_click"),
    (("wind", "room tone", "ambience", "atmosphere", "hallway"), "room_tone"),
)

_TURN_CUES = ("but ", "until ", "turns out", "except", "suddenly", "however", "then one", "what happened")
_REVEAL_CUES = (
    "turns out", "actually", "the reason", "the truth", "was probably", "wasn't", "was not",
    "turned out", "nobody knows", "no one knows", "it was really", "mistranscription", "in fact",
)
_ESCALATION_CUES = (
    "every ", "always", "still", "never", "decades", "centuries", "millions", "billions",
    "thousands", "only ever", "24 hours", "around the clock", "non-stop",
)
_CTA_CUES = ("subscribe", "follow me", "like this", "comment below", "smash that", "part two")

# Claims the script presents as belief rather than fact. These scenes must be
# labelled as unconfirmed on screen and may never use authentic-source framing.
_SPECULATION_CUES = (
    "some believed", "some believe", "some listeners believe", "some think", "some say",
    "some thought", "some people", "many believed", "many thought", "others believe",
    "others believed", "others thought", "others say", "others tied", "others claim",
    "believed", "theory", "rumor", "rumour", "speculat", "never been confirmed",
    "not confirmed", "unconfirmed", "allegedly", "reportedly", "supposedly", "claimed",
    "conspiracy", "scientists think", "experts say",
)

_UNIT_ABBREVIATIONS: dict[str, str] = {
    "kilohertz": "kHz", "khz": "kHz", "hertz": "Hz", "megahertz": "MHz", "mhz": "MHz",
    "gigahertz": "GHz", "kilometers": "km", "kilometres": "km", "kilometers ": "km",
    "meters": "m", "metres": "m", "miles": "mi", "feet": "ft", "years": "years",
    "percent": "%", "degrees": "°", "celsius": "°C", "fahrenheit": "°F",
    "megabytes": "MB", "gigabytes": "GB", "terabytes": "TB", "dollars": "$", "euros": "€",
}

_STOPWORDS = frozenset(
    """a an and are as at be been but by can could did do does for from had has have he her here hers him his
    how i if in into is it its just like me more most my no nor not of on once one only or other our out over own
    same she so some such than that the their them then there these they this those through to too under until up
    very was we were what when where which while who whom why will with would you your it's every""".split()
)

_NUMBER_WORDS = frozenset(
    """zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen
    sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety hundred
    thousand million billion""".split()
)

# Pronouns and hedges carry no visual meaning, so they must never become a search.
_WEAK_KEYWORDS = frozenset(
    """nobody somebody anyone everyone something anything nothing really actually probably maybe
    perhaps already always never still even also just very quite rather almost enough unless""".split()
)

# Words that must not end or begin a shot: the cut would break the phrase.
_NO_TRAILING_BREAK = frozenset(
    "a an the to of for in on at by from with and or but that which into onto over under near as is are was were".split()
)
_NO_LEADING_BREAK = frozenset(
    "a an the to of for in on at by from with and or but that which into onto over under near as is are was were".split()
)

_EMPHASIS_WORDS = frozenset(
    """decades never still every always only suddenly nobody everyone real actual actually exactly
    impossible believed theory rumored""".split()
)

_SALIENT_VERBS = frozenset(
    """run runs running drive drives driving walk walks walking move moves moving fly flies flying
    record records recording broadcast broadcasts broadcasting speak speaks talking read reads reading""".split()
)

_GRAPHIC_CUES = (
    "map", "chart", "graph", "screenshot", "document", "waveform", "spectrum", "frequency", "kilohertz",
    "logo", "sign", "label", "newspaper", "headline", "timeline", "calendar", "diagram", "photo",
    "photograph", "picture", "image", "wikipedia", "archive", "receipt", "number",
)


@dataclass(frozen=True)
class ScriptBeat:
    """One narration block with whatever annotations the author supplied."""

    index: int
    narration: str
    annotations: Mapping[str, str] = field(default_factory=dict)
    timecode: str = ""

    def get(self, key: str, default: str = "") -> str:
        return str(self.annotations.get(key, default) or default).strip()


@dataclass(frozen=True)
class ScenePlan:
    """Everything the rest of the pipeline needs to know about one shot."""

    scene_id: str
    narration: str
    purpose: str
    estimated_duration: float
    keywords: tuple[str, ...] = ()
    entities: tuple[str, ...] = ()
    visual_queries: tuple[str, ...] = ()
    preferred_asset: str = "video"
    prefer_real_footage: bool = True
    allow_image: bool = True
    allow_graphic: bool = False
    motion: str = "static"
    transition: str = "cut"
    hold_after: float = 0.0
    text_overlay: str = ""
    overlay_position: str = "top"
    caveat: str = ""
    emphasis: tuple[str, ...] = ()
    sfx: tuple[str, ...] = ()
    music_intensity: float = 0.4
    authentic_audio: bool = False
    silence_after: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        for key, value in list(payload.items()):
            if isinstance(value, tuple):
                payload[key] = list(value)
        return payload


@dataclass(frozen=True)
class ScriptPlan:
    """The complete planning result for one script."""

    content_id: str
    topic: str
    series: str
    target_duration: float
    scenes: tuple[ScenePlan, ...] = ()
    hook_overlay: str = ""
    emphasis_words: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    retention: Mapping[str, Any] = field(default_factory=dict)
    authentic_audio_requests: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "content_id": self.content_id,
            "topic": self.topic,
            "series": self.series,
            "target_duration": self.target_duration,
            "hook_overlay": self.hook_overlay,
            "emphasis_words": list(self.emphasis_words),
            "scenes": [scene.to_dict() for scene in self.scenes],
            "metadata": dict(self.metadata),
            "retention": dict(self.retention),
            "authentic_audio_requests": list(self.authentic_audio_requests),
            "warnings": list(self.warnings),
        }


def parse_script(text: str) -> tuple[ScriptBeat, ...]:
    """Split a script into narration beats, honouring optional annotations."""
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    beats: list[ScriptBeat] = []
    pending: dict[str, str] = {}
    pending_timecode = ""
    narration_lines: list[str] = []
    saw_annotation = False

    def flush() -> None:
        nonlocal pending, pending_timecode, narration_lines
        if narration_lines or pending:
            beats.append(
                ScriptBeat(
                    index=len(beats) + 1,
                    narration=" ".join(part.strip() for part in narration_lines if part.strip()).strip(),
                    annotations=dict(pending),
                    timecode=pending_timecode,
                )
            )
        pending = {}
        pending_timecode = ""
        narration_lines = []

    blank_seen = False
    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            blank_seen = True
            continue
        was_blank, blank_seen = blank_seen, False
        timecode_match = _TIMECODE.match(line)
        if timecode_match:
            flush()
            pending_timecode = line.strip("[]").strip()
            continue
        key_match = _KEY_LINE.match(line)
        if key_match and key_match.group(1).lower() in _ANNOTATION_KEYS:
            saw_annotation = True
            key = _ANNOTATION_KEYS[key_match.group(1).lower()]
            value = key_match.group(2).strip()
            if key == "narration":
                # A VOICE line after a blank line opens a new beat, so each block keeps its own VISUAL.
                if was_blank and narration_lines:
                    flush()
                narration_lines.append(value)
            elif key in {"visual", "sfx", "emphasis"}:
                parts = [part.strip() for part in re.split(r"[/,|]", value) if part.strip()]
                merged = pending.get(key, "")
                pending[key] = f"{merged}, {', '.join(parts)}" if merged else ", ".join(parts)
            else:
                pending[key] = value
            continue
        if _KEY_LINE.match(line) and key_match:
            # An unknown directive is content, not an instruction.
            narration_lines.append(line)
            continue
        narration_lines.append(line)
    flush()

    if not saw_annotation:
        return tuple(
            ScriptBeat(index=index, narration=sentence)
            for index, sentence in enumerate(_split_sentences(" ".join(b.narration for b in beats)), 1)
        )

    resolved: list[ScriptBeat] = []
    for beat in beats:
        if beat.narration:
            sentences = _split_sentences(beat.narration) if len(beat.narration) > 160 else [beat.narration]
            for position, sentence in enumerate(sentences):
                resolved.append(
                    ScriptBeat(
                        index=len(resolved) + 1,
                        narration=sentence,
                        annotations=beat.annotations if position == 0 else {},
                        timecode=beat.timecode if position == 0 else "",
                    )
                )
        elif resolved:
            previous = resolved[-1]
            merged = {**previous.annotations, **beat.annotations}
            resolved[-1] = ScriptBeat(
                index=previous.index, narration=previous.narration, annotations=merged, timecode=previous.timecode
            )
    return tuple(resolved)


def plan_script(
    text: str,
    *,
    topic: str = "",
    content_id: str = "",
    series: str = "",
    profile: SideplotProfile | None = None,
    source_path: str | Path | None = None,
    fiction: bool | None = None,
) -> ScriptPlan:
    """Build the scene plan for a finished script.

    ``fiction`` declares the script's intent to the metadata writer; see
    ``_metadata``. Leaving it unset keeps the genre-inference fallback.
    """
    profile = profile or SIDELPLOT_PROFILE
    beats = parse_script(text)
    if not beats:
        raise ValueError("The script contains no narration to plan.")
    warnings: list[str] = []
    full_text = " ".join(beat.narration for beat in beats)
    entities = _entities(full_text)
    resolved_topic = _clean(topic) or _derive_topic(full_text, entities, source_path)
    narration_units = _narration_units(beats, profile)

    # Truncating here would quietly cut the author's ending off the video, so an
    # over-long script is refused with the numbers needed to fix it.
    if len(narration_units) > profile.max_scenes:
        spoken_words = sum(len(_WORD.findall(unit[1])) for unit in narration_units)
        budget_words = round(spoken_words * profile.max_scenes / len(narration_units))
        raise ValueError(
            f"This script needs {len(narration_units)} shots but the Sideplot budget is "
            f"{profile.max_scenes}, and the words after the cut would never be spoken. "
            f"Trim it to about {budget_words} words, split it into two scripts, or raise "
            f"SIDEPLOT_MAX_SCENES (currently {profile.max_scenes})."
        )
    estimated = sum(_estimate_seconds(unit[1], profile) for unit in narration_units)
    if estimated > profile.max_duration_seconds:
        raise ValueError(
            f"This script narrates for about {estimated:.0f}s; the Sideplot maximum is "
            f"{profile.max_duration_seconds:.0f}s. Trim it or split it into two scripts."
        )

    total_shots = len(narration_units)
    scenes: list[ScenePlan] = []
    last_overlay_index = -profile.overlay_scene_gap
    overlay_count = 0
    used_overlay_stems: set[str] = set()
    for index, unit in enumerate(narration_units):
        beat, narration = unit
        purpose = _purpose(index, total_shots, narration)
        queries = _visual_queries(beat, narration, resolved_topic, entities, purpose)
        preferred, allow_image, allow_graphic, real_footage = _visual_preference(narration, queries, purpose)
        overlay, position = _text_overlay(
            beat, narration, purpose, entities, index, last_overlay_index, overlay_count, profile, used_overlay_stems
        )
        if overlay:
            last_overlay_index = index
            overlay_count += 1
        sfx = _sfx(beat, narration)
        emphasis = _emphasis(narration)
        motion = _motion(beat, preferred, allow_graphic)
        if index == 0 and motion == "static":
            motion = "slow_zoom"  # the opening shot must move inside the first 2-3 s (images only; video already moves)
        hold_after, silence_after = _holds(narration, purpose, index, total_shots)
        scenes.append(
            ScenePlan(
                scene_id=f"scene_{index + 1:02d}",
                narration=narration,
                purpose=purpose,
                estimated_duration=_estimate_seconds(narration, profile),
                keywords=_keywords(narration),
                entities=tuple(entity for entity in entities if entity.lower() in narration.lower())[:3],
                visual_queries=queries,
                preferred_asset=preferred,
                prefer_real_footage=real_footage,
                allow_image=allow_image,
                allow_graphic=allow_graphic,
                motion=motion,
                transition=_transition(beat, purpose),
                hold_after=hold_after,
                text_overlay=overlay,
                overlay_position=position,
                caveat=_caveat(beat.narration, narration),
                emphasis=emphasis,
                sfx=sfx,
                music_intensity=_music_intensity(purpose, index, total_shots),
                authentic_audio=_wants_authentic_audio(narration),
                silence_after=silence_after,
            )
        )

    target_duration = round(sum(scene.estimated_duration for scene in scenes) + sum(s.hold_after for s in scenes), 2)
    emphasis_words = _plan_emphasis_words(scenes)
    retention = _retention_report(scenes, profile)
    warnings.extend(retention.pop("messages", []))
    if target_duration > profile.max_duration_seconds:
        warnings.append(
            f"Estimated narration is {target_duration:.1f}s; the Sideplot maximum is {profile.max_duration_seconds:.0f}s."
        )
    if target_duration < profile.min_duration_seconds:
        warnings.append(
            f"Estimated narration is {target_duration:.1f}s; the Sideplot minimum is {profile.min_duration_seconds:.0f}s."
        )
    resolved_id = _clean(content_id) or f"{slugify(resolved_topic, 40)}_{_script_digest(full_text)}"
    # Series/part info drives the "(Part N)" title suffix, so it is resolved
    # once here and handed to _metadata. YouTube descriptions no longer carry
    # a part/series line.
    display_series, plan_part, plan_total = _series_parts(
        _clean(series) or profile.series, resolved_id, resolved_topic
    )
    plan = ScriptPlan(
        content_id=resolved_id,
        topic=resolved_topic,
        series=_clean(series) or profile.series,
        target_duration=target_duration,
        scenes=tuple(scenes),
        hook_overlay=(scenes[0].text_overlay or short_hook(scenes[0].narration or resolved_topic, 8)) if scenes else "",
        emphasis_words=emphasis_words,
        metadata=_metadata(
            resolved_topic,
            scenes,
            entities,
            series=display_series,
            part=plan_part,
            total_parts=plan_total,
            fiction=fiction,
        ),
        retention=retention,
        authentic_audio_requests=tuple(
            f"{scene.scene_id}: {scene.narration}" for scene in scenes if scene.authentic_audio
        ),
        warnings=tuple(warnings),
    )
    return plan


def plan_from_file(
    path: str | Path,
    *,
    topic: str = "",
    content_id: str = "",
    series: str = "",
    profile: SideplotProfile | None = None,
    fiction: bool | None = None,
) -> ScriptPlan:
    """Plan a script stored on disk."""
    script_path = Path(path).expanduser()
    text = script_path.read_text(encoding="utf-8")
    return plan_script(
        text,
        topic=topic or _topic_from_filename(script_path),
        content_id=content_id,
        series=series,
        profile=profile,
        source_path=script_path,
        fiction=fiction,
    )


def _split_sentences(text: str) -> list[str]:
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    if not flat:
        return []
    parts = [part.strip() for part in _SENTENCE_BREAK.split(flat) if part.strip()]
    merged: list[str] = []
    for part in parts:
        if merged and len(_WORD.findall(part)) <= 2:
            merged[-1] = f"{merged[-1]} {part}"
        else:
            merged.append(part)
    return merged or [flat]


def _narration_units(
    beats: Iterable[ScriptBeat], profile: SideplotProfile
) -> list[tuple[ScriptBeat, str]]:
    """Split long beats so no shot runs longer than the retention budget."""
    units: list[tuple[ScriptBeat, str]] = []
    for beat in beats:
        narration = beat.narration.strip()
        if not narration:
            continue
        if _estimate_seconds(narration, profile) <= profile.max_shot_seconds:
            units.append((beat, narration))
            continue
        for piece in _split_long_narration(narration, profile):
            units.append((ScriptBeat(beat.index, piece, beat.annotations, beat.timecode), piece))
    return units


def _split_long_narration(narration: str, profile: SideplotProfile) -> list[str]:
    """Break an over-long line at clause boundaries, never mid-word."""
    limit = profile.max_shot_seconds
    pieces = _greedy_split(narration, _CLAUSE_BREAK, limit, profile)

    # A line with no conjunction break still has to change visual. Prefer the
    # comma that yields the most even two shots, because that is where the
    # natural pause and the cut land together.
    relaxed: list[str] = []
    for piece in pieces:
        if _estimate_seconds(piece, profile) <= limit:
            relaxed.append(piece)
            continue
        balanced = _balanced_comma_split(piece, limit, profile)
        relaxed.extend(balanced or [piece])

    result: list[str] = []
    for piece in relaxed:
        # Last resort: cut on a word boundary, choosing the longest prefix that
        # still fits the shot budget so no single shot runs long.
        while _estimate_seconds(piece, profile) > limit * 1.2:
            words = piece.split()
            count = next(
                (
                    size
                    for size in range(len(words) - 1, 1, -1)
                    if _estimate_seconds(" ".join(words[:size]), profile) <= limit * 1.2
                ),
                None,
            )
            if count is None or count < max(2, int(len(words) * 0.35)):
                count = max(2, int(len(words) * 0.55))
            if len(words) - count < 3:
                # Never leave a stub shot behind; move the cut earlier instead.
                count = max(2, len(words) - 3)
            head = " ".join(words[:count])
            if not head or head == piece:
                break
            result.append(head)
            piece = piece[len(head) :].strip()
        if piece:
            result.append(piece)
    return [part for part in result if _WORD.findall(part)]


def _greedy_split(narration: str, pattern: re.Pattern[str], limit: float, profile: SideplotProfile) -> list[str]:
    """Cut at clause boundaries, keeping each delimiter with the words before it."""
    pieces: list[str] = []
    start = 0
    for match in pattern.finditer(narration):
        end = match.end()
        if _estimate_seconds(narration[start:end], profile) > limit and end > start:
            pieces.append(narration[start:end].strip())
            start = end
    pieces.append(narration[start:].strip())
    return [piece for piece in pieces if piece]


def _balanced_comma_split(piece: str, limit: float, profile: SideplotProfile) -> list[str] | None:
    """Split at the comma that gives two shots of near-equal spoken length."""
    best: tuple[float, str, str] | None = None
    for match in _COMMA_BREAK.finditer(piece):
        cut = match.end()
        if not _safe_break(piece, cut):
            continue
        left = piece[:cut].strip()
        right = piece[cut:].strip()
        if not left or not right:
            continue
        left_seconds = _estimate_seconds(left, profile)
        right_seconds = _estimate_seconds(right, profile)
        overshoot = max(0.0, left_seconds - limit) + max(0.0, right_seconds - limit)
        score = overshoot * 2 + abs(left_seconds - right_seconds)
        if best is None or score < best[0]:
            best = (score, left, right)
    if best is None:
        return None
    _, left, right = best
    if max(_estimate_seconds(left, profile), _estimate_seconds(right, profile)) > limit * 1.3:
        return None
    return [left, right]


def _safe_break(text: str, cut: int) -> bool:
    """Reject a cut that would strand a function word on the left.

    ``cut`` points just after the delimiter, so the left piece keeps its
    punctuation and the right piece starts the next phrase. Only a dangling
    left-hand word breaks the sentence, which is what this guards.
    """
    left = text[:cut].rstrip().rstrip(",;:.!?").casefold()
    if not left:
        return False
    return left.split()[-1] not in _NO_TRAILING_BREAK


def _estimate_seconds(narration: str, profile: SideplotProfile) -> float:
    words = len(_WORD.findall(narration))
    pauses = narration.count("...") * 0.35 + narration.count("—") * 0.2
    return round(max(0.8, words / max(1.0, profile.words_per_second) + pauses), 2)


def _purpose(index: int, total: int, narration: str) -> str:
    lowered = f" {narration.lower()} "
    if index == 0:
        return "hook"
    if any(cue in lowered for cue in _TURN_CUES):
        return "turn"
    if any(cue in lowered for cue in _REVEAL_CUES):
        return "reveal"
    if index == total - 1:
        return "payoff"
    if any(cue in lowered for cue in _ESCALATION_CUES):
        return "escalation"
    return "setup" if index <= 1 else "escalation"


def _entities(text: str) -> tuple[str, ...]:
    """Proper nouns, call signs and numbers that name the story's real subjects."""
    found: list[str] = []
    pattern = re.compile(
        r"\b(?:[A-Z]{2,}[-\d]*|[A-Z][a-zA-Z]{2,}(?:[-\s][A-Z][a-zA-Z]{2,})*|\d[\d,.]*\s?(?:kilohertz|kHz|hertz|Hz|megahertz|percent|%|years?))\b"
    )
    first_word_start = len(text) - len(text.lstrip())
    for match in pattern.finditer(text):
        token = match.group(0).strip()
        lowered = token.lower()
        if not token or lowered in _STOPWORDS or lowered in _NUMBER_WORDS or lowered in _WEAK_KEYWORDS:
            continue
        # A capitalised first word is usually sentence case, not a proper noun.
        if match.start() == first_word_start:
            continue
        if token not in found:
            found.append(token)
    return tuple(found[:8])


def _keywords(narration: str) -> tuple[str, ...]:
    counts: dict[str, int] = {}
    for word in (match.group(0).lower() for match in _WORD.finditer(narration)):
        if word in _STOPWORDS or word in _WEAK_KEYWORDS or len(word) < 4 or word.isdigit():
            continue
        counts[word] = counts.get(word, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple(word for word, _ in ordered[:6])


def _derive_topic(text: str, entities: tuple[str, ...], source_path: str | Path | None) -> str:
    first = _split_sentences(text)
    if first:
        candidate = first[0].strip()
        if 8 <= len(candidate) <= 60:
            return candidate.rstrip(".")
    if entities:
        return " / ".join(entities[:2])
    if source_path:
        return Path(source_path).stem.replace("-", " ").replace("_", " ").strip()
    return "Sideplot story"


def _topic_from_filename(script_path: Path) -> str:
    stem = script_path.stem.replace("-", " ").replace("_", " ").strip()
    return stem if len(stem) >= 4 else ""


def _clean(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _script_digest(text: str) -> str:
    normalized = re.sub(r"\W+", " ", str(text or "").lower()).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:6]


def _visual_queries(
    beat: ScriptBeat, narration: str, topic: str, entities: tuple[str, ...], purpose: str
) -> tuple[str, ...]:
    """Concrete subject queries first, mood words only as a last resort."""
    queries: list[str] = []
    annotated = beat.get("visual")
    if annotated:
        queries.extend(part.strip() for part in re.split(r"[/,|]", annotated) if part.strip())
    lowered = narration.lower()
    # Concepts describe what the shot shows, so they lead. The story's
    # identifier leads when there is no concept, because a nickname like "The
    # Buzzer" on its own finds doorbells and game shows.
    matched = [concept for concept in CONCEPT_QUERIES if concept in lowered]
    for concept in matched[:2]:
        queries.extend(CONCEPT_QUERIES[concept][:2])
    clean_topic = _clean(re.sub(r"[/|]+", " ", topic)).lower()
    topic_is_identifier = clean_topic if any(char.isdigit() for char in clean_topic) else ""
    if topic_is_identifier and not queries:
        queries.append(topic_is_identifier)
    for entity in entities:
        if entity.lower() in lowered:
            queries.append(entity.lower())
            break
    if not topic_is_identifier and clean_topic:
        queries.append(clean_topic)
    queries.append(_MOOD_QUERIES.get(purpose, ""))
    deduped: list[str] = []
    for query in queries:
        normalized = _clean(query).lower()
        if normalized and normalized not in {item.lower() for item in deduped}:
            deduped.append(_clean(query))
    return tuple(deduped[:3])


def _visual_preference(narration: str, queries: tuple[str, ...], purpose: str) -> tuple[str, bool, bool, bool]:
    """Pick the honest visual type for a shot; the ranker may still fall back."""
    lowered = narration.lower()
    named_graphic = any(cue in lowered for cue in _GRAPHIC_CUES)
    allow_graphic = named_graphic or purpose in {"turn", "reveal"}
    motion_words = [word for word in _WORD.findall(lowered) if word in _SALIENT_VERBS]
    if named_graphic and not motion_words:
        return "graphic", False, True, False
    if motion_words or purpose in {"escalation", "turn", "payoff"}:
        return "video", True, allow_graphic, True
    return "image", True, allow_graphic, False


def _motion(beat: ScriptBeat, preferred: str, allow_graphic: bool) -> str:
    requested = beat.get("motion").lower()
    if requested in {"static", "slow_zoom", "slow_pan"}:
        return requested
    if requested in {"zoom", "push_in", "ken_burns"}:
        return "slow_zoom"
    if requested in {"pan", "push", "drift"}:
        return "slow_pan"
    if preferred == "video" or allow_graphic:
        return "static"
    return "slow_zoom"


def _transition(beat: ScriptBeat, purpose: str) -> str:
    requested = beat.get("transition").lower()
    if requested in {"cut", "fade", "hard_cut"}:
        return "fade" if requested == "fade" else "cut"
    return "cut"


def _sfx(beat: ScriptBeat, narration: str) -> tuple[str, ...]:
    declared = beat.get("sfx")
    if declared:
        names: list[str] = []
        for part in re.split(r"[/,|]", declared):
            slug = re.sub(r"[^a-z0-9]+", "_", part.strip().lower()).strip("_")
            if slug and slug not in names:
                names.append(slug)
        return tuple(names[:2])
    lowered = narration.lower()
    matches = [name for cues, name in _SFX_CUES if any(cue in lowered for cue in cues)]
    return tuple(matches[:1])


def _emphasis(narration: str) -> tuple[str, ...]:
    words = _WORD.findall(narration)
    hits = [word for word in words if word.isupper() and len(word) > 2]
    hits += [word for word in words if word.lower() in _EMPHASIS_WORDS]
    hits += [word for word in words if any(char.isdigit() for char in word)]
    unique: list[str] = []
    for word in hits:
        if word.lower() not in {item.lower() for item in unique}:
            unique.append(word)
    return tuple(unique[:2])


def _plan_emphasis_words(scenes: Iterable[ScenePlan]) -> tuple[str, ...]:
    counts: dict[str, int] = {}
    for scene in scenes:
        for word in scene.emphasis:
            counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple(word for word, _ in ranked[:6])


def _short_fact(narration: str) -> str:
    """Compress a numeric or named fact into a readable overlay."""
    match = re.search(
        r"\b(\d[\d,.]*)\s*(kilohertz|kilohertz\w*|hertz|megahertz|megabytes?|gigabytes?|terabytes?|percent|%|years?|meters?|kilometres?|kilometers?|miles?)\b",
        narration,
        re.IGNORECASE,
    )
    if match:
        unit = _UNIT_ABBREVIATIONS.get(match.group(2).lower(), match.group(2))
        return f"{match.group(1)} {unit}".strip()
    for entity in _entities(narration):
        if len(entity) <= 14:
            return entity.upper()
    return ""


def _text_overlay(
    beat: ScriptBeat,
    narration: str,
    purpose: str,
    entities: tuple[str, ...],
    index: int,
    last_overlay_index: int,
    overlay_count: int,
    profile: SideplotProfile,
    used_stems: set[str] | None = None,
) -> tuple[str, str]:
    """Return the overlay for a shot, or nothing when it would just repeat."""
    declared = _clean(beat.get("text"))
    if declared:
        return declared[: profile.overlay_max_chars], "top"
    if index == 0 or index - last_overlay_index < profile.overlay_scene_gap:
        return "", "top"
    if overlay_count >= profile.max_overlays:
        return "", "top"
    if purpose in {"hook", "payoff"}:
        return "", "top"
    fact = _short_fact(narration)
    if not fact:
        return "", "top"
    stem = fact.casefold()[:4]
    if used_stems and stem in used_stems:
        # "RUSSIA" already told the viewer where this is; "RUSSIAN" adds nothing.
        return "", "top"
    if used_stems is not None:
        used_stems.add(stem)
    return fact[: profile.overlay_max_chars], "top"


def _holds(narration: str, purpose: str, index: int, total: int) -> tuple[float, float]:
    """A written pause becomes a real hold or a real silent bed, never filler."""
    trailing_pause = narration.rstrip().endswith("...") or narration.rstrip().endswith("…")
    words = len(_WORD.findall(narration))
    if trailing_pause and words <= 6:
        return 0.0, 0.45
    if trailing_pause and purpose in {"turn", "reveal"}:
        return 0.25, 0.0
    # A beat of silence lets a reveal land; without it every line runs straight into the next.
    if purpose == "reveal" and index < total - 1:
        return 0.3, 0.0
    # The cliffhanger line ("Come back tonight") is a silent beat before the payoff question.
    if purpose == "escalation" and index == total - 2:
        return 0.0, 0.5
    return 0.0, 0.0


def _music_intensity(purpose: str, index: int, total: int) -> float:
    base = {
        "hook": 0.35, "setup": 0.4, "escalation": 0.55, "turn": 0.7, "reveal": 0.6, "payoff": 0.45,
    }.get(purpose, 0.45)
    progress = index / max(1, total - 1)
    return round(min(0.85, base + 0.1 * progress), 2)


def _wants_authentic_audio(narration: str) -> bool:
    """Scenes where a real recording would carry the story, not decorate it."""
    lowered = narration.lower()
    if any(
        cue in lowered
        for cue in (
            "this sound", "you can hear", "recording", "recorded", "broadcasting",
            "actual audio", "the real", "hear it", "tune in", "sound itself",
        )
    ):
        return True
    return bool(re.search(r"\blisten(s|ed|ing)?\b", lowered))


def _is_speculative(narration: str) -> bool:
    """True when the script presents a claim as belief, rumour or theory."""
    lowered = narration.lower()
    return any(cue in lowered for cue in _SPECULATION_CUES)


def _caveat(source_narration: str, narration: str) -> str:
    """Label an unconfirmed claim on every shot of its sentence."""
    return "UNCONFIRMED" if _is_speculative(source_narration) else ""


def _retention_report(scenes: list[ScenePlan], profile: SideplotProfile) -> dict[str, Any]:
    messages: list[str] = []
    total = sum(scene.estimated_duration for scene in scenes)
    if not scenes:
        messages.append("No scenes were planned.")
    else:
        hook = scenes[0]
        if hook.estimated_duration > 3.0:
            messages.append(f"Opening shot runs {hook.estimated_duration:.1f}s; support the hook immediately.")
        if not hook.visual_queries:
            messages.append("Opening scene has no visual direction.")
        # A flat opening line has to earn the first seconds on its own. This is
        # the same test that already decides whether a title needs a variant.
        if _hook_is_flat(hook.narration):
            messages.append(
                "Opening line has no number, question or hook word; it has to earn the first three seconds unaided."
            )
    long_shots = [scene.scene_id for scene in scenes if scene.estimated_duration > profile.max_shot_seconds + 0.5]
    if long_shots:
        messages.append("Shots over the retention budget: " + ", ".join(long_shots))
    distinct = len({scene.visual_queries[0].lower() for scene in scenes if scene.visual_queries})
    if scenes and distinct < max(2, len(scenes) // 3):
        messages.append("Too few distinct visual directions; the cut rhythm will feel repetitive.")
    repeated = _repeated_narration(scenes)
    if repeated:
        messages.append(
            "The same line is narrated in "
            + ", ".join(item["scene_ids"][0] for item in repeated[:3])
            + "; the burned-in caption would repeat itself."
        )
    repeated_overlays = _repeated_overlays(scenes)
    if repeated_overlays:
        messages.append(
            f"Overlay text repeats: '{repeated_overlays[0]['text']}' on "
            + ", ".join(repeated_overlays[0]["scene_ids"])
            + "."
        )
    generic = _generic_visual_scenes(scenes)
    if generic:
        messages.append(
            "Shots with only a mood query for visual direction: "
            + ", ".join(generic[:4])
            + "; expect stock footage that does not show this story."
        )
    outro = scenes[-1] if scenes else None
    if outro and any(cue in outro.narration.lower() for cue in _CTA_CUES):
        messages.append(
            "Final scene reads as a call to action; Sideplot ends on the story, not on a promo. "
            "Put follow/subscribe invitations in platform copy instead of the narration."
        )
    if total and total / max(1, len(scenes)) > profile.max_shot_seconds:
        messages.append("Average shot length exceeds the Sideplot retention budget.")
    return {
        "scenes": len(scenes),
        "estimated_duration_seconds": round(total, 2),
        "average_shot_seconds": round(total / max(1, len(scenes)), 2),
        "distinct_visual_directions": distinct,
        "overlays": sum(1 for scene in scenes if scene.text_overlay),
        "hook": {
            "seconds": round(scenes[0].estimated_duration, 2) if scenes else 0.0,
            "words": len(_WORD.findall(scenes[0].narration)) if scenes else 0,
            "flat": bool(scenes) and _hook_is_flat(scenes[0].narration),
        },
        "repeated_narration": repeated,
        "repeated_overlays": repeated_overlays,
        "mood_only_shots": generic,
        "messages": messages,
    }


def _normalized_line(text: str) -> str:
    """Case- and whitespace-insensitive form used to spot a repeated line."""
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def _repeated_narration(scenes: list[ScenePlan]) -> list[dict[str, Any]]:
    """Lines narrated in more than one shot; the caption would repeat itself."""
    seen: dict[str, list[str]] = {}
    texts: dict[str, str] = {}
    for scene in scenes:
        key = _normalized_line(scene.narration)
        if not key:
            continue
        texts.setdefault(key, scene.narration)
        seen.setdefault(key, []).append(scene.scene_id)
    return [{"text": texts[key], "scene_ids": ids} for key, ids in seen.items() if len(ids) > 1]


def _repeated_overlays(scenes: list[ScenePlan]) -> list[dict[str, Any]]:
    """Overlay text used on more than one shot; it reads as a duplicated caption."""
    seen: dict[str, list[str]] = {}
    texts: dict[str, str] = {}
    for scene in scenes:
        if not scene.text_overlay:
            continue
        key = _normalized_line(scene.text_overlay)
        texts.setdefault(key, scene.text_overlay)
        seen.setdefault(key, []).append(scene.scene_id)
    return [{"text": texts[key], "scene_ids": ids} for key, ids in seen.items() if len(ids) > 1]


def _generic_visual_scenes(scenes: list[ScenePlan]) -> list[str]:
    """Shots whose only direction is a mood word: stock footage, not this story."""
    flagged: list[str] = []
    for scene in scenes:
        queries = [query.strip().casefold() for query in scene.visual_queries if query.strip()]
        if queries and all(query in _MOOD_QUERY_VALUES for query in queries):
            flagged.append(scene.scene_id)
    return flagged


_TITLE_LIMIT = MAX_TITLE_LEN
_DESCRIPTION_TAG_COUNT = 3

# Words that slip past generic tag filters but still read as junk in a tag.
_TAG_NOISE = frozenset({"behind", "alone", "away", "somebody", "around"})

_SERIES_FRACTION = re.compile(r"^(?P<name>.*?)\s*(?P<part>\d+)\s*/\s*(?P<total>\d+)$")
_PART_PATTERNS = (
    re.compile(r"(?:\(\s*part\s*|(?<![a-z])part[\s_-])(\d{1,3})\)?\s*$", re.IGNORECASE),
    re.compile(r"[\s_-]p\s?(\d{1,3})$", re.IGNORECASE),
)

_QUESTION_DEFAULT = "What do you think happened?"

# Platform-appropriate follow invitations for the copy that is actually posted.
# These are general invitations only: no date, named next episode, DM, follower
# target or reach claim. They belong in metadata, never in the narrated ending.
_YOUTUBE_FOLLOW_CTA = "Subscribe for more Sideplot stories."
_INSTAGRAM_FOLLOW_CTA = "Follow for more Sideplot stories."
_INSTAGRAM_CAPTION_LIMIT = 220

#: The one disclosure line used on both platforms. A guessed genre must never
#: decide whether it appears: an explicitly declared intent does (see
#: ``_metadata``'s ``fiction`` argument), with the genre only as a fallback.
_FICTION_DISCLOSURE = "A work of fiction."

_DEFAULT_GENRE: tuple[str, dict[str, Any]] = (
    "storytime",
    {
        "yt": ("story", "storytime"),
        "ig": ("#storytime", "#shortstory", "#storytelling"),
        "question": _QUESTION_DEFAULT,
        "category": "mystery",
        "fiction": False,
        "display": "storytime",
    },
)

# Small keyword map: which story worlds does the script itself name? A phrase
# may contain spaces; matching is word-boundary based. Order breaks ties.
_GENRE_LIBRARY: tuple[tuple[str, tuple[str, ...], dict[str, Any]], ...] = (
    (
        "horror",
        (
            "horror", "creepy", "scary", "terrifying", "terrified", "afraid", "scream", "screamed",
            "screaming", "blood", "ghost", "ghosts", "haunted", "nightmare", "demon", "demonic",
            "chilling", "eerie", "dread", "monster", "shadow", "shadows", "whisper", "whispers",
            "footsteps", "unopened", "stalking", "stalker", "midnight", "timestamp", "tomorrow",
            "possession", "possessed", "ritual", "curse", "knocking", "siren", "dripping",
            "elevator", "haunting", "unsettling", "creeping",
        ),
        {
            "yt": ("horror", "creepy", "scary story", "horror story"),
            "ig": ("#creepystory", "#scarystories", "#horrorstorytime", "#storytime"),
            "question": "Would you have done the same?",
            "category": "shock",
            "fiction": True,
            "display": "horror",
        },
    ),
    (
        "true crime",
        (
            "murder", "murdered", "killer", "killers", "crime", "criminal", "criminals", "victim",
            "victims", "kidnapped", "kidnapping", "stolen", "robbery", "burglary", "detective",
            "homicide", "autopsy", "forensic", "alibi", "suspect", "interrogation",
        ),
        {
            "yt": ("true crime", "crime", "cold case"),
            "ig": ("#truecrime", "#crimestory", "#storytime"),
            "question": "What would you have done?",
            "category": "mystery",
            "fiction": False,
            "display": "true crime",
        },
    ),
    (
        "sci-fi",
        (
            "alien", "aliens", "spaceship", "spacecraft", "ufo", "ufos", "extraterrestrial",
            "wormhole", "dimension", "dimensions", "multiverse", "simulation", "simulated",
            "robot", "robots", "android", "cyborg", "spacetime", "teleport", "interstellar",
            "time travel", "future self", "alternate reality",
        ),
        {
            "yt": ("sci-fi", "science fiction", "sci-fi story"),
            "ig": ("#scifi", "#sciencefiction", "#scifistory", "#storytime"),
            "question": "Would you have taken the risk?",
            "category": "mystery",
            "fiction": True,
            "display": "sci-fi",
        },
    ),
    (
        "mystery",
        (
            "mystery", "mysterious", "strange", "vanished", "disappeared", "unexplained",
            "unsolved", "enigma", "cryptic", "riddle", "supernatural", "paranormal", "legend",
            "folklore",
        ),
        {
            "yt": ("mystery", "unsolved", "strange story"),
            "ig": ("#mystery", "#unsolvedmystery", "#strangestory", "#storytime"),
            "question": "What do you think really happened?",
            "category": "mystery",
            "fiction": False,
            "display": "mystery",
        },
    ),
)

# Genre detection still uses the keywords above to name the story world, but a
# story known to be fiction must not advertise itself as a real case. These
# replace only the public-facing copy for the two genres whose default tags and
# question imply a factual "what really happened" story; their keywords and
# category are untouched. Explicit or inferred fiction uses them, factual
# stories keep the original copy.
_FICTION_COPY: dict[str, dict[str, Any]] = {
    "true crime": {
        "yt": ("fictional crime", "crime fiction", "mystery story"),
        "ig": ("#crimestory", "#fiction", "#shortstory", "#storytime"),
        "question": "Would you have solved it?",
        "display": "crime fiction",
    },
    "mystery": {
        "yt": ("mystery", "fiction story", "strange story"),
        "ig": ("#mystery", "#fiction", "#shortstory", "#storytime"),
        "question": "Where would you look next?",
        "display": "mystery",
    },
}


def _series_parts(series: str, content_id: str, topic: str) -> tuple[str, int | None, int | None]:
    """Split trailing part info from a series string or a content id/topic.

    ``'Photo From Tomorrow 3/10'`` yields the stripped series name with
    ``part=3, total=10``; ``'(Part 3)'`` / ``'part-03'`` / ``'-p03'`` suffixes
    on the content id or topic yield just the part. Without signals everything
    falls back to the plain, unchanged values.
    """
    display = _clean(series)
    part: int | None = None
    total: int | None = None
    fraction = _SERIES_FRACTION.match(display)
    if fraction and int(fraction.group("total")):
        part = int(fraction.group("part"))
        total = int(fraction.group("total"))
        display = fraction.group("name").strip()
    if part is None:
        for text in (_clean(content_id), _clean(topic)):
            for pattern in _PART_PATTERNS:
                match = pattern.search(text)
                if match:
                    part = int(match.group(1))
                    break
            if part is not None:
                break
    return display, part, total


def _detect_genre(full_text: str) -> tuple[str, dict[str, Any]]:
    """Detect the story world from the script's own words; default storytime."""
    lowered = re.sub(r"\s+", " ", str(full_text or "").lower())
    best_name, best_info = _DEFAULT_GENRE[0], _DEFAULT_GENRE[1]
    best_hits = 0
    for name, keywords, info in _GENRE_LIBRARY:
        hits = sum(len(re.findall(rf"\b{re.escape(k)}\b", lowered)) for k in keywords)
        if hits > best_hits:
            best_name, best_info, best_hits = name, info, hits
    return best_name, best_info


def _theme_nouns(full_text: str, limit: int) -> tuple[str, ...]:
    """Distinctive story nouns for tags; never stop-words, times or numbers."""
    counts: dict[str, int] = {}
    for word in _tokens(full_text):
        if _is_tag_word(word) and word not in _TAG_NOISE:
            counts[word] = counts.get(word, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple(word for word, _count in ranked[:limit])


def _hook_is_flat(hook: str) -> bool:
    """True when the hook has no hook word, number or question to pull clicks."""
    text = hook.strip()
    if not text or text.endswith("?"):
        return False
    if any(char.isdigit() for char in text):
        return False
    words = {word.lower() for word in _WORD.findall(text)}
    return not bool(words & STRONG_HOOK_WORDS)


_DANGLING_END = frozenset(
    "a an the of and or but to in on at for with from by as that which who whose his her their its is was "
    "were be been it this these those into over under than then when while if not no".split()
)
_LEADING_JOINER = frozenset({"and", "but", "or", "so", "then", "because"})
_CLAUSE_SPLIT = re.compile(r"\s*(?:[,;:](?=\s)|[\u2014\u2013]|\s-\s)\s*")
#: Standalone platform titles stay under this, inside the platform's own 60 limit.
_TITLE_TARGET = 55


def _word_key(word: str) -> str:
    return word.lower().strip(".,;:!?\u2026'\"")


def _is_standalone(phrase: str) -> bool:
    words = phrase.split()
    return len(words) >= 3 and _word_key(words[-1]) not in _DANGLING_END and _word_key(words[0]) not in _LEADING_JOINER


def _short_phrase(text: str, *, max_chars: int | None = None, max_words: int | None = None) -> str:
    """The longest standalone phrase from the first sentence that fits, or '' (never a mid-sentence cut)."""
    sentence = _SENTENCE_BREAK.split(_clean(text), maxsplit=1)[0].strip(" ,;:")

    def fits(phrase: str) -> bool:
        return bool(phrase) and (max_chars is None or len(phrase) <= max_chars) and (
            max_words is None or len(phrase.split()) <= max_words
        )

    if fits(sentence):
        return sentence
    clauses = [clause for clause in _CLAUSE_SPLIT.split(sentence) if clause.strip()]
    prefixes = [", ".join(clauses[:count]) for count in range(len(clauses), 0, -1)]
    for group in (prefixes, sorted(clauses, key=len, reverse=True)):
        for phrase in group:
            if fits(phrase) and _is_standalone(phrase):
                return phrase.strip(" ,;:")
    return ""


def short_hook(text: str, max_words: int) -> str:
    """A punchy on-screen line of at most ``max_words`` words that still reads as a thought."""
    phrase = _short_phrase(text, max_words=max_words).rstrip(".")
    if phrase:
        return phrase
    words = _clean(text).split()[:max_words]
    while words and _word_key(words[-1]) in _DANGLING_END:
        words.pop()
    return (" ".join(words).rstrip(" ,;:.") + "\u2026") if words else ""


def _platform_title(
    hook: str, info: Mapping[str, Any], part: int | None, nouns: tuple[str, ...] = ()
) -> str:
    """A standalone title (<=55 chars with the part suffix), never a sentence cut mid-way."""
    suffix = f" (Part {part})" if part else ""
    limit = _TITLE_TARGET - len(suffix)
    text = _clean(hook)
    base = _short_phrase(text, max_chars=limit).rstrip(".\u2026!")
    if not base and nouns:
        display = str(info.get("display") or "mystery")
        for candidate in (f"A {display} story about the {nouns[0]}", f"The {nouns[0]} {display} story"):
            if len(candidate) <= limit:
                base = candidate
                break
    if not base:
        return (f"A {info.get('display') or 'Sideplot'} story" + suffix).strip()[: _TITLE_LIMIT]
    # A statement is never rewritten into a question or an ellipsis teaser.
    return f"{base}{suffix}".strip()


def _youtube_tags(nouns: tuple[str, ...], info: Mapping[str, Any]) -> list[str]:
    """6-10 tags: story nouns first, then the genre, then discovery tags."""
    tags: list[str] = []

    def add(tag: str) -> None:
        cleaned = re.sub(r"\s+", " ", str(tag).strip()).lower()
        if not cleaned or cleaned in {"am", "pm"} or cleaned.isdigit() or len(cleaned) <= 2:
            return
        if cleaned not in tags:
            tags.append(cleaned)

    for word in nouns[:3]:
        add(word)
    for tag in info.get("yt", ()):  # genre tags, e.g. 'horror story'
        add(tag)
    for tag in ("shorts", "storytime"):  # discovery tags
        add(tag)
    # No "true story": a latent factual claim on a tag line can mislabel a
    # fictional short as fact, and it is reach bait rather than a story tag.
    for tag in ("scary story", "creepy", "mystery", "story"):
        if len(tags) >= 6:
            break
        add(tag)
    return tags[:10]


def _instagram_hashtags(nouns: tuple[str, ...], info: Mapping[str, Any]) -> list[str]:
    """Up to eight tags: #shorts, brand tags, genre tags, then story nouns."""
    tags: list[str] = []

    def add(tag: str) -> None:
        slug = re.sub(r"[^A-Za-z0-9]+", "", str(tag)).lower()
        if len(slug) <= 3:
            return
        if any(slug == existing[1:].lower() for existing in tags):
            return
        tags.append(f"#{slug}")

    add("#shorts")
    for tag in BRAND_TAGS:
        add(tag)
    add("#reels")
    for tag in info.get("ig", ()):
        if str(tag).startswith("#"):
            if len(tag) > 3 and tag.lower() not in {existing.lower() for existing in tags}:
                tags.append(tag)
        else:
            add(tag)
    for word in nouns[:2]:
        add(word)
    # Descriptive tags only. #viral/#foryou-style filler guesses at reach and
    # describes neither this story nor the channel, so it is left out.
    return tags[:8]


#: Formats and reach guesses never describe the story, so they are excluded
#: from the three YouTube description hashtags.
_DESCRIPTION_HASHTAG_BAIT = frozenset({"#reels", "#viral", "#foryou", "#truestory"})


def _description_hashtags(
    ig_tags: list[str], preferred: tuple[str, ...] = ()
) -> list[str]:
    """Exactly three hashtags for the description's last line, #shorts first.

    ``preferred`` lets the metadata writer put relevant story/genre tags ahead
    of generic brand tags. Callers that pass only ``ig_tags`` keep the original
    #shorts-then-brand shape. #reels and reach bait (#viral/#foryou/...) are
    never selected.
    """
    tags: list[str] = ["#shorts"]

    def add(tag: str) -> None:
        if len(tags) >= _DESCRIPTION_TAG_COUNT:
            return
        slug = re.sub(r"[^A-Za-z0-9]+", "", str(tag)).lower()
        if not slug or f"#{slug}" in _DESCRIPTION_HASHTAG_BAIT:
            return
        if any(slug == existing[1:].lower() for existing in tags):
            return
        tags.append(f"#{slug}")

    for tag in preferred:
        add(tag)
    for tag in ig_tags:
        add(tag)
    return tags[:_DESCRIPTION_TAG_COUNT]


def _series_line(series: str, part: int | None, total_parts: int | None) -> str:
    """A neutral 'Part N of M in the <series> series' label.

    Kept for callers that still need the label; YouTube descriptions no longer
    include it. Series/part info on Sideplot copy lives in the title instead.
    """
    if part is None:
        return ""
    display = _clean(series)
    if not display:
        return ""
    if total_parts:
        return f"Part {part} of {total_parts} in the {display} series."
    return f"Part {part} in the {display} series."


def _metadata(
    topic: str,
    scenes: list[ScenePlan],
    entities: tuple[str, ...],
    series: str = "",
    part: int | None = None,
    total_parts: int | None = None,
    fiction: bool | None = None,
) -> dict[str, Any]:
    """Honest, specific platform copy derived from the script itself.

    ``fiction`` is the declared intent of the author/caller. When it is given it
    is authoritative: a fictional script keeps its disclosure even if its words
    happen to score higher for a factual genre, and a factual script is never
    labelled fictional by a keyword guess. Only when intent is undeclared does
    the genre keyword inference act as a fallback, so existing callers are
    unchanged.
    """
    full_text = " ".join(scene.narration for scene in scenes) or str(topic or "")
    hook = _SENTENCE_BREAK.split(_clean(full_text), maxsplit=1)[0] if scenes else _clean(topic)
    genre_name, genre = _detect_genre(full_text)
    is_fiction = bool(genre.get("fiction")) if fiction is None else bool(fiction)
    # Keep the detected world but swap any copy that would pass fiction off as
    # a real case (e.g. "true crime" tags or a "what really happened" question).
    fiction_copy = _FICTION_COPY.get(genre_name) if is_fiction else None
    if fiction_copy:
        genre = {**genre, **fiction_copy}
    display = genre.get("display") or genre_name
    nouns = _theme_nouns(full_text, 5)

    title = _platform_title(hook, genre, part, nouns)
    ig_hashtags = _instagram_hashtags(nouns, genre)
    question = str(genre.get("question") or _QUESTION_DEFAULT)

    # YouTube description: hook + story context + fiction disclosure + subscribe
    # invitation + question, with its own hashtags on the final line. Series and
    # part info stays in the title only; it is not repeated in the description.
    yt_parts = [hook or _clean(topic) or "A new Sideplot story."]
    yt_parts.append(f"A {display} short story.")  # no keyword salad: the hook line already names the subject
    if is_fiction:
        yt_parts.append(_FICTION_DISCLOSURE)
    # YouTube copy invites subscriptions; the story still ends on its payoff,
    # and this invitation only ever lives in the description.
    yt_parts.append(_YOUTUBE_FOLLOW_CTA)
    yt_parts.append(question)
    preferred_hashtags = tuple(genre.get("ig", ())) + tuple(f"#{word}" for word in nouns[:2])
    yt_parts.append(" ".join(_description_hashtags(ig_hashtags, preferred_hashtags)))
    description = "\n".join(part for part in yt_parts if part)

    # Instagram caption: hook, the same fiction disclosure as YouTube, a follow
    # invitation for this platform, and the question. Reserve room for the fixed
    # lines first so a long hook cannot squeeze out the disclosure or the CTA,
    # then trim only the hook to stay inside the caption limit. No duplication
    # of the YouTube description.
    caption_tail = [
        line
        for line in (
            _FICTION_DISCLOSURE if is_fiction else "",
            _INSTAGRAM_FOLLOW_CTA,
            question,
        )
        if line
    ]
    fixed_length = len("\n\n".join(caption_tail)) + (2 if hook else 0)
    hook_budget = max(0, _INSTAGRAM_CAPTION_LIMIT - fixed_length)
    if hook and len(hook) > hook_budget:
        hook = _fit(hook, hook_budget)
    caption_parts = ([hook] if hook else []) + caption_tail
    caption = "\n\n".join(part for part in caption_parts if part)

    alt = f"Vertical {display} short about {_clean(topic) or 'this story'}, narrated with on-screen captions."
    return {
        "youtube_title": title,
        "youtube_description": description,
        "youtube_tags": _youtube_tags(nouns, genre),
        "instagram_caption": caption,
        "instagram_hashtags": ig_hashtags,
        "instagram_alt_text": alt,
    }
