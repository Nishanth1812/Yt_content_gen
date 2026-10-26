import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ContentConstraints:
    min_word_count: int = 30
    max_word_count: int = 72
    min_duration: int = 15
    max_duration: int = 30
    opening_hook_seconds: float = 1.5
    opening_hook_max_words: int = 7
    language_style: str = "hook_first"
    mystery_limit: int = 2
    ending_rule: str = "strong_reframe_or_twist"
    minimum_viral_score: float = 72.0
    preferred_max_duration: float = 28.0

    # Six-stage formula constraints
    require_blueprint: bool = True
    min_stages_present: int = 5
    require_concrete_detail: bool = True
    require_comment_bait: bool = True
    require_loop_trigger: bool = False
    min_emotional_hook_score: float = 5.0
    min_reveal_score: float = 5.0

    banned_elements: tuple = (
        "this is a story about",
        "like and subscribe before",
        "nothing happened",
        "in conclusion",
        "let me explain",
        "boring",
        "and that was it",
        "that is the end",
        "happily ever after",
        "the end",
    )


CONSTRAINTS = ContentConstraints()


# ── Animated-fruit lane coherence ───────────────────────────────────────────
# The animated-fruit lane stars exactly one fruit per archetype. A script that
# mentions a different fruit (or none at all) reads as a broken, stitched
# together story, so the mapping below is the single source of truth for the
# coherence gate used by the story generators and the content validator.

FRUIT_ARCHETYPE_FRUITS: dict[str, str] = {
    "Banana HR": "banana",
    "Orange DMV": "orange",
    "Apple Gym": "apple",
    "Grapes Union": "grapes",
    "Lemon Weather": "lemon",
    "Pineapple Bouncer": "pineapple",
}

# Word-boundary patterns so "pineapple" is never read as an "apple".
FRUIT_TERM_PATTERNS: dict[str, str] = {
    "banana": r"bananas?",
    "orange": r"oranges?",
    "apple": r"apples?",
    "grapes": r"grapes?",
    "lemon": r"lemons?",
    "pineapple": r"pineapples?",
}

# 'orange' doubles as a colour word. An 'orange'/'orances' match is ignored as
# the fruit when it is clearly colour usage: a colour noun right after it, or a
# colour adjective right before it.
_ORANGE_COLOUR_NEXT = {
    "sunset", "sunrise", "glow", "light", "lights", "sky", "hue", "tint",
    "color", "colour", "flame", "flames", "haze", "dusk", "dawn",
}
_ORANGE_COLOUR_PREV = {
    "bright", "burnt", "deep", "warm", "glowing", "fiery", "neon",
}


def fruits_mentioned(text: str) -> set[str]:
    """Return the six lane fruits explicitly named in ``text``."""
    lowered = (text or "").lower()
    found: set[str] = set()
    for fruit, pattern in FRUIT_TERM_PATTERNS.items():
        if fruit != "orange":
            if re.search(rf"\b{pattern}\b", lowered):
                found.add(fruit)
            continue
        # 'orange' is ambiguous (fruit vs colour); count it only when at least
        # one occurrence is clearly the fruit, not a colour word.
        words = re.findall(r"\b\w+\b", lowered)
        for i, word in enumerate(words):
            if word not in ("orange", "oranges"):
                continue
            prev = words[i - 1] if i > 0 else ""
            nxt = words[i + 1] if i + 1 < len(words) else ""
            if prev in _ORANGE_COLOUR_PREV or nxt in _ORANGE_COLOUR_NEXT:
                continue
            found.add("orange")
            break
    return found


def fruit_coherence_issue(archetype_name: str, text: str) -> str | None:
    """Describe why ``text`` is incoherent for a fruit archetype, or None.

    Returns None for archetypes that are not part of the animated-fruit lane so
    callers can apply this unconditionally.
    """
    expected = FRUIT_ARCHETYPE_FRUITS.get(archetype_name)
    if not expected:
        return None

    mentioned = fruits_mentioned(text)
    if expected not in mentioned:
        return f"Script does not mention the {expected} character"
    others = sorted(mentioned - {expected})
    if others:
        return f"Script mentions other fruit characters: {', '.join(others)}"
    return None
