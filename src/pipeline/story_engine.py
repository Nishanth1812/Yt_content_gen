"""Research-driven retention engine for short-form story contracts.

This module replaces the rigid six-stage story template with a
retention-engineered contract built on current YouTube Shorts and Instagram
Reels ranking research.

Why the shape is what it is:

* Shorts is an autoplay feed, so the gate is "stayed to watch", not thumbnail
  CTR. Most of the drop-off happens in the first three seconds.
* Reels ranks on watch time, likes per reach and, above all, sends per reach.
  A send trigger is built into the story instead of begging for shares.
* Since 2025-07-15 "repetitious content" is "inauthentic content". Every story
  must be genuinely different, so the engine tracks the concepts it produced
  and tells the model to avoid them.

The engine is deterministic about planning, validation and scoring, and
non-deterministic only at the LLM boundary. One LLM call per candidate, never
a batched call: batched JSON replies get truncated mid-object by the free
providers.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any, Mapping, Sequence

from core.config import PLOTFLICKS_WORDS_PER_SECOND, PipelineConfig
from core.cache_keys import cache_key as build_cache_key
from core.constraints import (
    FRUIT_ARCHETYPE_FRUITS,
    PLATFORM_FOLLOW_RE,
    QUOTED_DIALOGUE_RE,
    ContentConstraints,
    banned_element_present,
)
from core.gemini_client import generate_gemini_text
from core.model_config import GEMINI_MODEL
from pipeline.performance_plan import build_performance_plan
from pipeline.story_contract import StoryAttempt, StoryProviderError
from pipeline.story_generator import StoryBlueprint, StoryOutput

#: Measured delivery rate of the Fish narration used by this pipeline: a
#: 60-word script produced 18.1 s of audio, which is 3.3 words per second.
#: The old estimate of 2.2 words per second made the model write far more
#: words than the target duration needed. The value lives in core.config so
#: both tracks share one documented calibration table.
MEASURED_WORDS_PER_SECOND = PLOTFLICKS_WORDS_PER_SECOND

#: How far over the word band a script may run before it is rejected. The
#: model miscounts words, and a script 20% over is still a good short; the
#: duration gates catch a script that is genuinely too long.
#: The value is deliberately small: the pipeline's own content gate enforces
#: the same band, so a wider slack here would just move the rejection.
WORD_BAND_SLACK = 0.0


HOOK_TYPES: tuple[str, ...] = (
    "open_loop",
    "impossible_claim",
    "question",
    "confession",
    "contradiction",
    "countdown",
    "forbidden_knowledge",
)

BEAT_ROLES: tuple[str, ...] = (
    "hook",
    "promise",
    "escalation",
    "turn",
    "payoff",
    "reframe",
)

_BEAT_PURPOSE: dict[str, str] = {
    "hook": "open the one loop mid-action, inside the first second",
    "promise": "state exactly what the viewer gets if they stay",
    "escalation": "add cost, pressure or a new fact; never restate the last beat",
    "turn": "the re-hook at 5-7 s: contradict, reveal or flip the expectation",
    "payoff": "close the loop opened in the hook, at maximum intensity",
    "reframe": "the line that makes a second viewing mean something new",
}

_EXTRA_BANNED_PHRASES: tuple[str, ...] = (
    "in this video",
    "let me explain",
    "subscribe",
    # Phrase-level on purpose. Bare "follow me" is ordinary noir dialogue
    # ("Follow me," she said); only the platform ask is a hard failure.
    "follow me for more",
    "like and share",
    "part 1",
    "link in bio",
)

_COMMENT_BAIT_PHRASES: tuple[str, ...] = (
    "type yes",
    "comment yes",
    "double tap",
    "smash that",
    "follow me",
    "like and share",
    "share this",
    "tag someone",
    "tag a friend",
)
#: Only the words that are ALWAYS bait on their own. "follow", "like" and
#: "share" are legitimate vocabulary inside a question ("would you follow a
#: banana into a meeting?"), so they are matched as phrases instead.
_COMMENT_BAIT_WORDS: tuple[str, ...] = (
    "subscribe",
)

_EMOTIONAL_TERMS: frozenset[str] = frozenset(
    {
        "realised",
        "realized",
        "noticed",
        "felt",
        "knew",
        "wrong",
        "afraid",
        "calm",
        "empty",
        "quiet",
        "alone",
        "cost",
        "ruined",
        "hate",
        "truth",
        "trap",
        "broke",
        "quit",
        "proof",
        "fired",
        "lied",
        "panic",
        "regret",
        "humiliated",
    }
)

_STRONG_HOOK_TERMS: frozenset[str] = frozenset(
    {
        "worst",
        "nobody",
        "never",
        "wrong",
        "dangerous",
        "hate",
        "weird",
        "missing",
        "fake",
        "real",
        "secret",
        "pattern",
        "text",
        "reply",
        "proof",
        "lied",
        "trap",
        "behind",
        "wait",
        "banned",
        "fired",
        "broke",
        "illegal",
        "impossible",
        "refused",
        "signed",
        "quit",
    }
)

_SPECIFICITY_TERMS: frozenset[str] = frozenset(
    {
        "text",
        "message",
        "timestamp",
        "screen",
        "photo",
        "door",
        "corner",
        "mirror",
        "voice",
        "window",
        "receipt",
        "clipboard",
        "form",
        "badge",
        "signature",
        "stamp",
        "ledger",
        "email",
        "camera",
        "ticket",
    }
)

_EMOJI_RE = re.compile(
    "["
    "\U0001f000-\U0001faff"
    "\U00002600-\U000027bf"
    "\U0001f1e6-\U0001f1ff"
    "\u2b00-\u2bff"
    "\ufe0f\u200d\u2764"
    "]+"
)
_BRACKET_RE = re.compile(r"\[[^\]]*\]")
_PAREN_STAGE_RE = re.compile(r"\([^)]*[A-Za-z]{2,}[^)]*\)")
_ASTERISK_RE = re.compile(r"\*[^*]+\*")
_QUOTED_RE = re.compile(r"[\"\u201c\u201d'][^\"\u201c\u201d']{2,}[\"\u201c\u201d']")

#: Words that start a sentence and are therefore not proper nouns.
_SENTENCE_STARTERS = frozenset(
    {
        "a", "an", "and", "as", "at", "but", "by", "every", "for", "he", "her",
        "his", "i", "if", "in", "it", "its", "my", "no", "nobody", "not",
        "of", "on", "one", "our", "she", "so", "somebody", "someone",
        "something", "that", "the", "their", "then", "there", "they", "this",
        "those", "two", "we", "what", "when", "which", "who", "why", "you",
        "your",
    }
)

_CLAIM_RISK_OK = frozenset({"", "none", "low", "minimal"})

_WORD_BUDGET_ROUNDING = 5.0
_CACHE_TTL_SECONDS = 86400
_STORY_MAX_OUTPUT_TOKENS = 1800
_MAX_SEEN_CONCEPTS = 200

# The one story cache this module consults, and only for single-candidate runs.
_STORY_CACHE: dict[str, tuple[str, float]] = {}

# Concepts already emitted by this process. Passed back into later prompts so
# the engine never mass-produces the same story shape (inauthentic content).
_SEEN_CONCEPTS: list[str] = []


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoryBeat:
    """One spoken beat with a matching visual direction."""

    role: str
    text: str
    visual_direction: str
    target_seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "text": self.text,
            "visual_direction": self.visual_direction,
            "target_seconds": self.target_seconds,
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "StoryBeat":
        if not isinstance(payload, Mapping):
            return cls(role="", text="", visual_direction="")
        try:
            seconds = float(payload.get("target_seconds") or 0.0)
        except (TypeError, ValueError):
            seconds = 0.0
        return cls(
            role=str(payload.get("role") or "").strip().lower(),
            text=str(payload.get("text") or "").strip(),
            visual_direction=str(payload.get("visual_direction") or "").strip(),
            target_seconds=max(0.0, seconds),
        )


@dataclass(frozen=True)
class StoryContract:
    """A complete speakable short-form story plus its production metadata."""

    concept: str = ""
    hook: str = ""
    hook_type: str = ""
    beats: tuple[StoryBeat, ...] = ()
    narration: str = ""
    audience_promise: str = ""
    comment_prompt: str = ""
    loop_trigger: str = ""
    send_trigger: str = ""
    on_screen_hook: str = ""
    visual_beats: tuple[dict[str, Any], ...] = ()
    audio_direction: str = ""
    self_critique: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "concept": self.concept,
            "hook": self.hook,
            "hook_type": self.hook_type,
            "beats": [beat.to_dict() for beat in self.beats],
            "narration": self.narration,
            "audience_promise": self.audience_promise,
            "comment_prompt": self.comment_prompt,
            "loop_trigger": self.loop_trigger,
            "send_trigger": self.send_trigger,
            "on_screen_hook": self.on_screen_hook,
            "visual_beats": [dict(item) for item in self.visual_beats],
            "audio_direction": self.audio_direction,
            "self_critique": dict(self.self_critique),
        }

    @classmethod
    def from_dict(cls, payload: Any) -> "StoryContract | None":
        if not isinstance(payload, Mapping):
            return None

        raw_beats = payload.get("beats")
        beats: list[StoryBeat] = []
        if isinstance(raw_beats, list):
            for item in raw_beats:
                if isinstance(item, Mapping):
                    beat = StoryBeat.from_dict(item)
                    if beat.text or beat.role:
                        beats.append(beat)

        raw_visual = payload.get("visual_beats")
        visual_beats: list[dict[str, Any]] = []
        if isinstance(raw_visual, list):
            visual_beats = [
                dict(item) for item in raw_visual if isinstance(item, Mapping)
            ]

        critique = payload.get("self_critique")
        self_critique = dict(critique) if isinstance(critique, Mapping) else {}

        return cls(
            concept=str(payload.get("concept") or "").strip(),
            hook=str(payload.get("hook") or "").strip(),
            hook_type=str(payload.get("hook_type") or "").strip().lower(),
            beats=tuple(beats),
            narration=str(payload.get("narration") or "").strip(),
            audience_promise=str(payload.get("audience_promise") or "").strip(),
            comment_prompt=str(payload.get("comment_prompt") or "").strip(),
            loop_trigger=str(payload.get("loop_trigger") or "").strip(),
            send_trigger=str(payload.get("send_trigger") or "").strip(),
            on_screen_hook=str(payload.get("on_screen_hook") or "").strip(),
            visual_beats=tuple(visual_beats),
            audio_direction=str(payload.get("audio_direction") or "").strip(),
            self_critique=self_critique,
        )

    def words(self) -> list[str]:
        return re.findall(r"\b[\w'-]+\b", self.narration or "")

    def total_words(self) -> int:
        return len(self.words())

    def estimated_duration(self, words_per_second: float = 2.2) -> float:
        rate = float(words_per_second or 0.0)
        if rate <= 0.0:
            return 0.0
        return self.total_words() / rate


@dataclass(frozen=True)
class QualityResult:
    """Hard-gate outcome for one contract."""

    passed: bool
    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    metrics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class StoryCandidate:
    """A scored contract, ready for the caller's ranking step.

    ``trend`` is the trend actually assigned to this candidate's plan slot. It
    must travel with the contract so downstream gates score the candidate
    against its own topic instead of the run's primary trend. Defaults to empty
    for legacy callers that construct a candidate from a contract alone.
    """

    contract: StoryContract
    score: float
    quality: QualityResult
    trend: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "contract": self.contract.to_dict(),
            "score": self.score,
            "trend": self.trend,
            "quality": {
                "passed": self.quality.passed,
                "errors": list(self.quality.errors),
                "warnings": list(self.quality.warnings),
                "metrics": dict(self.quality.metrics),
            },
        }


# ---------------------------------------------------------------------------
# Small text helpers
# ---------------------------------------------------------------------------


def _clean(text: Any) -> str:
    return " ".join(str(text or "").split())


def _count_words(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text or ""))


def _normalise(text: str) -> str:
    return _clean(text).lower()


def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    """Whole-word pattern, tolerating inflections on single words."""
    if " " in phrase:
        return re.compile(rf"\b{re.escape(phrase)}\b", re.IGNORECASE)
    return re.compile(rf"\b{re.escape(phrase)}\w*", re.IGNORECASE)


def _has_word(text: str, words: Sequence[str]) -> str:
    lowered = text or ""
    for word in words:
        if re.search(rf"\b{re.escape(word)}\b", lowered, re.IGNORECASE):
            return word
    return ""


def _contains_banned(text: str, phrases: Sequence[str]) -> str:
    for phrase in phrases:
        if not phrase:
            continue
        # "the end" is banned only as a standalone outro; the shared matcher
        # keeps "at the end of the hall" from tripping this hard gate. Every
        # other phrase keeps the existing whole-word/inflection behaviour.
        if " ".join(str(phrase).lower().split()) == "the end":
            if banned_element_present(text, phrase):
                return phrase
            continue
        if _phrase_pattern(phrase).search(text or ""):
            return phrase
    return ""


def _has_emoji(text: str) -> bool:
    return bool(_EMOJI_RE.search(text or ""))


def _stage_direction_kind(text: str) -> str:
    if _BRACKET_RE.search(text or ""):
        return "square-bracket stage direction"
    if _PAREN_STAGE_RE.search(text or ""):
        return "parenthetical stage direction"
    if _ASTERISK_RE.search(text or ""):
        return "asterisk emphasis"
    return ""


def _has_concrete_detail(text: str) -> bool:
    return bool(re.search(r"\d", text or "")) or bool(_QUOTED_RE.search(text or ""))


#: A number written out, which is how a script usually states one.
_NUMBER_WORD_RE = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|twenty|thirty|forty|fifty|hundred|thousand)\b",
    re.IGNORECASE,
)

#: A clock time, which scripts use to make a detail concrete.
_CLOCK_RE = re.compile(r"\b\d{1,2}[:.]\d{2}\b")


def _has_specific_detail(text: str) -> bool:
    """A concrete detail: the research allows a number, a quote, an object.

    A digit, a quoted line, a spelled-out number, a clock time, or a proper
    noun counts. The old check only accepted a digit or a quote, which threw
    away perfectly good scripts that named a specific thing.
    """
    body = str(text or "")
    if not body.strip():
        return False
    if re.search(r"\d", body) or _QUOTED_RE.search(body):
        return True
    if _CLOCK_RE.search(body) or _NUMBER_WORD_RE.search(body):
        return True
    # A proper noun that is not simply the first word of a sentence.
    for sentence in re.split(r"(?<=[.!?])\s+", body):
        for word in sentence.split():
            if not word[:1].isupper():
                continue
            if word.lower() in _SENTENCE_STARTERS:
                continue
            return True
    return False


def _beats_join(beats: Sequence[StoryBeat]) -> str:
    return " ".join(beat.text.strip() for beat in beats if beat.text.strip())


def _word_budget(target_seconds: float, words_per_second: float) -> tuple[int, int, int]:
    """Return (budget, low, high), all rounded to the nearest 5 words."""
    raw = max(1.0, float(target_seconds)) * max(0.5, float(words_per_second))
    budget = max(20, int(round(raw / _WORD_BUDGET_ROUNDING) * _WORD_BUDGET_ROUNDING))
    low = max(15, int(round(budget * 0.85 / 5.0) * 5))
    high = int(round(budget * 1.15 / 5.0) * 5)
    return budget, low, high


# ---------------------------------------------------------------------------
# Prompt construction
# ---------------------------------------------------------------------------


_JSON_SHAPE = """{
  "concept": "the distinct story idea in one sentence",
  "hook": "3-7 spoken words",
  "hook_type": "open_loop | impossible_claim | question | confession | contradiction | countdown | forbidden_knowledge",
  "on_screen_hook": "3-6 words for the first frame",
  "audience_promise": "what the viewer will feel or learn",
  "beats": [
    {"role": "hook", "text": "spoken line", "visual_direction": "what the camera shows", "target_seconds": 1.0}
  ],
  "narration": "the complete spoken script, beats joined with single spaces",
  "comment_prompt": "a low-stakes pick-a-side question grounded in the story",
  "loop_trigger": "what makes a second viewing useful",
  "send_trigger": "why someone would DM this to a friend",
  "visual_beats": [{"start": 0, "end": 3, "direction": "specific visual"}],
  "audio_direction": "voice and sound mood",
  "self_critique": {"novelty": 8, "retention_risk": "one short risk note", "claim_risk": "none"}
}"""


_RESEARCH_BRIEF = """RESEARCH BRIEF YOU MUST ENCODE (never mention it on camera, it is not content):
- YouTube Shorts is an autoplay feed. There is no click and no thumbnail CTR in
  the feed. The gate is "stayed to watch". The working band is 70-79%
  stayed-to-watch, strong is 80%+, and a failed hook reads under 50-60%.
