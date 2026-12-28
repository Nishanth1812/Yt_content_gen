import json
from pathlib import Path

import pytest

from pipeline.claims import Claim, ClaimLedger, ClaimsNotApproved, claims_gate
from pipeline.qa.gates import GateContext, Status


def test_missing_source_or_approval_blocks(tmp_path):
    ledger = ClaimLedger([Claim("The launch happened in 2024", "", "")])
    ledger.write(tmp_path)
    with pytest.raises(ClaimsNotApproved):
        ledger.require_approved(tmp_path)
    result = claims_gate(GateContext("run", "sideplot", tmp_path, None, {}))
    assert result.status is Status.FAIL
    assert result.blocks_publish


def test_approved_ledger_passes(tmp_path):
    ledger = ClaimLedger([Claim("The launch happened in 2024", "https://example.test", "Launched in 2024")])
    ledger.write(tmp_path)
    ledger.approve(tmp_path)
    ledger.require_approved(tmp_path)
    result = claims_gate(GateContext("run", "sideplot", tmp_path, None, {}))
    assert result.status is Status.PASS
    assert not result.blocks_publish


def test_changed_claim_invalidates_approval(tmp_path):
    original = ClaimLedger([Claim("Launched in 2024", "https://example.test", "Launched in 2024")])
    original.write(tmp_path)
    original.approve(tmp_path)
    changed = ClaimLedger([Claim("Launched in 2025", "https://example.test", "Launched in 2025")])
    changed.write(tmp_path)
    with pytest.raises(ClaimsNotApproved):
        changed.require_approved(tmp_path)


def test_explicit_fiction_is_not_factual_verification(tmp_path):
    ledger = ClaimLedger([], fiction=True)
    ledger.write(tmp_path)
    ledger.require_approved(tmp_path)
    data = json.loads((tmp_path / "claims.json").read_text())
    assert data["fiction"] is True
    result = claims_gate(GateContext("run", "sideplot", tmp_path, None, {"fiction": True}))
    assert result.status is Status.PASS
    assert result.evidence["factual_verification"] is False
