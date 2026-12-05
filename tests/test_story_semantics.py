import json
from pathlib import Path

import pytest

from pipeline.topic_check import JudgeConfigurationError, topic_matches
from pipeline.title_ctr import score_title


def test_semantic_judge_threshold_is_inclusive():
    assert not topic_matches("a lost dog", "a found puppy", judge=lambda *_: 0.59)
    assert topic_matches("a lost dog", "a found puppy", judge=lambda *_: 0.6)


def test_semantic_judge_rejects_word_overlap_and_accepts_paraphrase():
    assert not topic_matches("apple gym workout", "apple pie recipe", judge=lambda *_: 0.1)
    assert topic_matches("a dog finds its way home", "a lost puppy returns to its family", judge=lambda *_: 0.85)


def test_missing_judge_fails_closed():
    with pytest.raises(JudgeConfigurationError, match="judge"):
        topic_matches("topic", "candidate")


def test_golden_score_fit_dominates_sensational_title():
    fixture = json.loads((Path(__file__).parent / "fixtures/story_score_golden.json").read_text())
    faithful = score_title(fixture["faithful_title"], category="default", topic="lost dog returns home", opening=fixture["faithful_opening"])
    sensational = score_title(fixture["sensational_title"], category="default", topic="lost dog returns home", opening=fixture["sensational_opening"])
    assert faithful["measured_factors"]["topic_opening_fit"] > sensational["measured_factors"]["topic_opening_fit"]
    assert faithful["score_basis"] == "uncalibrated heuristic"
    assert "measured_factors" in faithful