- 50-60% of all drop-off happens in the FIRST 3 SECONDS. The second cliff is
  3-8 s, where the promise fails to pay off. Beat one must be live before 1.0 s.
- The first frame must be legible ON MUTE, at thumb size, in under 0.5 s, with
  the category instantly obvious. Start mid-action. No logo, no greeting, no
  establishing shot, never "in this video".
- Instagram Reels ranks on watch time, likes per reach and SENDS PER REACH. Sends
  are the headline metric: about 0.5% is normal, 1% is strong, 2-3% is breakout,
  and a DM send carries 3-5x the reach impact of a like. Do not beg for shares;
  that reads as bait. Build a genuine send trigger instead.
- Instagram's own system card confirms an LLM "content quality / informativeness"
  score is a real ranking input. The script has to be worth hearing on its own.
- Instagram de-prioritises "majority text" Reels: keep on-screen text under about
  one third of the frame. Voiceover content ranks normally.
- 2025-07-15 policy: repetitious, mass-produced output is "inauthentic content"
  and is not monetisable. Every upload must differ in concept, beat shape,
  character and payoff. Template reuse is a failure, not a shortcut."""


_RETENTION_SPINE = """RETENTION SPINE (seconds, total about {target:.0f}s):
0.0-1.0  HOOK: one open loop, mid-action, spoken and shown at the same time.
1.0-4.0  PROMISE: tell the viewer exactly what the payoff is going to be.
4.0-7.0  RE-HOOK: the second cliff. Contradict the promise, reveal a twist, or
         raise the cost hard enough that leaving at 6 s feels like a loss.
