"""Legacy readers, lane attribution and migration for the v2 run state manifest."""

import json
from dataclasses import asdict
from pathlib import Path

import pytest

from pipeline.advanced_visual_assembler import ClipSegment
from pipeline.artifacts import ContentLayout, RunManifest
from pipeline.run_state import (
    MANIFEST_FILENAME,
    RunState,
    RunStateCorrupt,
    RunStateError,
    deserialize_audit,
    deserialize_story,
    deserialize_visual_result,
    serialize_audit,
    serialize_story,
    serialize_visual_result,
)
from pipeline.story_generator import StoryBlueprint, StoryOutput
from pipeline.viral_strategy import ViralAudit

INPUTS = {"topic": "missing frame", "seed": 7}
LEGACY_FILENAME = "manifest.json"
BACKUP_FILENAME = "manifest.json.v1.bak"


def _legacy_shared(mode="brief", artifact_path=None):
    """Shape written by pipeline.artifacts.RunManifest (schema_version 1)."""
    return {
        "schema_version": 1,
        "run_id": "run-001",
        "created_at": "2026-12-01T00:00:00+00:00",
        "updated_at": "2026-12-01T00:00:00+00:00",
        "inputs": {"mode": mode, "brief_hash": "abc123"},
        "stages": {
            "brief": {
                "status": "completed",
                "artifact": {"path": artifact_path} if artifact_path else None,
                "cache_hit": False,
                "duration_seconds": 1.5,
                "finished_at": "2026-12-01T00:00:02+00:00",
                "error": None,
            },
            "scripts": {
                "status": "running",
                "artifact": None,
                "cache_hit": False,
                "duration_seconds": None,
                "error": None,
                "started_at": "2026-12-01T00:00:03+00:00",
            },
        },
    }


def _legacy_sideplot(status="RUNNING"):
    """Flat shape written by pipeline.sideplot_runner (no schema_version, no stages)."""
    return {
        "run_id": "20261201_000000_000001_ep-1",
        "content_id": "ep-1",
        "status": status,
        "package": "/work/package.json",
        "package_sha256": "deadbeef",
    }


def _write_legacy(run_dir: Path, payload) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / LEGACY_FILENAME
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _snapshot(run_dir: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(run_dir.iterdir()) if p.is_file()}


def make_story():
    blueprint = StoryBlueprint(
        topic="Missing frame",
        declare="The frame was missing.",
        assess="The clip looked normal.",
        isolate="Then the timestamp changed.",
        process="Nobody could explain it.",
        build="It happened twice.",
        reveal="The camera had never stopped.",
        concrete_detail="03:17",
        comment_bait="Would you have noticed it?",
        loop_trigger="Watch the first frame again.",
    )
    return StoryOutput(
        voice_script="The frame was missing. The clip looked normal. Then the timestamp changed.",
        subtitle_script=[("The frame was missing.", 0.0, 1.2)],
        hook_line="The frame was missing",
        duration_seconds=18.0,
        content_category="mystery",
        mood="tense",
        music_mood="tense",
        visual_style="atmospheric",
        blueprint=blueprint,
        emotional_hook_type="curiosity",
        comment_bait=blueprint.comment_bait,
        loop_trigger=blueprint.loop_trigger,
        concrete_detail=blueprint.concrete_detail,
        concept="Missing frame",
        audience_promise="Find the clue",
        visual_beats=[{"start": 0, "end": 2, "direction": "show the frame"}],
        audio_direction="restrained",
        self_critique={"claim_risk": "none"},
    )


# --- v2 manifests: version and lane refusals never write -------------------------


def test_future_version_rejected_without_write(tmp_path):
    RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)
    path = tmp_path / MANIFEST_FILENAME
    future = json.loads(path.read_text(encoding="utf-8"))
    future["schema_version"] = 3
    path.write_text(json.dumps(future, indent=2), encoding="utf-8")
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateError, match="schema"):
        RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert _snapshot(tmp_path) == before


def test_wrong_lane_rejected(tmp_path):
    RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateError, match="lane"):
        RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)

    assert _snapshot(tmp_path) == before


