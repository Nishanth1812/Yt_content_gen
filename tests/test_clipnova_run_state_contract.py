"""ClipNova lane contract for the shared run state (P2 Task 6).

Part 1 characterises ``ClipNovaRunner.run`` with every heavy stage faked: stage order, arguments,
outputs, error propagation and the QA/export gates must not change. The clip files, the staging
copies, the report and the export are real, so the run owns its inputs and the gates see real files.

Part 2 proves the durable restart behaviour: a crash after a stage starts reruns it, intact completed
work is reused, changed relevant configuration reruns the affected stages and their downstream only,
same-size corruption reruns the corrupted stage and downstream, a failed QA verdict is never reused,
the terminal status is ``complete`` only after export, legacy state is backed up and migrated, future
or wrong-lane state is refused without being overwritten, a changed source clip is refused, and every
recorded artifact is run-owned and root-relative so a moved content root resumes without work.
"""

from __future__ import annotations

import json
import shutil
import types
from contextlib import ExitStack, contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from pipeline.artifacts import ContentLayout, LEGACY_MANIFEST_FILENAME, RunManifest
from pipeline.clipnova.commentary import CommentaryScript
from pipeline.clipnova.highlights import HighlightWindow
from pipeline.clipnova.runner import ClipNovaRunner

LANE_STAGES = ("fetch", "ingest", "highlights", "commentary", "render", "package", "qa")
MANIFEST = "run_state.json"

# Mocked work in stage order for the two-clip world (alpha, beta), one highlight each.
HIGHLIGHT_CALLS = ["detect", "detect"]
COMMENTARY_CALLS = ["commentary", "voiceover", "commentary", "voiceover"]
RENDER_CALLS = ["render", "used", "render", "used"]
PACKAGE_CALLS = ["thumbnail", "variants", "thumbnail", "variants"]
QA_CALLS = ["validate", "validate"]
FIRST_RUN_CALLS = HIGHLIGHT_CALLS + COMMENTARY_CALLS + RENDER_CALLS + PACKAGE_CALLS + QA_CALLS
RENDER_AND_DOWNSTREAM = RENDER_CALLS + PACKAGE_CALLS + QA_CALLS
HIGHLIGHTS_AND_DOWNSTREAM = HIGHLIGHT_CALLS + COMMENTARY_CALLS + RENDER_AND_DOWNSTREAM
REUSED_THROUGH_COMMENTARY = ["fetch", "ingest", "highlights", "commentary"]


def _config(**overrides):
    values = dict(
        clipnova_min_highlight_duration=15.0,
        clipnova_max_highlight_duration=30.0,
        clipnova_max_highlights=1,
        clipnova_enable_commentary=True,
        clipnova_highlight_energy_threshold=1.5,
        clipnova_commentary_provider="openrouter",
        clipnova_commentary_voice="en-US-ChristopherNeural",
        clipnova_game_audio_volume=0.25,
        clipnova_commentary_volume=1.0,
        clipnova_max_clip_seconds=30.0,
        target_resolution=(1080, 1920),
        clipnova_max_clips=1,
        clipnova_max_source_minutes=30,
        clipnova_region="US",
    )
    values.update(overrides)
    return types.SimpleNamespace(**values)


