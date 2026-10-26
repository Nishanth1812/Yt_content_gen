"""
Research-informed Shorts strategy scoring — v8.0
Six-stage blueprint scoring + engagement mechanics.

Scoring dimensions:
  declare (15) | blueprint_structure (15) | retention (12)
  specificity (8) | emotional_engagement (15) | comment_bait (12)
  loop_rewatch (13) | platform_fit (10)  = 100
"""
from __future__ import annotations

import re
from dataclasses import dataclass, asdict
from typing import Any, Iterable, List, Optional, Sequence

from core.constraints import ContentConstraints
from pipeline.story_generator import StoryOutput, StoryBlueprint
from pipeline.trend_alignment import trend_alignment_score


# ── Scoring vocabulary ──────────────────────────────────────────────────────

STRONG_HOOK_TERMS = {
    "worst", "nobody", "never", "wrong", "dangerous", "hate", "weird",
    "missing", "fake", "real", "secret", "pattern", "text", "reply",
    "proof", "lied", "trap", "behind", "watch", "wait", "part",
}

# The animated-fruit lane is absurd comedy, so the dark-lane curiosity words
# above rarely appear in a good hook. These lane-specific words still create a
# clear curiosity gap ("an orange is stuck at the DMV") without loosening the
# vocabulary for the other categories.
FRUIT_HOOK_TERMS = {
    "banana", "orange", "apple", "grapes", "grape", "lemon", "pineapple",
    "union", "strike", "treadmill", "gym", "dmv", "manager", "boss",
    "forecast", "weather", "club", "bouncer", "juicer",
}

WEAK_OPENERS = (
    "today",
    "this is a story",
    "let me explain",
    "i want to talk",
    "in this video",
    "welcome back",
    "hello everyone",
)

SPECIFICITY_TERMS = {
    "text", "message", "timestamp", "screen", "photo", "door", "corner",
    "mirror", "voice", "window", "apartment", "thread", "comment",
    "name", "number", "typing", "bubble", "camera", "receipt",
}

EMOTIONAL_TERMS = {
    "realized", "noticed", "felt", "knew", "wrong", "afraid", "calm",
    "empty", "quiet", "alone", "defensive", "cost", "ruined", "hate",
    "argue", "truth", "trap", "broke", "quit", "proof",
}

COMMENT_TERMS = {
    "you", "would", "argue", "agree", "disagree", "tell me", "if this",
    "why", "what", "count", "rewatch", "watch", "comment",
}

ENDING_TERMS = {
    "you", "again", "still", "never", "proof", "point", "closer",
    "first", "last", "truth", "nothing", "happening", "answer",
}


# ── Audit dataclass ─────────────────────────────────────────────────────────

