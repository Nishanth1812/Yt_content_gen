"""Evidence ledger and fail-closed publication gate for factual claims."""

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from pipeline.qa.gates import GateContext, GateResult, Status


class ClaimsNotApproved(Exception):
    """Raised when factual claims lack readable evidence or matching approval."""


@dataclass(frozen=True)
class Claim:
    text: str
    source_url: str
    quote: str


@dataclass
class ClaimLedger:
    claims: list[Claim]
    fiction: bool = False

    def _canonical(self) -> bytes:
        payload = {
            "claims": [asdict(claim) for claim in self.claims],
            "fiction": self.fiction,
        }
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def fingerprint(self) -> str:
        return hashlib.sha256(self._canonical()).hexdigest()

    def write(self, run_dir: Path) -> None:
        directory = Path(run_dir)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "claims.json").write_bytes(self._canonical())

    def approve(self, run_dir: Path) -> None:
        """Record explicit owner approval for this exact ledger fingerprint."""
        (Path(run_dir) / "claims_approval.json").write_text(
            json.dumps({"approved_fingerprint": self.fingerprint()}, sort_keys=True),
            encoding="utf-8",
        )

    @classmethod
    def require_approved(cls, run_dir: Path) -> None:
        try:
            ledger_data = json.loads((Path(run_dir) / "claims.json").read_text(encoding="utf-8"))
            claims = ledger_data["claims"]
            fiction = ledger_data.get("fiction", False)
            if not isinstance(claims, list) or not isinstance(fiction, bool):
                raise ValueError("invalid claims ledger")
            ledger = cls([Claim(**claim) for claim in claims], fiction)
            if fiction:
                return
            if not claims:
                raise ValueError("factual ledger is empty")
            if any(not claim.text.strip() or not claim.source_url.strip() or not claim.quote.strip() for claim in ledger.claims):
                raise ValueError("claim evidence is incomplete")
            approval = json.loads((Path(run_dir) / "claims_approval.json").read_text(encoding="utf-8"))
            if approval.get("approved_fingerprint") != ledger.fingerprint():
                raise ValueError("approval does not match current claims")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise ClaimsNotApproved(f"claims missing evidence or matching owner approval: {exc}") from exc


def claims_gate(ctx: GateContext) -> GateResult:
    evidence: dict[str, Any] = {"run_dir": str(ctx.run_dir)}
    try:
        ClaimLedger.require_approved(ctx.run_dir)
        ledger = json.loads((Path(ctx.run_dir) / "claims.json").read_text(encoding="utf-8"))
        is_fiction = bool(ledger.get("fiction", False))
        evidence.update({"claim_count": len(ledger["claims"]), "factual_verification": not is_fiction})
        return GateResult("claims", Status.PASS, "claims evidence and approval verified", evidence, False)
    except ClaimsNotApproved as exc:
        evidence["error"] = str(exc)
        return GateResult("claims", Status.FAIL, str(exc), evidence, True)