class World:
    """Two local clips and fake heavy stages that record every call in order."""

    def __init__(self, root: Path, monkeypatch) -> None:
        self.root = root
        monkeypatch.chdir(root)
        self.content_root = root / "Content"
        self.config = _config()
        self.calls: list[str] = []
        self.args: dict[str, list[dict]] = {}
        self.errors: dict[str, BaseException] = {}
        self.rejected: dict[str, str] = {}
        self.render_tag = ""  # appended to every rendered file, so a changed render produces new bytes
        self.real_commentary = False  # True: run the real commentary generator (provider transport stubbed)
        self.alpha = root / "alpha.mp4"
        self.beta = root / "beta.mp4"
        self.alpha.write_bytes(b"alpha clip input")
        self.beta.write_bytes(b"beta clip input")
        self.clip_list = root / "clips.txt"
        self.clip_list.write_text(f"{self.alpha}\n{self.beta}\n", encoding="utf-8")
        monkeypatch.setenv("YT_OUTPUT_ROOT", str(root / "exports"))

    @property
    def exports(self) -> Path:
        return self.root / "exports" / "ClipNova"

    def log(self, name: str, **fields) -> None:
        self.calls.append(name)
        self.args.setdefault(name, []).append(fields)
        if name in self.errors:
            raise self.errors[name]

    def reset_calls(self) -> None:
        self.calls.clear()
        self.args.clear()

    # Fakes for the heavy stages. Signatures follow the real functions the runner calls.
    def detect(self, path, clip_id, **kwargs):
        self.log("detect", clip_id=clip_id)
        return [HighlightWindow(clip_id=clip_id, start=0.0, end=1.0, energy_score=1.0)]

    def commentary(self, source, highlight, energy_threshold, provider):
        self.log("commentary", clip_id=source.clip_id, provider=provider)
        return CommentaryScript(clip_id=source.clip_id, text=f"Commentary for {source.clip_id}", tone="reaction")

    def voiceover(self, text, output_path, voice=None, **kwargs):
        self.log("voiceover", voice=voice)
        Path(output_path).write_bytes(text.encode("utf-8"))
        return 1.0

    def render(self, source_path, output_path, clip_id, *, highlight, hook_text, voiceover_path, **kwargs):
        output = Path(output_path)
        self.log("render", output=output.name, source=Path(source_path).name, hook=hook_text,
                 voiceover=Path(voiceover_path).name if voiceover_path else None)
        output.write_bytes(f"render {output.name}{self.render_tag}".encode("utf-8"))
        return output

    def thumbnail(self, video_path, output_path, **kwargs):
        self.log("thumbnail", output=Path(output_path).name)
        Path(output_path).write_bytes(b"\xff\xd8cover " + Path(output_path).name.encode("utf-8"))
        return True

    def variants(self, base_thumbnail, output_dir, stem):
        self.log("variants", stem=stem)
        paths = [Path(output_dir) / f"{stem}_thumbnail_{name}.jpg" for name in ("red", "orange")]
        for path in paths:
            path.write_bytes(b"\xff\xd8variant")
        return paths

    def validate(self, video_path, **kwargs):
        name = Path(video_path).name
        self.log("validate", output=name)
        if name in self.rejected:
            return {"passed": False, "reason": self.rejected[name]}
        return {"passed": True, "reason": "ok"}

    def used(self, content_root, source):
        self.log("used", clip_id=source.clip_id)

    @contextmanager
    def patched(self):
        runner = "pipeline.clipnova.runner."
        with ExitStack() as stack:
            stack.enter_context(patch(runner + "detect_highlights_from_audio", new=self.detect))
            if not self.real_commentary:
                stack.enter_context(patch(runner + "generate_commentary_script", new=self.commentary))
            stack.enter_context(patch(runner + "synthesize_voiceover", new=self.voiceover))
            stack.enter_context(patch(runner + "create_viral_gaming_clip", new=self.render))
            stack.enter_context(patch(runner + "extract_clip_thumbnail", new=self.thumbnail))
            stack.enter_context(patch(runner + "generate_thumbnail_variants", new=self.variants))
            stack.enter_context(patch(runner + "validate_clipnova_output", new=self.validate))
            stack.enter_context(patch(runner + "record_used_clip", new=self.used))
            yield


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    return World(tmp_path, monkeypatch)


def _run(world: World, *, resume: str | None = None, config=None, clips: Path | None = None):
    with world.patched():
        runner = ClipNovaRunner(content_root=world.content_root, config=config or world.config, run_id=resume)
        return runner.run(clips if clips is not None else world.clip_list)


def _run_dirs(world: World) -> list[Path]:
    final = world.content_root / "Final Videos"
    return sorted(p for p in final.iterdir() if p.is_dir()) if final.exists() else []


def _state_path(run_dir: Path) -> Path:
    return run_dir / MANIFEST


def _state(run_dir: Path) -> dict:
    return json.loads(_state_path(run_dir).read_text(encoding="utf-8"))


def _events(run_dir: Path) -> list[dict]:
    path = run_dir / "events.jsonl"
    if not path.is_file():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


def _resumed_since(run_dir: Path, mark: int) -> list[str]:
    return [e["stage"] for e in _events(run_dir)[mark:] if e.get("event") == "stage_resumed"]


