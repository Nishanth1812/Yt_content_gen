"""Fail-closed admission for an artifact covered by a QA report."""
import hashlib
from pathlib import Path
from typing import Any, Mapping

from pipeline.qa.gates import PublishBlocked, QaReport, require_publishable

_CHUNK_BYTES = 1024 * 1024


def _stream_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_admission(run_dir: Path, video_path: Path) -> QaReport:
    """Return the QA report only if it blocks nothing and matches ``video_path``'s bytes.

    Evidence records an absolute path, so a run moved after QA is refused with
    a reason that names the mismatch. P3 will make recorded paths relative.
    """
    report = require_publishable(run_dir)
    path = Path(video_path)
    try:
        target = path.resolve()
        recorded = []
        for result in report.results:
            evidence = result.evidence
            recorded_path = evidence.get("video_path", evidence.get("path"))
            digest = evidence.get("video_sha256", evidence.get("sha256"))
            if isinstance(recorded_path, str) and isinstance(digest, str):
                recorded.append((Path(recorded_path).resolve(), recorded_path, digest))
    except (OSError, RuntimeError) as exc:
        raise PublishBlocked("Video or QA evidence path cannot be resolved") from exc

    for_video = [digest for resolved, _, digest in recorded if resolved == target]
    if not for_video:
        elsewhere = sorted({text for resolved, text, _ in recorded if resolved != target})
        if elsewhere:
            raise PublishBlocked(
                f"QA evidence names a different path ({', '.join(elsewhere)}); "
                f"the run may have been moved since QA, so QA must run again"
            )
        raise PublishBlocked("No QA digest recorded for video")

    try:
        actual = _stream_sha256(path)
    except OSError as exc:
        raise PublishBlocked("Video cannot be read") from exc
    if any(digest != actual for digest in for_video):
        raise PublishBlocked("Video changed since QA")
    return report


def file_record(path: Path | str) -> dict[str, Any]:
    """Path, size and SHA-256 of one delivered file, hashed in chunks."""
    path = Path(path)
    return {"path": str(path), "sha256": _stream_sha256(path), "size": path.stat().st_size}


def file_matches(path: Path | str, record: Mapping[str, Any]) -> bool:
    """True only if ``path`` is a regular file whose size and digest equal ``record``."""
    try:
        path = Path(path)
        if not path.is_file() or path.stat().st_size != record["size"]:
            return False
        return _stream_sha256(path) == record["sha256"]
    except (OSError, KeyError, TypeError):
        return False


def deliverable_record(run_dir: Path, name: str) -> dict[str, Any] | None:
    """The QA-recorded record for a delivered file, or ``None`` if no evidence names it.

    Raises PublishBlocked if the QA report itself is missing, unreadable or blocking.
    """
    report = require_publishable(run_dir)
    for result in report.results:
        deliverables = result.evidence.get("deliverables")
        if isinstance(deliverables, Mapping) and isinstance(deliverables.get(name), Mapping):
            return dict(deliverables[name])
    return None


_JPEG_SIGNATURE = b"\xff\xd8"


def record_deliverables(paths: Mapping[str, Path | str]) -> dict[str, dict[str, Any]]:
    """Path, size and SHA-256 of each shipped file, for a QA ``deliverables`` gate.

    Fails closed: a missing or empty file raises (FileNotFoundError, ValueError), and a
    ``.jpg`` must start with the JPEG signature. Callers turn the raise into a blocking ERROR.
    """
    records: dict[str, dict[str, Any]] = {}
    for name, path in paths.items():
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"{name} is missing before QA")
        record = file_record(path)
        if record["size"] == 0:
            raise ValueError(f"{name} is empty")
        if name.endswith(".jpg"):
            with path.open("rb") as stream:
                if stream.read(len(_JPEG_SIGNATURE)) != _JPEG_SIGNATURE:
                    raise ValueError(f"{name} is not a JPEG")
        records[name] = record
    return records


def require_deliverables(run_dir: Path, paths: Mapping[str, Path | str]) -> dict[str, dict[str, Any]]:
    """Check every named file against its QA record; the first mismatch or missing record raises."""
    return {name: require_deliverable(run_dir, name, Path(path)) for name, path in paths.items()}


def require_deliverable(run_dir: Path, name: str, path: Path) -> dict[str, Any]:
    """Return the QA record for ``path`` only if it names that path and still matches its bytes.

    Checked at delivery, immediately before the file is read or copied.
    """
    record = deliverable_record(run_dir, name)
    if record is None:
        raise PublishBlocked(f"No QA evidence for {name}")
    try:
        if Path(record["path"]).resolve() != Path(path).resolve():
            raise PublishBlocked(
                f"QA evidence for {name} names a different path ({record['path']}); "
                f"the run may have been moved since QA, so QA must run again"
            )
    except (OSError, RuntimeError, KeyError, TypeError) as exc:
        raise PublishBlocked(f"QA evidence for {name} cannot be resolved") from exc
    if not file_matches(path, record):
        raise PublishBlocked(f"{name} changed since QA")
    return record
