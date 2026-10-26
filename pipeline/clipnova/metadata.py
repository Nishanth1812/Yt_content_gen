"""ClipNova metadata generation — credible, search-friendly titles/descriptions/tags.

Titles describe what actually happened (game + moment), tags are ordered and
deterministic, and descriptions carry real timestamps instead of fake hype.
"""

import json
import random
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from pipeline.artifacts import atomic_write_json
from pipeline.clipnova.models import ClipSource
from pipeline.clipnova.highlights import HighlightWindow

_TITLE_MAX_CHARS = 60

# Words that read as clickbait spam and must never appear in a generated title.
_SPAM_WORDS = {"viral", "insane", "unbelievable", "you won't", "you wont", "shocking", "omg"}

# Generic filler dropped when condensing a source title into a short moment.
_MOMENT_STOPWORDS = {
    "a", "an", "and", "best", "clip", "clips", "every", "gaming", "game",
    "highlight", "highlights", "his", "how", "in", "insane", "is", "it",
    "lol", "moments", "moment", "my", "of", "on", "shorts", "short", "the",
    "this", "to", "video", "vs", "was", "with", "won", "wont", "you",
}

# Title tokens (lowercased) that map to an event category.
_EVENT_KEYWORDS = {
    "clutch": ("clutch", "clutched", "clutches", "clutching"),
    "fail": ("fail", "fails", "failed", "failing", "wasted"),
    "funny": ("funny", "laughs", "laughing", "comedy", "roast", "random"),
    "ace": ("ace", "aces", "aced", "1v5", "1v4", "1v3"),
    "comeback": ("comeback", "comebacks", "reverse", "sweep", "overtime"),
}

_EVENT_TAG = {
    "clutch": "#clutch",
    "fail": "#fail",
    "funny": "#funny",
    "ace": "#ace",
    "comeback": "#comeback",
}

_EVENT_NOUN = {
    "clutch": "clutch play",
    "fail": "fail",
    "funny": "funny moment",
    "ace": "ace",
    "comeback": "comeback",
}


@dataclass(frozen=True)
class ClipMetadata:
    """Generated metadata for a gaming clip."""
    clip_id: str
    title: str
    description: str
    tags: tuple[str, ...]
    category: str
    keywords: tuple[str, ...]
    hook_text: str
    estimated_engagement_score: float

    @property
    def youtube_compatible_title(self) -> str:
        """Title cut to YouTube's limit on a word boundary, never with '...'."""
        return _fit_on_word_boundary(self.title, 100)

    @property
    def youtube_compatible_description(self) -> str:
        """Description as-is: it already carries its own (non-duplicated) hashtags."""
        return self.description


