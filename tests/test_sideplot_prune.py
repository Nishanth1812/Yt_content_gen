import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.sideplot_runner import KEPT_OUTPUTS, _prune_outputs


class PruneOutputsTest(unittest.TestCase):
    def _populate(self, work: Path):
        # The full review record plus the large intermediates.
        for name in KEPT_OUTPUTS:
            (work / name).write_text("x")
        for name in ("preview.mp4", "instagram_reel.mp4", "youtube_short.mp4"):
            (work / name).write_text("x")
        (work / "audio").mkdir()

    def test_review_record_survives_and_intermediates_are_dropped(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SIDEPLOT_KEEP_REPORTS": ""}):
            work = Path(tmp)
            self._populate(work)
            _prune_outputs(work)
            remaining = {p.name for p in work.iterdir()}
            # Review reports and captions stay in the work directory.
            self.assertTrue(KEPT_OUTPUTS.issubset(remaining))
            # Large intermediates are removed.
            for name in ("preview.mp4", "instagram_reel.mp4", "youtube_short.mp4", "audio"):
                self.assertNotIn(name, remaining)

    def test_keep_reports_flag_keeps_everything(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SIDEPLOT_KEEP_REPORTS": "1"}):
            work = Path(tmp)
            self._populate(work)
            before = {p.name for p in work.iterdir()}
            _prune_outputs(work)
            self.assertEqual({p.name for p in work.iterdir()}, before)


if __name__ == "__main__":
    unittest.main()