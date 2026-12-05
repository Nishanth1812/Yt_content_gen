"""Offline CLI that issues the existing hash-bound Phase 5 quality approval.

The verdict and the gate statuses come only from operator-supplied review
artifacts; this module never upgrades a held or failed review to an approval.
The exact bytes of the finished Sideplot upload assets are streamed through
SHA-256 and handed to ``write_quality_approval``. Importing this module starts
no upload, network, provider, analytics or OAuth work.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

from pydantic import ValidationError

from intelligence.contracts import QaReport
from intelligence.services.quality import write_quality_approval

# The exact upload assets that make up a finished Sideplot Video_N folder.
UPLOAD_ASSETS: dict[str, str] = {
    "master": "master.mp4",
    "cover": "cover.jpg",
    "metadata": "metadata.txt",
}
_CHUNK_SIZE = 1024 * 1024


class ApprovalError(Exception):
    """An input or policy precondition for issuing an approval was not met."""


def _stream_sha256(path: Path) -> str:
    """Hash a finished asset in bounded chunks, never loading it all into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_qa_report(path: str | Path) -> QaReport:
    source = Path(path)
    try:
        text = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise ApprovalError(f"cannot read QA report: {source}") from exc
    try:
        return QaReport.model_validate_json(text)
    except (ValidationError, ValueError) as exc:
        raise ApprovalError(f"invalid QA report: {exc}") from exc


def _load_gates(path: str | Path) -> dict[str, str]:
    source = Path(path)
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ApprovalError(f"cannot read deterministic gates: {source}") from exc
    except json.JSONDecodeError as exc:
        raise ApprovalError(f"invalid deterministic gates JSON: {exc}") from exc
    if not isinstance(data, Mapping) or not data:
        raise ApprovalError("deterministic gates must be a non-empty JSON object")
    gates: dict[str, str] = {}
    for name, status in data.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(status, str):
            raise ApprovalError("deterministic gates must map names to string statuses")
        gates[name] = status
    return gates


def _hash_upload_assets(
    folder: str | Path, hasher: Callable[[Path], str]
) -> dict[str, str]:
    root = Path(folder)
    if not root.is_dir():
        raise ApprovalError(f"finished video folder is missing: {root}")
    hashes: dict[str, str] = {}
    for key, filename in UPLOAD_ASSETS.items():
        asset = root / filename
        if not asset.is_file():
            raise ApprovalError(f"finished upload asset is missing: {asset}")
        try:
            hashes[key] = hasher(asset)
        except OSError as exc:
            raise ApprovalError(f"cannot hash finished upload asset: {asset}") from exc
    return hashes


def _validate_output_path(approval: str | Path, folder: str | Path) -> Path:
    target = Path(approval).expanduser().resolve()
    root = Path(folder).expanduser().resolve()
    if target == root or target.is_relative_to(root):
        raise ApprovalError("approval output must be outside the finished upload folder")
    if not target.name or target.is_dir():
        raise ApprovalError("approval output must name a file outside the finished folder")
    if target.exists():
        raise ApprovalError(f"quality approval already exists: {target}")
    return target


def issue_approval(
    *,
    qa_report: str | Path,
    gates: str | Path,
    folder: str | Path,
    approval: str | Path,
    revisions: int = 0,
    writer: Callable[..., tuple[Path, dict]] = write_quality_approval,
    hasher: Callable[[Path], str] = _stream_sha256,
) -> tuple[Path, dict]:
    """Issue the existing deterministic approval from operator-supplied artifacts.

    ``writer`` and ``hasher`` are injectable so callers and tests can exercise
    the decision path without touching the filesystem or the real approval
    service. With the defaults, the only write is the approval itself.
    """
    if isinstance(revisions, bool) or not isinstance(revisions, int) or revisions < 0:
        raise ApprovalError("revisions must be a non-negative integer")
    target = _validate_output_path(approval, folder)
    report = _load_qa_report(qa_report)
    gate_statuses = _load_gates(gates)
    artifact_hashes = _hash_upload_assets(folder, hasher)
    try:
        return writer(
            report,
            gate_statuses,
            artifact_hashes,
            target,
            revisions=revisions,
        )
    except (ValueError, OSError) as exc:
        # PolicyViolation (a ValueError) and FileExistsError (an OSError) both
        # surface here; neither leaves an approval behind.
        raise ApprovalError(f"quality approval refused: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="quality_approval_cli",
        description=(
            "Issue a hash-bound Phase 5 quality approval from an operator-supplied "
            "QaReport JSON and deterministic gate mapping, binding the exact bytes "
            "of a finished Sideplot Video_N folder's upload assets."
        ),
    )
    parser.add_argument("folder", help="finished Video_N upload folder")
    parser.add_argument(
        "--qa-report", type=Path, required=True, help="QaReport JSON from the reviewer"
    )
    parser.add_argument(
        "--gates",
        type=Path,
        required=True,
        help=(
            "JSON object mapping gate names to pass/waived/fail statuses; a "
            "waived gate requires an explicit user-approved waiver in the QaReport"
        ),
    )
    parser.add_argument(
        "--approval",
        "--approval-output",
        dest="approval",
        type=Path,
        required=True,
        help="approval output JSON path (outside the finished upload folder)",
    )
    parser.add_argument(
        "--revisions", type=int, default=0, help="revision count (default: 0)"
    )
    args = parser.parse_args(argv)

    try:
        issue_approval(
            qa_report=args.qa_report,
            gates=args.gates,
            folder=args.folder,
            approval=args.approval,
            revisions=args.revisions,
        )
    except ApprovalError as exc:
        print(f"APPROVAL REFUSED: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
