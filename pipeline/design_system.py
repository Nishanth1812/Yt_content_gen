"""Tokenised design system and caption engine for vertical short-form video.

Single source of truth for safe areas, caption typography, word-level caption
cards and the ASS subtitle document rendered by libass through ffmpeg's
``ass`` filter. Import the public names here instead of hard-coding pixel
magnitudes in the renderer.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

#: Set once the automatic font fetch has been attempted, so a missing network
#: is not retried on every call.
_FONT_FETCH_ATTEMPTED = False

CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920

_HOOK_EVENT_SECONDS = 1.6

_SENTENCE_ENDINGS = (".", "!", "?", "…")

_FONT_SEARCH_DIRS: tuple[Path, ...] = (
    Path("assets") / "fonts",
    Path("C:/Windows/Fonts"),
    Path("C:/Windows/System32"),
    Path("/usr/share/fonts"),
    Path("/Library/Fonts"),
    Path.home() / "AppData/Local/Microsoft/Windows/Fonts",
)

# File-stem aliases so display names resolve to real font files.
_FONT_ALIASES: dict[str, tuple[str, ...]] = {
    "arialblack": ("ariblk", "arialblk", "arialblack"),
    "arialbold": ("arialbd",),
    "montserratextrabold": ("montserratextrabold", "montserratextrab", "montserratxblend"),
    "montserrat": ("montserrat", "montreg", "montserratregular"),
}

_WORD_SUFFIXES = ("extrabold", "bold", "italic", "semibold", "light", "regular", "black", "xbold")

# Average glyph advance as a fraction of the font size, for the heavy
# condensed sans faces the hook card uses. Used only when the real font file
# cannot be measured.
_AVG_CHAR_WIDTH = 0.55


@dataclass(frozen=True)
class SafeArea:
    """Screen margins the platform UI reserves, in pixels from each edge."""

    top: int
    bottom: int
    right: int
    left: int

    def usable_box(self) -> tuple[int, int, int, int]:
        """Return the usable text box as ``(x0, y0, x1, y1)``."""
        return (
            self.left,
            self.top,
            CANVAS_WIDTH - self.right,
            CANVAS_HEIGHT - self.bottom,
        )


SAFE_AREA_YOUTUBE_SHORTS = SafeArea(top=270, bottom=470, right=180, left=60)
SAFE_AREA_INSTAGRAM_REELS = SafeArea(top=220, bottom=670, right=110, left=60)
# Union of both overlays: text everywhere is safe to crosspost.
SAFE_AREA_CROSSPOST = SafeArea(
    top=max(SAFE_AREA_YOUTUBE_SHORTS.top, SAFE_AREA_INSTAGRAM_REELS.top),
    bottom=max(SAFE_AREA_YOUTUBE_SHORTS.bottom, SAFE_AREA_INSTAGRAM_REELS.bottom),
    right=max(SAFE_AREA_YOUTUBE_SHORTS.right, SAFE_AREA_INSTAGRAM_REELS.right),
    left=min(SAFE_AREA_YOUTUBE_SHORTS.left, SAFE_AREA_INSTAGRAM_REELS.left),
)

DEFAULT_FONT_FALLBACKS = (
    "Montserrat ExtraBold",
    "Montserrat Bold",
    "Anton",
    "Impact",
    "Arial Black",
    "arialbd.ttf",
)


@dataclass(frozen=True)
class CaptionStyle:
    """Caption typography and chunking contract, tuned to the safe areas."""

    font_name: str = "Montserrat ExtraBold"
    font_size: int = 68
    base_color: str = "#FFFFFF"
    accent_color: str = "#FFD700"
    outline_color: str = "#0A0A0A"
    outline_width: int = 4
    back_opacity: int = 0x64
    bold: bool = True
    max_words_per_card: int = 3
    max_words_per_card_hard: int = 5
    max_lines: int = 2
    max_chars_per_line: int = 28
    min_cue_seconds: float = 0.70
    max_chars_per_second: float = 17.0
    silence_break_seconds: float = 0.60
    block_center_y: int = 1000
    max_height: int = 1250


@dataclass(frozen=True)
class WordTiming:
    """One word of speech with its utterance window."""

    text: str
    start: float
    end: float


@dataclass(frozen=True)
class CaptionCard:
    """A short on-screen caption built from a handful of spoken words."""

    words: tuple[WordTiming, ...]
    start: float
    end: float

    @property
    def text(self) -> str:
        """Plain text of the card with single spaces between words."""
        return " ".join(word.text for word in self.words)

    def line_count(self, style: CaptionStyle) -> int:
        """Number of wrapped lines this card occupies under ``style``."""
        return len(_wrap_lines(self.text.split(), style.max_chars_per_line))

    def to_dict(self) -> dict:
        """JSON-friendly representation for run manifests and review."""
        return {
            "text": self.text,
            "start": self.start,
            "end": self.end,
            "words": [
                {"text": w.text, "start": w.start, "end": w.end}
                for w in self.words
            ],
        }


@dataclass(frozen=True)
class DesignTheme:
    """Full visual + audio presentation preset for a run."""

    name: str
    caption: CaptionStyle
    safe_area: SafeArea
    hook_font: str = "Anton"
    hook_size: int = 96
    hook_color: str = "#FFE000"
    hook_block_center_y: int = 620
    accent_color: str = "#FFD700"
    music_gain_db: float = -8.0
    sfx_gain_db: float = -6.0
    voice_lufs: float = -14.0
    target_lufs: float = -14.0
    true_peak_db: float = -1.0


_DEFAULT_CAPTION = CaptionStyle()
_DEFAULT_HOOK = dict(
    hook_font="Anton",
    hook_size=96,
    hook_color="#FFE000",
    hook_block_center_y=620,
)

THEMES: dict[str, DesignTheme] = {
    "default": DesignTheme(
        name="default",
        caption=_DEFAULT_CAPTION,
        safe_area=SAFE_AREA_CROSSPOST,
        accent_color=_DEFAULT_CAPTION.accent_color,
        music_gain_db=-8.0,
        sfx_gain_db=-6.0,
    ),
    "bold": DesignTheme(
        name="bold",
        caption=CaptionStyle(
            font_size=75,
            accent_color="#FFE000",
            outline_width=5,
            max_lines=2,
        ),
        safe_area=SAFE_AREA_CROSSPOST,
        hook_block_center_y=600,
        accent_color="#FFE000",
        music_gain_db=-6.0,
        sfx_gain_db=-5.0,
    ),
}
DEFAULT_THEME = "default"


def ensure_fonts(auto_fetch: bool = True) -> dict[str, Path]:
    """Make sure the project typefaces are available, fetching them if needed.

    The caption and hook-card styles are designed around Montserrat ExtraBold
    and Anton. Both are SIL Open Font License, and they live in
    ``assets/fonts`` which is not tracked, so a fresh checkout has to fetch
    them once. Montserrat ships as a variable font; libass cannot select a
    variable-font axis, so the static weights are cut from it with fontTools.

    Returns a mapping of role -> resolved path. Never raises: a missing font
    degrades to the system fallback chain.
    """
    global _FONT_FETCH_ATTEMPTED
    root = Path(__file__).resolve().parents[1]
    font_dir = root / "assets" / "fonts"
    required = {
        "caption": font_dir / "Montserrat-ExtraBold.ttf",
        "hook": font_dir / "Anton-Regular.ttf",
    }
    missing = [name for name, path in required.items() if not path.is_file()]
    if missing and auto_fetch and not _FONT_FETCH_ATTEMPTED:
        _FONT_FETCH_ATTEMPTED = True
        try:
            _fetch_project_fonts(font_dir)
        except Exception as error:  # network or tooling problem, never fatal
            print(f"      Font fetch unavailable ({error}); using system fallbacks")
    resolved: dict[str, Path] = {}
    for name, path in required.items():
        if path.is_file():
            resolved[name] = path
    return resolved


def _fetch_project_fonts(font_dir: Path) -> None:
    """Download Montserrat and Anton and cut the static Montserrat weights."""
    import subprocess
    import urllib.request

    font_dir.mkdir(parents=True, exist_ok=True)
    github = "https://github.com/google/fonts/raw/main"
    sources = (
        ("ofl/montserrat/Montserrat%5Bwght%5D.ttf", "Montserrat-Variable.ttf"),
        ("ofl/anton/Anton-Regular.ttf", "Anton-Regular.ttf"),
    )
    for path, filename in sources:
        target = font_dir / filename
        if target.is_file() and target.stat().st_size > 10_000:
            continue
        request = urllib.request.Request(
            f"{github}/{path}", headers={"User-Agent": "Mozilla/5.0"}
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            data = response.read()
        if len(data) < 10_000 or data[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO", b"ttcf"):
            raise RuntimeError(f"{filename} is not a TrueType file")
        target.write_bytes(data)

    variable = font_dir / "Montserrat-Variable.ttf"
    if not variable.is_file():
        return
    for weight, filename, style_name in (
        (800, "Montserrat-ExtraBold.ttf", "ExtraBold"),
        (700, "Montserrat-Bold.ttf", "Bold"),
        (400, "Montserrat-Regular.ttf", "Regular"),
    ):
        target = font_dir / filename
        if target.is_file() and target.stat().st_size > 10_000:
            continue
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "fontTools.varLib.instancer",
                str(variable),
                f"wght={weight}",
                "-o",
                str(target),
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"fontTools instancer failed for wght={weight}")
        _name_instance(target, "Montserrat", style_name)


def _name_instance(path: Path, family: str, style: str) -> None:
    """Give a cut font instance correct name records.

    ``fontTools.varLib.instancer`` leaves the name table describing the
    variable font's default instance, so the file says "Montserrat Thin" even
    though it is the ExtraBold cut. FreeType reads the legacy family name
    (nameID 1) first, and libass matches styles by family, so a wrong name
    record means the wrong face is used or none at all.
    """
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        return
    font = TTFont(str(path))
    records = {
        1: family,
        2: style,
        3: f"{family}-{style}; outline",
        4: f"{family} {style}",
        6: f"{family}-{style}",
        16: family,
        17: style,
    }
    for name_id, value in records.items():
        font["name"].setName(value, name_id, 3, 1, 0x409)
        font["name"].setName(value, name_id, 1, 0, 0)
    font.save(str(path))


def get_theme(name: str = DEFAULT_THEME) -> DesignTheme:
    """Resolve a theme by name, falling back to the default preset."""
    return THEMES.get(name, THEMES[DEFAULT_THEME])


def _normalise_name(value: str) -> str:
    """Lowercase and strip spaces, dashes and underscores for font matching."""
    return re.sub(r"[-_\s]+", "", (value or "").lower())


def _font_candidates(name: str) -> tuple[str, ...]:
    """Stem aliases a display font name may be stored under, best first.

    Exact names beat alias files, which beat weight-suffix-stripped stems, so
    "Arial Black" resolves to ``ariblk.ttf`` and not plain ``arial.ttf``.
    """
    normalised = _normalise_name(re.sub(r"\.(ttf|otf|ttc)$", "", name))
    ordered: list[str] = []
    if normalised:
        ordered.append(normalised)
    ordered.extend(_FONT_ALIASES.get(normalised, ()))
    for word in _WORD_SUFFIXES:
        if normalised.endswith(word) and len(normalised) > len(word):
            stripped = normalised[: -len(word)]
            if stripped not in ordered:
                ordered.append(stripped)
    return tuple(ordered)


def _font_stem_matches(path: Path, candidates: Sequence[str]) -> bool:
    """True when the file stem matches the highest-priority candidate.

    A stem also matches when the only difference is a weight suffix, so
    "Anton" finds "Anton-Regular.ttf" and "Montserrat" finds
    "Montserrat-ExtraBold.ttf".
    """
    stem = _normalise_name(path.stem)
    for candidate in candidates:
        if not candidate:
            continue
        if stem == candidate:
            return True
        if stem.startswith(candidate):
            remainder = stem[len(candidate) :]
            if remainder in _WORD_SUFFIXES:
                return True
    return False


def _collect_font_files(directory: Path) -> list[Path]:
    """Font files in a directory, non-recursively.

    The order is deterministic and prefers the heaviest weight, so
    "Montserrat" resolves to the ExtraBold cut rather than whichever file the
    filesystem happens to list first.
    """
    if not directory.is_dir():
        return []
    files = [
        path
        for path in directory.iterdir()
        if path.suffix.lower() in (".ttf", ".otf", ".ttc") and path.is_file()
    ]
    weight_rank = {
        "extrabold": 0,
        "xbold": 0,
        "black": 1,
        "bold": 2,
        "semibold": 3,
        "regular": 4,
        "light": 5,
        "italic": 6,
    }

    def sort_key(path: Path) -> tuple[int, str]:
        stem = _normalise_name(path.stem)
        rank = 9
        for suffix, value in weight_rank.items():
            if stem.endswith(suffix):
                rank = min(rank, value)
                break
        return rank, path.name.lower()

    return sorted(files, key=sort_key)


def resolve_font(preferred: str, fallbacks: Sequence[str] = DEFAULT_FONT_FALLBACKS) -> Path | None:
    """Locate the best available font file for a preference chain.

    Candidates are tried in preference order before falling back, so
    "Arial Black" resolves to ``ariblk.ttf`` instead of plain ``arial.ttf``.
    """
    for name in (preferred, *fallbacks):
        if not name:
            continue
        for candidate in _font_candidates(name):
            for directory in _FONT_SEARCH_DIRS:
                for path in _collect_font_files(directory):
                    if _font_stem_matches(path, (candidate,)):
                        return path
    return None


def font_path_for(style_or_name: "CaptionStyle | str") -> Path | None:
    """Resolve a :class:`CaptionStyle` or font name to a real font file."""
    if isinstance(style_or_name, CaptionStyle):
        preferred = style_or_name.font_name
        fallbacks: Sequence[str] = DEFAULT_FONT_FALLBACKS
    else:
        preferred = str(style_or_name)
        fallbacks = ()
    return resolve_font(preferred, fallbacks)


def font_family_name(style_or_name: "CaptionStyle | str") -> str:
    """Family name libass should use, derived from the resolved font file.

    Falls back to the requested name when no font file can be located, which
    lets libass apply its own substitution on systems we cannot inspect.
    """
    if isinstance(style_or_name, CaptionStyle):
        requested = style_or_name.font_name
        fallbacks = DEFAULT_FONT_FALLBACKS
    else:
        requested = str(style_or_name)
        fallbacks = tuple(
            name
            for name in DEFAULT_FONT_FALLBACKS
            if _normalise_name(name) != _normalise_name(requested)
        )
    path = resolve_font(requested, fallbacks)
    if path is None:
        return requested
    return _family_from_stem(path.stem) or requested


def _family_from_stem(stem: str) -> str:
    """Guess a family name from a font file stem like ``arialbd``."""
    normalised = _normalise_name(stem)
    special = {
        "ariblk": "Arial Black",
        "arialblack": "Arial Black",
        "impact": "Impact",
        "anton": "Anton",
        "montserrat": "Montserrat",
    }
    if normalised in special:
        return special[normalised]
    for word in _WORD_SUFFIXES:
        if normalised.endswith(word) and len(normalised) > len(word):
            normalised = normalised[: -len(word)]
            break
    if normalised.startswith("arial"):
        return "Arial"
    if not normalised:
        return ""
    return normalised.capitalize()


# ---------------------------------------------------------------- timing ---


def ass_time(seconds: float) -> str:
    """Format seconds as an ASS ``H:MM:SS.cc`` timestamp.

    Uses centisecond rounding but never rounds up into the next second,
    which keeps relative cue ordering stable at boundaries such as 59.995.
    """
    total = max(0.0, float(seconds))
    whole = int(total)
    fraction = total - whole
    centiseconds = round(fraction * 100.0)
    if centiseconds >= 100:
        centiseconds = 99
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}.{centiseconds:02d}"


def _ass_colour(hex_color: str, alpha: int = 0x00) -> str:
    """Convert ``#RRGGBB`` to the ASS ``&HAABBGGRR`` colour literal."""
    text = (hex_color or "#000000").lstrip("#")
    if len(text) != 6:
        text = "0A0A0A"
    red = int(text[0:2], 16)
    green = int(text[2:4], 16)
    blue = int(text[4:6], 16)
    alpha = max(0, min(0xFF, int(alpha)))
    return f"&H{alpha:02X}{blue:02X}{green:02X}{red:02X}"


