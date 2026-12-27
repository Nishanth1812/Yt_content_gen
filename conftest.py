"""Shared pytest collection policies."""
import shutil

import pytest


def pytest_collection_modifyitems(items):
    if shutil.which("ffmpeg") is None:
        skip = pytest.mark.skip(reason="ffmpeg executable is not available on PATH")
        for item in items:
            if item.get_closest_marker("ffmpeg"):
                item.add_marker(skip)


@pytest.fixture(autouse=True)
def _isolated_topic_ledger(tmp_path, monkeypatch):
    """Runs under test must never read or write the real output/state/topic_ledger.json."""
    monkeypatch.setenv("TOPIC_LEDGER_PATH", str(tmp_path / "topic_ledger.json"))
