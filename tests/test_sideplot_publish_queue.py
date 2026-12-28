import hashlib
import json
import sqlite3
from datetime import datetime, timezone

import pytest

from backend import sideplot_youtube_schedule as sched
from backend.publish_queue import PublishJobSpec, PublishQueue, UploadState, approval_digest
from pipeline.qa.gates import GateResult, QaReport, Status


PUBLISH_AT = "2030-06-01T13:00:00Z"
NOW = datetime(2029, 1, 1, tzinfo=timezone.utc)


class _Request:
    def __init__(self, response):
        self.response = response

    def next_chunk(self):
        return None, self.response


class _Videos:
    def __init__(self):
        self.insert_calls = 0

    def insert(self, **kwargs):
        self.insert_calls += 1
        return _Request({"id": "SIDE123", "status": {"privacyStatus": "private", "publishAt": PUBLISH_AT}})


class _YouTube:
    def __init__(self):
        self._videos = _Videos()
        self._thumbnails = self
        self.thumbnail_calls = 0

    def channels(self):
        return self

    def list(self, **kwargs):
        return self

    def execute(self):
        return {"items": [{"id": "UC-sideplot", "snippet": {"title": "Sideplot"}}]}

    def videos(self):
        return self._videos

    def thumbnails(self):
        return self

    def set(self, **kwargs):
        self.thumbnail_calls += 1
        raise RuntimeError("thumbnail unavailable")