def _corrupt_same_size(path: Path) -> None:
    path.write_bytes(b"X" * path.stat().st_size)


# --- Part 1: characterisation of the existing entry point -------------------------------------


def test_existing_cli_stage_order_and_outputs(world):
    result = _run(world)

    assert world.calls == FIRST_RUN_CALLS
    assert result.status == "complete" and result.success and result.passed_qa
    assert (result.ingested, result.highlights, result.commentary, result.rendered) == (2, 2, 2, 2)
    assert [call["output"] for call in world.args["render"]] == ["alpha_01.mp4", "beta_01.mp4"]
    assert [call["voiceover"] for call in world.args["render"]] == ["alpha_01_voiceover.mp3", "beta_01_voiceover.mp3"]
    assert [call["hook"] for call in world.args["render"]] == ["alpha", "beta"]
    assert all(Path(call["source"]).name.startswith(("alpha-", "beta-")) for call in world.args["render"])

    run_dir = result.final_videos_dir
    assert sorted(p.name for p in run_dir.glob("*.mp4")) == ["alpha_01.mp4", "beta_01.mp4"]
    report = json.loads((run_dir / "qa_report.json").read_text(encoding="utf-8"))
    assert [item["status"] for item in report["results"]] == ["PASS", "PASS"]

    # Export: one folder per output, holding exactly the three shipped files.
    folders = sorted(p.name for p in world.exports.iterdir())
    assert folders == [f"{result.run_id}_alpha_01", f"{result.run_id}_beta_01"]
    for folder in world.exports.iterdir():
        assert {p.name for p in folder.iterdir()} == {"master.mp4", "cover.jpg", "metadata.txt"}


def test_existing_cli_error_paths_unchanged(world):
    result = _run(world, clips=world.root / "missing.txt")
    assert result.status == "failed" and not result.success
    assert world.calls == []

    world.errors["render"] = RuntimeError("boom")
    result = _run(world)
    assert result.status == "failed" and not result.success
    assert "render: boom" in result.reason
    assert not world.exports.exists()


def test_rejected_output_blocks_the_run_and_exports_nothing(world):
    world.rejected["beta_01.mp4"] = "wrong fruit colour"
    result = _run(world)
    assert result.status == "failed" and not result.success
    assert "wrong fruit colour" in result.reason
    assert not world.exports.exists()


@pytest.mark.parametrize("stage", ["detect", "commentary"])
def test_each_stage_failure_is_reported_and_stops_the_run(world, stage):
    world.errors[stage] = RuntimeError(f"{stage} exploded")
    result = _run(world)
    assert result.status == "failed" and not result.success
    assert "render" not in world.calls and "validate" not in world.calls


# --- Part 2: restart and integrity -----------------------------------------------------------


def test_intact_completed_work_is_reused_with_zero_work(world):
    first = _run(world)
    assert first.success
    world.reset_calls()
    mark = len(_events(first.final_videos_dir))

    second = _run(world, resume=first.run_id)

    assert second.success and second.status == "complete"
    assert world.calls == []
    assert _resumed_since(first.final_videos_dir, mark) == list(LANE_STAGES)
    assert _state(first.final_videos_dir)["status"] == "complete"


def test_crash_after_stage_start_reruns_that_stage(world):
    import pipeline.stage_executor as stage_executor

    # A hard kill leaves the attempt persisted as running: no failure record is written.
    world.errors["render"] = KeyboardInterrupt()
    with patch.object(stage_executor, "_record_failure", lambda state, name, exc: None):
        with pytest.raises(KeyboardInterrupt):
            _run(world)
    run_dir = _run_dirs(world)[0]
    assert _state(run_dir)["stages"]["render"]["state"] == "running"

    world.errors.clear()
    world.reset_calls()
    mark = len(_events(run_dir))
    result = _run(world, resume=run_dir.name)

    assert result.success
    assert world.calls == RENDER_AND_DOWNSTREAM
    assert _resumed_since(run_dir, mark) == REUSED_THROUGH_COMMENTARY


