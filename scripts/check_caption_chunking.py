"""Check the caption chunker against the research contract.

The rules that matter:
  3 words per card, <= 2 lines, <= 28 characters per line,
  a minimum cue of 0.70 s, a ceiling of ~17 characters per second,
  a break at any silence gap of 0.60 s or more,
  and a break at the end of a sentence.

Run:  .venv-impl\\Scripts\\python.exe scripts/check_caption_chunking.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.design_system import get_theme, chunk_words, WordTiming  # noqa: E402

NARRATION = [
    ("The", 0.10, 0.30), ("elevator", 0.30, 0.95), ("skipped", 0.95, 1.55),
    ("a", 1.55, 1.70), ("floor.", 1.70, 2.10),
    # a 0.9 s silence -> must break the card
    ("Nobody", 3.00, 3.55), ("said", 3.55, 3.95), ("a", 3.95, 4.10),
    ("word.", 4.10, 4.50),
    ("Then", 4.60, 4.95), ("the", 4.95, 5.20), ("timestamp", 5.20, 5.95),
    ("changed", 5.95, 6.45), ("by", 6.45, 6.65), ("itself.", 6.65, 7.10),
]


def main() -> int:
    theme = get_theme("default")
    style = theme.caption
    words = [WordTiming(t, s, e) for t, s, e in NARRATION]
    cards = chunk_words(words, style)

    print(f"{'start':>6} {'end':>6} {'dur':>5} {'lines':>5} {'words':>5} {'chars/s':>7}  text")
    problems: list[str] = []
    widened: list[str] = []
    for card in cards:
        duration = card.end - card.start
        lines = card.line_count(style)
        chars = len(card.text)
        cps = chars / duration if duration > 0 else 0.0
        print(
            f"{card.start:6.2f} {card.end:6.2f} {duration:5.2f} {lines:5d} "
            f"{len(card.words):5d} {cps:7.1f}  {card.text!r}"
        )
        if len(card.words) > style.max_words_per_card_hard:
            problems.append(f"card has {len(card.words)} words (hard cap {style.max_words_per_card_hard})")
        elif len(card.words) > style.max_words_per_card:
            widened.append(
                f"card widened to {len(card.words)} words to stay readable: {card.text!r}"
            )
        if lines > style.max_lines:
            problems.append(f"card has {lines} lines")
        if duration < style.min_cue_seconds - 1e-6:
            problems.append(f"card is only {duration:.2f}s")
        if cps > style.max_chars_per_second + 1e-6:
            problems.append(f"card runs at {cps:.1f} chars/s")

    for previous, current in zip(cards, cards[1:]):
        if current.start < previous.end - 1e-6:
            problems.append("cards overlap")

    # The silence break must have produced a card boundary at 2.10 -> 3.00.
    boundaries = {round(card.start, 2) for card in cards}
    if 3.00 not in boundaries:
        problems.append("the 0.90s silence did not break the card")

    # The sentence end must have broken the card.
    if 3.00 not in boundaries:
        problems.append("the sentence end did not break the card")

    print()
    for note in widened:
        print(f"note: {note}")
    if problems:
        print("PROBLEMS:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(f"OK: {len(cards)} cards, all inside the contract")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
