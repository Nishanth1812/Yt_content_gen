from pathlib import Path

import pytest

from pipeline.claims import Claim, ClaimLedger, claims_gate
from pipeline.qa.gates import (
    GateContext,
    PublishBlocked,
    finalize_qa_report,
    require_publishable,
    run_gates,
)
from pipeline.story_timing_gate import first_two_seconds_gate


def test_claims_gate_blocks_unapproved_claim(tmp_path):
    ClaimLedger([Claim("A factual claim", "https://example.test", "Source quote")]).write(tmp_path)
    ctx = GateContext("run", "clipnova", tmp_path, None, {})
    report = run_gates([("claims", claims_gate)], ctx)
    finalize_qa_report(report, tmp_path)
    with pytest.raises(PublishBlocked):
        require_publishable(tmp_path)


def test_missing_timing_evidence_blocks(tmp_path):
    ctx = GateContext("run", "clipnova", tmp_path, None, {})
    report = run_gates([("story_timing", first_two_seconds_gate)], ctx)
    finalize_qa_report(report, tmp_path)
    with pytest.raises(PublishBlocked):
        require_publishable(tmp_path)


def test_approved_claims_and_timed_evidence_publish(tmp_path):
    ledger = ClaimLedger([Claim("A factual claim", "https://example.test", "Source quote")])
    ledger.write(tmp_path)
    ledger.approve(tmp_path)
    ctx = GateContext("run", "clipnova", tmp_path, None, {
        "hook_start_s": 0.0,
        "anomaly_start_s": 1.5,
        "anomaly_description": "A clock jumps backward",
        "alignment": {"aligned": True},
    })
    report = run_gates(
        [("claims", claims_gate), ("story_timing", first_two_seconds_gate)], ctx
    )
    finalize_qa_report(report, tmp_path)
    published = require_publishable(tmp_path)
    assert not published.blocks_publish


def test_default_gate_list_includes_p4_gates():
    from pipeline.qa.gates import p4_story_gates

    gate_ids = {gate_id for gate_id, _ in p4_story_gates()}
    assert {"claims", "story_timing"} <= gate_ids