@pytest.mark.parametrize(
    "change, expected_calls, expected_resumed",
    [
        ({"clipnova_max_highlight_duration": 20.0}, HIGHLIGHTS_AND_DOWNSTREAM, ["fetch", "ingest"]),
        ({"clipnova_game_audio_volume": 0.5}, RENDER_AND_DOWNSTREAM, REUSED_THROUGH_COMMENTARY),
        ({"clipnova_region": "EU"}, [], list(LANE_STAGES)),  # not used by a clip-list run
    ],
)
def test_changed_configuration_reruns_affected_stages_only(world, change, expected_calls, expected_resumed):
    first = _run(world)
    assert first.success
    world.reset_calls()
    mark = len(_events(first.final_videos_dir))

    second = _run(world, resume=first.run_id, config=_config(**change))

    assert second.success
    assert world.calls == expected_calls
    assert _resumed_since(first.final_videos_dir, mark) == expected_resumed


@pytest.mark.parametrize(
    "folder, name, expected_calls, expected_resumed",
    [
        ("Final Videos", "alpha_01.mp4", RENDER_AND_DOWNSTREAM, REUSED_THROUGH_COMMENTARY),
        ("Scripts", "alpha_highlights.json", HIGHLIGHTS_AND_DOWNSTREAM, ["fetch", "ingest"]),
    ],
)
def test_same_size_corruption_reruns_that_stage_and_downstream(world, folder, name, expected_calls, expected_resumed):
    first = _run(world)
    assert first.success
    run_dir = first.final_videos_dir
    _corrupt_same_size(world.content_root / folder / first.run_id / name)
    world.reset_calls()
    mark = len(_events(run_dir))

    second = _run(world, resume=first.run_id)

    assert second.success
    assert world.calls == expected_calls
    assert _resumed_since(run_dir, mark) == expected_resumed


def test_failed_qa_verdict_is_not_reused(world):
    world.rejected["beta_01.mp4"] = "broken second output"
    first = _run(world)
    assert first.status == "failed"
    world.rejected.clear()
    world.reset_calls()

    second = _run(world, resume=first.run_id)

    assert second.status == "complete" and second.success
    assert world.calls == QA_CALLS


def test_failed_export_is_not_terminal_and_resume_exports(world, monkeypatch):
    import pipeline.clipnova.runner as runner

    real_export = runner._export_output

    def refused(*args, **kwargs):
        raise ValueError("export refused for the test")

    monkeypatch.setattr(runner, "_export_output", refused)
    first = _run(world)
    assert first.status == "failed" and not first.success
    assert "export refused" in first.reason
    assert _state(first.final_videos_dir)["status"] != "complete"

    monkeypatch.setattr(runner, "_export_output", real_export)
    world.reset_calls()
    second = _run(world, resume=first.run_id)

    # The refused export left QA unverified, so QA runs again; everything before it is reused.
    assert second.status == "complete" and second.success
    assert world.calls == QA_CALLS
    assert _state(first.final_videos_dir)["status"] == "complete"


def test_per_output_upstream_change_reruns_qa_and_export_for_every_output(world):
    first = _run(world)
    assert first.success
    run_dir = first.final_videos_dir
    state = _state(run_dir)
    recorded = {(entry["root"], entry["path"]) for entry in state["stages"]["render"]["artifacts"]}
    assert recorded == {("final", "alpha_01.mp4"), ("final", "beta_01.mp4")}

    _corrupt_same_size(run_dir / "beta_01.mp4")
    world.reset_calls()
    second = _run(world, resume=first.run_id)

    assert second.success
    assert world.calls == RENDER_AND_DOWNSTREAM
    assert [call["output"] for call in world.args["validate"]] == ["alpha_01.mp4", "beta_01.mp4"]
    assert len(list(world.exports.iterdir())) == 2
    for folder in world.exports.iterdir():
        assert {p.name for p in folder.iterdir()} == {"master.mp4", "cover.jpg", "metadata.txt"}


def test_every_recorded_artifact_is_root_relative_and_run_owned(world):
    result = _run(world)
    state = _state(result.final_videos_dir)
    for name, record in state["stages"].items():
        for entry in record["artifacts"]:
            assert "root" in entry, name
            assert not Path(entry["path"]).is_absolute(), name
    assert state["lane"] == "clipnova"
    assert state["status"] == "complete"
    staged = [e for e in state["stages"]["ingest"]["artifacts"] if e["path"].endswith(".mp4")]
    assert {e["root"] for e in staged} == {"assets"}


