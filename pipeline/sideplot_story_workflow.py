"""Reviewable original Sideplot story briefs, built from topic + evidence.

This module is the missing planning link between research and the existing
production pipeline. It answers one question: "what original 20–25 second
Sideplot fiction should we review for this explicit topic, given what public
niche research and Sideplot's own local analytics actually support?" It is
deliberately *not* part of the build:

* Explicit input. The caller supplies the topic and genre. Nothing here
  invents a topic from a trend feed, and no output is a licence to copy a
  competitor's story, title, hook or format.
* Public research is evidence, not truth. The niche-research report
  (``pipeline.sideplot_niche_research``) is read for its *aggregates* only:
  sample window, per-query sample sizes and medians, caveats and source
  names. The sampled videos' titles, ids, urls and channels are never read
  into the brief or the model prompt. Unavailable, partial, stale or
  malformed research degrades to loud caveats, never to invented trends.
* Private analytics never leave the machine and never reach an external
  model. The local retention sample is read through
  ``pipeline.sideplot_feedback.planning_cues``. Only when the sample is fresh
  and agreeing (``evidence.usable``) is a *generic editorial cue* derived
  from it (e.g. "tighten the hook"), with no numbers, no segment names and no
  video identifiers. Everything else degrades to "no analytics cue".
* Bounded model use, only when explicitly invoked. Without ``--generate`` (or
  an injected generator) the deterministic local template produces a clearly
  labelled draft and no model is called. ``--generate`` calls the existing
  free-provider interface once; a failure falls back to the template unless
  ``--require-model`` is passed, in which case the run fails instead. A draft
  that parses but fails validation may get ONE bounded revision through the
  same generator (MAX_GENERATION_CALLS total, honest provenance in the brief).
  There is no per-candidate fan-out and no new or paid provider path.
* Output is a script file the existing build accepts. ``script.txt`` holds
  narration lines only, so ``python -m pipeline.sideplot --fiction --script
  "<path>"`` can plan it as the fiction the brief declares. The brief records
  ``script_sha256`` over the exact bytes written to ``script.txt``, so the build
  can confirm the reviewed script was not swapped for a same-length rewrite.
  Rendering, synthesis, upload and scheduling are never performed here or in
  tests.

The story itself must be original fiction with a full hook -> turn -> payoff
arc, an emotional core, realistic story-matched visuals and exactly one
caption track. There are no guaranteed-performance claims anywhere in the
output; the brief says what evidence it rests on and what it does not.

Craft suggestions (worn phrasing, an unpaid question ending, unattributed
dialogue) are recorded as non-blocking ``validation.advisories``. Hard
validation is reserved for defects that break the script or the handoff, so a
valid creative alternative is never failed for a wording heuristic.

Run ``python -m pipeline.sideplot_story_workflow --topic "the lighthouse
keeper" --genre mystery`` to write a reviewable draft into the Sideplot work
area. Pass ``--research report.json`` and/or ``--analytics report.json`` for
evidence, ``--generate`` to use the free provider, and ``--output-dir`` to
choose where the draft lands.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from core.constraints import PLATFORM_FOLLOW_RE
# Reuse the story engine's tag audit so repeated attributions (three "said"
# tags on three quotes) count as three tags, not one distinct word. The engine
# imports only core modules plus performance_plan/story_generator, none of
# which import this module, so there is no import cycle.
from pipeline.story_engine import _dialogue_tag_stats

SCHEMA = "sideplot_story_workflow/v1"
BRIEF_FILENAME = "story_brief.json"
SCRIPT_FILENAME = "script.txt"
#: Brief field that binds ``intent.fiction`` to the exact bytes of script.txt.
#: A word count is not identity proof: a rewritten, same-length script must not
#: inherit the old brief's intent. The digest is taken from the very byte string
#: written to script.txt, so it stays correct on every platform and encoding.
SCRIPT_SHA256_FIELD = "script_sha256"
TARGET_SECONDS_DEFAULT = 22
TARGET_SECONDS_RANGE = (20, 25)
WORDS_PER_SECOND = 2.2  # matches pipeline.story_generator / run_integration estimates
HOOK_PLACEMENT_SECONDS = 3.0
#: Public niche research older than this is labelled stale: its aggregates are
#: still readable for provenance, but they no longer count as usable evidence.
RESEARCH_MAX_AGE_DAYS = 30
MAX_MODEL_OUTPUT_TOKENS = 1200
#: A topic this long (or containing a relative clause) reads as a prose prompt,
#: not a noun phrase the deterministic scaffolds can quote inside short frames.
#: Quoting it verbatim is what pushed two real runs to 35.5s and 31.8s.
FULL_PROMPT_TOPIC_WORDS = 6
#: At most two calls to the SAME injected generator: one draft and one bounded
#: revision after a validation failure. No new provider, no retry on a
#: provider/parse error, and never a silent extra call in the no-generator path.
MAX_GENERATION_CALLS = 2

RESEARCH_SCHEMA = "sideplot_niche_research/v1"

#: Phrases that assert an outcome or a sensational claim without evidence.
#: A story may be gripping; it may not be dishonest about what it knows.
BANNED_CLAIM_PHRASES = (
    "guaranteed viral",
    "guaranteed to go viral",
    "will go viral",
    "100% true",
    "scientists are baffled",
    "doctors hate",
    "they don't want you to know",
    "one weird trick",
    "shocking truth they",
    "you won't believe what happens next",
    "this will blow your mind",
    "proven to work",
)

#: Visual directions that imply footage the production does not have.
BANNED_VISUAL_PHRASES = (
    "actual footage",
    "real footage",
    "leaked footage",
    "authentic footage",
    "real video of",
    "actual video of",
)

VISUAL_KINDS = frozenset({"realistic", "illustrative"})

#: Invitations belong in platform copy, never in the narrated ending
#: (docs/SIDEPLOT_STYLE.md: "Do not replace the payoff with a spoken promo or a
#: call to action"). Phrase-level on purpose: ordinary story words and noir
#: dialogue ("Don't forget to lock the door.") must not trip it, while the
#: common platform asks must. This is a lexical check, not a semantic verdict.
_NARRATED_CTA_RE = re.compile(
    r"\b(?:subscribe|like and subscribe|smash that like|hit the bell|ring the bell|"
    r"follow for more|follow me for|follow (?:the|this) channel for more|"
    r"link in (?:the )?(?:bio|description)|check the link|"
    r"comment below|share this video|thanks for watching)\b",
    re.IGNORECASE,
)

#: Function words carry no hook signal. Ignored when comparing the first
#: narration line with the declared hook so generic "the/a/of" overlap alone
#: cannot make an unrelated opening look like a match.
_HOOK_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "at", "by", "for",
    "with", "as", "is", "are", "was", "were", "be", "been", "being", "it",
    "its", "that", "this", "these", "those", "from", "into", "if", "but",
    "not", "no", "he", "she", "they", "them", "his", "her", "their", "you",
    "your", "i", "we", "our",
})

#: Minimum share of the hook's content words that must reappear in the first
#: line. Deliberately a low bar: a tripwire for "the hook was ignored", not a
#: claim that the two sentences mean the same thing. An equivalent paraphrase
#: keeps the concrete detail's content words and passes.
HOOK_TOKEN_OVERLAP_MIN = 0.5

#: Clause/function words carry no premise detail in a full-sentence topic.
_PREMISE_STOPWORDS = _HOOK_STOPWORDS | frozenset({
    "who", "whom", "whose", "which", "that", "where", "what",
})
#: Minimum share of a full prompt's stated details that must survive into the
#: narration. A lexical tripwire for "the premise was dropped", never a
#: semantic verdict: the problem text asks for human confirmation.
PREMISE_TOKEN_OVERLAP_MIN = 0.7
#: Minimum content-word overlap between the declared payoff and the FINAL
#: narration sentence. Catches a reveal declared in `payoff` but buried before
#: a filler closing line.
PAYOFF_LAST_OVERLAP_MIN = 0.4

#: Worn openers, pivots and closers that read as generic AI prose. They are
#: "avoid" guidance in the model prompt and advisories in :func:`review_notes`,
#: never hard failures: a reviewer may deliberately place a familiar phrase in
#: fresh dialogue, and a lexical list cannot judge intent.
STORY_CLICHE_PHRASES = (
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
    "in that moment i",
    "slowly but surely",
    "the more i thought about it",
    "there was something about",
)

#: Craft rules carried verbatim into the model prompt. They are deliberately
#: about story shape, not platform metrics: the channel brief asks for an
#: original suspenseful arc with an earned ending, not growth bait.
STORY_CRAFT_RULES = (
    "STORY CRAFT (apply it to THIS topic, never fall back to a house template):\n"
    "- One fresh concept per topic. Do not re-skin a previous twist with a new noun,\n"
    "  and do not narrate a generic 'account of / the thing nobody tells' scaffolding.\n"
    "- Every beat after the hook must add a NEW fact, object or consequence. Never\n"
    "  restate the previous line in different words, and never pad with mood.\n"
    "- The payoff is EARNED: a concrete reveal, reversal or unsettling implication\n"
    "  that changes the meaning of the opening. Land it on a showable final image.\n"
    "  No 'you start to understand why', no 'and then it was gone', no dangling\n"
    "  question that leaves the mystery unpaid.\n"
    "- Emotional connection comes from one specific human stake (loss, duty, guilt,\n"
    "  dread), not from telling the viewer what to feel.\n"
    "- Only use dialogue when the story benefits. A spoken line must be short, carry\n"
    "  a named speaker tag ('the keeper said'), and be readable aloud by the SAME\n"
    "  single narrator - no second voice and no actor-like directions.\n"
    "- Name a person or thing before using he/she/it/they. Never leave a pronoun\n"
    "  pointing at two possible subjects.\n"
    "- No brackets, parentheses or asterisks in the script: those are scene cues,\n"
    "  not words. Put them in visual_plan instead.\n"
    "- Restrained, concrete language. Avoid stacked adjectives and purple prose."
)


def _content_tokens(text: str) -> list[str]:
    """Lowercase word tokens used for the hook-opening comparison."""
    return re.findall(r"[A-Za-z0-9']+", str(text or "").lower())


def _hook_content_tokens(text: str) -> set[str]:
    """Content words only: enough to compare a hook with an opening line."""
    return {token for token in _content_tokens(text) if token not in _HOOK_STOPWORDS}


def _premise_coverage(topic: str, narration: str) -> tuple[float, tuple[str, ...]]:
    """What share of a full prompt's DISTINGUISHING details reach the narration.

    A full prompt typically opens with a generic role ("a bookstore owner")
    that a story can imply through action, then closes with the specific
    premise ("a return slip for a book published next year"). Only that tail
    is checked: requiring the generic head too would flag faithful drafts that
    simply show the role instead of naming it. Returns (coverage, missing
    words). Purely lexical - a paraphrase can be flagged, so the caller asks
    for human confirmation rather than claiming a semantic verdict.
    """
    tokens = [token for token in _content_tokens(topic) if token not in _PREMISE_STOPWORDS]
    if not tokens:
        return 1.0, ()
    expected = set(tokens[-(len(tokens) + 1) // 2:])
    missing = tuple(sorted(expected - set(_content_tokens(narration))))
    return (len(expected) - len(missing)) / len(expected), missing


def _contains_cliche(text: str) -> str:
    """First worn phrase in the text, or ''. Lexical check, not a verdict."""
    lowered = str(text or "").lower()
    for phrase in STORY_CLICHE_PHRASES:
        if re.search(rf"\b{re.escape(phrase)}\b", lowered):
            return phrase
    return ""


def _scene_cue_kind(text: str) -> str:
    """Script-unfriendly cue left in spoken text, or ''.

    Brackets, parentheticals and asterisk emphasis belong in the visual plan,
    never in a script a single narrator reads straight through.
    """
    body = str(text or "")
    if re.search(r"\[[^\]]*\]", body):
        return "square-bracket stage direction"
    if re.search(r"\([^)]*[A-Za-z]{2,}[^)]*\)", body):
        return "parenthetical stage direction"
    if re.search(r"\*[^*]+\*", body):
        return "asterisk emphasis"
    return ""


def _repeated_sentence(text: str) -> str:
    """First sentence repeated verbatim in the narration, or ''."""
    seen: set[str] = set()
    for sentence in _narration_sentences(text):
        normalised = re.sub(r"[^a-z0-9]+", " ", sentence.lower()).strip()
        if not normalised:
            continue
        if normalised in seen:
            return sentence.strip()
        seen.add(normalised)
    return ""


def _next_step_command(script_path: Path) -> str:
    """Copy-ready build command for a generated story script.

    The path is double-quoted so folders containing spaces work in cmd,
    PowerShell and POSIX shells alike. ``--fiction`` is explicit because the
    brief declares ``intent.fiction: true``; the build must not fall back to
    genre-keyword inference and risk mislabelling the piece.
    """
    return f'python -m pipeline.sideplot --fiction --script "{script_path}"'

_PROMPT_CAVEAT = (
    "Public YouTube Data API data only. Competitor retention, watch time and traffic sources are private "
    "and are not available; nothing below says or implies why any video performed."
)

_NO_ANALYTICS_NOTE = (
    "No usable analytics cue. Do not infer performance trends from this brief; plan from the story itself."
)


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def _slugify(value: str, limit: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return (slug[:limit].strip("-") or "sideplot-story")


def _word_count(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-]*", str(text or "")))


#: A full stop followed by a closing quote still ends a sentence. The old
#: ``(?<=[.!?])\s+`` split merged "...for her.' The lobby..." into one beat,
#: so a four-sentence draft was falsely reported as having only three.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])['\"\u201d\u2019]?\s+|\n+")


def _narration_sentences(text: str) -> list[str]:
    """Sentences for counting and review; a closing quote is not glue."""
    return [part.strip() for part in _SENTENCE_SPLIT_RE.split(str(text or "")) if part.strip()]


def estimate_seconds(text: str) -> float:
    """Same 2.2 words/second estimate the rest of the pipeline uses."""
    return round(_word_count(text) / WORDS_PER_SECOND, 2)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_bytes(data)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _atomic_write(path: Path, text: str) -> None:
    """Write text as exact UTF-8 bytes, with no platform newline translation.

    The digest stored in the brief is computed from these same bytes. Writing
    text mode here would silently turn ``\\n`` into ``\\r\\n`` on Windows and
    make a freshly generated brief fail its own verification.
    """
    _atomic_write_bytes(path, text.encode("utf-8"))


def _error_type(exc: BaseException) -> str:
    """An error label safe to record: a type name, never a message or key."""
    return type(exc).__name__


# ---------------------------------------------------------------------------
# Requests and results
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StoryRequest:
    """Explicit input for one story-brief run."""

    topic: str
    genre: str = "mystery"
    research_path: Path | None = None
    analytics_path: Path | None = None  # defaults to the standard report at call time
    output_dir: Path | None = None
    target_seconds: int = TARGET_SECONDS_DEFAULT
    require_model: bool = False
    force: bool = False

    def normalized(self) -> "StoryRequest":
        topic = re.sub(r"\s+", " ", str(self.topic or "")).strip()
        if not topic:
            raise ValueError("A topic is required; nothing here invents one.")
        genre = re.sub(r"\s+", " ", str(self.genre or "")).strip().lower() or "mystery"
        try:
            target = int(self.target_seconds)
        except (TypeError, ValueError):
            target = TARGET_SECONDS_DEFAULT
        target = max(TARGET_SECONDS_RANGE[0], min(TARGET_SECONDS_RANGE[1], target))
        return replace(self, topic=topic, genre=genre, target_seconds=target)


@dataclass(frozen=True)
class NicheSummary:
    """Aggregate-only view of a niche-research report. Titles never enter."""

    status: str
    path: str | None
    generated_at: str = ""
    queries: tuple[str, ...] = ()
    sample_window: Mapping[str, Any] = field(default_factory=dict)
    evidence: tuple[Mapping[str, Any], ...] = ()
    videos_sampled: int = 0
    caveats: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    errors: int = 0


@dataclass(frozen=True)
class StoryResult:
    status: str  # ready | invalid | model_failed | exists
    script_path: Path | None
    brief_path: Path | None
    draft_source: str
    validation_problems: tuple[str, ...]
    generation_calls: int
    caveats: tuple[str, ...]
    review_advisories: tuple[str, ...] = ()  # non-blocking craft notes


# ---------------------------------------------------------------------------
# Evidence loading (aggregate-only, fail-safe)
# ---------------------------------------------------------------------------


def load_niche_research(path: str | Path | None, *, today: date | None = None) -> NicheSummary:
    """Read the *aggregates* of a niche-research report.

    Never raises. A missing, unreadable, malformed or wrong-schema report is
    returned as a named status with caveats so the draft can be built with an
    explicit "unresearched" label instead of invented market signals. The
    sampled videos' titles, ids, urls and channels are deliberately dropped
    here; nothing downstream can copy them.
    """
    if path is None:
        return NicheSummary(
            status="not_supplied",
            path=None,
            caveats=("No niche-research report was supplied; the topic is unresearched.",),
        )
    resolved = Path(path).expanduser()
    try:
        raw = resolved.read_text(encoding="utf-8")
    except OSError:
        return NicheSummary(
            status="missing",
            path=str(resolved),
            caveats=(f"Niche-research report not readable at {resolved}; treat the topic as unresearched.",),
        )
    try:
        report = json.loads(raw)
    except ValueError:
        return NicheSummary(
            status="malformed",
            path=str(resolved),
            caveats=("Niche-research report is malformed JSON; treat the topic as unresearched. "
                     "Regenerate it with `python -m pipeline.sideplot_niche_research`.",),
        )
    if not isinstance(report, Mapping):
        return NicheSummary(
            status="malformed",
            path=str(resolved),
            caveats=("Niche-research report is not a JSON object; treat the topic as unresearched.",),
        )
    schema = str(report.get("schema", ""))
    if schema != RESEARCH_SCHEMA:
        return NicheSummary(
            status="unsupported_schema",
            path=str(resolved),
            caveats=(f"Niche-research report has schema {schema or '<missing>'}, expected {RESEARCH_SCHEMA}; "
                     "treat the topic as unresearched.",),
        )

    evidence_in = report.get("evidence")
    evidence: list[Mapping[str, Any]] = []
    sampled = 0
    if isinstance(evidence_in, list):
        for block in evidence_in:
            if not isinstance(block, Mapping):
                continue
            kept = {
                "query": str(block.get("query", "")),
                "videos_sampled": int(block["videos_sampled"]) if isinstance(block.get("videos_sampled"), (int, float)) else 0,
                "sample_window": dict(block.get("sample_window") or {}),
                "duration_seconds": block.get("duration_seconds"),
                "view_count": block.get("view_count"),
                "like_count": block.get("like_count"),
                "comment_count": block.get("comment_count"),
                "videos_with_hidden_statistics": block.get("videos_with_hidden_statistics", 0),
                "published_range": block.get("published_range"),
            }
            sampled += kept["videos_sampled"]
            evidence.append(kept)

    sources = tuple(
        str(source.get("name", ""))
        for source in (report.get("sources") or [])
        if isinstance(source, Mapping) and source.get("name")
    )
    caveats = tuple(str(item) for item in (report.get("caveats") or []))
    status = str(report.get("status") or "unknown")
    window = report.get("sample_window") if isinstance(report.get("sample_window"), Mapping) else {}
    queries = tuple(
        str(query)
        for query in ((report.get("input") or {}).get("queries", []) if isinstance(report.get("input"), Mapping) else [])
    )
    errors = report.get("errors")
    error_count = len(errors) if isinstance(errors, list) else 0

    # A research report is a snapshot of public search results. Once it ages
    # past the window it can describe, its medians are no longer evidence for a
    # new draft. Keep the file readable for provenance, but downgrade its status
    # so downstream consumers stop treating it as a usable signal.
    today = today or date.today()
    try:
        generated_date = date.fromisoformat(str(report.get("generated_at") or "")[:10])
    except (TypeError, ValueError):
        generated_date = None
    if generated_date is None:
        caveats = caveats + (
            "Niche research has no usable generated_at date; treat it as stale and regenerate it "
            "before using its aggregates as evidence.",
        )
        stale = True
    else:
        research_age = (today - generated_date).days
        stale = not 0 <= research_age <= RESEARCH_MAX_AGE_DAYS
        if stale:
            caveats = caveats + (
                f"Niche research was generated {generated_date} ({research_age} days ago); treat it as "
                "stale and regenerate it before using its aggregates as evidence.",
            )
    if stale and status in {"ready", "partial"}:
        status = "stale"

    if status in {"error", "no_results", "no_queries"} and not evidence:
        caveats = caveats + (f"Niche research returned status '{status}'; no public evidence supports any claim about this niche.",)
    return NicheSummary(
        status=status,
        path=str(resolved),
        generated_at=str(report.get("generated_at", "")),
        queries=queries,
        sample_window=dict(window),
        evidence=tuple(evidence),
        videos_sampled=sampled,
        caveats=caveats,
        sources=sources,
        errors=error_count,
    )


@dataclass(frozen=True)
class _FallbackEvidence:
    status: str = "error"
    reason: str = "analytics unavailable"
    confidence: str = "none"
    usable: bool = False
    weakest: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"status": self.status, "reason": self.reason, "confidence": self.confidence,
                "usable": self.usable, "caveats": []}


@dataclass(frozen=True)
class _FallbackCues:
    evidence: _FallbackEvidence


def _unavailable_cues(reason: str) -> _FallbackCues:
    return _FallbackCues(evidence=_FallbackEvidence(reason=reason))


def load_analytics_cues(report_path: str | Path | None = None, *, today: date | None = None):
    """Read Sideplot's own local retention cues. Never raises, never network."""
    try:
        from pipeline.sideplot_feedback import PLANNING_REPORT_PATH, planning_cues, unavailable
    except Exception as exc:  # noqa: BLE001 - analytics must never break planning
        return _unavailable_cues(f"analytics unavailable ({_error_type(exc)})")
    try:
        return planning_cues(report_path or PLANNING_REPORT_PATH, today=today)
    except Exception as exc:  # noqa: BLE001 - degrade to no-analytics, never crash
        try:
            from pipeline.sideplot_feedback import unavailable
            return unavailable(f"analytics unavailable ({_error_type(exc)})", status="error")
        except Exception:
            return _unavailable_cues(f"analytics unavailable ({_error_type(exc)})")


