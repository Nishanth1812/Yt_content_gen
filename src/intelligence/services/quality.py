"""Deterministic, hash-bound quality approval for reviewed preview artifacts."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from filelock import FileLock

from intelligence.contracts import QaReport
from intelligence.services.policy import PolicyViolation
from pipeline.artifacts import atomic_write_json, content_hash

MAX_VIDEO_REVISIONS = 2
MINIMUM_SCORE = 80.0
MAX_QUALITY_APPROVAL_BYTES = 64 * 1024
REQUIRED_MODALITIES = {
    "script": frozenset({"script", "text", "narration", "transcript"}),
    "visual": frozenset({"visual", "video", "frames", "image"}),
    "audio": frozenset({"audio", "audio_metadata", "sound"}),
}
_SCORE_WEIGHTS = {
    "hook": 20,
    "story": 20,
    "pacing": 15,
    "visual": 15,
    "audio": 10,
    "originality": 10,
    "engagement": 5,
    "technical": 5,
}
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class QualityDecision:
    status: str
    score: float | None
    reason: str


def decide_quality(
    report: QaReport,
    deterministic_gates: Mapping[str, str],
    *,
    revisions: int = 0,
) -> QualityDecision:
    """Fail closed when technical gates, review modalities or rubric data are missing.

    A gate marked ``waived`` is accepted only when the QaReport carries that
    gate's explicit user-approved waiver (non-empty reason and authorization).
    Failed and otherwise unmeasured gates keep their existing fail-closed paths.
    """
    if revisions > MAX_VIDEO_REVISIONS:
        return QualityDecision("revision_limit", None, "video revision limit reached")
    failed = sorted(name for name, status in deterministic_gates.items() if status == "fail")
    if failed:
        return QualityDecision("held_quality", None, f"deterministic gates failed: {', '.join(failed)}")
    waived = sorted(name for name, status in deterministic_gates.items() if status == "waived")
    undocumented = sorted(name for name in waived if name not in report.gate_waivers)
    if undocumented:
        return QualityDecision(
            "insufficient_review", None,
            f"gates marked waived without an explicit user-approved waiver: {', '.join(undocumented)}",
        )
    unmeasured = sorted(
        name for name, status in deterministic_gates.items()
        if status != "pass" and status != "waived"
    )
    if unmeasured:
        return QualityDecision("insufficient_review", None, f"deterministic gates not passed: {', '.join(unmeasured)}")
    modalities = {item.casefold() for item in report.inspected_modalities}
    missing = sorted(
        name for name, aliases in REQUIRED_MODALITIES.items()
        if not modalities.intersection(aliases)
    )
    if missing:
        return QualityDecision("insufficient_review", None, f"required modalities not inspected: {', '.join(missing)}")
    if any(issue.severity == "blocking" for issue in report.issues):
        return QualityDecision("held_quality", None, "QA reported blocking issues")
    if report.verdict != "pass" or report.hard_failures:
        return QualityDecision("held_quality", None, "independent QA did not pass")
    if set(report.scores) < set(_SCORE_WEIGHTS):
        return QualityDecision("insufficient_review", None, "QA rubric scores are incomplete")
    score = sum(report.scores[name] * weight for name, weight in _SCORE_WEIGHTS.items()) / 10
    if score < MINIMUM_SCORE or any(report.scores[name] < 6 for name in ("hook", "story", "visual")):
        return QualityDecision("held_quality", score, "creative score is below the approval threshold")
    return QualityDecision("approved", score, "all deterministic and independent QA gates passed")


def _validate_hashes(hashes: Mapping[str, str]) -> dict[str, str]:
    normalized = dict(sorted(hashes.items()))
    if not normalized or any(not key or not _HASH_RE.fullmatch(value) for key, value in normalized.items()):
        raise ValueError("approval requires named lowercase SHA-256 artifact hashes")
    return normalized


def write_quality_approval(
    report: QaReport,
    deterministic_gates: Mapping[str, str],
    artifact_hashes: Mapping[str, str],
    path: str | Path,
    *,
    revisions: int = 0,
) -> tuple[Path, dict]:
    """Persist a one-time approval bound to the exact reviewed input hashes."""
    decision = decide_quality(report, deterministic_gates, revisions=revisions)
    if decision.status != "approved":
        raise PolicyViolation(f"quality approval blocked: {decision.status}: {decision.reason}")
    hashes = _validate_hashes(artifact_hashes)
    waivers = {
        name: {
            "reason": report.gate_waivers[name].reason,
            "authorization": report.gate_waivers[name].authorization,
        }
        for name, status in sorted(deterministic_gates.items())
        if status == "waived"
    }
    target = Path(path).expanduser().resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "schema": "quality_approval/v1",
        "status": "approved",
        "composition_version": report.composition_version,
        "artifact_hashes": hashes,
        "qa_report_hash": content_hash(report.model_dump()),
        "waivers": waivers,
        "score": round(decision.score or 0.0, 2),
        "issued_at": datetime.now(timezone.utc).isoformat(),
    }
    record["approval_sha256"] = hashlib.sha256(
        json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    with FileLock(str(target) + ".lock"):
        if target.exists():
            raise FileExistsError(f"quality approval already exists: {target}")
        atomic_write_json(target, record)
    return target, record


def verify_quality_approval(path: str | Path, artifact_hashes: Mapping[str, str]) -> dict:
    """Reject stale, malformed or tampered approvals before a final render or publish."""
    target = Path(path).expanduser().resolve()
    if not target.is_file():
        raise ValueError("quality approval is missing or oversized")
    try:
        with target.open("rb") as handle:
            payload = handle.read(MAX_QUALITY_APPROVAL_BYTES + 1)
    except OSError as exc:
        raise ValueError("quality approval is unreadable") from exc
    if len(payload) > MAX_QUALITY_APPROVAL_BYTES:
        raise ValueError("quality approval is missing or oversized")
    try:
        record = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("quality approval is unreadable") from exc
    if not isinstance(record, dict) or record.get("schema") != "quality_approval/v1" or record.get("status") != "approved":
        raise ValueError("quality approval is not valid")
    if record.get("artifact_hashes") != _validate_hashes(artifact_hashes):
        raise ValueError("quality approval is stale because reviewed inputs changed")
    expected_hash = record.pop("approval_sha256", None)
    actual_hash = hashlib.sha256(
        json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    if expected_hash != actual_hash:
        raise ValueError("quality approval record was modified")
    record["approval_sha256"] = expected_hash
    return record
