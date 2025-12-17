from dataclasses import dataclass


@dataclass(frozen=True)
class ContentConstraints:
    max_word_count: int = 80
    language_style: str = "cryptic"
    mystery_limit: int = 1
    ending_rule: str = "abrupt_unresolved"
    banned_elements: tuple = (
        "jumpscare",
        "exposition",
        "happy ending",
        "gore",
        "explanation",
        "resolution",
        "closure",
    )


CONSTRAINTS = ContentConstraints()
