"""Fail-closed admission for an artifact covered by a QA report."""
import hashlib
from pathlib import Path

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
