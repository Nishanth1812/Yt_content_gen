from pathlib import Path

import pytest

from pipeline.clipnova.qa import NarrationOverrunError, narration_fits_edit
from pipeline.qa.gates import GateContext, Status


def context(extra):
    return GateContext("run", "clipnova", Path("."), Path("clip.mp4"), extra)


def test_narration_overrun_blocks_publish():
    result = narration_fits_edit(context({"narration_duration_ms": 5100, "edit_duration_ms": 5000}))
    assert result.status == Status.FAIL
    assert result.gate_id == "narration_fits_edit"
    assert result.blocks_publish is True
    with pytest.raises(NarrationOverrunError):
        narration_fits_edit(context({"narration_duration_ms": 5100, "edit_duration_ms": 5000, "raise_on_overrun": True}))


def test_explicit_extension_within_limit_passes_and_over_limit_fails():
    within = narration_fits_edit(context({"narration_duration_ms": 5100, "edit_duration_ms": 5000,
                                         "extension_ms": 200, "timeline_duration_ms": 5200,
                                         "max_duration_ms": 6000}))
    assert within.status == Status.PASS
    beyond = narration_fits_edit(context({"narration_duration_ms": 6100, "edit_duration_ms": 5000,
                                          "extension_ms": 1200, "timeline_duration_ms": 6200,
                                          "max_duration_ms": 6000}))
    assert beyond.status == Status.FAIL
    assert beyond.blocks_publish


def test_missing_measurements_are_blocking_error():
    result = narration_fits_edit(context({}))
    assert result.status == Status.ERROR
    assert result.blocks_publish