def test_wrong_lane_legacy_manifest_rejected_without_backup_or_migration(tmp_path):
    legacy = _write_legacy(tmp_path, _legacy_shared(mode="brief"))
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateError, match="lane"):
        RunState.load_or_create(tmp_path, lane="clipnova", inputs=INPUTS)

    assert _snapshot(tmp_path) == before
    assert not (tmp_path / BACKUP_FILENAME).exists()
    assert not (tmp_path / MANIFEST_FILENAME).exists()
    assert legacy.is_file()


# --- legacy migration: backup, no trusted outputs, idempotency -------------------


def test_legacy_backup_and_no_trusted_artifacts(tmp_path):
    artifact = tmp_path / "brief.json"
    artifact.write_text("{}", encoding="utf-8")
    original = _write_legacy(tmp_path, _legacy_shared(mode="brief", artifact_path=str(artifact)))
    original_bytes = original.read_bytes()

    state = RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert (tmp_path / BACKUP_FILENAME).read_bytes() == original_bytes
    assert original.read_bytes() == original_bytes
    assert state.status == "running"
    # The brief stage was "completed" with an existing file, but without hashes it is not trusted.
    assert state.can_resume_stage("brief") is False
    assert state.can_resume_stage("scripts") is False
    with pytest.raises(RunStateError):
        state.mark_complete()
    migrated = json.loads((tmp_path / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert migrated["schema_version"] == 2
    assert migrated["lane"] == "brief"
    assert migrated["stage_order"] == ["brief", "scripts"]
    assert all(record["artifacts"] == [] for record in migrated["stages"].values())
    assert all(record["state"] != "complete" for record in migrated["stages"].values())


def test_legacy_migration_refuses_different_existing_backup(tmp_path):
    original = _write_legacy(tmp_path, _legacy_shared(mode="brief"))
    other = b'{"previous": "backup"}'
    (tmp_path / BACKUP_FILENAME).write_bytes(other)
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateError, match="backup"):
        RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert _snapshot(tmp_path) == before
    assert (tmp_path / BACKUP_FILENAME).read_bytes() == other
    assert original.is_file()
    assert not (tmp_path / MANIFEST_FILENAME).exists()


def test_legacy_migration_accepts_identical_existing_backup(tmp_path):
    original = _write_legacy(tmp_path, _legacy_shared(mode="brief"))
    (tmp_path / BACKUP_FILENAME).write_bytes(original.read_bytes())

    state = RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert state.status == "running"
    assert (tmp_path / MANIFEST_FILENAME).is_file()
    assert (tmp_path / BACKUP_FILENAME).read_bytes() == original.read_bytes()


def test_legacy_migration_is_idempotent(tmp_path):
    _write_legacy(tmp_path, _legacy_shared(mode="brief"))
    RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)
    after_first = _snapshot(tmp_path)

    second = RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert _snapshot(tmp_path) == after_first
    assert sorted(after_first) == sorted([LEGACY_FILENAME, BACKUP_FILENAME, MANIFEST_FILENAME])
    assert second.can_resume_stage("brief") is False


def test_real_run_manifest_output_migrates_for_its_lane(tmp_path):
    layout = ContentLayout(tmp_path)
    manifest = RunManifest.create(
        "run-001", layout, {"mode": "clipnova", "clip_list_path": None}, stages=("fetch", "render")
    )
    manifest.finish_stage("fetch", {"path": str(tmp_path / "clips.json")})
    manifest.write()
    run_dir = layout.manifest_path("run-001").parent
    original_bytes = layout.manifest_path("run-001").read_bytes()

    state = RunState.load_or_create(run_dir, lane="clipnova", inputs=INPUTS)

    assert (run_dir / BACKUP_FILENAME).read_bytes() == original_bytes
    assert state.can_resume_stage("fetch") is False
    assert state.can_resume_stage("render") is False