def _escape_ass_text(text: str) -> str:
    """Escape ASS special characters so libass renders the literal text."""
    safe = str(text).replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    safe = safe.replace("\n", "\\N").replace("\r", "")
    if safe.startswith(" "):
        safe = "\\" + safe
    if safe.endswith(" "):
        safe = safe[:-1] + "\\ "
    return safe


# ------------------------------------------------------------- chunking ---


def _wrap_lines(words: Sequence[str], max_chars_per_line: int) -> tuple[str, ...]:
    """Greedy word wrap into lines of at most ``max_chars_per_line`` chars."""
    lines: list[str] = []
    current: list[str] = []
    for word in words:
        candidate = " ".join([*current, word])
        if current and len(candidate) > max_chars_per_line:
            lines.append(" ".join(current))
            current = [word]
        else:
            current.append(word)
    if current:
        lines.append(" ".join(current))
    return tuple(lines)


def _ends_sentence(text: str) -> bool:
    """True when the word text closes a sentence."""
    stripped = text.strip()
    return stripped.endswith(tuple(_SENTENCE_ENDINGS))


def _card_line_count(word_texts: Sequence[str], style: CaptionStyle) -> int:
    return len(_wrap_lines(word_texts, style.max_chars_per_line))


def _cards_too_dense(word_texts: Sequence[str], span: float, style: CaptionStyle) -> bool:
    """True when reading the card would exceed the max characters/second."""
    if span <= 0:
        return True
    characters = len(" ".join(word_texts))
    return characters / span > style.max_chars_per_second