def safe_editorial_cues(evidence) -> tuple[tuple[str, ...], str]:
    """Generic, number-free editorial cues from the local sample.

    Returns (cues, note). Cues are only produced when the evidence is ready
    and the sample agrees with itself; otherwise nothing is prescribed and
    the note says why. No numbers, segment names or video identifiers ever
    leave this function.
    """
    if evidence is None:
        return (), _NO_ANALYTICS_NOTE
    status = str(getattr(evidence, "status", "no_report"))
    if status != "ready" or not getattr(evidence, "usable", False):
        # The detailed reason (dates, counts) stays in the local brief; the
        # model only ever sees the coarse status.
        if status == "ready":
            return (), f"Local analytics present but confidence is '{getattr(evidence, 'confidence', 'none')}'; no editorial cue is prescribed. {_NO_ANALYTICS_NOTE}"
        return (), f"Local analytics not usable ({status}); no editorial cue is prescribed. {_NO_ANALYTICS_NOTE}"
    weakest = str(getattr(evidence, "weakest", ""))
    if weakest == "10%":
        cues = ("Open on the arresting detail immediately; the first line must carry the hook inside the opening seconds.",)
    elif weakest == "50%":
        cues = ("Start the turn earlier; compress the middle so the escalation does not stall before the reveal.",)
    else:
        cues = ("Land the reveal and its implication on the final beat; no filler outro.",)
    return cues, (
        "Editorial cues derived from Sideplot's own local retention sample (aggregate, number-free). "
        "They are prompts for judgement, not prescriptions, and they identify no video, no cause and no guarantee."
    )