def test_legacy_sideplot_manifest_migrates_for_sideplot_only(tmp_path):
    original = _write_legacy(tmp_path, _legacy_sideplot(status="READY_FOR_REVIEW"))
    original_bytes = original.read_bytes()

    state = RunState.load_or_create(tmp_path, lane="sideplot", inputs=INPUTS)

    assert (tmp_path / BACKUP_FILENAME).read_bytes() == original_bytes
    migrated = json.loads((tmp_path / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert migrated["lane"] == "sideplot"
    assert migrated["stage_order"] == []
    assert state.status == "running"


def test_legacy_sideplot_manifest_refused_for_other_lanes(tmp_path):
    _write_legacy(tmp_path, _legacy_sideplot())
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateError, match="lane"):
        RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize(
    ("mode", "lane"),
    [("shorts", "plotflicks"), ("brief", "brief"), ("clipnova", "clipnova")],
)
def test_legacy_shared_mode_attributes_its_lane(tmp_path, mode, lane):
    _write_legacy(tmp_path, _legacy_shared(mode=mode))

    state = RunState.load_or_create(tmp_path, lane=lane, inputs=INPUTS)

    assert json.loads((tmp_path / MANIFEST_FILENAME).read_text(encoding="utf-8"))["lane"] == lane
    assert state.status == "running"


@pytest.mark.parametrize(
    ("mode", "wrong_lane"),
    [("shorts", "sideplot"), ("brief", "clipnova"), ("clipnova", "brief")],
)
def test_legacy_shared_mode_mismatch_rejected(tmp_path, mode, wrong_lane):
    _write_legacy(tmp_path, _legacy_shared(mode=mode))
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateError, match="lane"):
        RunState.load_or_create(tmp_path, lane=wrong_lane, inputs=INPUTS)

    assert _snapshot(tmp_path) == before

    assert _snapshot(tmp_path) == before


def test_legacy_without_explicit_lane_is_not_guessed(tmp_path):
    payload = _legacy_shared(mode="brief")
    payload["inputs"] = {"brief_hash": "abc123"}  # no explicit mode field
    _write_legacy(tmp_path, payload)
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateError):
        RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert _snapshot(tmp_path) == before


# --- malformed, unknown-version and non-object legacy input is rejected -----------


def _mutate(base, **changes):
    data = json.loads(json.dumps(base))
    for key, value in changes.items():
        if value is ...:
            data.pop(key, None)
        else:
            data[key] = value
    return data


MALFORMED_LEGACY = {
    "list_not_object": ["not", "an", "object"],
    "schema_version_zero": _mutate(_legacy_shared(), schema_version=0),
    "schema_version_string": _mutate(_legacy_shared(), schema_version="1"),
    "schema_version_two_at_legacy_path": _mutate(_legacy_shared(), schema_version=2),
    "schema_version_future": _mutate(_legacy_shared(), schema_version=3),
    "shared_missing_stages": _mutate(_legacy_shared(), stages=...),
    "shared_stages_not_object": _mutate(_legacy_shared(), stages=["brief"]),
    "shared_stage_record_not_object": _mutate(
        _legacy_shared(), stages={"brief": "completed"}
    ),
    "shared_unknown_stage_status": _mutate(
        _legacy_shared(),
        stages={"brief": {"status": "maybe", "artifact": None, "error": None}},
    ),
    "shared_inputs_not_object": _mutate(_legacy_shared(), inputs=["brief"]),
    "shared_run_id_not_string": _mutate(_legacy_shared(), run_id=42),
    "sideplot_missing_package_sha": {
        k: v for k, v in _legacy_sideplot().items() if k != "package_sha256"
    },
    "sideplot_status_not_string": _mutate(_legacy_sideplot(), status=None),
    "unknown_shape_without_version": {"hello": "world"},
}


@pytest.mark.parametrize("payload", list(MALFORMED_LEGACY.values()), ids=list(MALFORMED_LEGACY))
def test_malformed_legacy_manifest_rejected_without_write(tmp_path, payload):
    _write_legacy(tmp_path, payload)
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateError):
        RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert _snapshot(tmp_path) == before


def test_non_json_legacy_manifest_rejected_without_write(tmp_path):
    (tmp_path / LEGACY_FILENAME).write_bytes(b"{not json")
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateCorrupt):
        RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert _snapshot(tmp_path) == before


def test_v2_manifest_with_legacy_schema_is_rejected_without_write(tmp_path):
    (tmp_path / MANIFEST_FILENAME).write_text(
        json.dumps(_legacy_shared(mode="brief"), indent=2), encoding="utf-8"
    )
    before = _snapshot(tmp_path)

    with pytest.raises(RunStateError):
        RunState.load_or_create(tmp_path, lane="brief", inputs=INPUTS)

    assert _snapshot(tmp_path) == before