def _make_run(tmp_path, *, review=True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    folder = tmp_path / "Video_7"
    folder.mkdir()
    master = folder / "master.mp4"
    master.write_bytes(b"approved Sideplot master")
    (folder / "cover.jpg").write_bytes(b"\xff\xd8cover")
    (folder / "metadata.txt").write_text(
        "YOUTUBE SHORTS\n\nTITLE\nA Quiet Signal\n\nDESCRIPTION\nA work of fiction.\n\nTAGS\nshorts, Sideplot, fiction\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(master.read_bytes()).hexdigest()
    (tmp_path / "master.mp4").write_bytes(master.read_bytes())
    qa = QaReport("fixture", "sideplot", [GateResult(
        "video", Status.PASS, "passed", {"video_path": str(tmp_path / "master.mp4"), "video_sha256": digest}, True,
    )], datetime.now(timezone.utc).isoformat())
    qa.write(folder / "qa_report.json")
    work_report = tmp_path / "build_report.json"
    work_report.write_text(json.dumps({"status": "READY_FOR_REVIEW", "qa": "passed", "errors": []}), encoding="utf-8")
    # The work directory holds one merged qa_report.json (gate schema + legacy keys),
    # matching what the Sideplot runner writes.
    merged = {
        **qa.to_dict(),
        "status": "READY_FOR_REVIEW",
        "summary": {"status": "PASS" if review else "FAIL"},
        "errors": [],
        "passed": review,
        "master_sha256": digest,
        "production_qa": {"passed": review, "failures": [] if review else ["review required"]},
    }
    (tmp_path / "qa_report.json").write_text(json.dumps(merged), encoding="utf-8")
    from pipeline.qa.gates import require_publishable
    spec = PublishJobSpec("Sideplot", tmp_path / "master.mp4", digest, "A Quiet Signal", "A work of fiction.", ("shorts", "Sideplot", "fiction"), datetime.fromisoformat(PUBLISH_AT.replace("Z", "+00:00")), "")
    spec = PublishJobSpec(
        spec.channel, spec.video_path, spec.video_sha256, spec.title,
        spec.description, spec.tags, spec.publish_at_utc,
        approval_digest(spec, require_publishable(tmp_path)),
    )
    return folder, master, work_report, spec


def _schedule(folder, work_report, db, youtube, *, cover=False):
    return sched.schedule_video(
        str(folder), PUBLISH_AT, work_report, execute=True, cover=cover,
        state_file=db.parent / "legacy_state.json", queue_db=db,
        now=NOW, youtube=youtube, expect_channel_id="UC-sideplot",
    )


def test_copy_same_master_no_second_upload(tmp_path):
    folder, _, work_report, _ = _make_run(tmp_path)
    db = tmp_path / "publish.db"
    youtube = _YouTube()
    first = _schedule(folder, work_report, db, youtube)
    copied_folder, _, copied_report, _ = _make_run(tmp_path / "copied")
    second = _schedule(copied_folder, copied_report, db, youtube)
    assert first["job_id"] == second["job_id"]
    assert second["status"] == "already_completed"
    assert youtube._videos.insert_calls == 1
    assert PublishQueue(db).get(first["job_id"]).state == UploadState.SCHEDULED


def test_other_channel_backlog_does_not_block(tmp_path):
    folder, _, work_report, _ = _make_run(tmp_path)
    db = tmp_path / "publish.db"
    PublishQueue(db)
    with sqlite3.connect(db) as raw:
        raw.execute("INSERT INTO jobs(job_id,channel,video_path,video_sha256,title,description,tags,publish_at_utc,approval_hash,state) "
                    "VALUES('old','shorts','x','y','t','d','[]','2000-01-01T00:00:00+00:00','','QUEUED')")
    assert _schedule(folder, work_report, db, _YouTube())["status"] == "scheduled"
    assert PublishQueue(db).get("old").state == UploadState.QUEUED


def test_thumbnail_failure_preserves_id(tmp_path):
    folder, _, work_report, _ = _make_run(tmp_path)
    db = tmp_path / "publish.db"
    youtube = _YouTube()
    result = _schedule(folder, work_report, db, youtube, cover=True)
    assert result["thumbnail"]["ok"] is False
    job = PublishQueue(db).get(result["job_id"])
    assert job.youtube_video_id == "SIDE123"
    assert job.state == UploadState.SCHEDULED


def test_review_required(tmp_path):
    folder, _, work_report, _ = _make_run(tmp_path, review=False)
    youtube = _YouTube()
    with pytest.raises(sched.ScheduleError, match="QA gate not passed"):
        _schedule(folder, work_report, tmp_path / "publish.db", youtube)
    assert youtube._videos.insert_calls == 0


def test_production_does_not_upload(tmp_path, monkeypatch):
    from pipeline.sideplot_upload import publish_upload
    run = tmp_path / "run"
    run.mkdir()
    (run / "master.mp4").write_bytes(b"master")
    (run / "cover.jpg").write_bytes(b"\xff\xd8cover")
    (run / "metadata.json").write_text(json.dumps({
        "content_id": "fixture", "platforms": {"youtube_shorts": {
            "youtube_title": "A Quiet Signal", "youtube_description": "A work of fiction.",
            "youtube_tags": ["shorts", "Sideplot"],
        }}, "research_sources": [],
    }), encoding="utf-8")
    (run / "build_report.json").write_text(json.dumps({"status": "READY_FOR_REVIEW"}), encoding="utf-8")
    from pipeline.qa.admission import file_record
    from pipeline.qa.gates import GateResult, QaReport, Status
    files = {name: file_record(run / name) for name in ("master.mp4", "cover.jpg", "metadata.json")}
    QaReport("fixture", "sideplot", [GateResult("video", Status.PASS, "passed", {
        "video_path": str(run / "master.mp4"), "video_sha256": files["master.mp4"]["sha256"],
        "deliverables": files,
    }, True)], datetime.now(timezone.utc).isoformat()).write(run / "qa_report.json")
    def forbidden(*args, **kwargs):
        raise AssertionError("packaging must not schedule or upload")
    monkeypatch.setattr(sched, "schedule_video", forbidden)
    destination = publish_upload(run, tmp_path / "exports")
    assert sorted(path.name for path in destination.iterdir()) == ["cover.jpg", "master.mp4", "metadata.txt"]