def test_moved_content_root_reuses_every_stage_and_refuses_export_safely(world):
    # Stage checkpoints are root-relative, so every stage is reused after a move. The QA evidence binds
    # the absolute deliverable paths (P1b), so the export refuses the moved files instead of re-pointing them.
    first = _run(world)
    assert first.success
    moved = world.root / "MovedContent"
    shutil.move(str(world.content_root), str(moved))
    moved_run = moved / "Final Videos" / first.run_id
    mark = len(_events(moved_run))
    world.reset_calls()

    with world.patched():
        runner = ClipNovaRunner(content_root=moved, config=world.config, run_id=first.run_id)
        second = runner.run(world.clip_list)

    assert world.calls == []
    assert _resumed_since(moved_run, mark) == list(LANE_STAGES)
    assert second.status == "failed" and not second.success
    assert "Missing passing QA evidence" in second.reason
    assert _state(moved_run)["status"] != "complete"


def test_changed_source_clip_is_refused_without_write(world):
    first = _run(world)
    assert first.success
    run_dir = first.final_videos_dir
    before = _state_path(run_dir).read_bytes()
    world.alpha.write_bytes(b"alpha clip input, edited after the run started")
    world.reset_calls()

    second = _run(world, resume=first.run_id)

    assert second.status == "failed" and not second.success
    assert "start a new run" in second.reason
    assert _state_path(run_dir).read_bytes() == before
    assert world.calls == []


def test_future_version_state_is_rejected_without_write(world, capsys):
    from run_pipeline import run_clipnova

    first = _run(world)
    run_dir = first.final_videos_dir
    data = _state(run_dir)
    data["schema_version"] = 3
    raw = json.dumps(data).encode("utf-8")
    _state_path(run_dir).write_bytes(raw)
    world.reset_calls()

    result = _run(world, resume=first.run_id)
    assert result.status == "failed"
    assert "unsupported run_state schema" in result.reason
    assert _state_path(run_dir).read_bytes() == raw
    assert world.calls == []

    with world.patched():
        assert run_clipnova(world.clip_list, content_root=world.content_root, resume_run_id=first.run_id) != 0
    assert "unsupported run_state schema" in capsys.readouterr().out
    assert _state_path(run_dir).read_bytes() == raw


def test_wrong_lane_state_is_rejected_without_write(world):
    first = _run(world)
    run_dir = first.final_videos_dir
    data = _state(run_dir)
    data["lane"] = "brief"
    raw = json.dumps(data).encode("utf-8")
    _state_path(run_dir).write_bytes(raw)
    world.reset_calls()

    result = _run(world, resume=first.run_id)

    assert result.status == "failed"
    assert "belongs to lane 'brief'" in result.reason
    assert _state_path(run_dir).read_bytes() == raw
    assert world.calls == []


def test_wrong_lane_legacy_manifest_is_refused_without_backup(world):
    layout = ContentLayout(world.content_root)
    run_id = "legacy_brief_run"
    paths = layout.ensure_run(run_id)
    legacy = {
        "schema_version": 1,
        "run_id": run_id,
        "inputs": {"mode": "brief"},
        "stages": {"brief": {"status": "completed", "artifact": None}},
    }
    raw = json.dumps(legacy).encode("utf-8")
    (paths["final"] / LEGACY_MANIFEST_FILENAME).write_bytes(raw)
    world.reset_calls()

    result = _run(world, resume=run_id)

    assert result.status == "failed"
    assert "belongs to lane 'brief'" in result.reason
    assert not (paths["final"] / (LEGACY_MANIFEST_FILENAME + ".v1.bak")).exists()
    assert not _state_path(paths["final"]).exists()
    assert (paths["final"] / LEGACY_MANIFEST_FILENAME).read_bytes() == raw
    assert world.calls == []