def _fits_limits(
    word_texts: Sequence[str],
    span: float,
    style: CaptionStyle,
    words: Sequence[WordTiming],
) -> bool:
    """Whether a candidate card stays within the word/line/density limits."""
    if len(words) > style.max_words_per_card_hard:
        return False
    if _card_line_count(word_texts, style) > style.max_lines:
        return False
    if _cards_too_dense(word_texts, span, style) and span > 0:
        return False
    return True


def chunk_words(
    words: Sequence[WordTiming], style: CaptionStyle
) -> tuple[CaptionCard, ...]:
    """Group timed words into caption cards under the chunking contract.

    A card breaks at a silence gap, at a sentence ending, or when it would
    exceed the word, line or density limits. Inside a run of speech the words
    are split by TIME, not by a greedy word count, so every card is long
    enough to read: the research is explicit that a cue shorter than 0.7 s is
    unreadable, while a 3-word card is the sweet spot and 2-5 words is
    acceptable.
    """
    if not words:
        return ()

    cards: list[CaptionCard] = []
    for run in _split_runs(words, style):
        cards.extend(_split_run(run, style))
    return tuple(cards)


def _split_runs(
    words: Sequence[WordTiming], style: CaptionStyle
) -> list[list[WordTiming]]:
    """Split the word stream at hard breaks: silences and sentence endings."""
    runs: list[list[WordTiming]] = []
    current: list[WordTiming] = []
    for word in words:
        if current:
            previous = current[-1]
            gap = word.start - previous.end
            if gap >= style.silence_break_seconds or _ends_sentence(previous.text):
                runs.append(current)
                current = []
        current.append(word)
    if current:
        runs.append(current)
    return runs


