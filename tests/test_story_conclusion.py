import json
import unittest
import importlib.util
from dataclasses import replace
from pathlib import Path
from unittest import mock

from core.archetypes import ARCHETYPES
from pipeline import story_engine
_spec = importlib.util.spec_from_file_location("story_engine_fixtures", Path(__file__).with_name("test_story_engine.py"))
_fixtures = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_fixtures)
_contract = _fixtures._contract


class StoryConclusionTests(unittest.TestCase):
    def contract(self, times):
        base = _contract()
        beats = tuple(replace(beat, target_seconds=seconds) for beat, seconds in zip(base.beats, times))
        return replace(base, beats=beats, narration=" ".join(beat.text for beat in beats))

    def test_late_payoff_is_reported_with_measured_seconds(self):
        result = story_engine.validate_contract(self.contract([1, 2, 3, 4, 6, 2]))
        error = next(error for error in result.errors if "payoff lands" in error)
        self.assertIn("16.0s", error)
        self.assertIn("15.3s", error)
        self.assertEqual(result.metrics["payoff_seconds"], 16.0)

    def test_early_payoff_passes_timing_gate(self):
        result = story_engine.validate_contract(self.contract([1, 2, 3, 1, 2, 2]))
        self.assertFalse(any("payoff lands" in error for error in result.errors))

    def test_over_twenty_seconds_is_not_gated(self):
        result = story_engine.validate_contract(self.contract([1, 4, 8, 12, 17, 3]))
        self.assertFalse(any("payoff lands" in error for error in result.errors))

    def test_missing_timings_is_not_gated(self):
        result = story_engine.validate_contract(self.contract([0, 0, 0, 0, 0, 0]))
        self.assertFalse(any("payoff lands" in error for error in result.errors))
        self.assertIsNone(result.metrics["payoff_seconds"])

    def test_three_quotes_each_tagged_said_stay_valid(self):
        base = _contract()
        beats = list(base.beats)
        beats[-1] = replace(
            beats[-1],
            text="The keeper said, 'One,' the clerk said, 'Two,' and I said, 'Three.'",
        )
        contract = replace(base, beats=tuple(beats), narration=" ".join(b.text for b in beats))
        result = story_engine.validate_contract(contract)
        self.assertTrue(result.passed, result.errors)
        self.assertFalse(any("speaker tags" in warning for warning in result.warnings))
        self.assertGreaterEqual(story_engine.score_contract(contract), 60.0)

    def test_candidates_run_concurrently_and_return_in_plan_order(self):
        calls = []
        def request(prompt, provider):
            calls.append(prompt)
            data = _contract().to_dict()
            data["hook_type"] = "invalid"
            return json.dumps(data)

        with mock.patch.object(story_engine, "_request_story", side_effect=request), \
             mock.patch.object(story_engine, "_read_cache", return_value=""), \
             mock.patch.object(story_engine, "_SEEN_CONCEPTS", []):
            candidates = story_engine.generate_candidates(ARCHETYPES[0], count=3)
        self.assertEqual(len(calls), 3)
        self.assertEqual([c.contract.hook_type for c in candidates], [p["hook_type"] for p in story_engine.build_candidate_plan((), 3)])


if __name__ == "__main__":
    unittest.main()