def public_research_insights(summary: NicheSummary) -> tuple[str, ...]:
    """What the public sample observably shows — directional, never causal."""
    if summary.status not in {"ready", "partial"} or not summary.evidence:
        return ("No usable public niche evidence; treat the topic as unresearched.",)
    insights: list[str] = []
    window = summary.sample_window or {}
    after, before = window.get("published_after", "?"), window.get("published_before", "?")
    insights.append(
        f"Public sample window {after} to {before} across queries {list(summary.queries)}; "
        f"{summary.videos_sampled} public <=60s videos in total (YouTube search ranking, not a random draw)."
    )
    for block in summary.evidence:
        query = block.get("query", "")
        n = block.get("videos_sampled", 0)
        duration = block.get("duration_seconds")
        views = block.get("view_count")
        comments = block.get("comment_count")
        hidden = block.get("videos_with_hidden_statistics", 0)
        parts = [f"query '{query}': {n} videos sampled"]
        if isinstance(duration, Mapping):
            parts.append(f"median duration {duration.get('median'):.0f}s" if isinstance(duration.get("median"), (int, float)) else "median duration n/a")
        if isinstance(views, Mapping) and isinstance(views.get("median"), (int, float)):
            parts.append(f"median public views {views['median']:.0f}")
        if isinstance(comments, Mapping) and isinstance(comments.get("median"), (int, float)):
            parts.append(f"median public comments {comments['median']:.0f}")
        if hidden:
            parts.append(f"{hidden} video(s) with hidden statistics")
        insights.append("; ".join(parts) + ".")
    insights.append(
        "These are directional public market signals only: they describe what YouTube surfaced for the "
        "queries in the window, imply nothing about watch-time, retention or causation, and are not a licence "
        "to copy any story, title, hook or format from the sample."
    )
    return tuple(insights)