7.0-end  ESCALATE: each beat adds a new fact, object or consequence. No filler,
         no recap, nothing the viewer already knows.
end      PAYOFF at maximum intensity, then the loop line that points back to the
         first frame. One loop opened, one loop closed.

SUB-20s FORMAT RULE (when target is 20s or less):
- The payoff MUST land by second 16-18; everything after is the loop line only.
- No beat may be filler: every sentence raises the stakes or closes the loop.
- The conclusion must feel surprising AND inevitable."""


def _payoff_timing_error(beats: Sequence[StoryBeat]) -> tuple[str | None, float | None]:
    total = sum(float(beat.target_seconds or 0.0) for beat in beats)
    elapsed = 0.0
    for beat in beats:
        elapsed += float(beat.target_seconds or 0.0)
        if beat.role == "payoff":
            if total > 20.0 or not any(item.target_seconds for item in beats):
                return None, round(elapsed, 1) if any(item.target_seconds for item in beats) else None
            deadline = min(total * 0.85, total - 2.0)
            measured = round(elapsed, 1)
            if elapsed > deadline:
                return f"payoff lands at {measured:.1f}s; a sub-20s story must close the loop by {deadline:.1f}s", measured
            return None, measured
    return None, None


_HOOK_RULES = """HOOK RULES
- The spoken hook is 3-6 words, one idea, understandable with zero context.
- Start mid-action with a number, contradiction, confession or forbidden fact.
  Never open with "today", "so", "hi", "welcome back", "this is a story about".
- The hook opens exactly one loop, and that loop is closed once, at the payoff.
- A hook that promises something the story never delivers gets suppressed.
- At least one CONCRETE detail must appear: a number, a timestamp, a quoted
  line, an exact object or a specific behaviour. "It was intense" is not a detail."""


_ON_SCREEN_RULES = """ON-SCREEN HOOK
- "on_screen_hook" is SEPARATE from the spoken hook. It is the text OVERLAY
  burned into frame one, not a transcript of the voiceover.
- 3-6 words, at most 2 lines, one idea, readable ON MUTE at thumb size.
- It sets the expectation for what the viewer is about to see, so a viewer who
  reads only this line still knows the category and wants the next second.
- It must not repeat the spoken hook word for word, and it must fit inside about
  one third of the frame. No hashtags, no emoji, no account handle."""


_LOOP_AND_SEND = """LOOP AND SEND
- LOOP: the last frame must flow back into the first frame, and the final line
  must gain a second meaning on rewatch. A clean loop produces retention spikes,
  which the feed reads as rewatch interest.
- SEND: give a real reason to DM this to one specific person: surprising
  knowledge, identity content ("send this to the person who..."), or a useful
  twist. Never write "share this", "send this to a friend" or "tag someone"."""


_COMMENT_RULES = """COMMENT PROMPT
- One low-stakes pick-a-side question grounded in this exact story. It must be
  answerable in three words, with no wrong answer.
- End it with a question mark, keep it at 14 words or fewer.
- Never write "type YES", "comment YES", "like", "share", "follow", "subscribe"
  or "tag". Tag bait is reported to lose 40-60% of reach."""


_BANNED_RULES = """BANNED
- No stage directions, no bracket sound effects, no asterisk emphasis, no emoji.
- No "in this video", "let me explain", "subscribe", "follow me for more",
  "like and share", "part 1", "link in bio".
- No hashtags in the narration; hashtags belong in the caption only.
- No "true story" claims, no invented statistics, no real people, no brands.
- No sentence that only restates the previous sentence."""


_ORIGINALITY_RULES = """ORIGINALITY (HARD REQUIREMENT)
- Invent a concept that has not been used before: a new setting, a new rule, a
  new supporting character and a new payoff shape.
- Do not reuse the same joke, twist or closing line with a swapped noun.
- Prefer one raw, specific, human detail over three polished generic ones."""

#: Worn story phrasing. Advisory only in validation and a modest scoring signal:
#: a reviewer may keep a familiar line when the rest of the story earns it, and
#: a lexical list cannot judge that.
_STORY_CLICHE_PHRASES: tuple[str, ...] = (
    "every account of",
    "the story nobody tells",
    "little did i know",
    "what happened next",
    "and that's when i knew",
    "and that is when i knew",
    "it all started when",
    "to make matters worse",
    "out of nowhere",
    "as i turned around",
    "i couldn't believe my eyes",
    "you start to understand why",
    "here's the thing",
    "needless to say",
    "slowly but surely",
    "the more i thought about it",
    "there was something about",
)

#: Words that make quoted dialogue readable by one narrator. A quote with no
#: such tag leaves the viewer guessing who is speaking.
_DIALOGUE_TAG_WORDS: tuple[str, ...] = (
    "said", "says", "asked", "replied", "answered", "whispered", "murmured",
    "told", "called", "added", "continued",
)

#: Shared with the Sideplot craft reviewer so both lanes treat an apostrophe in
#: "couldn't"/"manager's"/"it's" as a word character, not a quote delimiter.
_DIALOGUE_QUOTE_RE = QUOTED_DIALOGUE_RE
_DIALOGUE_TAG_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(word) for word in _DIALOGUE_TAG_WORDS) + r")\b",
    re.IGNORECASE,
)
#: How much of the text next to a quote may attribute a tag to it. Keeps a tag
#: from a distant beat from satisfying a quote in a different scene.
_TAG_ADJACENCY_CHARS = 64


def _dialogue_tag_stats(narration: str) -> tuple[int, int]:
    """Return ``(quoted spans, quotes with a nearby tag word)``.

    Purely lexical: a tag word in the text immediately before or after a quote
    is treated as its tag, and one tag occurrence serves one quote. It says
    nothing about *who* speaks — only that a single narrator has a visible cue
    for each spoken line instead of guessing.
    """
    text = narration or ""
    spans = list(_DIALOGUE_QUOTE_RE.finditer(text))
    if not spans:
        return 0, 0

    # edges[i] is the unquoted text immediately before quote i; edges[i + 1]
    # is the unquoted text immediately after it.
    edges = [text[: spans[0].start()]]
    edges.extend(
        text[previous.end() : current.start()]
        for previous, current in zip(spans, spans[1:])
    )
    edges.append(text[spans[-1].end() :])

    tagged = 0
    used_edges: set[int] = set()
    for index in range(len(spans)):
        # "the keeper said, '...'" is the common form, so prefer the leading
        # edge; fall back to "'...', the keeper said" only when needed.
        candidates = (
            (index, edges[index][-_TAG_ADJACENCY_CHARS:]),
            (index + 1, edges[index + 1][:_TAG_ADJACENCY_CHARS]),
        )
        owner = next(
            (
                edge
                for edge, segment in candidates
                if edge not in used_edges and _DIALOGUE_TAG_RE.search(segment)
            ),
            None,
        )
        if owner is not None:
            used_edges.add(owner)
            tagged += 1
    return len(spans), tagged


_CRAFT_RULES = """STORY CRAFT (apply to THIS concept, never fall back to a template)
- The opening beat is one concrete, showable anomaly, not a mood or a thesis.
- Each later beat adds a NEW fact, object or consequence. Never restate the last
  beat with different words, and never fill time with atmosphere alone.
- The payoff is EARNED: a reveal, reversal or unsettling implication that makes
  the opening mean something new. Close the loop on a showable final image.
  Do not end on a bare question that leaves the mystery unpaid.
- Emotional weight comes from one specific human stake, not from telling the
  viewer what to feel.
- Dialogue is optional: use it only when it carries the story. Keep each spoken
  line short, tag who says it by name or role, and write it so the SAME single
  narrator can read it aloud - no second voice, no actor directions.
