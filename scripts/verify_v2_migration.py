"""Exercise the production v1 to v2 migration paths on disposable copies."""

import argparse
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

from backend.publish_queue import PublishQueue, UploadState, import_legacy_json_queue
from pipeline.run_state import RunState


def verify_migration(manifest_path: Path, queue_json_path: Path, work_dir: Path) -> None:
    manifest_path, queue_json_path, work_dir = map(Path, (manifest_path, queue_json_path, work_dir))
    original_manifest = manifest_path.read_bytes()
    original_queue = queue_json_path.read_bytes()
    manifest = json.loads(original_manifest)
    queue_data = json.loads(original_queue)
    work_dir.mkdir(parents=True, exist_ok=True)

    run_dir = work_dir / "run"
    run_dir.mkdir()
    legacy_manifest = run_dir / "manifest.json"
    legacy_manifest.write_bytes(original_manifest)
    state = RunState.load_or_create(run_dir, lane="plotflicks", inputs={"migration_check": True})
    backup = legacy_manifest.with_name("manifest.json.v1.bak")
    migrated = json.loads((run_dir / "run_state.json").read_text(encoding="utf-8"))
    if legacy_manifest.read_bytes() != original_manifest or backup.read_bytes() != original_manifest:
        raise ValueError("legacy manifest or byte-identical backup changed")
    if migrated.get("schema_version") != 2 or migrated.get("migrated_from", {}).get("sha256") != hashlib.sha256(original_manifest).hexdigest():
        raise ValueError("manifest did not migrate to schema v2")
    if any(record.get("state") != "invalidated" or record.get("artifacts") for record in migrated.get("stages", {}).values()):
        raise ValueError("legacy artifacts were trusted for resume")
    if state._data.get("schema_version") != 2:
        raise ValueError("RunState did not produce v2 state")
    if not isinstance(manifest, dict):
        raise ValueError("legacy manifest is not an object")

    queue_copy = work_dir / "legacy_queue.json"
    queue_copy.write_bytes(original_queue)
    queue = PublishQueue(work_dir / "publish_queue.sqlite3")
    first = import_legacy_json_queue(queue_copy, queue)
    second = import_legacy_json_queue(queue_copy, queue)
    if first != len(queue_data["shorts"]) or second != 0:
        raise ValueError("queue import count or idempotence mismatch")
    if queue_copy.read_bytes() != original_queue or queue_copy.with_name(queue_copy.name + ".bak").read_bytes() != original_queue:
        raise ValueError("legacy queue or byte-identical backup changed")
    for record in queue_data["shorts"]:
        job = queue.get("legacy:" + record["id"])
        remote = record.get("youtube_video_id") or record.get("video_id")
        if job.youtube_video_id != remote:
            raise ValueError(f"remote ID mismatch for {record['id']}")
        if record.get("status") != "approved" and job.state is not UploadState.UNCERTAIN:
            raise ValueError(f"ambiguous record {record['id']} is not UNCERTAIN")
    if manifest_path.read_bytes() != original_manifest or queue_json_path.read_bytes() != original_queue:
        raise ValueError("input files were modified")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--queue", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory(dir=args.work_dir) as temp:
            verify_migration(args.manifest, args.queue, Path(temp))
        print(json.dumps({"ok": True, "manifest": "migrated", "queue": "verified", "idempotent": True}))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
