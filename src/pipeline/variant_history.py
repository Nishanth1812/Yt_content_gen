"""Deterministic selection of story variants with caller supplied history."""

import random
from collections.abc import Sequence


def choose_variant(
    archetype: str,
    candidates: Sequence[str],
    recent: Sequence[str],
    batch: Sequence[str],
    rng: random.Random,
) -> str:
    """Choose a candidate not used recently or in the current batch.

    History is passed by the caller so it can be persisted alongside its run.
    Candidate values are variant IDs as well as the selected authored text.
    """
    available = [candidate for candidate in candidates if candidate not in recent and candidate not in batch]
    if not available:
        raise ValueError(f"No available variants for archetype {archetype!r}")
    return rng.choice(available)