- Name a person or thing before using he/she/it/they; never leave a pronoun
  pointing at two possible subjects.
- No brackets, parentheses or asterisks in spoken text. Those are scene cues,
  not words; put them in visual_direction.
- Restrained, concrete language. Avoid stacked adjectives and purple prose.

Avoid these worn phrases (they read as generic AI writing):
""" + ", ".join(f"'{phrase}'" for phrase in _STORY_CLICHE_PHRASES) + "."


def _beat_table(roles: Sequence[str], target_seconds: float) -> str:
    lines = ["BEAT ROLES (use this exact order, one beat object per role):"]
    for index, role in enumerate(roles, start=1):
        purpose = _BEAT_PURPOSE.get(role, "advance the story")
        lines.append(f"  {index}. {role}: {purpose}.")
    lines.append(
        "  The beat target_seconds values must add up to about "
        f"{target_seconds:.1f}s. The hook is 1.0s or less; the payoff gets the "
        "most time."
    )
    return "\n".join(lines)


def _originality_instruction(used_concepts: Sequence[str]) -> str:
    """Only the previously-used concept list.

    The originality and craft *rules* already ship inside
    :func:`build_story_prompt`. Returning them here as well made the actual
    generator prompt carry two copies of each block. This function is appended
    to that prompt and therefore returns only the run-specific part.
    """
    cleaned = [
        " ".join(str(item).split()) for item in used_concepts if str(item).strip()
    ]
    cleaned = list(dict.fromkeys(cleaned))[-25:]
    if not cleaned:
        return ""
    listed = "\n".join(f"  - {concept}" for concept in cleaned)
    return (
        "Concepts already produced by this channel (DO NOT reuse, re-skin or\n"
        "continue any of them; build a different world):\n"
        f"{listed}"
    )


def build_story_prompt(
    archetype: Any,
    trend: str = "",
    hook_type: str = "open_loop",
    beat_roles: Sequence[str] = BEAT_ROLES,
    words_per_second: float = 2.2,
    target_seconds: float = 36.0,
    word_band: tuple[int, int] | None = None,
) -> str:
    """Build the single generation prompt for one story candidate.

    The prompt encodes the retention research as hard instructions and asks for
    the strict JSON contract parsed by :func:`parse_contract`.

    ``word_band`` pins the script length to the band the content constraints
    allow. Without it the budget is derived from the target duration, which
    can put the model outside the band the validator enforces and waste every
    candidate.
    """
    roles = tuple(role for role in beat_roles if role in BEAT_ROLES) or BEAT_ROLES
    chosen_hook = hook_type if hook_type in HOOK_TYPES else "open_loop"
    target = max(5.0, float(target_seconds or 36.0))
    rate = max(0.5, float(words_per_second or 2.2))
    budget, low, high = _word_budget(target, rate)
    if word_band:
        low = max(1, int(word_band[0]))
        high = max(low, int(word_band[1]))
        # The model miscounts, so the stated ceiling carries the same slack
        # the validator allows. Aiming at the middle of the band is what
        # actually lands inside it.
        high = high + int(round(high * WORD_BAND_SLACK))
        budget = (low + high) // 2

    name = str(getattr(archetype, "name", "the protagonist") or "the protagonist")
    fruit = FRUIT_ARCHETYPE_FRUITS.get(name, "")
    checklist = _final_checklist(low, high, str(fruit or ""))

    description = str(getattr(archetype, "description", "") or "").strip()
    category = str(getattr(archetype, "content_category", "short_form") or "short_form")
    mood = str(getattr(archetype, "mood", "playful") or "playful")
    visual_mode = str(getattr(archetype, "visual_mode", "vertical") or "vertical")
    width, height = getattr(PipelineConfig, "target_resolution", (1080, 1920))

    trend_line = (
        f"OPTIONAL CULTURAL SPARK (use at most one angle, never force it): "
        f"{_clean(trend)}"
        if _clean(trend)
        else "No trend assigned. Invent the idea from the character and the rule."
    )

    character_rule = (
        f"- The narration MUST name the {fruit} character by name, and must not "
        f"name any other fruit. The content gate rejects the script otherwise.\n"
        if fruit
        else ""
    )

    header = f"""You are the senior writer and retention editor for a faceless vertical
short-form channel. Write ONE original story for one video. This is not a
template fill-in: it is a script a real person will watch on mute, then rewatch.

ARCHETYPE
- Name: {name}
- Description: {description or "an absurd character in a mundane setting"}
- Category: {category}
- Mood: {mood}
- Visual mode: {visual_mode}
- Frame: {width}x{height} vertical, 9:16, text safe inside the middle third.

ASSIGNED SLOT (do not trade with another candidate)
- Hook type (MANDATORY): {chosen_hook}
- {trend_line}
{character_rule}"""

    word_budget = (
        "WORD BUDGET\n"
        f"Speak at about {rate:.1f} words per second. For {target:.0f}s that is "
        f"{budget} words. Write BETWEEN {low} AND {high} WORDS - the validator "
        "rejects anything outside that band, so a script that overshoots is "
        "thrown away. Never pad to hit a number and never rush the payoff to "
        "fit one."
    )

    visual_audio = (
        "VISUAL AND AUDIO\n"
        "- visual_direction describes what the camera actually shows: subject, "
        "framing, action. It is never spoken.\n"
        "- visual_beats cover the whole runtime with start/end seconds and one "
        "concrete direction each. Change the image at least every 2.5 seconds.\n"
        "- audio_direction names the voice delivery and the sound mood; no "
        "bracket sound effects and no named copyrighted track."
    )

    closing = (
        "RETURN STRICT JSON ONLY\n"
        "No markdown fences, no commentary before or after. Use exactly these "
        "keys:\n"
        f"{_JSON_SHAPE}\n\n"
        "The beat roles must be exactly: "
        f"{', '.join(roles)}. The text of the beats joined with single spaces must "
        'equal the "narration" field character for character. "hook_type" must be '
        f"one of: {', '.join(HOOK_TYPES)}. Return the JSON object now."
    )

    sections = (
        header,
        _RESEARCH_BRIEF,
        _RETENTION_SPINE.format(target=target),
        _beat_table(roles, target),
        word_budget,
        _HOOK_RULES,
        _ON_SCREEN_RULES,
        _LOOP_AND_SEND,
        _COMMENT_RULES,
        _BANNED_RULES,
        visual_audio,
        _ORIGINALITY_RULES,
        _CRAFT_RULES,
        closing,
        checklist,
    )
    return "\n\n".join(sections)


def build_candidate_plan(
    trends: Sequence[str],
    count: int,
    hook_types: Sequence[str] = HOOK_TYPES,
) -> list[dict[str, Any]]:
    """Assign a distinct hook type (and trend) to every candidate slot.

    Hook types and trends are cycled, so adjacent candidates never share one
    until the pool is exhausted. The assignment is carried on the plan so the
    generated candidate keeps it.
    """
    try:
        total = max(0, int(count))
    except (TypeError, ValueError):
        return []
    if total == 0:
        return []

    hooks = tuple(
        dict.fromkeys(
            str(hook).strip().lower()
            for hook in hook_types
            if str(hook).strip().lower() in HOOK_TYPES
        )
    ) or HOOK_TYPES
    clean_trends = [_clean(trend) for trend in trends if _clean(trend)]

    plans: list[dict[str, Any]] = []
    for index in range(total):
        plans.append(
            {
                "index": index,
                "hook_type": hooks[index % len(hooks)],
                "trend": clean_trends[index % len(clean_trends)] if clean_trends else "",
            }
        )
    return plans


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _balanced_slice(text: str, start: int) -> str | None:
    """Return the balanced ``{...}`` slice beginning at ``start``."""
    depth = 0
    in_string = False
    escaped = False
    for position in range(start, len(text)):
        char = text[position]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return text[start : position + 1]
    return None


def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Pull the first parseable JSON object out of an LLM reply."""
    text = (raw_text or "").strip()
    if not text:
        return None

    fenced = re.search(
        r"```(?:json)?\s*(.*?)\s*```", text, flags=re.IGNORECASE | re.DOTALL
    )
    if fenced:
        text = fenced.group(1).strip()

    try:
        direct = json.loads(text)
    except json.JSONDecodeError:
        direct = None
    if isinstance(direct, dict):
        return direct

    start = text.find("{")
    while start != -1:
        candidate = _balanced_slice(text, start)
        if candidate:
            try:
                payload = json.loads(candidate)
            except json.JSONDecodeError:
                payload = None
            if isinstance(payload, dict):
                return payload
        start = text.find("{", start + 1)
    return None