@dataclass
class ViralAudit:
    score: float
    grade: str
    subscores: dict[str, float]
    metrics: dict[str, Any]
    strengths: List[str]
    risks: List[str]
    recommendations: List[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ── Helpers ─────────────────────────────────────────────────────────────────

def split_sentences(text: str) -> List[str]:
    sentences = [
        item.strip()
        for item in re.split(r"(?<=[.!?])\s+", (text or "").strip())
        if item.strip()
    ]
    if not sentences and text:
        return [text.strip()]
    return sentences


def count_words(text: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", text or ""))


def _contains_any(text: str, terms: Iterable[str]) -> bool:
    lowered = (text or "").lower()
    return any(term in lowered for term in terms)


def grade_score(score: float) -> str:
    if score >= 88:
        return "A"
    if score >= 78:
        return "B"
    if score >= 68:
        return "C"
    if score >= 58:
        return "D"
    return "F"


# ── Scorers ─────────────────────────────────────────────────────────────────

def _score_declare(
    hook: str,
    first_sentence: str,
    constraints: ContentConstraints,
    risks: List[str],
    strengths: List[str],
    extra_terms: Iterable[str] = (),
) -> float:
    """
    Score the DECLARE stage — opening hook quality.  (max 15)
    Measures: word-count fit, weak-opener avoidance, strong terms, punctuation.
    """
    score = 0.0
    hook_words = count_words(hook)

    if 4 <= hook_words <= constraints.opening_hook_max_words:
        score += 4
        strengths.append("Opening hook is in the ideal 4–8 word range.")
    elif hook_words <= 10:
        score += 2
    else:
        risks.append("Opening hook is too long for the Shorts feed.")

    if not hook.lower().startswith(WEAK_OPENERS):
        score += 3
    else:
        risks.append("Hook starts with a weak intro pattern.")

    if _contains_any(hook, STRONG_HOOK_TERMS) or _contains_any(hook, extra_terms):
        score += 4
        strengths.append("Hook uses a strong curiosity or tension word.")
    else:
        risks.append("Hook may not create enough curiosity.")

    if hook.endswith(("?", "!", ".")):
        score += 2

    if count_words(first_sentence) <= 10:
        score += 2

    return min(score, 15.0)


def _score_blueprint_structure(
    blueprint: Optional[StoryBlueprint],
    risks: List[str],
    strengths: List[str],
) -> float:
    """
    Score six-stage completeness and progression arc.  (max 15)
    Checks: all stages present, unique content, escalation pattern.
    """
    if blueprint is None:
        risks.append("No blueprint data available for structural scoring.")
        return 0.0

    score = 0.0
    stage_texts = [t for _, t in blueprint.to_stage_list()]

    present = sum(1 for t in stage_texts if t.strip())
    if present >= 6:
        score += 4
        strengths.append("All 6 narrative stages are present.")
    elif present >= 5:
        score += 2
        risks.append("One narrative stage is missing or empty.")
    else:
        risks.append(f"Only {present}/6 narrative stages present.")

    unique = set(t.lower().strip() for t in stage_texts if t.strip())
    if len(unique) >= present and present >= 5:
        score += 3
        strengths.append("Each stage adds distinct narrative value.")
    else:
        risks.append("Some stages may be redundant.")

    wc = [count_words(t) for t in stage_texts]
    if any(wc[i] > wc[i - 1] + 1 for i in range(1, len(wc)) if wc[i - 1] > 0):
        score += 3
        strengths.append("Stages show escalation in depth and intensity.")
    else:
        risks.append("Stage progression may be flat.")

    if blueprint.emotional_hook_type:
        score += 2
        strengths.append(f"Emotional driver: {blueprint.emotional_hook_type}.")

    if blueprint.comment_bait:
        score += 2
        strengths.append("Explicit comment bait present in blueprint.")

    if blueprint.loop_trigger:
        score += 1

    return min(score, 15.0)


def _score_retention(
    text: str,
    sentences: Sequence[str],
    constraints: ContentConstraints,
    risks: List[str],
    strengths: List[str],
    duration: float = 0.0,
) -> float:
    """Score sentence pacing, escalation language, and beat structure.  (max 12)"""
    score = 0.0
    word_count = count_words(text)
    sentence_count = len(sentences)
    sentence_lengths = [count_words(s) for s in sentences] or [0]
    avg_sentence = sum(sentence_lengths) / max(len(sentence_lengths), 1)
    max_sentence = max(sentence_lengths)

    if constraints.min_word_count <= word_count <= min(constraints.max_word_count, 85):
        score += 3
        strengths.append("Length supports high average percentage viewed.")
    elif word_count <= constraints.max_word_count:
        score += 2
    else:
        risks.append("Script is too long for the Shorts strategy.")

    # Duration-aware pacing: spoken Shorts run ~2.2-3.2 words/sec. If the
    # script length and video duration disagree, the edit will drag or feel
    # rushed — penalize the mismatch so score reflects expected retention.
    if duration > 0:
        wps = word_count / duration
        if 2.0 <= wps <= 3.5:
            score += 1
            strengths.append("Word count matches video duration (good pacing).")
        elif wps > 4.5:
            risks.append("Too many words for the duration — audio may be rushed.")
        elif wps < 1.2:
            risks.append("Too few words for the duration — likely dead air.")

    if 6 <= sentence_count <= 10:
        score += 3
    elif 5 <= sentence_count <= 12:
        score += 1
        risks.append("Sentence count is not in the ideal 6–10 beat range.")
    else:
        risks.append("Story has too few or too many beats.")

    if avg_sentence <= 9:
        score += 2
        strengths.append("Spoken cadence is punchy.")
    elif avg_sentence <= 12:
        score += 1
    else:
        risks.append("Average sentence length slows the perceived pace.")

    if max_sentence <= 16:
        score += 1

    if _contains_any(text, ("then", "but", "until", "after that", "that is when")):
        score += 2
        strengths.append("Script has escalation language.")
    else:
        risks.append("Script may need a clearer escalation turn.")

    if sentences and _contains_any(sentences[-1], ENDING_TERMS):
        score += 1

    return min(score, 12.0)


def _score_specificity(
    text: str,
    blueprint: Optional[StoryBlueprint],
    risks: List[str],
    strengths: List[str],
) -> float:
    """Score concrete details, numbers, and specific terms.  (max 8)"""
    score = 0.0
    lowered = text.lower()

    if blueprint and blueprint.concrete_detail:
        score += 2
        strengths.append("Blueprint includes marked concrete detail.")

    matched = [t for t in SPECIFICITY_TERMS if t in lowered]
    score += min(len(matched) * 1.5, 3)
    if matched:
        strengths.append(f"Specific details: {', '.join(matched[:2])}.")
    else:
        risks.append("No concrete visual, object, or behavioral detail.")

    if re.search(r'\d|"|\'', text):
        score += 2
        strengths.append("Includes a number or quoted detail.")

    # NOTE: emotional terms are scored under emotional_engagement; counting
    # them again here would double-count and dilute the specificity signal.

    return min(score, 8.0)


def _score_emotional_engagement(
    text: str,
    blueprint: Optional[StoryBlueprint],
    risks: List[str],
    strengths: List[str],
) -> float:
    """Score emotional hook strength and relatability.  (max 15)"""
    score = 0.0
    lowered = text.lower()

    emotional_matches = sum(1 for t in EMOTIONAL_TERMS if t in lowered)
    score += min(emotional_matches * 2, 5)
    if emotional_matches >= 2:
        strengths.append("Strong emotional language.")
    else:
        risks.append("May lack emotional resonance.")

    if re.search(r'\b(you|your|we|our|everyone|nobody|someone)\b', lowered):
        score += 3
        strengths.append("Audience address boosts relatability.")
    else:
        risks.append("No direct audience address.")

    if _contains_any(text, ("but", "then", "until", "when", "except")):
        score += 3
        strengths.append("Contains emotional turn or contradiction.")

    if _contains_any(text, ("wrong", "truth", "real", "fake", "lied", "afraid")):
        score += 2

    if blueprint and blueprint.emotional_hook_type:
        score += 2
        strengths.append(f"Emotional hook identified: {blueprint.emotional_hook_type}.")
    else:
        risks.append("No clear emotional hook type.")

    return min(score, 15.0)


def _score_comment_bait(
    text: str,
    blueprint: Optional[StoryBlueprint],
    sentences: Sequence[str],
    risks: List[str],
    strengths: List[str],
) -> float:
    """Score comment-driving mechanics.  (max 12)"""
    score = 0.0

    if blueprint and blueprint.comment_bait:
        score += 3
        strengths.append("Blueprint includes dedicated comment bait.")
    else:
        risks.append("No dedicated comment bait in blueprint.")

    if _contains_any(text, COMMENT_TERMS):
        score += 3
        strengths.append("Script contains audience-address or debate triggers.")
    else:
        risks.append("Weak comment bait mechanics.")

    if "?" in text:
        score += 2

    if _contains_any(text, ("but", "wrong", "except", "until", "still", "too late")):
        score += 2

    ending = sentences[-1] if sentences else ""
    if ending and count_words(ending) <= 10:
        score += 2
        strengths.append("Ending is short and quotable.")

    return min(score, 12.0)


def _score_loop_rewatch(
    text: str,
    blueprint: Optional[StoryBlueprint],
    sentences: Sequence[str],
    risks: List[str],
    strengths: List[str],
) -> float:
    """Score rewatch and loop potential.  (max 13)"""
    score = 0.0
    lowered = text.lower()

    if blueprint and blueprint.loop_trigger:
        score += 3
        strengths.append("Blueprint has explicit loop trigger.")
    else:
        risks.append("No loop trigger identified.")

    ending = sentences[-1].lower() if sentences else ""
    if _contains_any(ending, ENDING_TERMS):
        score += 3
        strengths.append("Ending is loop-friendly.")
    else:
        risks.append("Ending may not create rewatch impulse.")

    if _contains_any(lowered, ("rewatch", "watch again", "look closer", "count", "replay", "second time")):
        score += 3
        strengths.append("Script contains rewatch triggers.")

    if len(sentences) >= 2:
        first_words = set(sentences[0].lower().split()[:3])
        last_words = set(sentences[-1].lower().split()[:3])
        if first_words and last_words and first_words != last_words:
            score += 2
            strengths.append("Ending reframes the opening hook.")

    if blueprint and blueprint.concrete_detail:
        score += 2

    return min(score, 13.0)


def _score_platform_fit(
    story: StoryOutput,
    constraints: ContentConstraints,
    risks: List[str],
    strengths: List[str],
) -> float:
    """Score duration, subtitle timing, and platform readiness.  (max 10)"""
    score = 0.0
    duration = float(getattr(story, "duration_seconds", 0.0) or 0.0)
    subtitles = getattr(story, "subtitle_script", []) or []

    if constraints.min_duration <= duration <= constraints.preferred_max_duration:
        score += 3
        strengths.append("Duration encourages completion.")
    elif duration <= constraints.max_duration:
        score += 2
        risks.append("Longer Shorts need stronger retention.")
    else:
        risks.append("Outside configured Shorts bounds.")

    if subtitles:
        first_end = float(subtitles[0][2])
        if first_end <= constraints.opening_hook_seconds:
            score += 2
        else:
            risks.append("First subtitle hook appears too late.")
        max_sub = max(float(e) - float(s) for _, s, e in subtitles)
        if max_sub <= 4.5:
            score += 2
        elif max_sub <= 6.5:
            score += 1
            risks.append("Some subtitle beats stay on screen too long.")
        else:
            risks.append("Subtitle pacing is too slow.")
    else:
        risks.append("No subtitle beats for retention checks.")

    if getattr(story, "content_category", None):
        score += 1
    if getattr(story, "music_mood", None):
        score += 1
    if getattr(story, "blueprint", None):
        score += 1

    return min(score, 10.0)


# ── Orchestrator ────────────────────────────────────────────────────────────

def score_story(
    story: StoryOutput,
    constraints: ContentConstraints,
    required_trend: str | None = None,
) -> ViralAudit:
    text = story.voice_script or ""
    sentences = split_sentences(text)
    hook = story.hook_line or (sentences[0] if sentences else "")
    blueprint: Optional[StoryBlueprint] = getattr(story, "blueprint", None)

    strengths: List[str] = []
    risks: List[str] = []

    is_fruit_lane = getattr(story, "content_category", "") == "fruit_animated"
    extra_hook_terms = FRUIT_HOOK_TERMS if is_fruit_lane else ()

    subscores = {
        "declare": _score_declare(
            hook,
            sentences[0] if sentences else hook,
            constraints,
            risks,
            strengths,
            extra_terms=extra_hook_terms,
        ),
        "blueprint_structure": _score_blueprint_structure(blueprint, risks, strengths),
        "retention": _score_retention(text, sentences, constraints, risks, strengths,
                                     float(getattr(story, "duration_seconds", 0.0) or 0.0)),
        "specificity": _score_specificity(text, blueprint, risks, strengths),
        "emotional_engagement": _score_emotional_engagement(text, blueprint, risks, strengths),
        "comment_bait": _score_comment_bait(text, blueprint, sentences, risks, strengths),
        "loop_rewatch": _score_loop_rewatch(text, blueprint, sentences, risks, strengths),
        "platform_fit": _score_platform_fit(story, constraints, risks, strengths),
    }
    score = round(sum(subscores.values()), 1)

    recommendations = []
    if subscores["declare"] < 10:
        recommendations.append("Rewrite the first sentence as a 4–8 word curiosity gap.")
    if subscores["blueprint_structure"] < 10:
        recommendations.append("Fill all 6 narrative stages with distinct content.")
    if subscores["retention"] < 8:
        recommendations.append("Shorten long sentences and add an escalation turn.")
    if subscores["specificity"] < 5:
        recommendations.append("Add one concrete detail: timestamp, quote, visible object, or behavior.")
    if subscores["emotional_engagement"] < 10:
        recommendations.append("Strengthen the emotional hook and add audience address.")
    if subscores["comment_bait"] < 8:
        recommendations.append("Add a debate-worthy contradiction or a direct question.")
    if subscores["loop_rewatch"] < 8:
        recommendations.append("End with a line that reframes the opening or demands a rewatch.")
    if subscores["platform_fit"] < 7:
        recommendations.append("Tighten subtitle timing and keep the Short under 30 seconds.")

    metrics = {
        "word_count": count_words(text),
        "sentence_count": len(sentences),
        "avg_sentence_words": round(
            sum(count_words(s) for s in sentences) / max(len(sentences), 1), 1,
        ),
        "duration_seconds": round(float(getattr(story, "duration_seconds", 0.0) or 0.0), 1),
        "hook_words": count_words(hook),
        "category": getattr(story, "content_category", "unknown"),
        "has_blueprint": blueprint is not None,
        "stages_present": sum(1 for _, t in blueprint.to_stage_list() if t.strip()) if blueprint else 0,
        "trend_alignment": round(trend_alignment_score(story, required_trend), 2),
    }

    return ViralAudit(
        score=score,
        grade=grade_score(score),
        subscores={k: round(v, 1) for k, v in subscores.items()},
        metrics=metrics,
        strengths=list(dict.fromkeys(strengths))[:8],
        risks=list(dict.fromkeys(risks))[:8],
        recommendations=list(dict.fromkeys(recommendations))[:6],
    )


# ── Candidate selection ─────────────────────────────────────────────────────

def select_best_story(
    candidates: Sequence[StoryOutput],
    constraints: ContentConstraints,
    required_trend: str | None = None,
) -> tuple[StoryOutput, ViralAudit, List[tuple[StoryOutput, ViralAudit]]]:
    if not candidates:
        raise ValueError("No story candidates were generated")

    scored = [
        (
            candidate,
            score_story(
                candidate,
                constraints,
                required_trend=(
                    str(getattr(candidate, "trend_topic", "") or "").strip()
                    or required_trend
                ),
            ),
        )
        for candidate in candidates
    ]
    scored.sort(
        key=lambda item: (
            float(item[1].metrics.get("trend_alignment", 1.0)),
            item[1].score,
        ),
        reverse=True,
    )
    best_story, best_audit = scored[0]
    return best_story, best_audit, scored


# ── Formatting ──────────────────────────────────────────────────────────────

def format_audit(audit: ViralAudit) -> str:
    lines = [
        f"Viral Score: {audit.score:.1f}/100 ({audit.grade})",
        "",
        "Subscores:",
    ]
    for key, value in audit.subscores.items():
        lines.append(f"- {key}: {value:.1f}")

    lines.extend(["", "Metrics:"])
    for key, value in audit.metrics.items():
        lines.append(f"- {key}: {value}")

    if audit.strengths:
        lines.extend(["", "Strengths:"])
        lines.extend(f"- {item}" for item in audit.strengths)

    if audit.risks:
        lines.extend(["", "Risks:"])
        lines.extend(f"- {item}" for item in audit.risks)

    if audit.recommendations:
        lines.extend(["", "Recommendations:"])
        lines.extend(f"- {item}" for item in audit.recommendations)

    return "\n".join(lines)
