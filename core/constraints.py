from dataclasses import dataclass


@dataclass(frozen=True)
class ContentConstraints:
    min_word_count: int = 30
    max_word_count: int = 60
    min_duration: int = 15
    max_duration: int = 60
    opening_hook_seconds: float = 1.5
    opening_hook_max_words: int = 8
    language_style: str = "hook_first"
    mystery_limit: int = 2
    ending_rule: str = "strong_reframe_or_twist"
    minimum_viral_score: float = 68.0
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
