"""Queue admission: a QA report must gate the exact bytes that get queued."""

import hashlib
from pathlib import Path

import pytest

from pipeline.qa.admission import (
    file_matches,
    file_record,
    record_deliverables,
    require_admission,
    require_deliverable,
    require_deliverables,
)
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


def test_deliverable_must_match_its_recorded_bytes(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    cover = run_dir / "cover.jpg"
    cover.write_bytes(b"\xff\xd8cover")
    QaReport("run-2", "sideplot", [GateResult(
        "deliverables", Status.PASS, "ok", {"deliverables": {"cover.jpg": file_record(cover)}}, False,
    )], "2026-12-02T00:00:00+00:00").write(run_dir / "qa_report.json")

    assert require_deliverable(run_dir, "cover.jpg", cover)["sha256"] == _digest(cover)
    cover.write_bytes(b"\xff\xd8edited")
    with pytest.raises(PublishBlocked, match="changed since QA"):
        require_deliverable(run_dir, "cover.jpg", cover)


def test_deliverable_without_evidence_is_refused(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    cover = run_dir / "cover.jpg"
    cover.write_bytes(b"\xff\xd8cover")
    _write_report(run_dir, [GateResult("deliverables", Status.PASS, "ok", {}, False)])
    with pytest.raises(PublishBlocked, match="No QA evidence for cover.jpg"):
        require_deliverable(run_dir, "cover.jpg", cover)


def test_deliverable_recorded_for_another_path_is_refused(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    cover = run_dir / "cover.jpg"
    cover.write_bytes(b"\xff\xd8cover")
    other = tmp_path / "elsewhere.jpg"
    other.write_bytes(b"\xff\xd8cover")
    QaReport("run-3", "sideplot", [GateResult(
        "deliverables", Status.PASS, "ok", {"deliverables": {"cover.jpg": file_record(other)}}, False,
    )], "2026-12-02T00:00:00+00:00").write(run_dir / "qa_report.json")
    with pytest.raises(PublishBlocked, match="different path"):
        require_deliverable(run_dir, "cover.jpg", cover)


def test_file_matches_checks_size_and_digest(tmp_path):
    target = tmp_path / "file.bin"
    target.write_bytes(b"abc")
    record = file_record(target)
    assert file_matches(target, record)
    target.write_bytes(b"abd")
    assert not file_matches(target, record)
    target.unlink()
    assert not file_matches(target, record)


def _report_with_deliverables(run_dir: Path, records: dict) -> None:
    QaReport("run-4", "shorts", [GateResult(
        "deliverables", Status.PASS, "ok", {"deliverables": records}, False,
    )], "2026-12-02T00:00:00+00:00").write(run_dir / "qa_report.json")


def test_require_deliverables_checks_every_named_file(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    thumb, metadata, post = run_dir / "thumbnail.jpg", run_dir / "metadata.txt", run_dir / "post_metadata.json"
    thumb.write_bytes(b"\xff\xd8thumb")
    metadata.write_text("title", encoding="utf-8")
    post.write_text("{}", encoding="utf-8")
    shipped = {"thumbnail.jpg": thumb, "metadata.txt": metadata, "post_metadata.json": post}
    _report_with_deliverables(run_dir, record_deliverables(shipped))

    assert set(require_deliverables(run_dir, shipped)) == set(shipped)
    post.write_text('{"title": "edited"}', encoding="utf-8")
    with pytest.raises(PublishBlocked, match="post_metadata.json changed since QA"):
        require_deliverables(run_dir, shipped)


def test_require_deliverables_refuses_a_file_without_evidence(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    thumb, metadata = run_dir / "thumbnail.jpg", run_dir / "metadata.txt"
    thumb.write_bytes(b"\xff\xd8thumb")
    metadata.write_text("title", encoding="utf-8")
    _report_with_deliverables(run_dir, record_deliverables({"thumbnail.jpg": thumb}))
    with pytest.raises(PublishBlocked, match="No QA evidence for metadata.txt"):
        require_deliverables(run_dir, {"thumbnail.jpg": thumb, "metadata.txt": metadata})


def test_record_deliverables_accepts_jpeg_and_text(tmp_path):
    thumb, metadata = tmp_path / "thumbnail.jpg", tmp_path / "metadata.txt"
    thumb.write_bytes(b"\xff\xd8thumb")
    metadata.write_text("title", encoding="utf-8")
    records = record_deliverables({"thumbnail.jpg": thumb, "metadata.txt": metadata})
    assert records["thumbnail.jpg"]["sha256"] == _digest(thumb)
    assert records["metadata.txt"]["size"] == len("title")


@pytest.mark.parametrize(
    ("name", "content", "error"),
    [
        ("thumbnail.jpg", None, FileNotFoundError),
        ("thumbnail.jpg", b"", ValueError),
        ("thumbnail.jpg", b"PNG-not-a-jpeg", ValueError),
        ("metadata.txt", b"", ValueError),
    ],
)
def test_record_deliverables_fails_closed(tmp_path, name, content, error):
    path = tmp_path / name
    if content is not None:
        path.write_bytes(content)
    with pytest.raises(error):
        record_deliverables({name: path})
