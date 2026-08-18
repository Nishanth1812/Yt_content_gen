"""Offline-safe staging primitives for ClipNova source files."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Sequence

from .manifest import ALLOWED_RIGHTS_STATUSES
from .models import ClipSource
from .providers.base import ClipProvider


@dataclass(frozen=True)
class StagedClip:
    clip: ClipSource
    path: Path
    sha256: str
    bytes_copied: int
    status: str


@dataclass(frozen=True)
class ClipIngestionReport:
    accepted: tuple[StagedClip, ...]
    rejected: tuple[dict, ...]
    skipped: tuple[dict, ...]


def _is_under(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _safe_clip_id(clip_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", clip_id).strip(".-")
    return safe[:100] or "clip"


def _hash_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            total += len(chunk)
    return digest.hexdigest(), total


def _validate_source_path(source: ClipSource, allowed_roots: Sequence[Path]) -> Path:
    rights = source.rights
    if rights.status not in ALLOWED_RIGHTS_STATUSES:
        raise ValueError(f"{source.clip_id}: rights status is not authorized")
    if not source.creator.strip() or not source.source_url.strip():
        raise ValueError(f"{source.clip_id}: creator and source_url are required")
    if not rights.license_name.strip() or not rights.proof_reference.strip():
        raise ValueError(f"{source.clip_id}: rights proof and license are required")
    if not rights.attribution.strip():
        raise ValueError(f"{source.clip_id}: rights attribution is required")
    if rights.expires_at is not None and rights.expires_at < date.today():
        raise ValueError(f"{source.clip_id}: rights are expired")

    candidate = source.local_path.expanduser().resolve()
    if not candidate.exists():
        raise ValueError(f"{source.clip_id}: source file does not exist")
    if not candidate.is_file():
        raise ValueError(f"{source.clip_id}: source path is not a regular file")
    roots = tuple(Path(root).expanduser().resolve() for root in allowed_roots)
    if roots and not any(_is_under(candidate, root) for root in roots):
        raise ValueError(f"{source.clip_id}: source file is outside allowed roots")
    return candidate


def stage_clip(
    source: ClipSource,
    destination_dir: Path,
    allowed_roots: Sequence[Path] = (),
) -> StagedClip:
    """Copy one validated local source to a checksum-addressed working file."""

    source_path = _validate_source_path(source, allowed_roots)
    destination = Path(destination_dir).expanduser().resolve()
    destination.mkdir(parents=True, exist_ok=True)
    source_hash, source_size = _hash_file(source_path)
    target = destination / (
        f"{_safe_clip_id(source.clip_id)}-{source_hash[:12]}{source_path.suffix.lower()}"
    )
    if target.exists():
        existing_hash, existing_size = _hash_file(target)
        if existing_hash == source_hash and existing_size == source_size:
            return StagedClip(source, target, source_hash, source_size, "skipped")
        raise ValueError(f"{source.clip_id}: destination checksum collision")

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix=f".{_safe_clip_id(source.clip_id)}.tmp-",
            dir=destination,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            with source_path.open("rb") as source_handle:
                while True:
                    chunk = source_handle.read(1024 * 1024)
                    if not chunk:
                        break
                    temporary.write(chunk)
            temporary.flush()
            os.fsync(temporary.fileno())

        staged_hash, staged_size = _hash_file(temporary_path)
        if staged_hash != source_hash or staged_size != source_size:
            raise IOError(f"{source.clip_id}: staged checksum verification failed")
        os.replace(temporary_path, target)
        temporary_path = None
        return StagedClip(source, target, source_hash, source_size, "accepted")
    finally:
        if temporary_path is not None:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass


def run_ingestion(
    provider: ClipProvider,
    destination_dir: Path,
    allowed_roots: Sequence[Path] = (),
) -> ClipIngestionReport:
    """Stage provider sources and retain a useful per-clip audit report."""

    accepted: list[StagedClip] = []
    sources = tuple(provider.iter_sources())
    rejected: list[dict] = [
        {"clip_id": issue.clip_id, "message": issue.message}
        for issue in getattr(provider, "issues", ())
    ]
    skipped: list[dict] = []
    for source in sources:
        try:
            staged = stage_clip(source, destination_dir, allowed_roots)
        except (OSError, ValueError) as exc:
            rejected.append({"clip_id": source.clip_id, "message": str(exc)})
            continue
        if staged.status == "skipped":
            skipped.append(
                {
                    "clip_id": source.clip_id,
                    "path": str(staged.path),
                    "sha256": staged.sha256,
                }
            )
        else:
            accepted.append(staged)
    return ClipIngestionReport(tuple(accepted), tuple(rejected), tuple(skipped))


def write_report(report: ClipIngestionReport, path: Path) -> None:
    """Write an ingestion report atomically without embedding secret data."""

    output = Path(path).expanduser().resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "accepted": [
            {
                "clip_id": item.clip.clip_id,
                "path": str(item.path),
                "sha256": item.sha256,
                "bytes_copied": item.bytes_copied,
                "creator": item.clip.creator,
                "game": item.clip.game,
                "title": item.clip.title,
                "attribution": item.clip.rights.attribution,
                "proof_reference": item.clip.rights.proof_reference,
            }
            for item in report.accepted
        ],
        "rejected": list(report.rejected),
        "skipped": list(report.skipped),
    }
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=output.parent,
        prefix=f".{output.name}.tmp-",
        delete=False,
    ) as temporary:
        temporary_path = Path(temporary.name)
        json.dump(payload, temporary, indent=2)
        temporary.write("\n")
        temporary.flush()
        os.fsync(temporary.fileno())
    try:
        os.replace(temporary_path, output)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
