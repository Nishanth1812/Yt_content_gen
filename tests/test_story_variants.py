import random

import pytest

from pipeline.dynamic_story_generator import FRUIT_ARCHETYPE_BANKS, _build_beats
from pipeline.variant_history import choose_variant


def test_identical_seeds_reproduce_non_fruit_and_fruit_beats():
    assert [b.text for b in _build_beats("mystery", seed=12)] == [
        b.text for b in _build_beats("mystery", seed=12)
    ]
    for name in FRUIT_ARCHETYPE_BANKS:
        assert [b.text for b in _build_beats("fruit_animated", seed=12, archetype_name=name)] == [
            b.text for b in _build_beats("fruit_animated", seed=12, archetype_name=name)
        ]


def test_batch_variants_do_not_repeat_when_alternatives_exist():
    rng = random.Random(3)
    candidates = ["a", "b", "c"]
    first = choose_variant("mystery", candidates, [], [], rng)
    second = choose_variant("mystery", candidates, [], [first], rng)
    assert second != first


def test_persisted_recent_ids_are_avoided():
    assert choose_variant("mystery", ["a", "b"], ["a"], [], random.Random(1)) == "b"


def test_exhausted_choices_raise_visible_error():
    with pytest.raises(ValueError, match="No available variants"):
        choose_variant("mystery", ["a"], ["a"], [], random.Random(1))


def test_fruit_archetypes_keep_their_own_banks():
    assert len(FRUIT_ARCHETYPE_BANKS) >= 2
    banks = list(FRUIT_ARCHETYPE_BANKS.values())
    assert all(banks[i] is not banks[j] for i in range(len(banks)) for j in range(i + 1, len(banks)))