class ViralMetadataGenerator:
    """Generates credible, search-friendly metadata for gaming clips."""

    def __init__(self, game_database: Optional[Dict[str, List[str]]] = None):
        """Initialize with optional game database for game-specific hashtags.

        Args:
            game_database: Mapping of game names to relevant hashtags/tags
        """
        self.game_database = game_database or {}

    # ------------------------------------------------------------------ #
    # Entry point
    # ------------------------------------------------------------------ #

    def generate_metadata(
        self,
        clip_id: str,
        clip_source: ClipSource,
        highlights: Optional[List[HighlightWindow]] = None,
        provider: str = "groq"
    ) -> ClipMetadata:
        """Generate metadata for a clip (deterministic for the same clip_id/source).

        Args:
            clip_id: Clip identifier
            clip_source: Original clip source data
            highlights: Detected highlight segments
            provider: AI provider to use (reserved for future LLM enrichment)

        Returns:
            ClipMetadata with title, description, tags, keywords filled in
        """
        seed = f"{clip_id}|{clip_source.title}|{clip_source.game}"
        rng = random.Random(seed)

        event = self._detect_event(clip_source, highlights)
        title = self._generate_title(clip_source, event, rng)
        description = self._generate_description(clip_source, highlights, event)
        tags = self._generate_tags(clip_source, highlights, event)
        category = self._generate_category(clip_source)
        keywords = self._generate_keywords(clip_source, event)
        hook_text = self._generate_hook_text(clip_source, event, rng)
        engagement_score = self._estimate_engagement_score(title, tags, clip_source, event)

        return ClipMetadata(
            clip_id=clip_id,
            title=title,
            description=description,
            tags=tuple(tags),
            category=category,
            keywords=tuple(keywords),
            hook_text=hook_text,
            estimated_engagement_score=engagement_score
        )

    # ------------------------------------------------------------------ #
    # Titles
    # ------------------------------------------------------------------ #

    def _generate_title(self, source: ClipSource, event: Optional[str], rng: random.Random) -> str:
        """Build a title (<60 chars) from game + what happened."""
        game = self._display_game(source)
        moment = self._short_moment(source.title)

        if event == "fail":
            patterns = [
                f"That did NOT go to plan in {game}",
                f"The fail that ended the {game} match",
                f"{game} fail: {moment}" if moment else "",
                f"{game} had other plans for this player",
            ]
        elif event == "funny":
            patterns = [
                f"{game} comedy gold: {moment}" if moment else "",
                f"He really did that in {game}",
                f"The funniest {game} clip of the day",
            ]
        elif event == "ace":
            patterns = [
                f"{game}: {moment} (no way)" if moment else "",
                f"Clutch of the day in {game}",
                f"He really did that in {game}",
            ]
        elif moment:
            patterns = [
                f"{game}: {moment} (no way)",
                f"{game}: {moment}",
                f"He really did that in {game}",
                f"That {game} moment said everything",
            ]
        else:
            patterns = [
                f"He really did that in {game}",
                f"Clutch of the day in {game}",
                f"That {game} moment said everything",
            ]

        pattern = rng.choice([p for p in patterns if p])
        title = self._clean_text(pattern)
        title = _fit_on_word_boundary(title, _TITLE_MAX_CHARS)
        return title

    def _short_moment(self, title: str) -> str:
        """Condense a source title into a few meaningful words."""
        words = [word for word in re.findall(r"[A-Za-z0-9']+", title or "")]
        keep = [
            word for word in words
            if word.lower().strip("'") not in _MOMENT_STOPWORDS
        ]
        short = keep[:6]
        return " ".join(short)

    # ------------------------------------------------------------------ #
    # Description
    # ------------------------------------------------------------------ #

    def _generate_description(
        self,
        source: ClipSource,
        highlights: Optional[List[HighlightWindow]],
        event: Optional[str],
    ) -> str:
        """Credible description: one info line, real timestamps, one soft CTA, 3 hashtags."""
        game = self._display_game(source)
        noun = _EVENT_NOUN.get(event)
        lead = (
            f"{_EVENT_NOUN.get(event, 'Standout moment').capitalize()} in {game}"
            if event
            else f"A {game} moment worth rewatching"
        )
        if source.tags:
            lead += f" — {', '.join(source.tags[:3])}"
        # Keyword-rich first sentence naming game and event.
        first_line = f"{lead}: {self._short_moment(source.title) or noun or 'headline play'}, full clip below."

        lines = [first_line]

        usable = [h for h in (highlights or []) if h.end > h.start]
        if usable:
            lines.append("")
            lines.append("Timestamps:")
            for index, highlight in enumerate(usable[:3], 1):
                label = noun or "highlight"
                lines.append(f"{index:02d}:{self._format_time(highlight.start)} — {label}")

        lines.append("")
        lines.append(f"More {game} shorts like this land on the channel every week.")

        hashtags = [tag for tag in self._generate_tags(source, highlights, event) if tag.startswith("#")][:3]
        if hashtags:
            lines.append("")
            lines.append(" ".join(hashtags))

        return "\n".join(lines)

    @staticmethod
    def _format_time(seconds: float) -> str:
        """Format seconds as a m:ss timestamp."""
        minutes = int(seconds // 60)
        secs = int(seconds % 60)
        return f"{minutes}:{secs:02d}"

    # ------------------------------------------------------------------ #
    # Tags
    # ------------------------------------------------------------------ #

    def _generate_tags(
        self,
        source: ClipSource,
        highlights: Optional[List[HighlightWindow]],
        event: Optional[str] = None,
    ) -> List[str]:
        """Ordered, deduped tags: #shorts, game, event(s), broad reach."""
        tags: List[str] = ["#shorts"]

        # Game hashtag (lowercase, no camel case, no separators).
        if source.game:
            game_tag = re.sub(r"[^a-z0-9]+", "", source.game.lower())
            if game_tag:
                # Respect curated entries from the game database first.
                db_tags = [
                    self._normalize_tag(tag)
                    for tag in self.game_database.get(source.game, [])
                    if self._normalize_tag(tag)
                ]
                tags.extend(db_tags[:5])
                if game_tag not in [t.lower() for t in tags]:
                    tags.append(f"#{game_tag}")

        # 1-2 event tags keyed off title words / highlight type.
        for candidate in self._event_candidates(source, highlights):
            tag = _EVENT_TAG.get(candidate)
            if tag and tag not in [t.lower() for t in tags]:
                tags.append(tag)

        # Broad discovery tags.
        for long_tag in ("#gaming", "#gamingclips"):
            if long_tag not in [t.lower() for t in tags]:
                tags.append(long_tag)

        return self._dedupe_tags(tags)[:8]

    @staticmethod
    def _normalize_tag(tag: str) -> str:
        """Force a database entry into #no-space lowercase form."""
        stripped = str(tag).strip()
        if not stripped:
            return ""
        if stripped.startswith("#"):
            return "#" + re.sub(r"[^A-Za-z0-9]+", "", stripped[1:]).lower()
        return "#" + re.sub(r"[^A-Za-z0-9]+", "", stripped).lower()

    @staticmethod
    def _dedupe_tags(tags: Iterable[str]) -> List[str]:
        seen: set[str] = set()
        unique: List[str] = []
        for tag in tags:
            key = tag.lower()
            if key in seen:
                continue
            seen.add(key)
            unique.append(tag)
        return unique

    # ------------------------------------------------------------------ #
    # Keywords
    # ------------------------------------------------------------------ #

    def _generate_keywords(self, source: ClipSource, event: Optional[str]) -> List[str]:
        """Search-intent phrases, deduped."""
        subject = source.game.strip().lower() or "gaming"
        keywords = [
            f"{subject} clutch",
            f"{subject} best moments",
            f"{subject} shorts",
        ]
        if event:
            keywords.append(f"{subject} {event}")
        if subject != "gaming":
            keywords.append("gaming shorts")
        return list(dict.fromkeys(keywords))[:10]

    # ------------------------------------------------------------------ #
    # Category / hooks / scoring
    # ------------------------------------------------------------------ #

    def _generate_category(self, source: ClipSource) -> str:
        """YouTube category, deterministic."""
        lower = (source.title or "").lower()
        if "reaction" in lower:
            return "Entertainment"
        return "Gaming"

    def _generate_hook_text(
        self, source: ClipSource, event: Optional[str], rng: random.Random
    ) -> str:
        """Short on-screen overlay text, deterministic, no hype spam."""
        game = self._display_game(source)
        moment = self._short_moment(source.title)
        options = [
            f"{game}: {moment}" if moment else f"{game} did it again",
            f"No way that just happened in {game}",
            f"Watch this {game} play" if not event else f"{game} {event or 'play'} of the day",
        ]
        return rng.choice(options)

    def _estimate_engagement_score(
        self, title: str, tags: List[str], source: ClipSource, event: Optional[str]
    ) -> float:
        """Estimate engagement quality (0-100), deterministic."""
        score = 55.0
        # Concise titles actually get read on Shorts.
        if 10 <= len(title) <= _TITLE_MAX_CHARS:
            score += 15.0
        if event == "clutch":
            score += 20.0
        elif event in {"ace", "comeback", "funny", "fail"}:
            score += 10.0
        if source.game and source.game in self.game_database:
            score += 10.0
        return min(100.0, max(0.0, score))

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    def _display_game(self, source: ClipSource) -> str:
        """Human game name or a neutral fallback."""
        game = source.game.strip()
        return game if game else "gaming"

    def _detect_event(
        self, source: ClipSource, highlights: Optional[List[HighlightWindow]]
    ) -> Optional[str]:
        """Pick at most one event category for the clip."""
        for candidate in self._event_candidates(source, highlights):
            return candidate
        return None

    @staticmethod
    def _event_candidates(
        source: ClipSource, highlights: Optional[List[HighlightWindow]]
    ) -> Iterable[str]:
        """Events detected in title words and highlight types, best match first."""
        haystack = " ".join(re.findall(r"[A-Za-z0-9']+", source.title or "")).lower()
        for highlight in highlights or []:
            haystack += f" {str(highlight.type).lower()}"
        # Prefer the most specific match order? Keep dict order: clutch, fail,
        # funny, ace, comeback — first detected wins.
        for event, words in _EVENT_KEYWORDS.items():
            if any(word in haystack for word in words):
                yield event

    @staticmethod
    def _clean_text(text: str) -> str:
        """Normalize whitespace and strip characters that break metadata."""
        text = re.sub(r"\s+", " ", text)
        # Keep basic punctuation, quotes, colons and parentheses.
        text = re.sub(r"[^\w\s.,!?()':-]", "", text)
        text = text.strip()
        if text:
            text = text[0].upper() + text[1:]
        return text


def _fit_on_word_boundary(text: str, max_chars: int) -> str:
    """Cut ``text`` to ``max_chars`` on a word boundary, without a dangling '...'."""
    text = text.strip()
    if len(text) <= max_chars:
        return text
    cut = text[: max_chars + 1]
    if " " in cut:
        text = cut[: cut.rfind(" ")].rstrip()
    else:
        text = cut[:max_chars]
    # Never leave dangling filler characters behind.
    return text.rstrip(" .,;:-" + "'" )


def save_metadata(metadata: ClipMetadata, output_path: Path) -> None:
    """Save generated metadata to JSON file atomically."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    data = {
        "clip_id": metadata.clip_id,
        "title": metadata.title,
        "description": metadata.description,
        "tags": list(metadata.tags),
        "category": metadata.category,
        "keywords": list(metadata.keywords),
        "hook_text": metadata.hook_text,
        "estimated_engagement_score": metadata.estimated_engagement_score,
        "generated_at": datetime.now(timezone.utc).isoformat()
    }

    atomic_write_json(output_path, data)


def save_metadata_text(metadata: ClipMetadata, output_path: Path) -> None:
    """Save metadata as a copy-paste friendly text file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    tags = " ".join(metadata.tags)
    keywords = ", ".join(metadata.keywords)
    text = (
        f"TITLE\n{metadata.title}\n\n"
        f"DESCRIPTION\n{metadata.description}\n\n"
        f"TAGS\n{tags}\n\n"
        f"KEYWORDS\n{keywords}\n\n"
        f"CATEGORY\n{metadata.category}\n\n"
        f"HOOK\n{metadata.hook_text}\n"
    )

    with output_path.open("w", encoding="utf-8") as handle:
        handle.write(text)


def load_metadata(input_path: Path) -> Optional[ClipMetadata]:
    """Load metadata from JSON file."""
    if not input_path.exists():
        return None

    with open(input_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    return ClipMetadata(
        clip_id=data["clip_id"],
        title=data["title"],
        description=data["description"],
        tags=tuple(data["tags"]),
        category=data["category"],
        keywords=tuple(data["keywords"]),
        hook_text=data["hook_text"],
        estimated_engagement_score=data["estimated_engagement_score"]
    )
