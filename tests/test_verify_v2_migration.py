import json
import shutil
from pathlib import Path

import pytest

from scripts.verify_v2_migration import verify_migration
from backend.publish_queue import PublishQueue, UploadState
from pipeline.run_state import RunState


FIXTURES = Path(__file__).parent / "fixtures" / "v2_migration"


def test_manifest_migrates_to_v2(tmp_path):
    manifest = tmp_path / "manifest.json"
    shutil.copyfile(FIXTURES / "legacy_manifest.json", manifest)
    original = manifest.read_bytes()
    verify_migration(manifest, FIXTURES / "legacy_queue.json", tmp_path / "work")
    assert manifest.read_bytes() == original
    assert json.loads(original)["schema_version"] == 1


def test_queue_import_is_idempotent(tmp_path):
    manifest = tmp_path / "manifest.json"
    shutil.copyfile(FIXTURES / "legacy_manifest.json", manifest)
    queue_file = tmp_path / "queue.json"
    shutil.copyfile(FIXTURES / "legacy_queue.json", queue_file)
    verify_migration(manifest, queue_file, tmp_path / "work")
    queue = PublishQueue(tmp_path / "work" / "publish_queue.sqlite3")
    assert queue.get("legacy:approved-1").youtube_video_id == "remote-123"
    assert queue.get("legacy:ambiguous-1").state == UploadState.UNCERTAIN
    assert queue.get("legacy:approved-1") is not None


def test_ambiguous_entry_is_uncertain_not_uploadable(tmp_path):
    manifest = tmp_path / "manifest.json"
    shutil.copyfile(FIXTURES / "legacy_manifest.json", manifest)
    queue_file = tmp_path / "queue.json"
    shutil.copyfile(FIXTURES / "legacy_queue.json", queue_file)
    verify_migration(manifest, queue_file, tmp_path / "work")
    queue = PublishQueue(tmp_path / "work" / "publish_queue.sqlite3")
    assert queue.get("legacy:ambiguous-1").state == UploadState.UNCERTAIN
    with queue._connect() as db:
        assert db.execute("SELECT state FROM jobs WHERE job_id=?", ("legacy:ambiguous-1",)).fetchone()[0] == "UNCERTAIN"

