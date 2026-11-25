"""Phase 1: explicit opt-in mode dispatch (legacy is the fail-safe default)."""

import unittest
from unittest.mock import patch

from intelligence.mode import (
    AGENTIC_MODE,
    LEGACY_MODE,
    agentic_mode_enabled,
    mode_gate,
    resolve_mode,
)


class TestIntelligenceMode(unittest.TestCase):
    def test_legacy_is_the_default_when_unset(self):
        with patch.dict("os.environ", {}, clear=False):
            import os

            os.environ.pop("SIDEPLOT_MODE", None)
            self.assertEqual(resolve_mode(), LEGACY_MODE)
            self.assertFalse(agentic_mode_enabled())

    def test_agentic_is_explicit_opt_in(self):
        with patch.dict("os.environ", {"SIDEPLOT_MODE": "agentic"}):
            self.assertEqual(resolve_mode(), AGENTIC_MODE)
            self.assertTrue(agentic_mode_enabled())

    def test_invalid_and_empty_values_fail_safe_to_legacy(self):
        for value in ("", "  ", "LOGACY", "supervisor", "shadow"):
            with self.subTest(value=value), patch.dict(
                "os.environ", {"SIDEPLOT_MODE": value}
            ):
                self.assertEqual(resolve_mode(), LEGACY_MODE)
                self.assertFalse(agentic_mode_enabled())

    def test_mode_gate_is_consumed_by_the_new_workflow(self):
        with patch.dict("os.environ", {"SIDEPLOT_MODE": "agentic"}):
            self.assertEqual(mode_gate(), AGENTIC_MODE)
        with patch.dict("os.environ", {}, clear=False):
            import os

            os.environ.pop("SIDEPLOT_MODE", None)
            self.assertEqual(mode_gate(), LEGACY_MODE)


if __name__ == "__main__":
    unittest.main()