def build_prompt(
    request: StoryRequest,
    niche: NicheSummary,
    editorial_cues: Sequence[str],
    analytics_note: str,
) -> str:
    """The exact text an external model would see.

    Contains: the explicit topic/genre, the format constraints, aggregate
    public niche evidence, generic number-free editorial cues, and the honesty
    rules. Never contains: analytics numbers, segment names, video ids,
    titles, channel names, urls, local paths or credentials.
    """
    insights = public_research_insights(niche)
    lines = [
        "You are writing an ORIGINAL fiction short for Sideplot, an eerie cinematic noir short-form channel.",
        f"Topic (chosen by the editor, do not substitute): {request.topic}",
        f"Genre: {request.genre}",
        "",
        "TOPIC CONTRACT - the topic is the editor's explicit premise, not a seed to reinterpret:",
        "- Every concrete detail the topic states is a REQUIRED fact of this fiction: each person,",
        "  object, place, condition and time reference (for example 'burned down years ago' or",
        "  'published next year', and a guest's specific request). Keep every one in the narration.",
        "  Never silently drop, replace or generalise a detail because it is awkward for the arc.",
        "- Do not invent new factual or causal claims the story does not establish. A cause may be",
        "  stated only when the narration itself shows it; never present invented cause and effect,",
        "  statistics or real-world explanations as fact. This is labelled fiction, not reporting.",
        "- If a required detail will not fit the word budget, tighten the prose around it. Do not",
        "  fabricate evidence and do not swap in a different premise; if you genuinely cannot honour",
        "  the topic, return nothing rather than a story about something else.",
        "",
        "Hard constraints — every one is mandatory:",
        f"- Final narration must run 20-25 seconds at a natural reading pace (about {int(WORDS_PER_SECOND * 20)}-{int(WORDS_PER_SECOND * 25)} words).",
        "- Structure: hook -> turn -> payoff. Open inside the first 3 seconds on a concrete, visualizable anomaly: one specific, showable detail that is already wrong (an object, a light, a number, a behaviour), not a vague mood or a rhetorical question. Make the anomaly fit the chosen genre. Restate that detail in the FIRST narration line in your own words, keeping its key content words, so the opening visibly matches the declared `hook` field. The turn escalates or reverses it.",
        "- The PAYOFF MUST BE THE FINAL NARRATION LINE: land the reveal there and add no descriptive line after it. Write the narration as 4-6 separate short lines, one sentence per line where possible, with the last line matching the declared `payoff` field. No filler outro, no call to action.",
        "- The narrated ending stays inside the story: no platform asks or promo (subscribe, follow the channel for more, link in the description, thanks for watching, comment below). Invitations belong in platform copy only.",
        "- Emotional connection: a viewer must feel something specific — dread, unease, empathy — not just puzzle over a premise.",
        "- Original fiction: do not reuse, paraphrase or pastiche any existing video, story, creepypasta, article or copyrighted work. Competitors' stories are off limits entirely.",
        "- No sensational or false claims. Fiction is labelled as fiction; if the topic touches facts, hedge honestly rather than inflate them. No 'guaranteed' anything, no invented statistics or studies.",
        "- Visuals: every shot must realistically depict what the narration says (establishing detail, escalation, reveal). Mark every visual as 'realistic' (depictable with stock/generated imagery or animation) or 'illustrative' (evocative, not literal). Never claim real footage exists.",
        "- Exactly one caption track, max five words per caption, timed to the narration.",
        "- Voice: restrained, low, unhurried; noir restraint over theatrics.",
        "",
        STORY_CRAFT_RULES,
        "",
        "Avoid these worn story phrases (they read as generic AI writing): "
        + ", ".join(f"'{phrase}'" for phrase in STORY_CLICHE_PHRASES) + ".",
        "",
        "Public niche evidence (YouTube Data API, public counters only; treat as directional, never causal):",
        *[f"- {item}" for item in insights],
        f"- {_PROMPT_CAVEAT}",
        "",
        "Editorial cues from Sideplot's own local analytics (aggregate and number-free):",
    ]
    if editorial_cues:
        lines.extend(f"- {cue}" for cue in editorial_cues)
        lines.append(f"- {analytics_note}")
    else:
        lines.append(f"- {analytics_note}")
    lines += [
        "",
        "Return ONLY a JSON object (no markdown fences, no commentary) with exactly these keys:",
        '{"title": str, "hook": str, "turn": str, "payoff": str, "emotional_core": str,',
        ' "narration": str (the full voice-over, 45-55 words, one sentence per line, payoff on the FINAL line),',
        ' "visual_plan": [ {"beat": "hook"|"turn"|"payoff", "direction": str, "kind": "realistic"|"illustrative"} ] (>= 3 entries),',
        ' "captions_tracks": 1 }',
        "Write original material. If you cannot honour a constraint, omit the request rather than fabricate evidence.",
    ]
    return "\n".join(lines)


def _critical_problem_count(problems: Sequence[str]) -> int:
    """Premise/arc defects outrank a mere length overrun when choosing a draft."""
    markers = ("stated details", "final beat", "open on the hook", "fewer than", "missing a usable")
    return sum(
        1 for problem in problems
        if any(marker in str(problem).lower() for marker in markers)
    )


def _revision_prompt(base_prompt: str, previous_raw: str, problems: Sequence[str]) -> str:
    """One bounded revision request using the SAME contract and generator.

    It reuses the already-built (private-data-free) prompt and feeds back only
    the validation problems plus the model's own previous output. No analytics,
    research titles, local paths or credentials are added. This is a second
    call to the injected generator, never a new provider or an automatic paid
    path.
    """
    return (
        base_prompt
        + "\n\nREVISION - your previous draft failed these checks. Fix them without dropping any "
        "required topic detail and without inventing new facts:\n"
        + "\n".join(f"- {problem}" for problem in problems)
        + "\n\nYour previous output (revise it, do not just repeat it):\n"
        + str(previous_raw)
        + "\n\nReturn the same JSON object again, corrected, with the payoff on the final narration line."
    )


# ---------------------------------------------------------------------------
# Deterministic fallback draft (no provider, no network, fully local)
# ---------------------------------------------------------------------------