def parse_contract(raw_text: str) -> StoryContract | None:
    """Parse a model reply into a contract, or None for garbage.

    Tolerates ```json fences and prose before or after the object. Never raises.
    """
    try:
        payload = _extract_json_object(raw_text)
    except Exception:
        return None
    if payload is None:
        return None
    try:
        return StoryContract.from_dict(payload)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _default_banned(constraints: Any) -> tuple[str, ...]:
    default_banned = tuple(ContentConstraints().banned_elements)
    extra = tuple(getattr(constraints, "banned_elements", ()) or ())
    return tuple(dict.fromkeys((*default_banned, *extra, *_EXTRA_BANNED_PHRASES)))


def _word_band(constraints: Any) -> tuple[int, int]:
    if constraints is None:
        return 45, 110
    try:
        low = int(getattr(constraints, "min_word_count", 45))
        high = int(getattr(constraints, "max_word_count", 110))
    except (TypeError, ValueError):
        return 45, 110
    if low <= 0 or high <= 0 or low > high:
        return 45, 110
    return low, high


def validate_contract(
    contract: StoryContract,
    constraints: Any = None,
    archetype_name: str = "",
) -> QualityResult:
    """Apply the hard gates. ``passed`` is True only when ``errors`` is empty."""
    errors: list[str] = []
    warnings: list[str] = []

    if not isinstance(contract, StoryContract):
        if isinstance(contract, Mapping):
            parsed = StoryContract.from_dict(contract)
        else:
            parsed = None
        if parsed is None:
            return QualityResult(
                passed=False,
                errors=("contract must be a StoryContract",),
                warnings=(),
                metrics={},
            )
        contract = parsed

    beats = tuple(contract.beats)
    narration = contract.narration or ""
    hook = contract.hook or ""
    joined = _beats_join(beats)
    word_count = _count_words(narration)

    # 1. concept
    if not contract.concept.strip():
        errors.append("concept is required")

    # 2. hook length
    hook_words = _count_words(hook)
    if not hook.strip():
        errors.append("hook is required")
    elif hook_words > 8:
        errors.append(f"hook is {hook_words} words (max 8)")

    # 3. hook type
    if contract.hook_type not in HOOK_TYPES:
        errors.append(
            "hook_type must be one of " + ", ".join(HOOK_TYPES)
        )

    # 3b. the fruit lane has to name its own character
    if archetype_name:
        from core.constraints import fruit_coherence_issue

        issue = fruit_coherence_issue(str(archetype_name), narration)
        if issue:
            errors.append(issue)

    # 4. on-screen hook
    overlay = contract.on_screen_hook or ""
    overlay_words = _count_words(overlay)
    if not overlay.strip():
        errors.append("on_screen_hook is required")
    else:
        if overlay_words > 8:
            errors.append(f"on_screen_hook is {overlay_words} words (max 8)")
        if len(overlay.splitlines()) > 2:
            errors.append("on_screen_hook must be at most 2 lines")

    # 5. beats
    if len(beats) < 4:
        errors.append(f"at least 4 beats are required (got {len(beats)})")
    for index, beat in enumerate(beats):
        if beat.role not in BEAT_ROLES:
            errors.append(f"beats[{index}].role '{beat.role}' is not a known beat role")
        if not beat.text.strip():
            errors.append(f"beats[{index}].text is required")
        if not beat.visual_direction.strip():
            errors.append(f"beats[{index}].visual_direction is required")

    # 6. first beat is the hook
    if beats and beats[0].role != "hook":
        errors.append("the first beat must have role 'hook'")

    # 7. promise and payoff
    roles = [beat.role for beat in beats]
    if "promise" not in roles:
        errors.append("a 'promise' beat is required")
    if "payoff" not in roles:
        errors.append("a 'payoff' beat is required")
    payoff_error, payoff_seconds = _payoff_timing_error(beats)
    if payoff_error:
        errors.append(payoff_error)

    # 8. narration/beats coherence
    if _normalise(joined) != _normalise(narration):
        errors.append("narration does not match the beat texts joined in order")

    # 9. word band
    low, high = _word_band(constraints)
    # The model counts words badly, so a script a little over the band is
    # still usable and the duration gates cover the real limit. A script
    # under the band is not: a short script has no room for six beats.
    slack = int(round(high * WORD_BAND_SLACK))
    if not (low <= word_count <= high + slack):
        errors.append(
            f"narration is {word_count} words (expected {low}-{high + slack})"
        )

    # 10. banned phrases
    banned = _contains_banned(narration, _default_banned(constraints))
    if banned:        errors.append(f"banned phrase in narration: '{banned}'")
    # "follow me" alone is ordinary noir dialogue; the platform ask is not.
    # The shared matcher only fires when a real platform name follows, so
    # "Follow me," she said stays valid while "follow me on Instagram" fails.
    platform_promo = PLATFORM_FOLLOW_RE.search(narration)
    if platform_promo:
        errors.append(
            f"banned phrase in narration: '{platform_promo.group(0).lower()}'"
        )

    # 11. stage directions and emoji
    for field_name, value in (
        ("narration", narration),
        ("hook", hook),
        ("on_screen_hook", overlay),
        *((f"beats[{index}].text", beat.text) for index, beat in enumerate(beats)),
    ):
        kind = _stage_direction_kind(value)
        if kind:
            errors.append(f"{field_name} contains a {kind}")
    if _has_emoji(narration) or _has_emoji(overlay):
        errors.append("emoji are not allowed")

    # 12. concrete detail
    if not _has_specific_detail(narration):
        errors.append(
            "a concrete detail is required (a number, a timestamp, a quoted "
            "line, or a specific named object)"
        )

    # 13. comment prompt
    comment = contract.comment_prompt or ""
    comment_words = _count_words(comment)
    if not comment.strip():
        errors.append("comment_prompt is required")
    else:
        if not comment.rstrip().endswith("?"):
            errors.append("comment_prompt must end with a question mark")
        if comment_words > 14:
            errors.append(f"comment_prompt is {comment_words} words (max 14)")
        bait = _has_word(comment, _COMMENT_BAIT_WORDS)
        if bait:
            errors.append(f"comment_prompt contains engagement bait: '{bait}'")
        for phrase in _COMMENT_BAIT_PHRASES:
            if phrase in comment.lower():
                errors.append(f"comment_prompt contains engagement bait: '{phrase}'")
                break

    # 14. loop trigger
    if not contract.loop_trigger.strip():
        errors.append("loop_trigger is required")

    # 15. send trigger
    if not contract.send_trigger.strip():
        errors.append("send_trigger is required")

    # 16. claim risk
    critique = contract.self_critique if isinstance(contract.self_critique, Mapping) else {}
    claim_risk = str(critique.get("claim_risk", "") or "").strip().lower()
    if claim_risk not in _CLAIM_RISK_OK:
        errors.append(
            f"self_critique.claim_risk '{claim_risk}' is not allowed "
            "(use none, low or minimal)"
        )

    # Softer checks -> warnings, never errors. Craft notes belong here: a
    # lexical tripwire must never reject a valid creative alternative.
    if not contract.visual_beats:
        warnings.append("visual_beats is empty; the edit will improvise coverage")
    if not contract.audio_direction.strip():
        warnings.append("audio_direction is empty")
    if not _has_rehook(beats):
        warnings.append(
            "no re-hook beat: add a 'turn' beat (or an early escalation) around 5-7s"
        )

    cliche = _contains_banned(narration, _STORY_CLICHE_PHRASES)
    if cliche:
        warnings.append(f"worn phrase in narration: '{cliche}'")
    payoff_text = next(
        (beat.text.strip() for beat in beats if beat.role == "payoff"), ""
    )
    if payoff_text.endswith("?"):
        warnings.append(
            "payoff is a question; close the loop with a concrete reveal or reversal"
        )
    quoted, tagged = _dialogue_tag_stats(narration)
    if quoted and tagged < quoted:
        warnings.append(
            "dialogue has too few speaker tags; name who speaks and name each "
            "person before he/she/it/they so one narrator can read it clearly"
        )
    normalised_beats = [_normalise(beat.text) for beat in beats if beat.text.strip()]
    if len(normalised_beats) != len(set(normalised_beats)):
        warnings.append("a beat repeats another verbatim; every beat must add a new fact")

    metrics = {
        "word_count": word_count,
        "beat_count": len(beats),
        "hook_words": hook_words,
        "on_screen_words": overlay_words,
        "comment_words": comment_words,
        "estimated_duration": round(contract.estimated_duration(), 2),
        "has_payoff": "payoff" in roles,
        "has_loop": bool(contract.loop_trigger.strip()),
        "has_send": bool(contract.send_trigger.strip()),
        "payoff_seconds": payoff_seconds,
    }
    return QualityResult(
        passed=not errors,
        errors=tuple(errors),
        warnings=tuple(warnings),
        metrics=metrics,
    )