# --- pre-existing serialization helpers still round-trip --------------------------


def test_legacy_serializer_roundtrip(tmp_path):
    restored = deserialize_story(serialize_story(make_story()))
    assert restored.voice_script == make_story().voice_script
    assert restored.subtitle_script[0] == make_story().subtitle_script[0]
    assert restored.blueprint.reveal == "The camera had never stopped."
    assert restored.visual_beats[0]["direction"] == "show the frame"

    audit = ViralAudit(
        score=81.5,
        grade="B",
        subscores={"retention": 9.0},
        metrics={"word_count": 36},
        strengths=["specific"],
        risks=["slow"],
        recommendations=["tighten"],
    )
    assert deserialize_audit(serialize_audit(audit)) == audit

    assert deserialize_visual_result(serialize_visual_result("/clips/a.mp4", False)) == (
        "/clips/a.mp4",
        False,
    )
    clips = [ClipSegment(path="/clips/a.mp4", start_time=1.0, duration=2.5, theme="calm", intensity=2)]
    restored_clips, multi = deserialize_visual_result(serialize_visual_result(clips, True))
    assert multi is True
    assert [asdict(clip) for clip in restored_clips] == [asdict(clip) for clip in clips]

    layout = ContentLayout(tmp_path)
    manifest = RunManifest.create("run-001", layout, {"mode": "brief"}, stages=("brief", "scripts"))
    manifest.finish_stage("brief", {"path": str(tmp_path / "brief.json")})
    manifest.write()
    loaded = RunManifest.load(layout.manifest_path("run-001"))
    assert loaded.data == manifest.data
    assert loaded.is_complete("brief") is True


BRIEF_PIPELINE = ("brief", "scripts", "audio", "assets", "edit", "render", "package", "qa")
CLIPNOVA_PIPELINE = ("fetch", "ingest", "highlights", "commentary", "render", "package", "qa")


@pytest.mark.parametrize(
    "lane, mode, stages",
    [("brief", "brief", BRIEF_PIPELINE), ("clipnova", "clipnova", CLIPNOVA_PIPELINE)],
)
def test_real_run_manifest_migrates_in_pipeline_order(tmp_path, lane, mode, stages):
    """RunManifest writes sorted keys; a migrated run must keep the lane's pipeline order, not alphabetical."""
    layout = ContentLayout(tmp_path)
    manifest = RunManifest.create("run-001", layout, {"mode": mode}, stages=stages)
    for name in stages:
        manifest.finish_stage(name, None)
    manifest.write()
    run_dir = layout.manifest_path("run-001").parent

    RunState.load_or_create(run_dir, lane=lane, inputs=INPUTS)

    migrated = json.loads((run_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert migrated["stage_order"] == list(stages)


def test_lane_stage_orders_match_the_lanes_own_stage_tuples():
    import pipeline.run_state as run_state_module
    from pipeline import brief_runner
    from pipeline.clipnova.runner import CLIPNOVA_STAGES

    orders = run_state_module.LANE_STAGE_ORDERS
    assert tuple(orders["brief"]) == tuple(brief_runner.BRIEF_STAGES)
    assert tuple(orders["clipnova"]) == tuple(CLIPNOVA_STAGES)


def test_real_legacy_fruit_inserts_new_captions_before_downstream_stages(tmp_path):
    """The real seven-stage writer predates captions; its insertion must not invalidate it later."""
    from pipeline.artifacts import STAGES

    order = ('trends', 'scripts', 'audio', 'captions', 'assets', 'render', 'package', 'qa')
    layout = ContentLayout(tmp_path)
    legacy = RunManifest.create('fruit-real', layout, {'mode': 'shorts'}, stages=STAGES)
    for name in STAGES:
        legacy.finish_stage(name, None)
    legacy.write()
    run_dir = layout.manifest_path('fruit-real').parent
    state = RunState.load_or_create(run_dir, lane='plotflicks', inputs=INPUTS, stage_order=order)
    for name in order:
        state.begin_stage(name)
        state.complete_stage(name, [])
    state.mark_complete()
    data = json.loads((run_dir / MANIFEST_FILENAME).read_text(encoding='utf-8'))
    assert data['stage_order'] == list(order)
    assert data['stages']['captions']['state'] == 'complete'
    assert data['status'] == 'complete'
