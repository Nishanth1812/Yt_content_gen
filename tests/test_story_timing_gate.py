from pathlib import Path

from pipeline.qa.gates import GateContext, Status
from pipeline.story_timing_gate import first_two_seconds_gate


def context(extra):
    return GateContext("run", "sideplot", Path("."), None, extra)


def test_measured_aligned_hook_and_anomaly_pass():
    result = first_two_seconds_gate(context({"hook_start_s": 0.0, "anomaly_start_s": 2.0, "anomaly_description": "A clock jumps backward", "alignment": {"aligned": True}}))
    assert result.status == Status.PASS


def test_missing_or_late_evidence_blocks():
    for extra in ({}, {"hook_start_s": 0, "anomaly_start_s": 2.01, "anomaly_description": "clock", "alignment": {"aligned": True}}, {"hook_start_s": 0, "anomaly_start_s": 1, "alignment": {"aligned": True}}):
        result = first_two_seconds_gate(context(extra))
        assert result.status in (Status.FAIL, Status.ERROR)
        assert result.blocks_publish


def test_late_hook_and_missing_alignment_block():
    for extra in (
        {"hook_start_s": 2.01, "anomaly_start_s": 1, "anomaly_description": "clock", "alignment": {"aligned": True}},
        {"hook_start_s": 0, "anomaly_start_s": 1, "anomaly_description": "clock"},
    ):
        result = first_two_seconds_gate(context(extra))
        assert result.status in (Status.FAIL, Status.ERROR)
        assert result.blocks_publish


def test_malformed_or_negative_timing_blocks():
    for hook, anomaly in (("0", 1), (-0.1, 1), (0, float("nan")), (0, float("inf"))):
        result = first_two_seconds_gate(context({
            "hook_start_s": hook,
            "anomaly_start_s": anomaly,
            "anomaly_description": "A clock jumps backward",
            "alignment": {"aligned": True},
        }))
        assert result.status in (Status.FAIL, Status.ERROR)
        assert result.blocks_publish