#: Deterministic, original scaffolds used when no model is invoked. Each is a
#: complete hook -> turn -> payoff arc with a concrete anomaly, an escalating
#: new fact and a declarative ending. A small set of shapes keeps the local
#: fallback from being one repeated beat sequence; it is not a claim of full
#: creative variety, and the topic hash only picks a shape. The topic is woven
#: into the opening and a later beat, so the draft is about the supplied topic
#: rather than merely naming it once. These are review scaffolds, not finished
#: scripts or research-backed fact - the brief says so in its caveats.
_FALLBACK_TEMPLATES: tuple[Mapping[str, Any], ...] = (
    {
        "kind": "archive_photograph",
        "title": "The Photograph Out of Order",
        "neutral_anchor": "the archive",
        "neutral_label": "archive",
        "hook": "In the file on {topic}, one photograph is out of order.",
        "turn": "The archivist says the picture was added last week.",
        "payoff": "The date stamp reads 1987; the file was sealed before I was born.",
        "emotional_core": "the dread of finding a record that should not exist",
        "lines": (
            "In the file on {topic}, one photograph is out of order.",
            "The {topic_label} file shows a door in none of the others.",
            "I asked the archivist. She said, 'That picture was added last week.'",
            "The date stamp reads 1987.",
            "The file was sealed before I was born.",
        ),
        "visual_plan": (
            {"beat": "hook", "direction": "A manila file on a desk, one photograph slid out of sequence.", "kind": "realistic"},
            {"beat": "turn", "direction": "Abraded archive print showing a bricked doorway, lit from one side.", "kind": "illustrative"},
            {"beat": "payoff", "direction": "Close-up of an ink date stamp reading 1987 on the photograph's border.", "kind": "realistic"},
        ),
    },
    {
        "kind": "night_switchboard",
        "title": "The Call at 2:14",
        "neutral_anchor": "the switchboard",
        "neutral_label": "switchboard",
        "hook": "The night log on {topic} has one call at 2:14.",
        "turn": "A voice I knew answered when I asked who was calling.",
        "payoff": "The line was cut in 1999, and the receiver was cold.",
        "emotional_core": "the chill of hearing your own life reported back to you",
        "lines": (
            "The night log on {topic} has one call at 2:14.",
            "The {topic_label} line rings every morning. Nobody ever speaks.",
            "Last night I asked, 'Who is calling?'",
            "A voice I knew answered, 'You are.'",
            "I checked the line. It was cut in 1999.",
            "The receiver was cold.",
        ),
        "visual_plan": (
            {"beat": "hook", "direction": "An analogue switchboard at night, one line lamp lit, a clock reading 2:14.", "kind": "realistic"},
            {"beat": "turn", "direction": "A hand hovering over a receiver as a strip of tape reel turns beside it.", "kind": "illustrative"},
            {"beat": "payoff", "direction": "A severed phone cable behind a desk, the cut ends clean and still.", "kind": "realistic"},
        ),
    },
    {
        "kind": "inventory_key",
        "title": "One Key Too Many",
        "neutral_anchor": "the storeroom",
        "neutral_label": "storeroom",
        "hook": "The inventory for {topic} lists one key too many.",
        "turn": "The caretaker warned me not to open the spare.",
        "payoff": "In its place was the key I lost in 1998.",
        "emotional_core": "the unease of an object returning from a time you cannot reach",
        "lines": (
            "The inventory for {topic} lists one key too many.",
            "I count the {topic_label} keys twice. There are seven, and only six locks.",
            "The caretaker said, 'Don't open the spare.'",
            "This morning the spare was gone.",
            "In its place was the key I lost in 1998.",
        ),
        "visual_plan": (
            {"beat": "hook", "direction": "A numbered key rack on a pegboard, one empty hook beside six keys.", "kind": "realistic"},
            {"beat": "turn", "direction": "A caretaker's hand covering a small brass key on a workbench.", "kind": "illustrative"},
            {"beat": "payoff", "direction": "A tarnished key with a paper tag on a blank square of felt.", "kind": "realistic"},
        ),
    },
)


def _topic_phrase(topic: str) -> str:
    """Clean noun phrase for the prepositional frames in the scaffolds."""
    return re.sub(r"\s+", " ", str(topic or "")).strip().rstrip(".,;:!?")


def _topic_label(topic: str) -> str:
    """Attributive form: drop a leading article so "the X file" reads well."""
    return re.sub(
        r"^(?:the|a|an)\s+", "", _topic_phrase(topic), count=1, flags=re.IGNORECASE
    )


def _is_full_prompt_topic(topic: str) -> bool:
    """True when a topic reads as a prose prompt, not a quotable noun phrase.

    The scaffolds splice the topic into short frames ("The night log on
    {topic}"). A full sentence there both blows the 20-25s budget and reads as
    an ungrammatical noun. Length or a relative clause is enough to detect it;
    we never guess at a shortened version, because that would silently drop or
    invent details the editor asked for.
    """
    if len(_content_tokens(topic)) > FULL_PROMPT_TOPIC_WORDS:
        return True
    return bool(re.search(r"\b(?:who|which|that|where|whose)\b", topic, re.IGNORECASE))


def fallback_draft(request: StoryRequest) -> dict[str, Any]:
    """A clearly labelled, deterministic local story scaffold.

    The topic digest picks one of a small set of complete arcs; a short topic
    is used in the opening and in a later beat, so the draft is anchored to the
    requested subject and reads as a noun phrase in each frame. A full prose
    prompt is NOT spliced into those frames (that produced 35.5s/31.8s scripts
    with the topic repeated verbatim): it stays verbatim in the brief title and
    the narration uses a neutral anchor, with an explicit invalid-for-review
    flag so no detail is silently dropped and no low-quality draft is "ready".
    This is original fiction for human review, not verified fact and not a
    promise of creative variety or performance. A model pass, if explicitly
    invoked, must rewrite the voice before production.
    """
    topic = _topic_phrase(request.topic)
    if not topic:
        raise ValueError("A topic is required; nothing here invents one.")
    digest = int(hashlib.sha256(topic.encode("utf-8")).hexdigest(), 16)
    template = _FALLBACK_TEMPLATES[digest % len(_FALLBACK_TEMPLATES)]
    full_prompt = _is_full_prompt_topic(topic)
    if full_prompt:
        # Keep the frames grammatical and inside the word budget. The full
        # topic stays verbatim in the brief (topic/title) and is explicitly
        # flagged as unrepresented in the narration, never silently truncated.
        anchor = str(template["neutral_anchor"])
        label = str(template["neutral_label"])
    else:
        anchor = topic
        label = _topic_label(topic)
    narration = "\n".join(
        line.format(topic=anchor, topic_label=label) for line in template["lines"]
    )
    draft = {
        "title": f"{template['title']} ({topic})",
        "hook": str(template["hook"]).format(topic=anchor, topic_label=label),
        "turn": str(template["turn"]).format(topic=anchor, topic_label=label),
        "payoff": str(template["payoff"]).format(topic=anchor, topic_label=label),
        "emotional_core": str(template["emotional_core"]).format(
            topic=anchor, topic_label=label
        ),
        "narration": narration,
        "visual_plan": [dict(item) for item in template["visual_plan"]],
        "captions_tracks": 1,
        "_full_prompt_topic": full_prompt,
        "_full_prompt_word_count": len(_content_tokens(topic)),
    }
    return draft


# ---------------------------------------------------------------------------
# Model output parsing
# ---------------------------------------------------------------------------

_FENCE = re.compile(r"^\s*```(?:json)?\s*|\s*```\s*$", re.IGNORECASE | re.MULTILINE)


