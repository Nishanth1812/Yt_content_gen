import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.sideplot_runner import _prune_outputs


class PruneOutputsTest(unittest.TestCase):
    def _populate(self, work: Path):
        for name in ("master.mp4", "cover.jpg", "metadata.json", "qa_report.json", "captions.srt"):
            (work / name).write_text("x")
        (work / "audio").mkdir()

    def test_only_deliverables_remain(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SIDEPLOT_KEEP_REPORTS": ""}):
            work = Path(tmp)
            self._populate(work)
            _prune_outputs(work)
            self.assertEqual(sorted(p.name for p in work.iterdir()), ["cover.jpg", "master.mp4", "metadata.json"])

    def test_keep_reports_flag_keeps_everything(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"SIDEPLOT_KEEP_REPORTS": "1"}):
            work = Path(tmp)
            self._populate(work)
            _prune_outputs(work)
            self.assertEqual(len(list(work.iterdir())), 6)


if __name__ == "__main__":
    unittest.main()