def _has_rehook(beats: Sequence[StoryBeat]) -> bool:
    """A re-hook is a turn beat, or an escalation arriving before ~8 seconds."""
    elapsed = 0.0
    for index, beat in enumerate(beats):
        if index >= 2 and beat.role == "turn":
            return True
        if index >= 2 and beat.role == "escalation":
            if not any(item.target_seconds for item in beats) or elapsed <= 8.0:
                return True
        elapsed += float(beat.target_seconds or 0.0)
    return False


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

#: Per-dimension ceilings. They add up to 100 so ``score_contract`` is a true
#: 0-100 score: no dimension is clipped by a cap above the documented scale.
#: The relative weights keep hook/structure dominant and craft a small, visible
#: share rather than a bonus that disappears into the clamp.
SCORE_MAXIMA: Mapping[str, float] = {
    "hook": 22.0,
    "structure": 18.0,
    "specificity": 14.0,
    "emotional": 14.0,
    "comment": 9.0,
    "loop": 9.0,
    "send": 5.0,
    "craft": 9.0,
}


def _score_hook(contract: StoryContract) -> float:
    """Hook quality. (ceiling in SCORE_MAXIMA)"""
    hook = contract.hook.strip()
    if not hook:
        return 0.0
    words = _count_words(hook)
    score = 8.0
    if 2 <= words <= 8:
        score += 6.0
    elif words <= 10:
        score += 3.0
    if any(term in hook.lower() for term in _STRONG_HOOK_TERMS):
        score += 5.0
    if hook.rstrip().endswith(("?", "!", "...", "\u2026")):
        score += 3.0
    if _has_concrete_detail(hook):
        score += 3.0
    return min(score, SCORE_MAXIMA["hook"])


def _score_structure(contract: StoryContract) -> float:
    """Beat completeness and coherence. (ceiling in SCORE_MAXIMA)"""
    beats = tuple(contract.beats)
    roles = [beat.role for beat in beats]
    score = 0.0
    if len(beats) >= 4:
        score += 6.0
    elif beats:
        score += 6.0 * len(beats) / 4.0
    if "hook" in roles:
        score += 2.0
    if "promise" in roles:
        score += 3.0
    if "payoff" in roles:
        score += 3.0
    if "turn" in roles or "escalation" in roles:
        score += 2.0
    if beats and _normalise(_beats_join(beats)) == _normalise(contract.narration):
        score += 2.0
    if 45 <= contract.total_words() <= 110:
        score += 2.0
    return min(score, SCORE_MAXIMA["structure"])


def _score_specificity(contract: StoryContract) -> float:
    """Concrete, inspectable detail. (ceiling in SCORE_MAXIMA)"""
    narration = contract.narration
    score = 0.0
    if re.search(r"\d", narration):
        score += 5.0
    if _QUOTED_RE.search(narration):
        score += 4.0
    matched = [term for term in _SPECIFICITY_TERMS if term in narration.lower()]
    score += min(float(len(matched)), 4.0)
    if contract.beats and all(beat.visual_direction.strip() for beat in contract.beats):
        score += 2.0
    return min(score, SCORE_MAXIMA["specificity"])


def _score_emotional(contract: StoryContract) -> float:
    """Emotional movement and audience address. (ceiling in SCORE_MAXIMA)"""
    narration = contract.narration
    lowered = narration.lower()
    score = 0.0
    if re.search(r"\b(you|your|we|our|everyone|nobody|someone)\b", lowered):
        score += 4.0
    emotional = sum(1 for term in _EMOTIONAL_TERMS if term in lowered)
    score += min(emotional * 1.5, 5.0)
    if re.search(r"\b(but|until|then|except|instead|suddenly)\b", lowered):
        score += 3.0
    payoff = next(
        (beat.text for beat in contract.beats if beat.role == "payoff"), ""
    )
    # A bare question at the payoff is an unpaid mystery, not an emotional
    # high point. Any declarative reveal earns the +3: a restrained full stop
    # is not worth less than a theatrical exclamation mark.
    if payoff and not payoff.rstrip().endswith("?"):
        score += 3.0
    return min(score, SCORE_MAXIMA["emotional"])


def _score_comment(contract: StoryContract) -> float:
    """Low-stakes comment prompt quality. (ceiling in SCORE_MAXIMA)"""
    comment = contract.comment_prompt.strip()
    if not comment:
        return 0.0
    score = 3.0
    if comment.endswith("?"):
        score += 3.0
    if _count_words(comment) <= 14:
        score += 2.0
    if re.search(
        r"\b(or|would you|which|who|did you|team)\b", comment.lower()
    ):
        score += 2.0
    return min(score, SCORE_MAXIMA["comment"])


def _score_loop(contract: StoryContract) -> float:
    """Loop and rewatch mechanics. (ceiling in SCORE_MAXIMA)"""
    score = 0.0
    if contract.loop_trigger.strip():
        score += 4.0
    roles = [beat.role for beat in contract.beats]
    if roles and roles[-1] in {"payoff", "reframe"}:
        score += 3.0
    hook_words = set(re.findall(r"\b[a-z]{4,}\b", contract.hook.lower()))
    last_text = contract.beats[-1].text.lower() if contract.beats else ""
    last_words = set(re.findall(r"\b[a-z]{4,}\b", last_text))
    if hook_words and last_words and hook_words & last_words:
        score += 3.0
    return min(score, SCORE_MAXIMA["loop"])


def _score_send(contract: StoryContract) -> float:
    """Send-worthiness. (ceiling in SCORE_MAXIMA)"""
    trigger = contract.send_trigger.strip()
    if not trigger:
        return 0.0
    score = 3.0
    if len(trigger.split()) >= 4:
        score += 2.0
    return min(score, SCORE_MAXIMA["send"])


def _score_craft(contract: StoryContract) -> float:
    """Story craft: earned ending, fresh wording, readable dialogue. (ceiling in SCORE_MAXIMA)"""
    beats = tuple(contract.beats)
    payoff = next((beat.text.strip() for beat in beats if beat.role == "payoff"), "")
    narration = contract.narration or ""
    earlier = " ".join(beat.text for beat in beats if beat.role != "payoff")
    score = 0.0
    # An earned payoff is declarative and introduces at least one concrete word
    # the earlier beats did not use. A bare question scores nothing here.
    if payoff and not payoff.endswith("?"):
        score += 2.0
        payoff_words = set(re.findall(r"\b[a-z]{3,}\b", payoff.lower()))
        earlier_words = set(re.findall(r"\b[a-z]{3,}\b", earlier.lower()))
        if payoff_words - earlier_words:
            score += 2.0
    if not _contains_banned(narration, _STORY_CLICHE_PHRASES):
        score += 3.0
    quoted, tagged = _dialogue_tag_stats(narration)
    if not quoted or tagged >= quoted:
        score += 3.0
    return min(score, SCORE_MAXIMA["craft"])


def score_contract(contract: StoryContract) -> float:
    """Return a deterministic, uncalibrated craft score; it is not truth or topic approval.

    Callers must complete alignment and truth/fit review before using this score.
    """
    if not isinstance(contract, StoryContract):
        return 0.0
    if not contract.narration.strip() and not contract.beats:
        return 0.0
    total = (
        _score_hook(contract)
        + _score_structure(contract)
        + _score_specificity(contract)
        + _score_emotional(contract)
        + _score_comment(contract)
        + _score_loop(contract)
        + _score_send(contract)
        + _score_craft(contract)
    )
    return round(min(100.0, max(0.0, total)), 2)


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------


def _contract_cache_key(
    archetype: Any,
    provider: str,
    trends: Sequence[str],
    constraints: Any,
) -> str:
    return build_cache_key(
        archetype=str(getattr(archetype, "name", "")),
        provider=provider,
        model=GEMINI_MODEL,
        prompt_version="story-contract-v2",
        trends=[_clean(trend) for trend in trends],
        constraints={
            "min_word_count": getattr(constraints, "min_word_count", 45),
            "max_word_count": getattr(constraints, "max_word_count", 110),
        },
    )


def _read_cache(key: str) -> str:
    entry = _STORY_CACHE.get(key)
    if not entry:
        return ""
    raw, timestamp = entry
    if time.time() - timestamp >= _CACHE_TTL_SECONDS:
        _STORY_CACHE.pop(key, None)
        return ""
    return raw


def _write_cache(key: str, raw: str) -> None:
    _STORY_CACHE[key] = (raw, time.time())


def _remember_concept(concept: str) -> None:
    cleaned = _clean(concept)
    if not cleaned:
        return
    _SEEN_CONCEPTS.append(cleaned)
    del _SEEN_CONCEPTS[:-_MAX_SEEN_CONCEPTS]