def parse_model_draft(raw: str) -> dict[str, Any]:
    """Parse and minimally shape the model's JSON. Raises ValueError on junk."""
    text = _FENCE.sub("", str(raw or "")).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("model output contained no JSON object")
    payload = json.loads(text[start:end + 1])
    if not isinstance(payload, dict):
        raise ValueError("model output JSON was not an object")
    for key in ("hook", "turn", "payoff", "emotional_core", "narration"):
        if not isinstance(payload.get(key), str) or not payload[key].strip():
            raise ValueError(f"model output is missing a usable '{key}'")
    plan = payload.get("visual_plan")
    if not isinstance(plan, list) or len(plan) < 3:
        raise ValueError("model output needs a visual_plan of at least 3 beats")
    cleaned_plan = []
    for entry in plan:
        if not isinstance(entry, Mapping):
            raise ValueError("visual_plan entries must be objects")
        beat = str(entry.get("beat", "")).strip().lower()
        direction = str(entry.get("direction", "")).strip()
        kind = str(entry.get("kind", "")).strip().lower()
        if kind not in VISUAL_KINDS:
            kind = "illustrative"
        if not direction:
            raise ValueError("visual_plan entries need a direction")
        cleaned_plan.append({"beat": beat or "beat", "direction": direction, "kind": kind})
    payload["visual_plan"] = cleaned_plan
    payload["captions_tracks"] = 1
    payload["title"] = str(payload.get("title") or "").strip() or "Untitled Sideplot draft"
    return payload


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_draft(draft: Mapping[str, Any], request: StoryRequest) -> tuple[str, ...]:
    """Every constraint is explicit; a violation is listed, never waved through."""
    problems: list[str] = []
    narration = str(draft.get("narration") or "")
    words = _word_count(narration)
    seconds = estimate_seconds(narration)
    if words < 20:
        problems.append(f"narration is only {words} words; a 20-25 second story needs roughly 45-55")
    low, high = request.target_seconds - 3, request.target_seconds + 3
    if not low <= seconds <= high:
        problems.append(
            f"estimated narration runs {seconds:.1f}s; target is {request.target_seconds}s "
            f"(accepted band {low}-{high}s at {WORDS_PER_SECOND} words/second)"
        )
    sentences = _narration_sentences(narration)
    # A mechanical "four sentences" gate is not quality: a three-beat arc with
    # a concrete turn and a landed payoff is a valid story. Only an arc too
    # thin to hold hook -> turn -> payoff at all is a hard failure; three
    # sentences get a craft advisory in review_notes instead.
    if len(sentences) < 3:
        problems.append("narration has fewer than 3 sentences; a hook -> turn -> payoff arc cannot land")
    for field in ("hook", "turn", "payoff", "emotional_core"):
        if not str(draft.get(field) or "").strip():
            problems.append(f"'{field}' is empty; the story must carry hook, turn, payoff and an emotional core")

    # The prompt asks for the hook's concrete detail to be restated in the
    # first line. Compare content words, not the literal sentence: an
    # equivalent paraphrase keeps its concrete nouns and verbs, while a hook
    # that was ignored shares almost none. This is a lexical tripwire only — it
    # cannot prove the two sentences mean the same thing, so the message asks
    # for human confirmation instead of claiming semantic verification.
    hook_text = str(draft.get("hook") or "").strip()
    first_line = next((line.strip() for line in narration.splitlines() if line.strip()), "")
    if hook_text and first_line:
        hook_tokens = _hook_content_tokens(hook_text)
        if hook_tokens:
            line_tokens = _hook_content_tokens(first_line)
            overlap = len(hook_tokens & line_tokens) / len(hook_tokens)
            if overlap < HOOK_TOKEN_OVERLAP_MIN:
                problems.append(
                    f"first line does not clearly open on the hook (only {overlap:.0%} of the hook's "
                    "content words appear there; lexical check only) — confirm on review that the "
                    "concrete anomaly lands in the opening"
                )
        if hook_text.rstrip().endswith("?"):
            problems.append("hook is a rhetorical question; open on a concrete visualizable anomaly instead")

    # A full-sentence topic is an explicit premise, not a mood board. If the
    # draft silently drops its stated details or buries the declared payoff
    # before a closing line, it is not a faithful story for this request.
    # Both checks are lexical tripwires with an explicit review request.
    if _is_full_prompt_topic(request.topic):
        coverage, missing = _premise_coverage(request.topic, narration)
        if coverage < PREMISE_TOKEN_OVERLAP_MIN:
            problems.append(
                f"Only {coverage:.0%} of the topic's distinguishing premise details reach the narration "
                f"(missing: {', '.join(missing)}); a full prompt must not drop its stated premise. "
                "Lexical check only - confirm on review that no stated detail was dropped."
            )
        payoff_text = str(draft.get("payoff") or "").strip()
        final_sentence = sentences[-1] if sentences else ""
        if payoff_text and final_sentence:
            payoff_tokens = _hook_content_tokens(payoff_text)
            last_tokens = _hook_content_tokens(final_sentence)
            overlap = len(payoff_tokens & last_tokens) / len(payoff_tokens) if payoff_tokens else 1.0
            if overlap < PAYOFF_LAST_OVERLAP_MIN:
                problems.append(
                    f"the declared payoff is not the final beat (only {overlap:.0%} of its content words "
                    "appear in the last narration sentence); a filler line after the reveal is not a payoff. "
                    "Lexical check only - confirm on review."
                )

    # Style guide: no spoken promo or call to action in the narrated ending.
    # Platform copy carries invitations; the script must not.
    spoken = " ".join(str(draft.get(key) or "") for key in ("hook", "turn", "payoff", "narration"))
    # Platform follows are obvious promotion even though bare "follow me" is
    # not; the shared matcher keeps noir dialogue from tripping this gate.
    cta = _NARRATED_CTA_RE.search(spoken) or PLATFORM_FOLLOW_RE.search(spoken)
    if cta:
        problems.append(
            f"narrated story includes a call to action ('{cta.group(0).lower()}'); "
            "invitations belong in platform copy, not in the narrated ending"
        )

    # Scene cues are not spoken words. One narrator reads the script straight
    # through, so bracketed, parenthetical or asterisk directions must live in
    # visual_plan, never in the lines a viewer hears. Only the narration is
    # checked here: a parenthetical in a brief summary is not a script cue and
    # must not hard-fail an otherwise valid creative draft.
    cue = _scene_cue_kind(narration)
    if cue:
        problems.append(
            f"narration contains a {cue}; put scene cues in visual_plan, not in the script"
        )
    plan = draft.get("visual_plan") or []
    if not isinstance(plan, list) or len(plan) < 3:
        problems.append("visual_plan has fewer than 3 beats; every shot must match a narration beat")
    else:
        for index, entry in enumerate(plan):
            direction = str((entry or {}).get("direction", "")).lower()
            kind = str((entry or {}).get("kind", "")).lower()
            if kind not in VISUAL_KINDS:
                problems.append(f"visual_plan[{index}] kind '{kind or '<missing>'}' is not 'realistic' or 'illustrative'")
            for phrase in BANNED_VISUAL_PHRASES:
                if phrase in direction:
                    problems.append(f"visual_plan[{index}] claims '{phrase}'; the production has no such footage — reframe as illustrative")
    combined = " ".join(str(draft.get(key) or "") for key in ("hook", "turn", "payoff", "narration", "title")).lower()
    for phrase in BANNED_CLAIM_PHRASES:
        if phrase in combined:
            problems.append(f"narration/title uses the sensational unverifiable claim '{phrase}'")
    try:
        caption_tracks = int(draft.get("captions_tracks", 1) or 1)
    except (TypeError, ValueError):
        caption_tracks = -1
    if caption_tracks != 1:
        problems.append("exactly one caption track is required")
    if draft.get("_full_prompt_topic"):
        problems.append(
            "Topic is a full prompt whose stated details cannot fit a deterministic 20-25s "
            "scaffold; the narration uses a neutral anchor and does NOT retell those details. "
            "Marked invalid for review - generate with the model or edit by hand before building."
        )
    return tuple(problems)


