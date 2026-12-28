"""
Title CTR Scoring and Selection for YouTube Shorts.

Provides data-driven title selection based on proven viral patterns:
- Strong hook word presence (counted per unique word)
- Optimal word count (4-8 words for Shorts)
- Open loop and concrete-noun rewards
- Penalties: over-length (>60 chars), duplicate words, ALL-CAPS shouting,
  emoji spam, and generic filler phrases
- ``select_best_title`` can additionally penalize a title that repeats the
  hook line verbatim (pass ``hook_line=``)
"""
import re
from typing import Tuple, Dict

# Titles never help CTR once YouTube clips them; hard cap for Shorts.
MAX_TITLE_LEN = 60

# Strong hook words that boost CTR (based on YouTube Shorts analytics)
STRONG_HOOK_WORDS = {
    "worst", "nobody", "never", "wrong", "dangerous", "hate", "weird",
    "missing", "fake", "real", "secret", "pattern", "text", "reply",
    "proof", "lied", "trap", "behind", "watch", "wait", "part",
    "shock", "truth", "exposed", "trick"
}

CURIOSITY_WORDS = {
    "what", "why", "how", "when", "who", "which",
    "discover", "reveal", "unlock", "decode"
}

EMOTIONAL_TRIGGERS = {
    "fear", "anger", "disgust", "surprise", "joy", "sadness"
}

# Weak phrases with no concrete payoff. A title that is *just* filler is
# penalized; specificity always outranks it.
GENERIC_TITLE_FILLERS = {
    "watch this twice",
    "this changes everything",
    "you won't believe this",
    "wait for it",
    "wait for the reveal",
    "this is insane",
    "the last line changes it",
    "watch the end twice",
    "part one",
}

# Words holding no concrete noun weight when hunting for specificity.
NON_CONCRETE_WORDS = {
    "this", "that", "these", "those", "with", "about", "after", "again",
    "twice", "watch", "wait", "look", "see", "said", "told", "part", "thing",
    "things", "stuff", "story", "content", "video", "people", "everyone",
    "somebody", "nobody", "something", "everything", "nothing",
    "have", "here", "there", "then", "when", "what", "why", "how", "who",
    "made", "make", "gets", "was", "were", "will", "would", "could", "should",
    "warning",
}

# Phrases/words that signal an unresolved open loop the viewer must watch to close.
OPEN_LOOP_HINTS = {
    "wait", "until", "before", "what", "why", "how", "who", "which", "when",
    "nobody", "everyone", "part", "last", "first", "end", "ending", "twice",
    "again", "watch", "next", "then", "noticed", "secret", "pov", "rewatch",
}

EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u2049\u203C\u2122\u2764\u2757]"
)


def _filler_key(title: str) -> str:
    """Normalize a title to compare against the generic-filler phrase bank."""
    return re.sub(r"[^a-z' ]", "", title.lower()).strip()


