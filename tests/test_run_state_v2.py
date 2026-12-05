"""Tests for the durable v2 run state manifest (resume integrity)."""

import json
import os
from pathlib import Path

import pytest

from core.events import EVENTS_FILENAME
import pipeline.run_state as run_state_module
from pipeline.run_state import MANIFEST_FILENAME, RunState, inputs_fingerprint

INPUTS = {"topic": "missing frame", "seed": 7}


def test_crash_after_begin_restarts(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("audio")

    # Simulated crash: no complete_stage/fail_stage call; reload from disk.
    reloaded = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)

    assert reloaded.can_resume_stage("audio") is False


def test_same_size_corruption_invalidates_downstream(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    first = tmp_path / "first.bin"
    second = tmp_path / "second.bin"
    state.begin_stage("first")
    first.write_bytes(b"abc")
    state.complete_stage("first", [first])
    state.begin_stage("second")
    second.write_bytes(b"def")
    state.complete_stage("second", [second])

    intact = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert intact.can_resume_stage("first") is True
    assert intact.can_resume_stage("second") is True

    first.write_bytes(b"xyz")  # same size, different content

    corrupted = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert corrupted.can_resume_stage("first") is False
    assert corrupted.can_resume_stage("second") is False


def test_changed_inputs_invalidate(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    artifact = tmp_path / "script.json"
    state.begin_stage("script")
    artifact.write_bytes(b"payload")
    state.complete_stage("script", [artifact])

    same = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert same.can_resume_stage("script") is True

    changed = RunState.load_or_create(
        tmp_path, lane="sideplot", inputs={**INPUTS, "seed": 8}
    )
    assert changed.can_resume_stage("script") is False


def test_complete_rejects_incomplete(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("audio")

    with pytest.raises(ValueError):
        state.mark_complete()

    assert state.status == "running"


def test_missing_artifact_invalidates(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    artifact = tmp_path / "voice.wav"
    state.begin_stage("voice")
    artifact.write_bytes(b"audio")
    state.complete_stage("voice", [artifact])

    artifact.unlink()

    reloaded = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert reloaded.can_resume_stage("voice") is False


def test_unknown_stage_name_raises(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)

    with pytest.raises(ValueError):
        state.begin_stage("")
    with pytest.raises(ValueError):
        state.complete_stage("never_begun", [])
    with pytest.raises(ValueError):
        state.can_resume_stage("never_begun")


def _read_manifest(run_dir):
    return json.loads((run_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))


def test_attempt_counter_and_operation_id_persist_before_work(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)

    state.begin_stage("audio")
    first = _read_manifest(tmp_path)["stages"]["audio"]
    assert first["state"] == "running"
    assert first["attempt"] == 1
    assert isinstance(first["operation_id"], str) and first["operation_id"]

    retry = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    retry.begin_stage("audio")
    second = _read_manifest(tmp_path)["stages"]["audio"]
    assert second["attempt"] == 2
    assert second["operation_id"] != first["operation_id"]


def test_fail_stage_persists_error_and_run_status(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("render")

    state.fail_stage("render", "ffmpeg exited 1")

    record = _read_manifest(tmp_path)["stages"]["render"]
    assert record["state"] == "failed"
    assert record["error"] == "ffmpeg exited 1"
    reloaded = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert reloaded.status == "failed"
    assert reloaded.can_resume_stage("render") is False


def test_status_moves_running_to_complete(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert state.status == "running"

    state.begin_stage("audio")
    artifact = tmp_path / "audio.wav"
    artifact.write_bytes(b"audio")
    state.complete_stage("audio", [artifact])
    state.mark_complete()

    reloaded = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert reloaded.status == "complete"


def test_failed_manifest_write_leaves_previous_manifest(tmp_path, monkeypatch):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("audio")
    before = (tmp_path / MANIFEST_FILENAME).read_bytes()

    def failing_replace(src, dst):
        raise OSError("simulated disk failure")

    monkeypatch.setattr(os, "replace", failing_replace)
    with pytest.raises(OSError):
        state.begin_stage("render")
    monkeypatch.undo()

    assert (tmp_path / MANIFEST_FILENAME).read_bytes() == before
    assert "render" not in _read_manifest(tmp_path)["stages"]
    # events.jsonl is the one legitimate sibling; any temp or partial file still fails here.
    assert sorted(p.name for p in tmp_path.iterdir() if p.name != EVENTS_FILENAME) == [MANIFEST_FILENAME]


def test_restarting_upstream_stage_invalidates_downstream(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    upstream = tmp_path / "upstream.bin"
    downstream = tmp_path / "downstream.bin"
    state.begin_stage("upstream")
    upstream.write_bytes(b"old")
    state.complete_stage("upstream", [upstream])
    state.begin_stage("downstream")
    downstream.write_bytes(b"derived-from-old")
    state.complete_stage("downstream", [downstream])

    state.begin_stage("upstream")  # regenerate upstream
    upstream.write_bytes(b"new")
    state.complete_stage("upstream", [upstream])

    reloaded = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    assert reloaded.can_resume_stage("downstream") is False


def test_retry_after_failure_returns_run_to_running(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("render")
    state.fail_stage("render", "boom")
    assert state.status == "failed"

    state.begin_stage("render")

    assert state.status == "running"
    assert _read_manifest(tmp_path)["stages"]["render"]["attempt"] == 2


def test_wrong_lane_manifest_is_rejected_without_overwrite(tmp_path):
    RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    before = (tmp_path / MANIFEST_FILENAME).read_bytes()

    with pytest.raises(ValueError):
        RunState.load_or_create(tmp_path, lane="clipnova", inputs=INPUTS)

    assert (tmp_path / MANIFEST_FILENAME).read_bytes() == before


def test_future_schema_manifest_is_rejected_without_overwrite(tmp_path):
    future = {
        "schema_version": 3,
        "lane": "sideplot",
        "inputs_fingerprint": inputs_fingerprint(INPUTS),
        "status": "running",
        "stage_order": [],
        "stages": {},
    }
    path = tmp_path / MANIFEST_FILENAME
    path.write_text(json.dumps(future), encoding="utf-8")
    before = path.read_bytes()

    with pytest.raises(ValueError):
        RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)

    assert path.read_bytes() == before


def test_complete_requires_a_running_attempt(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("audio")
    artifact = tmp_path / "audio.wav"
    artifact.write_bytes(b"audio")
    state.complete_stage("audio", [artifact])

    with pytest.raises(ValueError):
        state.complete_stage("audio", [artifact])


def test_changed_inputs_on_complete_run_reset_status(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    artifact = tmp_path / "final.mp4"
    state.begin_stage("render")
    artifact.write_bytes(b"video")
    state.complete_stage("render", [artifact])
    state.mark_complete()
    assert state.status == "complete"

    changed = RunState.load_or_create(
        tmp_path, lane="sideplot", inputs={**INPUTS, "seed": 8}
    )

    assert changed.status == "running"
    assert _read_manifest(tmp_path)["status"] == "running"


def test_repeated_resume_check_does_not_rewrite_manifest(tmp_path, monkeypatch):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("audio")
    assert state.can_resume_stage("audio") is False  # first check invalidates once

    writes = []
    real_write = run_state_module.atomic_write_json

    def counting_write(path, data):
        writes.append(path)
        real_write(path, data)

    monkeypatch.setattr(run_state_module, "atomic_write_json", counting_write)
    assert state.can_resume_stage("audio") is False

    assert writes == []


def _complete_single_stage(run_dir, artifact_bytes):
    state = RunState.load_or_create(run_dir, lane="sideplot", inputs=INPUTS)
    artifact = run_dir / "final.mp4"
    state.begin_stage("render")
    artifact.write_bytes(artifact_bytes)
    state.complete_stage("render", [artifact])
    return state, artifact


def test_mark_complete_rejects_same_size_corrupted_artifact(tmp_path):
    state, artifact = _complete_single_stage(tmp_path, b"abc")
    artifact.write_bytes(b"xyz")

    with pytest.raises(run_state_module.RunStateIntegrityError):
        state.mark_complete()

    assert state.status == "running"
    assert _read_manifest(tmp_path)["stages"]["render"]["state"] == "invalidated"
    assert _read_manifest(tmp_path)["status"] == "running"


def test_mark_complete_rejects_missing_artifact(tmp_path):
    state, artifact = _complete_single_stage(tmp_path, b"abc")
    artifact.unlink()

    with pytest.raises(run_state_module.RunStateIntegrityError):
        state.mark_complete()

    assert _read_manifest(tmp_path)["stages"]["render"]["state"] == "invalidated"


def test_stale_instance_cannot_overwrite_newer_attempt(tmp_path):
    stale = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    stale.begin_stage("audio")  # attempt 1
    live = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    live.begin_stage("audio")  # attempt 2 supersedes attempt 1
    before = (tmp_path / MANIFEST_FILENAME).read_bytes()
    artifact = tmp_path / "audio.wav"
    artifact.write_bytes(b"audio")

    with pytest.raises(run_state_module.StaleOperationError):
        stale.complete_stage("audio", [artifact])
    with pytest.raises(run_state_module.StaleOperationError):
        stale.fail_stage("audio", "late failure")

    assert (tmp_path / MANIFEST_FILENAME).read_bytes() == before
    assert _read_manifest(tmp_path)["stages"]["audio"]["attempt"] == 2


def test_fail_stage_requires_a_running_attempt(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    artifact = tmp_path / "render.mp4"
    state.begin_stage("render")
    artifact.write_bytes(b"video")
    state.complete_stage("render", [artifact])
    before = (tmp_path / MANIFEST_FILENAME).read_bytes()

    with pytest.raises(run_state_module.RunStateError):
        state.fail_stage("render", "late failure after completion")
    assert (tmp_path / MANIFEST_FILENAME).read_bytes() == before

    state.begin_stage("upscale")
    assert state.can_resume_stage("upscale") is False  # invalidates the running attempt
    with pytest.raises(run_state_module.RunStateError):
        state.fail_stage("upscale", "failure after invalidation")
    assert _read_manifest(tmp_path)["stages"]["upscale"]["state"] == "invalidated"


_VALID_KEYS_ONLY_STAGES_MISSING = json.dumps(
    {
        "schema_version": 2,
        "lane": "sideplot",
        "inputs_fingerprint": inputs_fingerprint(INPUTS),
        "status": "running",
        "stage_order": [],
    }
)


@pytest.mark.parametrize(
    "payload",
    [
        '{"schema_version": 2, "lane": "sideplot", "inputs_fingerprint": ',
        "",
        "[1, 2, 3]",
        "null",
        _VALID_KEYS_ONLY_STAGES_MISSING,
        json.dumps({"lane": "sideplot", "status": "running", "stage_order": [], "stages": {}}),
    ],
    ids=["truncated", "empty", "non_object_list", "null", "missing_stages", "missing_schema"],
)
def test_corrupt_manifest_raises_typed_error_and_is_not_overwritten(tmp_path, payload):
    path = tmp_path / MANIFEST_FILENAME
    path.write_text(payload, encoding="utf-8")
    before = path.read_bytes()

    with pytest.raises(run_state_module.RunStateCorrupt):
        RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)

    assert path.read_bytes() == before


def test_manifest_path_escaping_run_dir_is_not_intact(tmp_path):
    run_dir = tmp_path / "run"
    state = RunState.load_or_create(run_dir, lane="sideplot", inputs=INPUTS)
    artifact = run_dir / "inside.bin"
    state.begin_stage("render")
    artifact.write_bytes(b"payload")
    state.complete_stage("render", [artifact])
    (tmp_path / "outside.bin").write_bytes(b"payload")  # same size and hash

    manifest = _read_manifest(run_dir)
    manifest["stages"]["render"]["artifacts"][0]["path"] = "../outside.bin"
    (run_dir / MANIFEST_FILENAME).write_text(json.dumps(manifest), encoding="utf-8")

    reloaded = RunState.load_or_create(run_dir, lane="sideplot", inputs=INPUTS)
    assert reloaded.can_resume_stage("render") is False


def test_artifact_outside_run_dir_is_recorded_absolute_and_checked(tmp_path):
    run_dir = tmp_path / "run"
    shared = tmp_path / "shared" / "voice.wav"
    shared.parent.mkdir()
    state = RunState.load_or_create(run_dir, lane="sideplot", inputs=INPUTS)
    state.begin_stage("voice")
    shared.write_bytes(b"audio")
    state.complete_stage("voice", [shared])

    recorded = _read_manifest(run_dir)["stages"]["voice"]["artifacts"][0]["path"]
    assert Path(recorded).is_absolute()
    assert RunState.load_or_create(run_dir, lane="sideplot", inputs=INPUTS).can_resume_stage("voice") is True

    shared.write_bytes(b"AUDIO")  # same size, different content
    assert RunState.load_or_create(run_dir, lane="sideplot", inputs=INPUTS).can_resume_stage("voice") is False


@pytest.mark.parametrize(
    "inputs",
    [
        {1: "x"},
        {"outer": {2: "nested int key"}},
        {"path": Path("clip.mp4")},
        {"tags": {"a", "b"}},
        {"handle": object()},
    ],
    ids=["int_key", "nested_int_key", "path_value", "set_value", "object_value"],
)
def test_fingerprint_rejects_non_string_keys_and_non_json_values(inputs):
    with pytest.raises(TypeError):
        inputs_fingerprint(inputs)


def test_fingerprint_is_key_order_independent_and_stable():
    assert inputs_fingerprint({"topic": "missing frame", "seed": 7}) == inputs_fingerprint(
        {"seed": 7, "topic": "missing frame"}
    )
    # Pinned so an accidental canonical-form change invalidates every stored run loudly.
    assert inputs_fingerprint(INPUTS) == "ff1b1610c566aff0fb34bd65ccb28cd1409df5e0f1bbb0b8b64b381b5ab9f14d"


def test_fingerprint_treats_tuple_and_list_alike():
    assert inputs_fingerprint({"scenes": (1, 2)}) == inputs_fingerprint({"scenes": [1, 2]})


def test_empty_artifact_list_is_recorded_explicitly_and_still_tied_to_inputs(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("plan")
    state.complete_stage("plan", [])

    assert _read_manifest(tmp_path)["stages"]["plan"]["artifacts"] == []
    assert RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS).can_resume_stage("plan") is True
    assert RunState.load_or_create(
        tmp_path, lane="sideplot", inputs={**INPUTS, "seed": 8}
    ).can_resume_stage("plan") is False


def test_complete_with_missing_artifact_raises_and_keeps_attempt_running(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)
    state.begin_stage("voice")

    with pytest.raises(FileNotFoundError):
        state.complete_stage("voice", [tmp_path / "never_written.wav"])

    record = _read_manifest(tmp_path)["stages"]["voice"]
    assert record["state"] == "running"
    assert record["artifacts"] == []


# --- Per-stage fingerprints, named roots, peek and hash-once (P2 Task 7 fix round 1) ---

import shutil

from pipeline.run_state import ArtifactOutsideRootError


def _read_raw(run_dir):
    return json.loads((run_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))


def _three_stage_run(run_dir, stage_inputs, roots=None):
    state = RunState.load_or_create(
        run_dir, lane="sideplot", inputs=INPUTS, stage_inputs=stage_inputs, roots=roots
    )
    for name in ("first", "second", "third"):
        state.begin_stage(name)
        artifact = _artifact_path(run_dir, roots, name)
        artifact.parent.mkdir(parents=True, exist_ok=True)
        artifact.write_bytes(f"{name}-bytes".encode())
        state.complete_stage(name, [artifact])
    return state


def _artifact_path(run_dir, roots, name):
    if roots is None:
        return run_dir / f"{name}.bin"
    return roots["assets"] / f"{name}.bin"


STAGE_INPUTS = {
    "first": {"voice": "a"},
    "second": {"render_fps": 30},
    "third": {},
}


def test_changed_stage_input_reruns_that_stage_and_downstream_only(tmp_path):
    _three_stage_run(tmp_path, STAGE_INPUTS)
    changed = {**STAGE_INPUTS, "second": {"render_fps": 60}}

    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS, stage_inputs=changed)

    assert state.can_resume_stage("first") is True
    assert state.can_resume_stage("second") is False
    assert state.can_resume_stage("third") is False
    records = _read_raw(tmp_path)["stages"]
    assert records["first"]["state"] == "complete"
    assert records["second"]["state"] == "invalidated"
    assert records["third"]["state"] == "invalidated"


def test_unchanged_stage_inputs_reuse_every_stage(tmp_path):
    _three_stage_run(tmp_path, STAGE_INPUTS)

    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS, stage_inputs=STAGE_INPUTS)

    assert [state.can_resume_stage(name) for name in ("first", "second", "third")] == [True] * 3


def test_legacy_stage_records_without_fingerprint_load_without_spurious_rerun(tmp_path):
    _three_stage_run(tmp_path, STAGE_INPUTS)
    raw = _read_raw(tmp_path)
    for record in raw["stages"].values():
        record.pop("fingerprint", None)  # shape written by P2-1..3 before per-stage fingerprints
    (tmp_path / MANIFEST_FILENAME).write_text(json.dumps(raw), encoding="utf-8")

    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS, stage_inputs=STAGE_INPUTS)

    assert [state.can_resume_stage(name) for name in ("first", "second", "third")] == [True] * 3


def test_stage_inputs_are_fingerprinted_and_never_persisted(tmp_path):
    marker = "voice-marker-7f3a"
    _three_stage_run(tmp_path, {**STAGE_INPUTS, "first": {"voice": marker}})

    assert marker not in (tmp_path / MANIFEST_FILENAME).read_text(encoding="utf-8")
    fingerprint = _read_raw(tmp_path)["stages"]["first"]["fingerprint"]
    assert len(fingerprint) == 64 and all(ch in "0123456789abcdef" for ch in fingerprint)


def test_non_json_stage_inputs_are_rejected(tmp_path):
    with pytest.raises(TypeError):
        RunState.load_or_create(
            tmp_path, lane="sideplot", inputs=INPUTS, stage_inputs={"first": {"x": object()}}
        )


def test_roots_record_relative_paths_and_survive_moving_the_content_root(tmp_path):
    content = tmp_path / "content"

    def roots_for(base):
        return {"assets": base / "assets", "scripts": base / "scripts"}

    run_dir = content / "final"
    _three_stage_run(run_dir, STAGE_INPUTS, roots=roots_for(content))
    raw = (run_dir / MANIFEST_FILENAME).read_text(encoding="utf-8")
    assert str(content) not in raw
    for record in _read_raw(run_dir)["stages"].values():
        for entry in record["artifacts"]:
            assert entry["root"] == "assets"
            assert not Path(entry["path"]).is_absolute()

    moved = tmp_path / "moved"
    shutil.move(str(content), str(moved))

    state = RunState.load_or_create(
        moved / "final", lane="sideplot", inputs=INPUTS, stage_inputs=STAGE_INPUTS,
        roots=roots_for(moved),
    )
    assert [state.can_resume_stage(name) for name in ("first", "second", "third")] == [True] * 3


def test_roots_missing_from_resume_make_artifacts_unverifiable(tmp_path):
    content = tmp_path / "content"
    roots = {"assets": content / "assets"}
    run_dir = content / "final"
    _three_stage_run(run_dir, STAGE_INPUTS, roots=roots)

    state = RunState.load_or_create(
        run_dir, lane="sideplot", inputs=INPUTS, stage_inputs=STAGE_INPUTS, roots={}
    )

    assert state.can_resume_stage("first") is False


def test_artifact_outside_every_root_is_rejected_and_attempt_stays_running(tmp_path):
    content = tmp_path / "content"
    roots = {"assets": content / "assets"}
    state = RunState.load_or_create(content / "final", lane="sideplot", inputs=INPUTS, roots=roots)
    stray = tmp_path / "elsewhere.bin"
    stray.write_bytes(b"x")
    state.begin_stage("first")

    with pytest.raises(ArtifactOutsideRootError):
        state.complete_stage("first", [stray])
    (content / "assets").mkdir(parents=True, exist_ok=True)
    (content / "elsewhere.bin").write_bytes(b"y")
    escaping = content / "assets" / ".." / "elsewhere.bin"
    with pytest.raises(ArtifactOutsideRootError):
        state.complete_stage("first", [escaping])
    assert _read_raw(content / "final")["stages"]["first"]["state"] == "running"


def test_peek_reads_state_without_writing_or_invalidating(tmp_path):
    _three_stage_run(tmp_path, STAGE_INPUTS)
    before = (tmp_path / MANIFEST_FILENAME).read_bytes()
    (tmp_path / "first.bin").write_bytes(b"short")  # different size: integrity fails

    peeked = RunState.peek(tmp_path, lane="sideplot")

    assert peeked is not None
    assert peeked.stage_is_intact("first") is False
    assert peeked.stage_is_intact("second") is True
    assert (tmp_path / MANIFEST_FILENAME).read_bytes() == before
    assert RunState.peek(tmp_path / "empty", lane="sideplot") is None


def test_peek_legacy_is_read_only_and_refuses_the_wrong_lane(tmp_path):
    legacy = {"schema_version": 1, "run_id": "r", "inputs": {"mode": "brief", "brief_hash": "h"}, "stages": {}}
    raw = json.dumps(legacy).encode("utf-8")
    (tmp_path / "manifest.json").write_bytes(raw)

    assert RunState.peek_legacy(tmp_path, lane="brief") == legacy
    assert sorted(p.name for p in tmp_path.iterdir()) == ["manifest.json"]  # no backup, no state
    with pytest.raises(run_state_module.RunStateError, match="belongs to lane 'brief'"):
        RunState.peek_legacy(tmp_path, lane="clipnova")
    assert (tmp_path / "manifest.json").read_bytes() == raw


def test_peek_legacy_returns_none_once_v2_state_exists(tmp_path):
    legacy = {"schema_version": 1, "run_id": "r", "inputs": {"mode": "brief"}, "stages": {}}
    (tmp_path / "manifest.json").write_text(json.dumps(legacy), encoding="utf-8")
    RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)  # migrates: v2 state now exists
    assert RunState.peek_legacy(tmp_path, lane="brief") is None


def test_metadata_is_persisted_without_invalidating_and_defaults_to_empty(tmp_path):
    state = RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)
    assert state.metadata == {}
    state.set_metadata("brief_input_hash", "abc")

    reloaded = RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)
    assert reloaded.metadata == {"brief_input_hash": "abc"}
    data = json.loads((tmp_path / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    data.pop("metadata")  # a state written before metadata existed still loads
    (tmp_path / MANIFEST_FILENAME).write_text(json.dumps(data), encoding="utf-8")
    assert RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS).metadata == {}


def test_each_artifact_is_hashed_at_most_once_per_instance(tmp_path, monkeypatch):
    _three_stage_run(tmp_path, STAGE_INPUTS)
    calls: dict[str, int] = {}
    real = run_state_module._file_size_and_sha256

    def counting(path):
        calls[str(Path(path).resolve())] = calls.get(str(Path(path).resolve()), 0) + 1
        return real(path)

    monkeypatch.setattr(run_state_module, "_file_size_and_sha256", counting)
    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS, stage_inputs=STAGE_INPUTS)
    assert [state.can_resume_stage(name) for name in ("first", "second", "third")] == [True] * 3
    state.mark_complete()

    assert calls and max(calls.values()) == 1


def test_guard_refusal_happens_before_any_write(tmp_path):
    _three_stage_run(tmp_path, STAGE_INPUTS)
    before = (tmp_path / MANIFEST_FILENAME).read_bytes()

    def refuse(stored):
        assert stored.stage_is_intact("first") is True
        raise RuntimeError("refused by guard")

    with pytest.raises(RuntimeError, match="refused by guard"):
        RunState.load_or_create(
            tmp_path, lane="sideplot", inputs={**INPUTS, "seed": 99}, guard=refuse
        )
    assert (tmp_path / MANIFEST_FILENAME).read_bytes() == before


def test_guard_runs_on_the_same_instance_so_each_artifact_is_hashed_once(tmp_path, monkeypatch):
    _three_stage_run(tmp_path, STAGE_INPUTS)
    calls: dict[str, int] = {}
    real = run_state_module._file_size_and_sha256

    def counting(path):
        calls[str(Path(path).resolve())] = calls.get(str(Path(path).resolve()), 0) + 1
        return real(path)

    monkeypatch.setattr(run_state_module, "_file_size_and_sha256", counting)
    state = RunState.load_or_create(
        tmp_path, lane="sideplot", inputs=INPUTS, stage_inputs=STAGE_INPUTS,
        guard=lambda stored: stored.stage_is_intact("first"),
    )
    assert state.can_resume_stage("second") is True

    assert max(calls.values()) == 1


@pytest.mark.parametrize('failed,other', [('audio', 'visuals'), ('visuals', 'audio')])
def test_independent_sibling_survives_failure_and_invalidates_downstream(tmp_path, failed, other):
    from pipeline.run_state import RunState
    from pipeline.stage_executor import execute_stage
    opts = dict(lane='sideplot', inputs={'v': 1}, independent_groups=[{'audio', 'visuals'}])
    state = RunState.load_or_create(tmp_path, **opts)
    for name in ('audio', 'visuals', 'render'):
        path = tmp_path / name
        execute_stage(state, name, lambda p=path: (p.write_text('data'), [p])[1])
    state.begin_stage(failed)
    state.fail_stage(failed, 'failed')
    resumed = RunState.load_or_create(tmp_path, **opts)
    assert resumed.can_resume_stage(other)
    assert not resumed.can_resume_stage('render')
    assert resumed.stage_is_intact(other)


@pytest.mark.parametrize('damaged,sibling', [('audio', 'visuals'), ('visuals', 'audio')])
def test_independent_sibling_survives_corruption(tmp_path, damaged, sibling):
    from pipeline.run_state import RunState
    from pipeline.stage_executor import execute_stage
    opts = dict(lane='sideplot', inputs={'v': 1}, independent_groups=[{'audio', 'visuals'}])
    state = RunState.load_or_create(tmp_path, **opts)
    for name in ('audio', 'visuals', 'render'):
        path = tmp_path / name
        execute_stage(state, name, lambda p=path: (p.write_text('abcd'), [p])[1])
    (tmp_path / damaged).write_text('wxyz')
    state = RunState.load_or_create(tmp_path, **opts)
    assert not state.can_resume_stage(damaged)
    assert state.can_resume_stage(sibling)
    assert not state.can_resume_stage('render')


def test_new_stage_is_inserted_in_supplied_order(tmp_path):
    from pipeline.run_state import RunState
    from pipeline.stage_executor import execute_stage
    opts = dict(lane='sideplot', inputs={'v': 1}, stage_order=('audio', 'captions', 'render'))
    state = RunState.load_or_create(tmp_path, **opts)
    for name in ('audio', 'render'):
        path = tmp_path / name
        execute_stage(state, name, lambda p=path: (p.write_text('data'), [p])[1])
    state.begin_stage('captions')
    import json
    data = json.loads((tmp_path / 'run_state.json').read_text())
    assert data['stage_order'] == ['audio', 'captions', 'render']
    assert data['stages']['render']['state'] == 'invalidated'
