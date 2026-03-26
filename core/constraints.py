from dataclasses import dataclass


@dataclass(frozen=True)
class ContentConstraints:
    min_word_count: int = 45
    max_word_count: int = 95
    min_duration: int = 15
    max_duration: int = 60
    opening_hook_seconds: float = 3.0
    opening_hook_max_words: int = 8
    language_style: str = "hook_first"
    mystery_limit: int = 2
    ending_rule: str = "strong_reframe_or_twist"
    banned_elements: tuple = (
        "this is a story about",
        "like and subscribe before",
        "nothing happened",
        "in conclusion",
        "let me explain",
        "boring",
    )


CONSTRAINTS = ContentConstraints()
