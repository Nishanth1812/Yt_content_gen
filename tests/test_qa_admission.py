"""Queue admission: a QA report must gate the exact bytes that get queued."""

import hashlib
from pathlib import Path

import pytest

from pipeline.qa.admission import require_admission
from pipeline.qa.gates import GateResult, PublishBlocked, QaReport, Status


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_report(run_dir: Path, results: list[GateResult]) -> None:
    QaReport("run-1", "sideplot", results, "2026-12-02T00:00:00+00:00").write(run_dir / "qa_report.json")


def _passing(video: Path, **overrides) -> GateResult:
    evidence = {"video_path": str(video), "sha256": _digest(video), **overrides}
    return GateResult("content", Status.PASS, "ok", evidence, False)


@pytest.fixture
def run_and_video(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    video = run_dir / "master.mp4"
    video.write_bytes(b"delivered-video-bytes")
    return run_dir, video


def test_missing_report_blocks(run_and_video):
    run_dir, video = run_and_video
    with pytest.raises(PublishBlocked):
        require_admission(run_dir, video)


def test_unreadable_report_blocks(run_and_video):
    run_dir, video = run_and_video
    (run_dir / "qa_report.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(PublishBlocked):
        require_admission(run_dir, video)


def test_report_path_that_cannot_be_read_as_a_file_blocks(run_and_video):
    run_dir, video = run_and_video
    (run_dir / "qa_report.json").mkdir()
    with pytest.raises(PublishBlocked):
        require_admission(run_dir, video)


def test_empty_report_blocks(run_and_video):
    run_dir, video = run_and_video
    _write_report(run_dir, [])
    with pytest.raises(PublishBlocked):
        require_admission(run_dir, video)


@pytest.mark.parametrize(
    "result",
    [
        GateResult("production", Status.ERROR, "checker raised", {"exception": "boom"}, True),
        GateResult("production", Status.FAIL, "blocking", {}, True),
        GateResult("production", Status.FAIL, "warn-only but still not queueable", {}, True),
    ],
)
def test_blocking_report_blocks(run_and_video, result):
    run_dir, video = run_and_video
    _write_report(run_dir, [_passing(video), result])
    with pytest.raises(PublishBlocked):
        require_admission(run_dir, video)


def test_changed_artifact_blocks(run_and_video):
    run_dir, video = run_and_video
    _write_report(run_dir, [_passing(video)])
    video.write_bytes(b"edited-after-qa")
    with pytest.raises(PublishBlocked):
        require_admission(run_dir, video)


def test_no_recorded_hash_blocks(run_and_video):
    run_dir, video = run_and_video
    _write_report(run_dir, [GateResult("content", Status.PASS, "ok", {"video_path": str(video)}, False)])
    with pytest.raises(PublishBlocked):
        require_admission(run_dir, video)


def test_hash_recorded_for_a_different_video_blocks(run_and_video, tmp_path):
    run_dir, video = run_and_video
    other = tmp_path / "other.mp4"
    other.write_bytes(b"some-other-video")
    _write_report(run_dir, [_passing(other)])
    with pytest.raises(PublishBlocked):
        require_admission(run_dir, video)


def test_matching_hash_passes(run_and_video):
    run_dir, video = run_and_video
    _write_report(run_dir, [_passing(video)])
    report = require_admission(run_dir, video)
    assert report.run_id == "run-1"


def test_artifact_is_read_in_bounded_chunks(run_and_video, monkeypatch):
    run_dir, video = run_and_video
    video.write_bytes(b"\x07" * (3 * 1024 * 1024 + 11))
    _write_report(run_dir, [_passing(video)])
    reads = []
    real_open = Path.open

    class Recording:
        def __init__(self, handle):
            self._handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self._handle.close()
            return False

        def read(self, size=-1):
            reads.append(size)
            return self._handle.read(size)

    def recording_open(self, *args, **kwargs):
        handle = real_open(self, *args, **kwargs)
        return Recording(handle) if self == video else handle

    monkeypatch.setattr(Path, "open", recording_open)
    assert require_admission(run_dir, video).run_id == "run-1"
    assert len(reads) >= 4, reads
    assert all(0 < size <= 1024 * 1024 for size in reads), reads


def test_unresolvable_path_is_blocked_not_raised(run_and_video, tmp_path):
    run_dir, video = run_and_video
    _write_report(run_dir, [_passing(video)])
    loop = tmp_path / "loop"
    loop.symlink_to(loop)
    with pytest.raises(PublishBlocked):
        require_admission(run_dir, loop)


def test_relocated_run_is_refused_with_a_path_reason(run_and_video, tmp_path):
    run_dir, video = run_and_video
    _write_report(run_dir, [_passing(video)])
    moved = tmp_path / "moved" / "master.mp4"
    moved.parent.mkdir()
    moved.write_bytes(video.read_bytes())
    with pytest.raises(PublishBlocked, match="QA evidence names a different path"):
        require_admission(run_dir, moved)