def score_title(title: str, category: str = "mystery", *, topic: str = "", opening: str = "") -> Dict[str, any]:
    """
    Score a YouTube Shorts title based on CTR-prediction factors.

    Rewards: strong hook words, question format, numbers/timestamps,
    curiosity words, emotional triggers, a concrete noun, and an open loop.
    Penalties: >60 chars, duplicate words, ALL-CAPS shouting beyond one word,
    emoji, empty filler phrases with no concrete noun.

    Returns dict with scores and recommendations.
    """
    if not title or not title.strip():
        return {
            "score": 0,
            "strong_hook_words": 0,
            "word_count": 0,
            "is_question": False,
            "has_number": False,
            "curiosity_gap": 0,
            "emotional_triggers": 0,
            "category": category,
            "score_basis": "uncalibrated heuristic",
            "measured_factors": {},
            "recommendations": ["Title is empty or missing"]
        }

    title_clean = title.strip()
    words = re.findall(r"\b[\w'-]+\b", title_clean.lower())
    unique_words = set(words)
    word_count = len(words)

    # Reward factor: concrete noun (a specific, non-generic word)
    concrete_words = [w for w in unique_words if len(w) >= 4 and w not in NON_CONCRETE_WORDS]
    open_loop = bool(title_clean.endswith("...") or (unique_words & OPEN_LOOP_HINTS))

    # Penalty factors
    dup_words = word_count - len(unique_words)
    length_penalty = 3 * max(0, len(title_clean) - MAX_TITLE_LEN)
    caps_words = [w for w in re.findall(r"[A-Za-z]{3,}", title_clean) if w.isupper()]
    caps_penalty = 6 * max(0, len(caps_words) - 1)  # one shouted word allowed
    emoji_penalty = 25 if EMOJI_RE.search(title_clean) else 0
    filler_penalty = 12 if _filler_key(title_clean) in GENERIC_TITLE_FILLERS else 0
    vague_penalty = 0 if concrete_words else 8

    # Factor 1: Strong hook word presence (unique words only, so spamming a
    # word cannot farm the cap)
    strong_hook_matches = sorted(w for w in unique_words if w in STRONG_HOOK_WORDS)
    strong_hook_score = min(len(strong_hook_matches) * 15, 45)  # Max 45 points

    # Factor 2: Question format
    is_question = title_clean.rstrip().endswith("?")
    question_bonus = 20 if is_question else 0

    # Factor 3: Number inclusion (specific time/number = CTR boost)
    has_number = bool(re.search(r'\d', title_clean))
    number_bonus = 15 if has_number else 0

    # Factor 4: Curiosity gap words
    curiosity_matches = [w for w in unique_words if w in CURIOSITY_WORDS]
    curiosity_score = min(len(curiosity_matches) * 10, 20)

    # Factor 5: Emotional triggers
    emotional_matches = [w for w in unique_words if w in EMOTIONAL_TRIGGERS]
    emotional_score = min(len(emotional_matches) * 5, 15)

    # Factor 6: Category-specific optimization
    category_bonus = _get_category_bonus(category, words)

    # Reward bonuses
    concrete_bonus = 4 if concrete_words else 0
    open_loop_bonus = 8 if open_loop else 0

    # Topic/opening fit is an explicit, inspectable adjustment, not an inferred CTR prediction.
    fit_tokens = {w for w in re.findall(r"[a-z0-9]+", f"{topic} {opening}".lower()) if len(w) > 3}
    title_tokens = set(words)
    fit_score = round(20 * len(title_tokens & fit_tokens) / max(1, len(title_tokens)), 1) if topic or opening else 0.0
    total_score = (
        strong_hook_score + question_bonus + number_bonus + curiosity_score
        + emotional_score + category_bonus + concrete_bonus + open_loop_bonus + fit_score
    ) - (length_penalty + 5 * dup_words + caps_penalty + emoji_penalty
         + filler_penalty + vague_penalty)
    total_score = max(0, min(total_score, 100))

    # Generate recommendations
    recommendations = []
    if word_count < 4:
        recommendations.append("Title too short - aim for 4-8 words for YouTube Shorts")
    elif word_count > 8:
        recommendations.append("Title too long - Shorts perform better with 4-8 words")

    if len(title_clean) > MAX_TITLE_LEN:
        recommendations.append("Title over 60 chars - YouTube will clip it")

    if dup_words:
        recommendations.append("Duplicate words lower CTR - remove repeats")

    if caps_penalty:
        recommendations.append("Too many ALL-CAPS words - keep to one at most")

    if emoji_penalty:
        recommendations.append("Emoji in titles read as spam - remove them")

    if filler_penalty:
        recommendations.append("Generic filler title - add a concrete noun or detail")

    if not is_question:
        recommendations.append("Consider adding '?' at end for CTR boost")

    if not has_number:
        recommendations.append("Consider adding a number or timestamp")

    if not strong_hook_matches:
        recommendations.append("Add a strong hook word (worst, nobody, never, secret, pattern)")

    if is_question and strong_hook_matches:
        recommendations.append("Excellent: Question + strong hook word = high CTR")

    return {
        "score": round(total_score, 1),
        "strong_hook_words": len(strong_hook_matches),
        "word_count": word_count,
        "is_question": is_question,
        "has_number": has_number,
        "curiosity_gap": curiosity_score,
        "emotional_triggers": emotional_score,
        "category": category,
        "score_basis": "uncalibrated heuristic",
        "measured_factors": {"hook_words": len(strong_hook_matches), "question": is_question, "number": has_number, "curiosity": curiosity_score, "emotional": emotional_score, "category_bonus": category_bonus, "concrete_noun": bool(concrete_words), "open_loop": open_loop, "penalties": length_penalty + 5 * dup_words + caps_penalty + emoji_penalty + filler_penalty + vague_penalty, "topic_opening_fit": fit_score},
        "has_concrete_noun": bool(concrete_words),
        "has_open_loop": open_loop,
        "recommendations": recommendations
    }


def _get_category_bonus(category: str, words: list[str]) -> int:
    """Get category-specific bonus points."""
    bonuses = {
        "mystery": 10 if any(w in STRONG_HOOK_WORDS for w in words) else 0,
        "shock": 15 if any(w in {"worst", "never", "wrong", "shock"} for w in words) else 0,
        "controversy": 10 if any(w in {"hate", "unpopular", "nobody"} for w in words) else 0,
        "motivation": 5 if any(w in {"win", "success", "achieve"} for w in words) else 0,
        "default": 0,
    }
    return bonuses.get(category, bonuses["default"])