def test_legacy_clipnova_manifest_is_backed_up_migrated_and_never_trusted(world):
    layout = ContentLayout(world.content_root)
    run_id = "legacy_clipnova_run"
    manifest = RunManifest.create(
        run_id, layout, {"mode": "clipnova", "clip_list_path": str(world.clip_list)}, stages=LANE_STAGES,
    )
    for stage in LANE_STAGES:
        manifest.finish_stage(stage, None)
    manifest.data["outputs"] = {"status": "complete", "qa": {"passed": True}, "exports": [], "video_dir": ""}
    manifest.write()
    legacy_path = layout.manifest_path(run_id)
    # A real legacy run kept its ingestion report: valid evidence that the sources are unchanged.
    scripts = layout.ensure_run(run_id)["scripts"]
    (scripts / "ingestion_report.json").write_text(json.dumps({
        "accepted": [{"clip_id": "alpha", "path": "Working/alpha.mp4", "sha256": _sha(world.alpha)}],
        "rejected": [],
        "skipped": [{"clip_id": "beta", "path": "Working/beta.mp4", "sha256": _sha(world.beta)}],
    }), encoding="utf-8")
    raw = legacy_path.read_bytes()

    result = _run(world, resume=run_id)

    run_dir = legacy_path.parent
    assert result.success
    assert (run_dir / (LEGACY_MANIFEST_FILENAME + ".v1.bak")).read_bytes() == raw
    state = _state(run_dir)
    assert state["migrated_from"]["file"] == LEGACY_MANIFEST_FILENAME
    # Nothing recorded in the legacy file is trusted: every stage reruns.
    assert world.calls == FIRST_RUN_CALLS


class _ProviderResponse:
    """The minimal shape of a ``requests`` response that core.gemini_client reads."""

    def __init__(self, payload: dict) -> None:
        self.ok = True
        self.status_code = 200
        self.headers: dict[str, str] = {}
        self.text = json.dumps(payload)
        self._payload = payload

    def json(self) -> dict:
        return self._payload


def test_secrets_never_enter_run_state_or_events(world, monkeypatch):
    # The real commentary generator runs; only the provider's HTTP transport is stubbed. The key therefore
    # reaches the request exactly as in production, and must still stay out of every file the run writes.
    secret = "sk-test-secret-value-7731"
    for name in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "ELEVENLABS_API_KEY"):
        monkeypatch.setenv(name, secret)
    world.real_commentary = True
    seen_auth: list[str] = []

    def fake_post(url, headers=None, json=None, timeout=None):
        seen_auth.append((headers or {}).get("Authorization", ""))
        return _ProviderResponse({"choices": [{"message": {"content": "Sharp play, huge finish!"},
                                               "finish_reason": "stop"}]})

    with patch("core.gemini_client.requests.post", new=fake_post):
        first = _run(world)
    assert first.success
    assert seen_auth and all(auth == f"Bearer {secret}" for auth in seen_auth)  # the key reached the transport
    run_dir = first.final_videos_dir
    assert any(e.get("event") == "stage_completed" for e in _events(run_dir))
    for path in [_state_path(run_dir), run_dir / "events.jsonl", *run_dir.glob("*.json")]:
        assert secret not in path.read_text(encoding="utf-8"), path.name
    for path in (world.content_root / "Scripts" / first.run_id).glob("*.json"):
        assert secret not in path.read_text(encoding="utf-8"), path.name
    commentary = list((world.content_root / "Scripts" / first.run_id).glob("*_commentary.json"))
    assert commentary and all("Sharp play" in p.read_text(encoding="utf-8") for p in commentary)  # real text came back

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-rotated-value-0042")
    world.reset_calls()
    assert _run(world, resume=first.run_id).success
    assert world.calls == []


def test_benchmark_reads_a_clipnova_run(world):
    from pipeline.benchmark import summarize_manifests

    result = _run(world)
    assert result.success
    summary = summarize_manifests(world.content_root)
    assert summary["run_count"] == 1
    assert summary["invalid_manifests"] == 0
    assert summary["video_bytes"] == len(b"render alpha_01.mp4")
    assert "render" in summary["stage_medians_seconds"]


# --- Part 3: fix round 1 (review 1) -----------------------------------------------------------


def _legacy_clipnova_run(world: World, run_id: str, ingest_sha: str) -> Path:
    """A pre-v2 ClipNova run as ``RunManifest`` writes it, plus the legacy ingestion report."""
    layout = ContentLayout(world.content_root)
    manifest = RunManifest.create(
        run_id, layout, {"mode": "clipnova", "clip_list_path": str(world.clip_list)}, stages=LANE_STAGES,
    )
    for stage in LANE_STAGES:
        manifest.finish_stage(stage, None)
    manifest.write()
    scripts = layout.ensure_run(run_id)["scripts"]
    report = {
        "accepted": [{"clip_id": "alpha", "path": "Working/alpha.mp4", "sha256": ingest_sha, "bytes_copied": 1}],
        "rejected": [],
        "skipped": [{"clip_id": "beta", "path": "Working/beta.mp4", "sha256": _sha(world.beta)}],
    }
    (scripts / "ingestion_report.json").write_text(json.dumps(report), encoding="utf-8")
    return layout.manifest_path(run_id)