def review_notes(draft: Mapping[str, Any], request: StoryRequest) -> tuple[str, ...]:
    """Non-blocking craft advisories for a validator-clean draft.

    These are lexical tripwires for habits that weaken a story - worn phrasing,
    a question left as the payoff, unattributed dialogue - not semantic verdicts.
    They are recorded in the brief for review and printed by the CLI, but they
    never change ``status`` or fail a build: a valid creative alternative must
    not be rejected because it happens to trip a wording heuristic.
    """
    notes: list[str] = []
    sentence_count = len(_narration_sentences(str(draft.get("narration") or "")))
    if sentence_count == 3:
        notes.append(
            "Narration uses three sentences; confirm the turn adds a new fact and the payoff "
            "lands on the final beat rather than relying on a fourth sentence to carry it."
        )
    for field in ("hook", "turn", "payoff", "narration", "title"):
        phrase = _contains_cliche(str(draft.get(field) or ""))
        if phrase:
            notes.append(f"Worn phrase '{phrase}' in {field}; find a fresher way to say it.")
            break

    payoff = str(draft.get("payoff") or "").strip()
    if payoff.endswith("?"):
        notes.append(
            "Payoff is a question; land a concrete reveal or reversal so the mystery is paid off."
        )
    elif payoff and not _is_full_prompt_topic(request.topic):
        sentences = _narration_sentences(str(draft.get("narration") or ""))
        final_sentence = sentences[-1] if sentences else ""
        payoff_tokens = _hook_content_tokens(payoff)
        last_tokens = _hook_content_tokens(final_sentence)
        if payoff_tokens and len(payoff_tokens & last_tokens) / len(payoff_tokens) < PAYOFF_LAST_OVERLAP_MIN:
            notes.append(
                "Declared payoff does not land on the final narration beat; confirm the reveal is last."
            )

    narration = str(draft.get("narration") or "")
    # A verbatim repeat may be deliberate (an eerie refrain), so flag it for
    # review rather than failing the draft.
    repeated = _repeated_sentence(narration)
    if repeated:
        notes.append(
            f"Narration repeats a sentence verbatim ('{repeated}'); check that the "
            "beat adds a new fact rather than recycling one."
        )
    # Count attribution tags per quote span, not per distinct tag word: three
    # quotes each tagged "said" are three tagged quotes, not one. The shared
    # audit also ignores apostrophes in "couldn't"/"manager's"/"it's" and only
    # counts a tag next to a quote, with one tag consumed per quote.
    quotes, tagged = _dialogue_tag_stats(narration)
    if quotes and tagged < quotes:
        notes.append(
            "Dialogue has too few speaker tags; name who speaks and name each person "
            "before he/she/it/they so one narrator can read it clearly."
        )
    return tuple(dict.fromkeys(notes))


# ---------------------------------------------------------------------------
# Draft assembly and file output
# ---------------------------------------------------------------------------


def _build_brief(
    request: StoryRequest,
    niche: NicheSummary,
    evidence,
    cues_used: Sequence[str],
    analytics_note: str,
    draft: Mapping[str, Any],
    draft_source: str,
    problems: tuple[str, ...],
    advisories: Sequence[str],
    now_iso: str,
    script_path: Path,
    script_bytes: bytes,
) -> dict[str, Any]:
    narration = str(draft.get("narration") or "")
    evidence_dict = None
    if evidence is not None and hasattr(evidence, "to_dict"):
        try:
            evidence_dict = evidence.to_dict()
        except Exception:  # noqa: BLE001 - provenance is best-effort, never fatal
            evidence_dict = None
    research_block = {
        "path": niche.path,
        "status": niche.status,
        "generated_at": niche.generated_at,
        "queries": list(niche.queries),
        "sample_window": dict(niche.sample_window or {}),
        "videos_sampled": niche.videos_sampled,
        "evidence": [dict(block) for block in niche.evidence],
        "caveats": list(niche.caveats),
        "sources": list(niche.sources),
        "local_provenance": True,
        "note": (
            "Public YouTube Data API aggregates, kept on this machine. The sampled videos' titles, ids, urls "
            "and channels are not recorded here and were not sent anywhere. Trends are directional, never causal, "
            "and never a licence to copy a story."
        ),
    }
    analytics_block = {
        "status": str(getattr(evidence, "status", "no_report")) if evidence is not None else "no_report",
        "reason": str(getattr(evidence, "reason", "")) if evidence is not None else "no analytics object",
        "confidence": str(getattr(evidence, "confidence", "none")) if evidence is not None else "none",
        "usable": bool(getattr(evidence, "usable", False)) if evidence is not None else False,
        "editorial_cues_used": list(cues_used),
        "note": analytics_note,
        "evidence": evidence_dict,
        "private": True,
        "note_private": (
            "Local-only retention evidence. No numbers, segment values, video identifiers or titles from it "
            "were sent to any external model; only the generic editorial cues above left this process, and only "
            "when the sample was fresh and agreeing."
        ),
    }
    caveats = list(niche.caveats)
    if niche.status not in {"ready", "partial"} or not niche.evidence:
        caveats.append("No public niche evidence backs this draft; the story is an editorial bet, not a researched one.")
    if niche.status == "partial":
        caveats.append("Niche research is partial (budget exhausted or calls failed); its medians describe only what was sampled.")
    if not analytics_block["usable"]:
        caveats.append("Local analytics did not support any editorial cue; no claim about what performs is made or implied.")
    if not str(draft_source).startswith("model"):
        caveats.append(
            f"Draft source is '{draft_source}': a deterministic local template or a labelled fallback. "
            "Rewrite the voice before production; it is a scaffold, not a finished story."
        )
    if draft.get("_full_prompt_topic"):
        caveats.append(
            f"The supplied topic is a full prompt ({draft.get('_full_prompt_word_count', '?')} content words). "
            "The deterministic scaffold cannot preserve its stated details inside 20-25s, so the narration "
            "uses a neutral anchor. The full topic is kept verbatim in 'topic'/'title', and the draft is "
            "marked invalid for review, not ready. Generate with the model or edit by hand before building."
        )
    caveats.append("No performance outcome is guaranteed or implied; this brief is an input to human review, not a prediction.")
    return {
        "schema": SCHEMA,
        "generated_at": now_iso,
        "topic": request.topic,
        "genre": request.genre,
        "target_seconds": request.target_seconds,
        "draft_source": draft_source,
        "intent": {
            "fiction": True,
            "emotional_core": str(draft.get("emotional_core", "")),
            "hook": str(draft.get("hook", "")),
            "turn": str(draft.get("turn", "")),
            "payoff": str(draft.get("payoff", "")),
            "title": str(draft.get("title", "")),
        },
        "constraints": {
            "duration_seconds": list(TARGET_SECONDS_RANGE),
            "structure": "hook -> turn -> payoff, full arc, emotional core required",
            "hook_inside_seconds": HOOK_PLACEMENT_SECONDS,
            "tone": "eerie cinematic noir, restrained narration",
            "visuals": "realistic depictions of the narration or labelled illustrative; never claimed real footage",
            "captions_tracks": 1,
            "captions_max_words": 5,
            "honesty": "no sensational or false claims; fiction labelled as fiction; no guaranteed performance",
        },
        "research": research_block,
        "analytics": analytics_block,
        "narration_stats": {
            "words": _word_count(narration),
            "estimated_seconds": estimate_seconds(narration),
            "words_per_second": WORDS_PER_SECOND,
        },
        # Identity proof for this brief's fiction intent. Derived from the
        # exact bytes create_story writes to script.txt, never from a re-read.
        SCRIPT_SHA256_FIELD: hashlib.sha256(script_bytes).hexdigest(),
        "visual_plan": list(draft.get("visual_plan") or []),
        "validation": {
            "ok": not problems,
            "problems": list(problems),
            "advisories": list(advisories),
            "advisories_note": (
                "Craft suggestions, not failures. They never block the build; a reviewer "
                "may keep a flagged phrase when the story earns it."
            ),
        },
        "caveats": caveats,
        "next_step": _next_step_command(script_path),
        "next_step_note": "Review this brief and the script first. Nothing is rendered, synthesized or scheduled by this module.",
    }


def _default_output_dir(topic: str) -> Path:
    from core.config import PipelineConfig

    work = PipelineConfig.get_sideplot_dirs()["work"]
    return work / f"{_slugify(topic)}-story"