def _request_story(prompt: str, provider: str) -> str:
    """Single LLM call through the existing router."""
    try:
        return (
            generate_gemini_text(
                None,
                prompt,
                model=GEMINI_MODEL,
                max_output_tokens=_STORY_MAX_OUTPUT_TOKENS,
            )
            or ""
        )
    except Exception as error:  # noqa: BLE001 - retain provider failure details
        raise StoryProviderError(
            f"Story provider {provider} failed: {error}",
            [StoryAttempt(provider=provider, model=GEMINI_MODEL, error=str(error))],
        ) from error


_STRICT_RETRY = (
    "STRICT MODE: your previous reply could not be parsed as JSON. Reply again "
    "with ONE JSON object and nothing else. No markdown fence, no preamble, no "
    "trailing commentary. Every key must be present and every beat text must be "
    "joined exactly into the narration field."
)

#: The final block of the prompt. Small models attend most strongly to the
#: end of an instruction, so the hard constraints are repeated there where
#: they can still be acted on.
_FINAL_CHECKLIST = """
BEFORE YOU REPLY, CHECK THIS LIST. If a line fails, fix it and send it again.
1. The narration is BETWEEN {low} AND {high} WORDS. Count the words. If it is
   longer, cut the least important beat; if it is shorter, add a concrete beat.
2. The narration NAMES the {subject} by name, and names no other fruit.
3. The hook is 3-6 words. The on_screen_hook is 3-6 words and is NOT a copy of
   the spoken hook.
4. The beats joined in order ARE the narration, word for word.
5. There is a concrete detail: a number, a time, a quoted line, or a named
   object that a camera could point at.
6. The comment_prompt is a question a viewer can answer in three words, and
   it is not an ask to like, follow, share, subscribe or tag.
7. The payoff CLOSES the loop with a concrete reveal or reversal, not a bare
    question. Every beat after the hook adds a new fact.
8. Any quoted dialogue names its speaker and reads aloud in ONE narrator's
   voice. No brackets, parentheses or asterisks in spoken text.
9. Each person or thing is named before he/she/it/they refers to it.
10. The reply is ONE JSON object and nothing else.
"""


def _final_checklist(low: int, high: int, fruit: str = "") -> str:
    """The closing checklist, with the real numbers filled in."""
    subject = f"{fruit} character" if fruit else "protagonist"
    return _FINAL_CHECKLIST.format(low=low, high=high, subject=subject)


def _apply_plan_assignment(
    contract: StoryContract, plan: Mapping[str, Any]
) -> StoryContract:
    """Keep the plan's hook type when the model returned a missing/invalid one."""
    assigned = str(plan.get("hook_type") or "").strip().lower()
    if assigned in HOOK_TYPES and contract.hook_type not in HOOK_TYPES:
        return replace(contract, hook_type=assigned)
    return contract


def generate_candidates(
    archetype: Any,
    trends: Sequence[str] = (),
    count: int = 3,
    provider: str = "gemini",
    constraints: Any = None,
    used_concepts: Sequence[str] = (),
    *,
    allow_cache: bool = True,
) -> list[StoryCandidate]:
    """Generate up to ``count`` distinct, validated story candidates.

    One LLM call per candidate. Multi-candidate runs always bypass the story
    cache. A candidate that cannot be produced is simply absent from the
    result; this function never raises for a single failed slot.
    """
    try:
        total = max(0, int(count))
    except (TypeError, ValueError):
        return []
    if total == 0:
        return []

    plans = build_candidate_plan(trends, total)
    cache_identity = build_cache_key(
        base=_contract_cache_key(archetype, provider, trends, constraints),
        used_concepts=list(used_concepts),
        seen_concepts=sorted(_SEEN_CONCEPTS),
        originality_context=_originality_instruction(
            list(dict.fromkeys([*(_clean(item) for item in used_concepts), *_SEEN_CONCEPTS]))
        ),
    )

    # A single-candidate run may reuse the cache; multi-candidate runs must be
    # fresh because variety is the whole point. Replacement draws pass
    # ``allow_cache=False`` so a failed slot does not replay the same contract.
    if total <= 1 and allow_cache:
        cached_raw = _read_cache(cache_identity)
        if cached_raw:
            cached_contract = parse_contract(cached_raw)
            if cached_contract is not None:
                return [
                    StoryCandidate(
                        contract=cached_contract,
                        score=score_contract(cached_contract),
                        quality=validate_contract(
                            cached_contract,
                            constraints,
                            str(getattr(archetype, "name", "") or ""),
                        ),
                        trend=str(plans[0].get("trend", "")) if plans else "",
                    )
                ]

    avoid = list(dict.fromkeys([*(_clean(item) for item in used_concepts), *_SEEN_CONCEPTS]))
    originality = _originality_instruction(avoid)

    # The script length has to land inside the band the content constraints
    # allow, otherwise every candidate is thrown away by the validator.
    band = _word_band(constraints)
    target_seconds = max(8.0, band[1] / MEASURED_WORDS_PER_SECOND)

    def generate_one(plan: Mapping[str, Any]) -> tuple[Mapping[str, Any], StoryContract | None, str]:
        prompt = (
            build_story_prompt(
                archetype,
                trend=plan["trend"],
                hook_type=plan["hook_type"],
                target_seconds=target_seconds,
                words_per_second=MEASURED_WORDS_PER_SECOND,
                word_band=band,
            )
            + "\n\n"
            + originality
        )
        try:
            try:
                raw = _request_story(prompt, provider)
            except StoryProviderError as error:
                text = str(error).lower()
                if any(marker.lower() in text for marker in ("401", "403", "auth", "API key", "quota")):
                    raise
                raw = ""
            contract = parse_contract(raw) if raw else None

            if contract is None:
                try:
                    retry_raw = _request_story(f"{prompt}\n\n{_STRICT_RETRY}", provider)
                except StoryProviderError as error:
                    text = str(error).lower()
                    if any(marker.lower() in text for marker in ("401", "403", "auth", "API key", "quota")):
                        raise
                    retry_raw = ""
                contract = parse_contract(retry_raw) if retry_raw else None
                if contract is not None:
                    raw = retry_raw
        except StoryProviderError:
            raise
        except Exception:
            contract, raw = None, ""

        if contract is None:
            print(
                f"      Warning: story candidate {plan['index'] + 1}/{total} "
                "unparseable; skipping it"
            )
            return plan, None, ""

        return plan, contract, raw

    if total <= 1:
        results = [generate_one(plan) for plan in plans]
    else:
        with ThreadPoolExecutor(max_workers=min(len(plans), 4)) as executor:
            results = list(executor.map(generate_one, plans))

    candidates: list[StoryCandidate] = []
    for plan, contract, raw in results:
        if contract is None:
            continue
        contract = _apply_plan_assignment(contract, plan)
        candidates.append(
            StoryCandidate(
                contract=contract,
                score=score_contract(contract),
                quality=validate_contract(
                    contract,
                    constraints,
                    str(getattr(archetype, "name", "") or ""),
                ),
                trend=str(plan.get("trend", "") or ""),
            )
        )
        _remember_concept(contract.concept)
        if total <= 1 and allow_cache and raw:
            _write_cache(cache_identity, raw)

    return candidates


# ---------------------------------------------------------------------------
# Bridge to the production lanes
# ---------------------------------------------------------------------------

#: Blueprint stages in narrative order.
_BLUEPRINT_STAGES: tuple[str, ...] = (
    "declare",
    "assess",
    "isolate",
    "process",
    "build",
    "reveal",
)

#: Which blueprint stage a contract beat owns. The payoff always lands on the
#: reveal, and reframe fills build so every stage has an owner.
_ROLE_TO_STAGE: dict[str, str] = {
    "hook": "declare",
    "promise": "assess",
    "escalation": "isolate",
    "turn": "process",
    "reframe": "build",
    "payoff": "reveal",
}

#: The performance plan speaks in production roles; the contract has richer
#: story roles, so only the two that differ are mapped.
_ROLE_TO_PLAN_ROLE: dict[str, str] = {
    "promise": "setup",
    "payoff": "reveal",
}

#: Caption cards stay short so the first card closes well inside 3 seconds.
_CARD_MAX_WORDS = 5

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?\u2026])\s+")
_CONCRETE_NUMBER_RE = re.compile(r"\b\d[\w:./%-]*\b")
_CONCRETE_QUOTE_RE = re.compile(
    "[\"\u201c\u201d'][^\"\u201c\u201d']{2,}[\"\u201c\u201d']"
)