def _sha(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_corrupt_ingest_record_does_not_hide_a_changed_source(world):
    first = _run(world)
    assert first.success
    run_dir = first.final_videos_dir
    _corrupt_same_size(world.content_root / "Scripts" / first.run_id / "ingested.json")
    world.alpha.write_bytes(b"alpha EDITED after the run started")
    before = _state_path(run_dir).read_bytes()
    world.reset_calls()

    second = _run(world, resume=first.run_id)

    assert second.status == "failed" and not second.success
    assert "start a new run" in second.reason
    assert _state_path(run_dir).read_bytes() == before
    assert world.calls == []


def test_corrupt_ingest_record_with_unchanged_source_reruns_ingest_and_downstream(world):
    first = _run(world)
    assert first.success
    run_dir = first.final_videos_dir
    _corrupt_same_size(world.content_root / "Scripts" / first.run_id / "ingested.json")
    world.reset_calls()
    mark = len(_events(run_dir))

    second = _run(world, resume=first.run_id)

    assert second.success
    assert world.calls == HIGHLIGHTS_AND_DOWNSTREAM
    assert _resumed_since(run_dir, mark) == ["fetch"]


def test_legacy_clipnova_manifest_with_changed_source_is_refused_without_write_or_backup(world):
    run_id = "legacy_changed_source"
    legacy_path = _legacy_clipnova_run(world, run_id, ingest_sha=_sha(world.alpha))
    world.alpha.write_bytes(b"alpha EDITED before the legacy run resumed")
    raw = legacy_path.read_bytes()
    world.reset_calls()

    result = _run(world, resume=run_id)

    assert result.status == "failed" and not result.success
    assert "start a new run" in result.reason
    assert legacy_path.read_bytes() == raw
    assert not (legacy_path.parent / (LEGACY_MANIFEST_FILENAME + ".v1.bak")).exists()
    assert not _state_path(legacy_path.parent).exists()
    assert world.calls == []


def test_adding_a_commentary_key_reruns_commentary_and_downstream(world, monkeypatch):
    for name in ("OPENROUTER_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    first = _run(world)
    assert first.success
    run_dir = first.final_videos_dir
    world.reset_calls()
    mark = len(_events(run_dir))
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-route-probe-value")

    second = _run(world, resume=first.run_id)

    assert second.success
    assert world.calls == COMMENTARY_CALLS + RENDER_AND_DOWNSTREAM
    assert _resumed_since(run_dir, mark) == ["fetch", "ingest", "highlights"]


def test_config_change_after_export_reexports_under_a_new_folder_and_keeps_the_old_export(world):
    first = _run(world)
    assert first.success
    run_id = first.run_id
    old_folder = world.exports / f"{run_id}_alpha_01"
    old_master = (old_folder / "master.mp4").read_bytes()
    world.render_tag = " volume=0.5"
    world.reset_calls()
    changed = _config(clipnova_game_audio_volume=0.5)

    second = _run(world, resume=run_id, config=changed)

    assert second.success and second.status == "complete"
    assert world.calls == RENDER_AND_DOWNSTREAM
    new_folder = world.exports / f"{run_id}_alpha_01_a2"
    assert {p.name for p in new_folder.iterdir()} == {"master.mp4", "cover.jpg", "metadata.txt"}
    assert (new_folder / "master.mp4").read_bytes() == b"render alpha_01.mp4 volume=0.5"
    assert (old_folder / "master.mp4").read_bytes() == old_master

    exports = _state(first.final_videos_dir)["metadata"]["exports"]
    assert exports["alpha_01"] == [f"{run_id}_alpha_01", f"{run_id}_alpha_01_a2"]

    # A further resume with the same configuration reuses the finished exports: nothing runs, nothing is added.
    world.reset_calls()
    third = _run(world, resume=run_id, config=changed)
    assert third.success and world.calls == []
    assert len(list(world.exports.iterdir())) == 4


# --- Part 4: fail-closed source identity (review 2) -------------------------------------------


def _legacy_report_path(world: World, run_id: str) -> Path:
    return ContentLayout(world.content_root).ensure_run(run_id)["scripts"] / "ingestion_report.json"


def test_legacy_run_with_missing_ingestion_report_and_edited_clip_is_refused_without_write_or_backup(world):
    run_id = "legacy_missing_report"
    legacy_path = _legacy_clipnova_run(world, run_id, ingest_sha=_sha(world.alpha))
    _legacy_report_path(world, run_id).unlink()
    world.alpha.write_bytes(b"alpha EDITED, and the evidence is gone")
    raw = legacy_path.read_bytes()
    world.reset_calls()

    result = _run(world, resume=run_id)

    assert result.status == "failed" and not result.success
    assert "source identity cannot be verified" in result.reason
    assert "start a new run" in result.reason
    assert legacy_path.read_bytes() == raw
    assert not (legacy_path.parent / (LEGACY_MANIFEST_FILENAME + ".v1.bak")).exists()
    assert not _state_path(legacy_path.parent).exists()
    assert world.calls == []


def test_legacy_run_with_corrupt_ingestion_report_is_refused_without_write_or_backup(world):
    run_id = "legacy_corrupt_report"
    legacy_path = _legacy_clipnova_run(world, run_id, ingest_sha=_sha(world.alpha))
    _legacy_report_path(world, run_id).write_text("{not valid json", encoding="utf-8")
    raw = legacy_path.read_bytes()
    world.reset_calls()

    result = _run(world, resume=run_id)

    assert result.status == "failed" and not result.success
    assert "source identity cannot be verified" in result.reason
    assert legacy_path.read_bytes() == raw
    assert not (legacy_path.parent / (LEGACY_MANIFEST_FILENAME + ".v1.bak")).exists()
    assert not _state_path(legacy_path.parent).exists()
    assert world.calls == []


def test_legacy_clip_without_a_recorded_digest_is_refused_without_write_or_backup(world):
    run_id = "legacy_no_digest"
    legacy_path = _legacy_clipnova_run(world, run_id, ingest_sha=_sha(world.alpha))
    report = json.loads(_legacy_report_path(world, run_id).read_text(encoding="utf-8"))
    report["accepted"] = []  # alpha is in the clip list but the report never recorded its digest
    _legacy_report_path(world, run_id).write_text(json.dumps(report), encoding="utf-8")
    raw = legacy_path.read_bytes()
    world.reset_calls()

    result = _run(world, resume=run_id)

    assert result.status == "failed" and not result.success
    assert "source identity cannot be verified" in result.reason
    assert legacy_path.read_bytes() == raw
    assert not (legacy_path.parent / (LEGACY_MANIFEST_FILENAME + ".v1.bak")).exists()
    assert world.calls == []


def test_legacy_run_with_valid_report_and_unchanged_sources_migrates_and_reruns(world):
    run_id = "legacy_valid_report"
    legacy_path = _legacy_clipnova_run(world, run_id, ingest_sha=_sha(world.alpha))
    raw = legacy_path.read_bytes()
    world.reset_calls()

    result = _run(world, resume=run_id)

    assert result.success
    assert (legacy_path.parent / (LEGACY_MANIFEST_FILENAME + ".v1.bak")).read_bytes() == raw
    assert world.calls == FIRST_RUN_CALLS  # migrated state trusts nothing: every stage reruns


def test_v2_state_predating_source_hashes_with_corrupt_ingest_record_is_refused_without_write(world):
    first = _run(world)
    assert first.success
    run_dir = first.final_videos_dir
    data = _state(run_dir)
    data["metadata"].pop("source_hashes")  # a state written before the hashes were kept in metadata
    raw = json.dumps(data).encode("utf-8")
    _state_path(run_dir).write_bytes(raw)
    _corrupt_same_size(world.content_root / "Scripts" / first.run_id / "ingested.json")
    world.reset_calls()

    second = _run(world, resume=first.run_id)

    assert second.status == "failed" and not second.success
    assert "source identity cannot be verified" in second.reason
    assert _state_path(run_dir).read_bytes() == raw
    assert world.calls == []