def _hook_repeat_penalty(score_data: dict, title: str, hook_line: str) -> dict:
    """Apply the verbatim-hook-repeat penalty to a (copied) score dict."""
    if hook_line and title.strip().lower() == hook_line.strip().lower():
        score_data["score"] = max(0.0, score_data["score"] - 6)
        score_data["recommendations"] = list(score_data["recommendations"]) + [
            "Repeats the hook line verbatim - rewrite it for the title"
        ]
    return score_data


def select_best_title(
    titles: list[str],
    category: str = "mystery",
    hook_line: str = "",
    *,
    topic: str = "",
    opening: str = "",
) -> Tuple[str, dict]:
    """
    Select the best title from a list based on CTR scoring.

    Args:
        titles: List of title candidates
        category: Story category for optimization
        hook_line: Optional hook the video opens with; a candidate repeating
            it verbatim is penalized so the title adds something new
        topic, opening: grounding for the topic/opening fit score; ``opening``
            defaults to ``hook_line`` so callers that pass a hook are grounded.

    Returns:
        (best_title, full_score_dict_for_best_title)
    """
    opening = opening or hook_line
    fit = {"topic": topic, "opening": opening}
    if not titles:
        return "Watch this twice", score_title("Watch this twice", category, **fit)

    if len(titles) == 1:
        return titles[0], score_title(titles[0], category, **fit)

    # Score all titles
    scores: list[tuple[str, dict]] = []
    for title in titles:
        score_data = dict(score_title(title, category, **fit))
        _hook_repeat_penalty(score_data, title, hook_line)
        scores.append((title, score_data))

    # Sort by score (descending)
    scores.sort(key=lambda x: x[1]["score"], reverse=True)

    best_title = scores[0][0]
    best_score_data = scores[0][1]  # Full dict

    return best_title, best_score_data


def generate_ctr_optimized_titles(
    hook_line: str,
    category: str,
    existing_titles: list[str] = None,
    topic: str = "",
) -> dict[str, any]:
    """
    Generate CTR-optimized title candidates from a hook line.

    Creates multiple title variations and scores them.

    Returns dict with:
    - best_title: The highest-scoring title
    - all_titles: List of (title, score) tuples
    - score_distribution: Score breakdown
    - recommendations: Optimization tips
    """
    # Build title candidates from hook line
    candidates = []

    # Original hook line
    if hook_line:
        candidates.append(hook_line.rstrip(".!?"))

    # Question format
    if hook_line:
        candidates.append(hook_line.rstrip(".!?") + "?" if not hook_line.rstrip(".!?").endswith("?") else hook_line.rstrip(".?"))

    # Number-prefix format
    if hook_line:
        numbers = re.findall(r'\d+', hook_line)
        if numbers:
            candidates.append(f"At {numbers[0]}: {hook_line}")

    # Curiosity-gap format
    if hook_line:
        candidates.append(f"The part you missed: {hook_line}")
        candidates.append(f"Wait for the reveal: {hook_line}")

    # Category-specific patterns
    category_patterns = {
        "mystery": ["The clue changes everything", "Wait for the last 5 seconds"],
        "shock": ["This should not be possible", "Wait for the reveal"],
        "controversy": ["People hate hearing this", "This opinion costs followers"],
        "motivation": ["This is where people quit", "The hard part comes first"],
    }

    patterns = category_patterns.get(category, ["Watch this twice"])
    for pattern in patterns:
        if hook_line:
            candidates.append(f"{pattern} - {hook_line}")
        else:
            candidates.append(pattern)

    # Deduplicate while preserving order
    seen = set()
    unique_candidates = []
    for c in candidates:
        key = c.lower().strip()
        if key not in seen and len(key) > 3:
            seen.add(key)
            unique_candidates.append(c)

    # Select best
    if unique_candidates:
        best_title, score_data = select_best_title(unique_candidates, category, hook_line=hook_line, topic=topic)
    else:
        best_title = "Watch this twice"
        score_data = score_title(best_title, category, topic=topic, opening=hook_line)

    # Build response
    all_titled = [(t, score_title(t, category, topic=topic, opening=hook_line)["score"]) for t in unique_candidates[:5]]
    all_titled.sort(key=lambda x: x[1], reverse=True)

    return {
        "best_title": best_title,
        "all_titles": all_titled,
        "score_distribution": score_data,
        "recommendations": score_data.get("recommendations", []),
        "category": category
    }


# Convenience function
def get_ctr_score(title: str, category: str = "mystery", *, topic: str = "", opening: str = "") -> int:
    """Quick CTR score extraction."""
    return score_title(title, category, topic=topic, opening=opening)["score"]