def create_story(
    request: StoryRequest,
    *,
    generator: Callable[[str], str] | None = None,
    today: date | None = None,
    now: datetime | None = None,
) -> StoryResult:
    """Write a reviewable script.txt + story_brief.json for one topic.

    ``generator`` is the injected model callable used by tests and by the
    explicit ``--generate`` path. When it is absent, the deterministic local
    template is used and no model is called. With a generator there is one
    call, plus at most one bounded revision only when the first draft parsed
    but failed validation (MAX_GENERATION_CALLS total, same generator, no new
    provider and no automatic paid path). It is never called implicitly.
    """
    request = request.normalized()
    now = now or datetime.now(timezone.utc)
    now_iso = now.isoformat().replace("+00:00", "Z")
    output_dir = Path(request.output_dir).expanduser() if request.output_dir else _default_output_dir(request.topic)
    script_path = output_dir / SCRIPT_FILENAME
    brief_path = output_dir / BRIEF_FILENAME

    if script_path.exists() and not request.force:
        return StoryResult(
            status="exists",
            script_path=script_path,
            brief_path=brief_path if brief_path.exists() else None,
            draft_source="none",
            validation_problems=(),
            generation_calls=0,
            caveats=(f"{script_path} already exists; pass --force to overwrite. No generation was attempted.",),
        )

    niche = load_niche_research(request.research_path, today=today)
    cues = load_analytics_cues(request.analytics_path, today=today)
    evidence = getattr(cues, "evidence", None)
    cues_used, analytics_note = safe_editorial_cues(evidence)
    prompt = build_prompt(request, niche, cues_used, analytics_note)

    generation_calls = 0

    if generator is None and request.require_model:
        return StoryResult(
            status="model_failed",
            script_path=None,
            brief_path=None,
            draft_source="model",
            validation_problems=(),
            generation_calls=0,
            caveats=(
                "--require-model was set but no generator was supplied, so no model call was made; "
                "no fallback draft was written and nothing was rendered.",
            ),
        )

    draft: Mapping[str, Any] | None = None
    draft_source = ""
    model_error: str | None = None
    revision_note = ""

    if generator is not None:
        generation_calls = 1
        try:
            raw = generator(prompt)
            draft = parse_model_draft(raw)
            draft_source = "model"
        except Exception as exc:  # noqa: BLE001 - typed failure, never leak a message/key
            model_error = _error_type(exc)

        # Bounded revision: ONLY after a parseable draft failed validation.
        # No retry on provider/parse errors (that would burn quota on a broken
        # provider), no new provider, and never more than MAX_GENERATION_CALLS
        # calls to the already-authorised injected generator.
        if draft is not None:
            first_problems = validate_draft(draft, request)
            if first_problems and generation_calls < MAX_GENERATION_CALLS:
                revision_request = _revision_prompt(prompt, raw, first_problems)
                generation_calls += 1  # count the attempt even if the provider throws
                try:
                    revised_raw = generator(revision_request)
                    revised = parse_model_draft(revised_raw)
                except Exception as exc:  # noqa: BLE001 - keep the original draft
                    revision_note = (
                        f"One bounded revision call failed ({_error_type(exc)}); the original "
                        "model draft was kept and remains invalid for review."
                    )
                else:
                    revised_problems = validate_draft(revised, request)
                    first_score = (len(first_problems), _critical_problem_count(first_problems))
                    revised_score = (len(revised_problems), _critical_problem_count(revised_problems))
                    if revised_score < first_score:
                        draft = revised
                        draft_source = "model_revised" if not revised_problems else "model_revised_partial"
                        revision_note = (
                            "The first model draft failed validation; one bounded revision using the "
                            "same generator was accepted "
                            + ("cleanly." if not revised_problems else
                               f"with {len(revised_problems)} problem(s) still open for review.")
                        )
                    else:
                        revision_note = (
                            "One bounded revision was tried and did not improve the draft; the "
                            "original model draft was kept and remains invalid for review."
                        )

    if draft is None:
        if model_error is not None and request.require_model:
            return StoryResult(
                status="model_failed",
                script_path=None,
                brief_path=None,
                draft_source="model",
                validation_problems=(),
                generation_calls=generation_calls,
                caveats=(
                    f"The configured generator failed ({model_error}) and --require-model was set; "
                    "no fallback draft was written and no retry was attempted.",
                ),
            )
        draft = fallback_draft(request)
        draft_source = "deterministic_template" if model_error is None else f"deterministic_fallback_after_model_error:{model_error}"

    problems = validate_draft(draft, request)
    advisories = review_notes(draft, request)
    # Build the script bytes exactly once. The brief's digest and the file on
    # disk come from this one value, so no re-read can race a concurrent write
    # and no newline/encoding translation can make a valid brief fail its own
    # check. The write is atomic, so a reader never sees a partial script.
    narration = str(draft.get("narration") or "").strip()
    script_bytes = (narration + "\n").encode("utf-8")
    brief = _build_brief(
        request, niche, evidence, cues_used, analytics_note,
        draft, draft_source, problems, advisories, now_iso, script_path, script_bytes,
    )
    brief["generation_calls"] = generation_calls
    if revision_note:
        brief["caveats"].insert(0, revision_note)

    _atomic_write_bytes(script_path, script_bytes)
    _atomic_write(brief_path, json.dumps(brief, indent=2, ensure_ascii=False) + "\n")

    caveats = tuple(brief["caveats"])
    if model_error is not None and draft_source.startswith("deterministic_fallback"):
        caveats = (f"The generator failed ({model_error}); the labelled deterministic template was used instead.",) + caveats
    return StoryResult(
        status="ready" if not problems else "invalid",
        script_path=script_path,
        brief_path=brief_path,
        draft_source=draft_source,
        validation_problems=problems,
        generation_calls=generation_calls,
        caveats=caveats,
        review_advisories=advisories,
    )


def _model_generator(prompt: str) -> str:
    """The existing free-provider interface, invoked only on explicit request."""
    from core.gemini_client import generate_gemini_text
    from core.model_config import GEMINI_MODEL

    return generate_gemini_text(None, prompt, model=GEMINI_MODEL, max_output_tokens=MAX_MODEL_OUTPUT_TOKENS)


def _cli_path(value: str | None) -> Path | None:
    return Path(value).expanduser() if value else None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--topic", required=True, help="Explicit topic; never invented by this tool")
    parser.add_argument("--genre", default="mystery", help="Story genre, e.g. mystery, horror, true crime, surreal (default: mystery)")
    parser.add_argument("--research", type=_cli_path, default=None, help="sideplot_niche_research JSON report (public, read-only)")
    parser.add_argument("--analytics", type=_cli_path, default=None, help="local Sideplot retention report (default: the standard local report)")
    parser.add_argument("--output-dir", type=_cli_path, default=None, help="where script.txt and story_brief.json are written (default: Sideplot work area)")
    parser.add_argument("--target-seconds", type=int, default=TARGET_SECONDS_DEFAULT, help=f"target narration length, {TARGET_SECONDS_RANGE[0]}-{TARGET_SECONDS_RANGE[1]}s (default {TARGET_SECONDS_DEFAULT})")
    parser.add_argument("--generate", action="store_true", help="call the existing free model provider to draft the story (one call, plus at most one bounded revision if validation fails)")
    parser.add_argument("--require-model", action="store_true", help="fail instead of using the local template: with --generate, fail when the provider fails; without it, fail because no model was requested")
    parser.add_argument("--force", action="store_true", help="overwrite an existing script.txt/story_brief.json")
    args = parser.parse_args(argv)

    request = StoryRequest(
        topic=args.topic,
        genre=args.genre,
        research_path=args.research,
        analytics_path=args.analytics,
        output_dir=args.output_dir,
        target_seconds=args.target_seconds,
        require_model=args.require_model,
        force=args.force,
    )
    try:
        request = request.normalized()
    except ValueError as exc:
        print(f"Story workflow config error: {exc}")
        return 2

    generator = _model_generator if args.generate else None
    try:
        result = create_story(request, generator=generator)
    except ValueError as exc:
        print(f"Story workflow config error: {exc}")
        return 2

    if result.status == "exists":
        print(result.caveats[0])
        return 2
    if result.status == "model_failed":
        print(result.caveats[0])
        return 1

    print(f"Story draft ({result.status}) - source: {result.draft_source}; model calls: {result.generation_calls}")
    print(f"Script: {result.script_path}")
    print(f"Brief:  {result.brief_path}")
    for caveat in result.caveats:
        print(f"  caveat: {caveat}")
    for advisory in result.review_advisories:
        print(f"  review note: {advisory}")
    if result.validation_problems:
        print("Validation problems:")
        for problem in result.validation_problems:
            print(f"  - {problem}")
        print("The draft was written for review; fix the problems or regenerate before building.")
        return 1
    if result.script_path:
        print(f"Next step (not run): {_next_step_command(result.script_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
