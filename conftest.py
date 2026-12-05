"""Shared pytest collection policies."""
import shutil

import pytest


def pytest_collection_modifyitems(items):
    if shutil.which("ffmpeg") is None:
        skip = pytest.mark.skip(reason="ffmpeg executable is not available on PATH")
        for item in items:
            if item.get_closest_marker("ffmpeg"):
                item.add_marker(skip)