def _caption_chunks(text: str, max_words: int = _CARD_MAX_WORDS) -> list[str]:
    """Split narration into short caption cards, never mid-word."""
    chunks: list[str] = []
    for sentence in _SENTENCE_SPLIT_RE.split(_clean(text)):
        words = sentence.split()
        for index in range(0, len(words), max_words):
            piece = " ".join(words[index : index + max_words]).strip()
            if piece:
                chunks.append(piece)
    return chunks


def _timed_caption_script(
    text: str, duration: float, max_words: int = _CARD_MAX_WORDS
) -> list[tuple[str, float, float]]:
    """Give every caption card a proportional slice of the estimated runtime."""
    chunks = _caption_chunks(text, max_words=max_words)
    total_seconds = max(0.1, float(duration or 0.0))
    words = [max(1, len(chunk.split())) for chunk in chunks]
    total_words = sum(words)
    if not chunks or total_words <= 0:
        return []

    cards: list[tuple[str, float, float]] = []
    cursor = 0.0
    for index, (chunk, weight) in enumerate(zip(chunks, words)):
        end = total_seconds if index == len(chunks) - 1 else cursor + total_seconds * weight / total_words
        cards.append((chunk, round(cursor, 3), round(max(end, cursor + 0.05), 3)))
        cursor = end
    last_text, last_start, _end = cards[-1]
    cards[-1] = (last_text, last_start, round(total_seconds, 3))
    return cards


def _concrete_detail(narration: str) -> str:
    """First verifiable detail in the narration (number, quote, else sentence)."""
    text = _clean(narration)
    match = _CONCRETE_NUMBER_RE.search(text) or _CONCRETE_QUOTE_RE.search(text)
    if match:
        return match.group(0).strip()
    sentences = _SENTENCE_SPLIT_RE.split(text)
    return sentences[0].strip() if sentences else text


def _beat_visual_beats(
    contract: StoryContract, duration: float
) -> list[dict[str, Any]]:
    """Visual beats shaped for the renderer and the content validator.

    Every entry carries a ``direction`` (the validator's hard requirement) plus
    proportional ``start``/``end`` seconds so the shot planner can fall back to
    them if the measured alignment is unavailable.
    """
    beats = [beat for beat in contract.beats if beat.text.strip()]
    if not beats:
        return []
    weights = [max(1, _count_words(beat.text)) for beat in beats]
    total = sum(weights)
    visual_beats: list[dict[str, Any]] = []
    cursor = 0.0
    for index, (beat, weight) in enumerate(zip(beats, weights)):
        end = duration if index == len(beats) - 1 else cursor + duration * weight / total
        raw = (
            dict(contract.visual_beats[index])
            if index < len(contract.visual_beats)
            else {}
        )
        direction = _clean(
            raw.get("direction")
            or raw.get("visual_direction")
            or beat.visual_direction
            or beat.text
        )
        visual_beats.append(
            {
                "direction": direction,
                "query": _clean(raw.get("query", "")),
                "beat_role": beat.role,
                "start": round(cursor, 3),
                "end": round(max(end, cursor + 0.05), 3),
            }
        )
        cursor = end
    visual_beats[-1]["end"] = round(duration, 3)
    return visual_beats


def contract_to_story_output(
    contract: StoryContract,
    archetype: Any,
    constraints: Any = None,
    trend_topic: str | None = None,
    contract_score: float | None = None,
) -> StoryOutput:
    """Convert a research-engine contract into the pipeline's ``StoryOutput``.

    The contract is the richer document: it owns the retention beats, the
    on-screen hook, visual directions and a send trigger. The rest of the
    pipeline (content gates, performance plan, audio, shot planning) still
    speaks ``StoryOutput``, so this is the single bridge between them.

    ``trend_topic`` is the candidate's assigned trend; when supplied it wins
    over a legacy ``constraints.trend_topic``. ``contract_score`` is the
    research-engine craft score, attached here so it survives the bridge into
    selection. Both default to absent so legacy callers keep their behaviour.

    Nothing is re-timed here: the subtitle script is proportional to the
    estimated spoken duration and is re-timed again, to the measured narration,
    after TTS. The performance plan is built from the contract beats so the
    audio stage speaks them in the authored order.
    """
    if not isinstance(contract, StoryContract):
        parsed = StoryContract.from_dict(contract)
        if parsed is None:
            raise ValueError("contract_to_story_output needs a StoryContract")
        contract = parsed

    narration = _clean(contract.narration) or _beats_join(contract.beats)
    if not narration:
        raise ValueError("contract has no narration to speak")

    word_total = _count_words(narration)
    duration = max(1.0, word_total / 2.2) if word_total else 1.0

    beats = tuple(contract.beats)
    stage_text: dict[str, str] = {}
    for beat in beats:
        stage = _ROLE_TO_STAGE.get(beat.role)
        if stage and not stage_text.get(stage) and beat.text.strip():
            stage_text[stage] = _clean(beat.text)
    pool = [_clean(beat.text) for beat in beats if beat.text.strip()] or [narration]
    for offset, stage in enumerate(_BLUEPRINT_STAGES):
        if not stage_text.get(stage):
            stage_text[stage] = pool[offset % len(pool)]

    category = str(getattr(archetype, "content_category", "mystery") or "mystery")
    visual_mode = (
        "animated_fruit" if category in {"fruit_animated", "surreal"} else "stock"
    )
    concrete_detail = _concrete_detail(narration)
    visual_beats = _beat_visual_beats(contract, duration)

    blueprint = StoryBlueprint(
        topic=_clean(contract.concept) or str(getattr(archetype, "name", "")),
        emotional_hook_type=contract.hook_type or "curiosity",
        target_audience="everyone",
        declare=stage_text["declare"],
        assess=stage_text["assess"],
        isolate=stage_text["isolate"],
        process=stage_text["process"],
        build=stage_text["build"],
        reveal=stage_text["reveal"],
        concrete_detail=concrete_detail,
        comment_bait=_clean(contract.comment_prompt),
        loop_trigger=_clean(contract.loop_trigger),
        archetype_name=str(getattr(archetype, "name", "") or ""),
        content_category=category,
        mood=str(getattr(archetype, "mood", "dark_cinematic") or "dark_cinematic"),
        music_mood=str(getattr(archetype, "music_mood", "tense") or "tense"),
        visual_style=str(getattr(archetype, "preferred_visual", "") or "atmospheric"),
    )

    segments = [
        {
            "id": f"segment_{index + 1:02d}",
            "text": _clean(beat.text),
            "beat_role": _ROLE_TO_PLAN_ROLE.get(beat.role, beat.role),
        }
        for index, beat in enumerate(beats)
        if beat.text.strip()
    ]
    performance_plan = build_performance_plan(
        {
            "narration_segments": segments,
            "visual_beats": visual_beats,
            "loop_trigger": _clean(contract.loop_trigger),
        },
        narration,
    )

    # An explicit candidate trend wins; the legacy constraint-level topic is a
    # fallback only for callers that do not supply one. No topic is invented
    # when neither is present.
    effective_trend = (
        _clean(trend_topic)
        if trend_topic is not None
        else _clean(getattr(constraints, "trend_topic", ""))
    )

    story = StoryOutput(
        voice_script=narration,
        subtitle_script=_timed_caption_script(narration, duration),
        hook_line=_clean(contract.hook),
        duration_seconds=round(duration, 2),
        content_category=category,
        mood=blueprint.mood,
        music_mood=blueprint.music_mood,
        visual_style=blueprint.visual_style,
        visual_mode=visual_mode,
        blueprint=blueprint,
        emotional_hook_type=contract.hook_type,
        comment_bait=_clean(contract.comment_prompt),
        loop_trigger=_clean(contract.loop_trigger),
        concrete_detail=concrete_detail,
        concept=_clean(contract.concept),
        audience_promise=_clean(contract.audience_promise),
        trend_topic=effective_trend,
        visual_beats=visual_beats,
        audio_direction=_clean(contract.audio_direction),
        self_critique=(
            dict(contract.self_critique)
            if isinstance(contract.self_critique, Mapping) and contract.self_critique
            else {"claim_risk": "none"}
        ),
        performance_plan=performance_plan,
    )
    # ``on_screen_hook`` is not a StoryOutput field, so it travels as an
    # attached attribute; the caption and QA stages read it with getattr.
    setattr(story, "on_screen_hook", _clean(contract.on_screen_hook) or story.hook_line)
    if contract_score is not None:
        setattr(story, "contract_score", float(contract_score))
    return story


__all__ = [
    "BEAT_ROLES",
    "HOOK_TYPES",
    "QualityResult",
    "StoryBeat",
    "StoryCandidate",
    "StoryContract",
    "build_candidate_plan",
    "build_story_prompt",
    "contract_to_story_output",
    "generate_candidates",
    "parse_contract",
    "score_contract",
    "validate_contract",
]