def _card_is_readable(
    group: Sequence[WordTiming], style: CaptionStyle
) -> bool:
    """Whether a group satisfies the line, density and minimum-cue rules."""
    if not group:
        return False
    span = group[-1].end - group[0].start
    texts = [word.text for word in group]
    if _card_line_count(texts, style) > style.max_lines:
        return False
    if _cards_too_dense(texts, span, style):
        return False
    return True


def _split_run(
    run: Sequence[WordTiming], style: CaptionStyle
) -> list[CaptionCard]:
    """Split one run of speech into the fewest cards that all read well.

    The word count per card is a target, not a hard rule: the research allows
    2-5 words but insists on a cue of at least 0.7 s. So the split prefers
    three-word cards, and only widens the cards when a three-word split would
    leave an unreadably short cue.
    """
    count = len(run)
    if count == 0:
        return []
    if count == 1:
        return [CaptionCard(words=tuple(run), start=run[0].start, end=run[0].end)]

    total = run[-1].end - run[0].start
    target = total / 2.0

    soft = max(1, int(style.max_words_per_card))
    hard = max(soft, int(style.max_words_per_card_hard))

    # Fewer cards means longer cues. Try the three-word split first, then
    # widen the cards until every cue clears the minimum.
    for cards_wanted in range(max(1, -(-count // soft)), max(1, -(-count // hard)) - 1, -1):
        groups = _partition_by_time(run, cards_wanted, style)
        if groups is None:
            continue
        return [
            CaptionCard(words=tuple(group), start=group[0].start, end=group[-1].end)
            for group in groups
        ]

    # Nothing satisfies the minimum cue: fall back to the greedy three-word
    # split so a short run still gets sensible cards.
    groups: list[list[WordTiming]] = []
    current: list[WordTiming] = []
    for word in run:
        candidate = [*current, word]
        if current and (
            len(candidate) > soft
            or _card_line_count([w.text for w in candidate], style) > style.max_lines
        ):
            groups.append(current)
            current = []
        current.append(word)
    if current:
        groups.append(current)
    return [
        CaptionCard(words=tuple(group), start=group[0].start, end=group[-1].end)
        for group in groups
    ]


def _partition_by_time(
    run: Sequence[WordTiming], parts: int, style: CaptionStyle
) -> list[list[WordTiming]] | None:
    """Split ``run`` into ``parts`` contiguous groups, balanced by time.

    A dynamic program picks the split points that minimise the squared
    deviation of each group's duration from the even share, subject to every
    group being readable: at most ``max_words_per_card_hard`` words, at least
    ``min_cue_seconds`` long, and inside the line and density limits.
    """
    count = len(run)
    if parts <= 0 or parts > count:
        return None
    share = (run[-1].end - run[0].start) / parts

    # best[group_index][word_index] = (cost, groups) for the prefix of
    # ``word_index`` words split into ``group_index`` groups.
    best: list[list[tuple[float, list[list[WordTiming]]] | None]] = [
        [None] * (count + 1) for _ in range(parts + 1)
    ]
    best[0][0] = (0.0, [])

    for group_index in range(1, parts + 1):
        for end_index in range(group_index, count + 1):
            for start_index in range(group_index - 1, end_index):
                previous = best[group_index - 1][start_index]
                if previous is None:
                    continue
                group = list(run[start_index:end_index])
                if len(group) > style.max_words_per_card_hard:
                    continue
                span = group[-1].end - group[0].start
                if span < style.min_cue_seconds - 1e-9:
                    continue
                if not _card_is_readable(group, style):
                    continue
                cost = previous[0] + (span - share) ** 2
                current = best[group_index][end_index]
                if current is None or cost < current[0] - 1e-12:
                    best[group_index][end_index] = (
                        cost,
                        [*previous[1], group],
                    )

    final = best[parts][count]
    if final is None:
        return None
    return final[1]


# ------------------------------------------------------------- geometry ---


def card_block_height(style: CaptionStyle, lines: int) -> int:
    """Rendered height of a caption block in pixels.

    Calibrated against real libass renders of the resolved family: the
    painted span of one caption line is about ``font_size`` pixels, the
    line-to-line advance equals the point size exactly (68 px per line at
    68 px), and the stroke plus shadow bleed is ``2 * outline + 5`` px in
    total beyond the bottom anchor. The model reproduces painted block
    centres within a pixel for 1- and 2-line bottom-anchored blocks.
    """
    sane_lines = max(1, int(lines))
    height = round(sane_lines * style.font_size) - (2 * style.outline_width + 5)
    return max(height, sane_lines * 24)


def compute_margin_v(style: CaptionStyle, lines: int) -> int:
    """Bottom-anchored ``MarginV`` that lands the block centre on target."""
    height = card_block_height(style, lines)
    return CANVAS_HEIGHT - (style.block_center_y + height // 2)


def measure_card_block_center(style: CaptionStyle, lines: int) -> int:
    """Predicted vertical centre of the rendered caption block."""
    height = card_block_height(style, lines)
    return CANVAS_HEIGHT - compute_margin_v(style, lines) - height // 2


def card_bottom_y(style: CaptionStyle, lines: int) -> int:
    """Lowest pixel the caption block may reach."""
    return CANVAS_HEIGHT - compute_margin_v(style, lines)


def _hook_margin_v(theme: DesignTheme) -> int:
    height = round(theme.hook_size) - (2 * theme.caption.outline_width + 5)
    return CANVAS_HEIGHT - (theme.hook_block_center_y + height // 2)


def _hook_layout(hook_text: str, theme: DesignTheme) -> tuple[tuple[str, ...], int]:
    """Wrap the hook text into at most 2 lines rendered with the hook style.

    Returns ``(lines, font_size)`` so single-word hooks can breathe at full
    size while multi-word hooks drop toward the caption size band at 75px.
    """
    words = hook_text.split()
    if not words:
        return (), theme.hook_size
    size = theme.hook_size
    lines = _wrap_lines(words, max_chars_per_line=14)
    if len(lines) > 2 or any(len(line) > 16 for line in lines):
        size = max(60, size - 20)
        lines = _wrap_lines(words, max_chars_per_line=max(10, size // 3))
    return tuple(lines[:2]), size


# ------------------------------------------------------------- ass docs ---


def _hook_layout(hook_text: str, theme: DesignTheme) -> tuple[tuple[str, ...], int]:
    """Balance the hook card across at most two lines and size it to fit.

    The first frame is the single most important frame in a short, and the
    research is explicit that it must read on mute at thumb size. So the hook
    never wraps past two lines: the words are balanced across the lines and
    the type size is reduced until the longest line fits the safe width.
    """
    words = [word for word in str(hook_text or "").split() if word]
    if not words:
        return (), int(theme.hook_size)

    if len(words) <= 3:
        lines = (" ".join(words),)
    else:
        split_at = (len(words) + 1) // 2
        lines = (" ".join(words[:split_at]), " ".join(words[split_at:]))

    usable = max(240, CANVAS_WIDTH - theme.safe_area.left - theme.safe_area.right)
    size = int(theme.hook_size)
    for line in lines:
        size = min(size, _fit_size(line, usable, size, theme.hook_font))
    size = max(48, size)

    # If even the floor size cannot fit the text, drop trailing words rather
    # than pushing the hook off the frame.
    while size <= 48 and any(
        len(line) > usable // (48 * _AVG_CHAR_WIDTH) for line in lines
    ):
        words = words[:-1]
        if not words:
            return (), 48
        split_at = (len(words) + 1) // 2
        lines = (" ".join(words[:split_at]), " ".join(words[split_at:]))
    return lines, size


def _fit_size(line: str, usable_width: int, upper: int, font_name: str) -> int:
    """Largest font size (<= upper) at which ``line`` fits the safe width."""
    if not line:
        return upper
    width = _measure_text(line, upper, font_name)
    if width <= 0:
        return upper
    return max(24, int(upper * usable_width / width))


def _measure_text(text: str, size: int, font_name: str) -> int:
    """Pixel width of ``text`` at ``size``, using the real font when available."""
    path = font_path_for(font_name)
    if path is not None:
        try:
            from PIL import ImageFont

            with ImageFont.truetype(str(path), size=size) as font:
                return int(font.getlength(text))
        except Exception:
            pass
    return int(len(text) * size * _AVG_CHAR_WIDTH)


def build_ass_document(
    cards: Sequence[CaptionCard],
    theme: DesignTheme,
    hook_text: str = "",
) -> str:
    """Build a complete ASS v4.00+ subtitle document.

    Spoken words are pulled forward with per-word ``\\k`` karaoke tags so
    libass paints the current word in the accent colour while upcoming words
    stay in the base colour.
    """
    style = theme.caption
    family = font_family_name(style)
    font_path = font_path_for(style)

    margin_l = theme.safe_area.left
    margin_r = theme.safe_area.right
    margin_v = compute_margin_v(style, style.max_lines)

    # libass paints a `\k` span in SecondaryColour and everything outside the
    # span in PrimaryColour, so the resting colour has to be the BASE colour
    # and the karaoke span has to be the ACCENT. The spoken word is then the
    # only accented one on screen.
    primary = _ass_colour(style.base_color)
    secondary = _ass_colour(style.accent_color)
    outline = _ass_colour(style.outline_color)
    back = _ass_colour("#000000", style.back_opacity)
    bold_flag = -1 if style.bold else 0

    hook_family = font_family_name(theme.hook_font)
    hook_primary = _ass_colour(theme.hook_color)
    hook_lines, hook_size = _hook_layout(hook_text, theme)
    hook_margin_v = _hook_margin_v(theme)

    header = "\n".join(
        [
            "[Script Info]",
            "; Generated by pipeline.design_system. Font file: "
            f"{font_path if font_path else 'unresolved (libass will substitute)'}",
            "ScriptType: v4.00+",
            f"PlayResX: {CANVAS_WIDTH}",
            f"PlayResY: {CANVAS_HEIGHT}",
            "WrapStyle: 2",
            "ScaledBorderAndShadow: yes",
            "YCbCr Matrix: TV.709",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
            "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding",
            (
                f"Style: Caption,{family},{style.font_size},{primary},{secondary},"
                f"{outline},{back},{bold_flag},0,0,0,100,100,0,0,1,"
                f"{style.outline_width},2,2,{margin_l},{margin_r},{margin_v},1"
            ),
            (
                f"Style: Hook,{hook_family},{hook_size},{hook_primary},"
                f"{hook_primary},{outline},&H64000000,-1,0,0,0,100,100,0,0,1,"
                f"{style.outline_width},2,2,{margin_l},{margin_r},{hook_margin_v},1"
            ),
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, "
            "MarginV, Effect, Text",
        ]
    )

    events: list[str] = []

    if hook_text:
        hook_payload = "\\N".join(_escape_ass_text(line) for line in hook_lines)
        events.append(
            f"Dialogue: 1,{ass_time(0.0)},{ass_time(_HOOK_EVENT_SECONDS)},"
            f"Hook,,0,0,0,,{hook_payload}"
        )

    for card in cards:
        lines = card.line_count(style)
        card_margin_v = compute_margin_v(style, lines)
        events.extend(
            _caption_events(card, style, margin_l, margin_r, card_margin_v)
        )

    return header + "\n" + "\n".join(events) + "\n"


def _caption_events(
    card: CaptionCard,
    style: CaptionStyle,
    margin_l: int,
    margin_r: int,
    margin_v: int,
) -> list[str]:
    """One dialogue event per word, with only the active word in the accent.

    ASS karaoke (``\\k``) paints a word in the primary colour once it has been
    spoken and in the secondary colour while it has not, which means the
    highlight trails the speech instead of leading it. The research wants the
    opposite: the word being spoken is the one in the accent colour and
    everything else is in the base colour.

    So each word gets its own event covering the span from its start to the
    next word's start. Every event carries the whole card with the same
    wrapping, so the line never shifts; only the colour of the active word
    changes.
    """
    if not card.words:
        return []
    accent = _ass_colour(style.accent_color)
    base = _ass_colour(style.base_color)
    wrapped = _wrap_lines([word.text for word in card.words], style.max_chars_per_line)
    line_word_counts = [len(line.split()) for line in wrapped]

    events: list[str] = []
    for index, word in enumerate(card.words):
        if index + 1 < len(card.words):
            span_end = card.words[index + 1].start
        else:
            span_end = card.end
        if span_end <= word.start:
            span_end = word.start + 0.01
        payload = _highlighted_card_text(card, style, index, accent, base)
        events.append(
            f"Dialogue: 0,{ass_time(word.start)},{ass_time(span_end)},"
            f"Caption,,{margin_l},{margin_r},{margin_v},,,{payload}"
        )
    return events


def _highlighted_card_text(
    card: CaptionCard,
    style: CaptionStyle,
    active: int,
    accent: str,
    base: str,
) -> str:
    """The whole card, with word ``active`` in the accent colour."""
    wrapped = _wrap_lines([word.text for word in card.words], style.max_chars_per_line)
    lines: list[str] = []
    cursor = 0
    for line in wrapped:
        count = len(line.split())
        pieces: list[str] = []
        for offset in range(count):
            index = cursor + offset
            token = _escape_ass_text(card.words[index].text)
            if index == active:
                pieces.append(f"{{\\c{accent}&}}{token}{{\\c{base}&}}")
            else:
                pieces.append(token)
        if pieces:
            lines.append(" ".join(pieces))
        cursor += count
    return "\\N".join(lines)


def _karaoke_text(card: CaptionCard, style: CaptionStyle) -> str:
    """Render a card with per-word ``\\k`` hard-switch karaoke tags.

    Each tag holds the previous word's colour until the next word starts, so
    word N turns accent exactly at its own start time. Lines follow the same
    greedy wrap as ``CaptionCard.line_count`` and are joined with ``\\N``
    because ``WrapStyle: 2`` disables automatic wrapping.
    """
    if not card.words:
        return ""
    pieces: list[str] = []
    for index, word in enumerate(card.words):
        if index + 1 < len(card.words):
            span_end = card.words[index + 1].start
        else:
            span_end = card.end
        centiseconds = max(1, round((span_end - word.start) * 100.0))
        token = _escape_ass_text(word.text)
        pieces.append(f"{{\\k{centiseconds}}}{token}")

    # Greedy-wrap word pieces using the *plain* text width per line.
    line_counts = _wrap_lines([w.text for w in card.words], style.max_chars_per_line)
    line_word_counts = [len(line.split()) for line in line_counts]
    lines: list[str] = []
    cursor = 0
    for count in line_word_counts:
        lines.append(" ".join(pieces[cursor: cursor + count]))
        cursor += count
    lines = [line for line in lines if line]
    return "\\N".join(lines)


def write_ass(
    cards: Sequence[CaptionCard],
    path: "str | Path",
    theme: DesignTheme = None,
    hook_text: str = "",
) -> str:
    """Write the ASS document to ``path`` and return the used path string."""
    resolved_theme = theme if theme is not None else get_theme(DEFAULT_THEME)
    document = build_ass_document(cards, resolved_theme, hook_text=hook_text)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(document)
    return str(destination)


__all__ = [
    "CANVAS_WIDTH",
    "CANVAS_HEIGHT",
    "CaptionCard",
    "CaptionStyle",
    "DEFAULT_THEME",
    "DesignTheme",
    "SafeArea",
    "SAFE_AREA_CROSSPOST",
    "SAFE_AREA_INSTAGRAM_REELS",
    "SAFE_AREA_YOUTUBE_SHORTS",
    "THEMES",
    "WordTiming",
    "ass_time",
    "build_ass_document",
    "card_block_height",
    "card_bottom_y",
    "chunk_words",
    "compute_margin_v",
    "font_family_name",
    "font_path_for",
    "get_theme",
    "measure_card_block_center",
    "resolve_font",
    "write_ass",
]
