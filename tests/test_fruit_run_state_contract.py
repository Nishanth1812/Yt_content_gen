"""Fruit / PlotFlicks lane contract for the shared run state (P2 Task 4).

Part 1 characterises the existing ``run_pipeline.main`` entry point with every heavy stage faked:
stage order, arguments, outputs and error propagation must not change.

Part 2 proves the durable restart behaviour: a crash after a stage starts reruns it, intact completed
work is reused, changed configuration reruns the affected stage and its downstream only, same-size
corruption reruns the corrupted stage and downstream, legacy state is backed up and not trusted,
future or wrong-lane state is refused without being overwritten, and recorded artifacts are
run-owned and root-relative so a moved content root resumes without work.
"""

from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import pipeline.run_state as run_state_module
import run_pipeline
from core.config import PipelineConfig
from pipeline.artifacts import LEGACY_MANIFEST_FILENAME, ContentLayout
from pipeline.qa.gates import GateResult, QaReport, Status
from pipeline.run_state import MANIFEST_FILENAME

FAKE_SECRET = "sk-fake-probe-0123456789abcdef"

# Stage names that the Fruit lane records in the shared run state, in execution order.
FRUIT_STAGE_ORDER = ["trends", "scripts", "audio", "captions", "assets", "render", "package", "qa"]
# Work that the existing CLI performs for a default surreal (Fruit) run, in order.
FULL_ORDER = [
    "process_audio",
    "render_surreal_video",
    "assemble_surreal_video",
    "extract_cover",
    "generate_thumbnail_variants",
    "validate_output",
    "validate_audio_artifact",
    "validate_timeline_bounds",
    "evaluate_video_file",
    "run_delivery_qa",
    "content_gate",
]
# Stages that rerun on every resume: their work (and the QA verdict) is always fresh.
ALWAYS_RERUN = ["package", "qa"]


class _Result:
    """Minimal stand-in for the QA result objects the real checkers return."""

    def __init__(self, passed: bool, reason: str = "", **extra) -> None:
        self.passed = passed
        self.reason = reason
        self.__dict__.update(extra)

    def to_dict(self) -> dict:
        return {"passed": self.passed, "reason": self.reason}


class World:
    """Filesystem, recorded calls and injected failures for one Fruit run."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.content_root = root / "Content"
        self.layout = ContentLayout(self.content_root)
        self.calls: list[str] = []
        self.args: dict[str, dict] = {}
        self.audio_duration = 12.0
        self.fail: dict[str, BaseException] = {}  # call name -> exception raised by that call
        self.content_passed = True
        self.shared_clip: Path | None = None  # outside the run folders, returned in place of the bed
        self.real_audio = False  # True: write a real tone and run the real audio validator

    def maybe_fail(self, name: str) -> None:
        error = self.fail.get(name)
        if error is not None:
            raise error

    def run_dirs(self) -> list[Path]:
        final_root = self.layout.final_root
        if not final_root.is_dir():
            return []
        return sorted(path for path in final_root.iterdir() if path.is_dir())

    def run_dir(self) -> Path:
        dirs = self.run_dirs()
        assert len(dirs) == 1, dirs
        return dirs[0]

    def run_id(self) -> str:
        return self.run_dir().name

    def reset_calls(self) -> None:
        self.calls.clear()


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    random.seed(20261202)
    state = World(tmp_path)
    for name in (
        "OPENROUTER_API_KEY",
        "PLOTFLICKS_TTS_VOICE",
        "PLOTFLICKS_TTS_RATE",
        "PLOTFLICKS_TTS_PITCH",
        "PLOTFLICKS_ALIGNMENT_MODEL",
        "PLOTFLICKS_TTS_PROVIDER",
        "OPENROUTER_TTS_MODEL",
        "OPENROUTER_TTS_VOICE",
        "PEXELS_API_KEY",
        "YT_OUTPUT_ROOT",
        "CONTENT_ROOT",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(PipelineConfig, "content_root", str(state.content_root))
    monkeypatch.setattr(PipelineConfig, "use_ai_stories", False)
    monkeypatch.setattr(PipelineConfig, "enable_queue", False)
    monkeypatch.setattr(PipelineConfig, "use_multi_asset_editing", False)
    state.monkeypatch = monkeypatch
    _install_fakes(monkeypatch, state)
    return state


def _install_fakes(monkeypatch, state: World) -> None:
    import pipeline.trending_searcher as trending
    # Never reach the live trend provider: no topics means the pipeline's own random-selection path.
    monkeypatch.setattr(trending, "search_trending_topics", lambda provider="gemini": [])
    import pipeline.advanced_visual_assembler as assembler
    import pipeline.audio.processor as processor
    import pipeline.audio.qa as audio_qa
    import pipeline.content_qa as content_qa
    import pipeline.dynamic_story_generator as story_generator
    import pipeline.render.ffmpeg_renderer as renderer
    import pipeline.surreal_visuals as surreal
    import pipeline.visual_quality as visual_quality

    real_story = story_generator.generate_dynamic_story
    real_audio_qa = audio_qa.validate_audio_artifact

    def counting_story(*args, **kwargs):
        state.calls.append("generate_dynamic_story")
        return real_story(*args, **kwargs)

    def fake_process_audio(text, archetype_name, duration, **kwargs):
        state.calls.append("process_audio")
        state.args["process_audio"] = {
            "text": text,
            "archetype_name": archetype_name,
            "duration": duration,
            "output_dir": kwargs["output_dir"],
        }
        state.maybe_fail("process_audio")
        output = Path(kwargs["output_dir"]) / "narration.mp3"
        output.parent.mkdir(parents=True, exist_ok=True)
        if state.real_audio:
            _write_tone(output, state.audio_duration)
        else:
            output.write_bytes(b"narration-audio")
        stages = {
            "tts_provider": "openrouter",
            "tts_model": "fake-model",
            "fallback_used": False,
            "audio_timeline": {"duration_seconds": state.audio_duration, "segments": []},
        }
        return str(output), state.audio_duration, stages

    def fake_surreal_bed(story, target_path, **kwargs):
        state.calls.append("render_surreal_video")
        state.args["render_surreal_video"] = {"target_path": str(target_path)}
        state.maybe_fail("render_surreal_video")
        if state.shared_clip is not None:  # a clip from outside the run, as a stock-library pick is
            return str(state.shared_clip)
        Path(target_path).parent.mkdir(parents=True, exist_ok=True)
        Path(target_path).write_bytes(b"surreal-bed")
        return str(target_path)

    def fake_assemble(story, visual_result, audio_path, output_path, **kwargs):
        state.calls.append("assemble_surreal_video")
        state.args["assemble_surreal_video"] = {
            "visual_result": str(visual_result),
            "audio_path": str(audio_path),
            "output_path": str(output_path),
            "ass_path": str(kwargs.get("ass_path")),
        }
        state.maybe_fail("assemble_surreal_video")
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"rendered-video")

    def fake_cover(video_path, thumbnail_path, timestamp=0.0, width=1080, height=1920):
        state.calls.append("extract_cover")
        state.maybe_fail("extract_cover")
        from PIL import Image

        Image.new("RGB", (48, 85), (200, 120, 30)).save(thumbnail_path, "JPEG")
        return True

    def fake_variants(story, archetype_name, resolution):
        state.calls.append("generate_thumbnail_variants")
        return {}

    def fake_validate_output(story, path, constraints, config):
        state.calls.append("validate_output")
        state.maybe_fail("validate_output")
        return _Result(True, "technical checks passed")

    def fake_audio_qa(path, duration):
        state.calls.append("validate_audio_artifact")
        if state.real_audio:
            return real_audio_qa(path, duration)
        return _Result(True, "audio ok", measured_duration=duration, loudness_measured=True)

    def fake_timeline_qa(timeline, subtitles):
        state.calls.append("validate_timeline_bounds")
        return _Result(True, "timeline ok")

    def fake_visual_qa(path):
        state.calls.append("evaluate_video_file")
        return _Result(True, "visual ok")

    def fake_delivery_qa(**kwargs):
        state.calls.append("run_delivery_qa")
        return None  # the Fruit lane's render verdict comes from the gates it runs; no production report

    def fake_content_gate(ctx):
        state.calls.append("content_gate")
        if state.content_passed:
            return GateResult("content", Status.PASS, "content matches", {"checks": []}, False)
        return GateResult(
            "content", Status.FAIL, "wrong fruit",
            {"checks": [{"name": "text_fruit_match", "passed": False, "detail": "pineapple"}]}, True,
        )

    monkeypatch.setattr(story_generator, "generate_dynamic_story", counting_story)
    monkeypatch.setattr(processor, "process_audio", fake_process_audio)
    monkeypatch.setattr(surreal, "render_surreal_video", fake_surreal_bed)
    monkeypatch.setattr(surreal, "assemble_surreal_video", fake_assemble)
    monkeypatch.setattr(renderer, "extract_cover", fake_cover)
    monkeypatch.setattr(assembler, "generate_thumbnail_variants", fake_variants)
    monkeypatch.setattr(run_pipeline, "validate_output", fake_validate_output)
    monkeypatch.setattr(audio_qa, "validate_audio_artifact", fake_audio_qa, raising=True)
    monkeypatch.setattr(audio_qa, "validate_timeline_bounds", fake_timeline_qa, raising=True)
    monkeypatch.setattr(visual_quality, "evaluate_video_file", fake_visual_qa)
    monkeypatch.setattr(run_pipeline, "run_delivery_qa", fake_delivery_qa)
    monkeypatch.setattr(content_qa, "content_gate", fake_content_gate)


def _write_tone(path: Path, seconds: float) -> None:
    """A real mono MP3 of the given length, so the real audio validator can measure it."""
    subprocess.run(
        [shutil.which("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=22050:cl=mono",
         "-t", f"{seconds:.3f}", "-q:a", "9", str(path)],
        check=True,
    )


def _run(world: World, *extra: str) -> int:
    """Run ``run_pipeline.main`` with the given CLI options; return its exit status."""
    argv = list(extra) if "--resume" in extra else ["--archetype", "Banana HR", *extra]
    world.monkeypatch.setattr(sys, "argv", ["run_pipeline.py", *argv])
    try:
        run_pipeline.main()
    except SystemExit as exit_request:
        return int(exit_request.code or 0)
    return 0


def _events(run_dir: Path) -> list[dict]:
    path = run_dir / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _started(run_dir: Path, since: int = 0) -> list[str]:
    """Stages whose attempt started after ``since`` events: the exact rerun set of a resume."""
    return [event["stage"] for event in _events(run_dir)[since:] if event.get("event") == "stage_started"]


def _event_count(run_dir: Path) -> int:
    return len(_events(run_dir))


def _state_path(world: World) -> Path:
    return world.run_dir() / MANIFEST_FILENAME


def _read_state(world: World) -> dict:
    return json.loads(_state_path(world).read_text(encoding="utf-8"))


def _narration(world: World) -> Path:
    return world.layout.assets_root / "runs" / world.run_id() / "narration.mp3"


def _render_output(world: World) -> Path:
    mp4 = sorted(world.run_dir().glob("*.mp4"))
    assert len(mp4) == 1, mp4
    return mp4[0]


# ---------------------------------------------------------------------------
# Part 1: characterisation of the existing CLI (must pass against HEAD unchanged)
# ---------------------------------------------------------------------------


def test_existing_cli_stage_order_and_outputs(world, capsys):
    assert _run(world) == 0

    # One template story call per candidate, then the fixed render/QA order.
    candidates = PipelineConfig.story_candidate_count
    assert world.calls == ["generate_dynamic_story"] * candidates + FULL_ORDER
    run_dir = world.run_dir()
    assert (run_dir / "metadata.txt").is_file()
    assert (run_dir / "post_metadata.json").is_file()
    assert (run_dir / "viral_audit.json").is_file()
    assert (run_dir / "shot_plan.json").is_file()
    assert (run_dir / "qa_details.json").is_file()
    assert _render_output(world).read_bytes() == b"rendered-video"
    assert _narration(world).is_file()

    audio = world.args["process_audio"]
    assert audio["archetype_name"] == "Banana HR"
    assert audio["duration"] > 0  # the story's estimate; the measured narration length comes back
    assert Path(audio["output_dir"]) == world.layout.assets_root / "runs" / world.run_id()

    surreal = world.args["render_surreal_video"]
    assert surreal["target_path"].endswith(f"surreal_visual_bed_{world.run_id()}.mp4")
    render = world.args["assemble_surreal_video"]
    assert render["output_path"] == str(_render_output(world))
    assert render["ass_path"].endswith("captions.ass")

    assert QaReport.load(world.run_dir() / "qa_report.json").blocks_publish is False
    out = capsys.readouterr().out
    assert "Content QA: PASSED" in out
    assert "PIPELINE COMPLETE" in out


def test_existing_cli_error_propagation_unchanged(world, capsys):
    world.fail["process_audio"] = RuntimeError("tts provider down")
    assert _run(world) == 1
    assert "Failed to generate audio: tts provider down" in capsys.readouterr().out
    assert "assemble_surreal_video" not in world.calls

    world.fail.clear()
    world.reset_calls()
    world.fail["assemble_surreal_video"] = RuntimeError("encoder crashed")
    assert _run(world) == 1
    assert "Failed to assemble video: encoder crashed" in capsys.readouterr().out
    assert "extract_cover" not in world.calls


def test_content_qa_failure_exits_nonzero_and_never_queues(world, capsys, monkeypatch):
    world.content_passed = False
    queued: list[str] = []
    monkeypatch.setattr(PipelineConfig, "enable_queue", True)
    monkeypatch.setattr(run_pipeline, "admit_short_for_queue", lambda *a, **k: queued.append("admit"))

    assert _run(world) == 1

    out = capsys.readouterr().out
    assert "CONTENT QA FAILED" in out
    assert "upload queueing is disabled" in out
    assert queued == []
    assert QaReport.load(world.run_dir() / "qa_report.json").blocks_publish is True
    assert "PIPELINE COMPLETE" not in out


def test_missing_resume_run_is_reported_and_exits_nonzero(world, capsys):
    assert _run(world, "--resume", "no-such-run") == 1
    assert "Manifest not found for run 'no-such-run'" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Part 2: durable restart, integrity and migration (new behaviour)
# ---------------------------------------------------------------------------

# A resume after the render stage's assembly call: audio, captions and assets are reused.
AFTER_ASSEMBLY = FULL_ORDER[2:]
# A resume that only reruns the render stage and its downstream (package, qa).
RENDER_AND_DOWNSTREAM = ["render", "package", "qa"]
AUDIO_AND_DOWNSTREAM = ["audio", "captions", "assets", "render", "package", "qa"]


def _legacy_manifest(run_dir: Path, run_id: str, mode: str = "shorts") -> bytes:
    """Bytes of a pre-v2 ``manifest.json`` shaped like the one ``RunManifest`` wrote."""
    stage = {"status": "completed", "artifact": None, "cache_hit": False, "duration_seconds": 1.0,
             "started_at": "2026-12-01T00:00:00+00:00",
             "finished_at": "2026-12-01T00:00:00+00:00", "error": None}
    payload = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": "2026-12-01T00:00:00+00:00",
        "updated_at": "2026-12-01T00:00:00+00:00",
        "inputs": {"mode": mode, "provider": "groq", "candidate_count": 3,
                   "content_lane": "surreal", "archetype_name": "Banana HR"},
        "stages": {name: dict(stage) for name in ("trends", "scripts", "audio", "assets", "render", "qa", "package")},
    }
    # Written as pipeline.artifacts.atomic_write_json writes it: keys sorted, so stage order is lost.
    raw = (json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    (run_dir / LEGACY_MANIFEST_FILENAME).write_bytes(raw)
    return raw


def _full_run(world: World) -> str:
    assert _run(world) == 0
    world.reset_calls()
    return world.run_id()


@pytest.mark.parametrize(
    "failing_call, failed_stage",
    [
        ("process_audio", "audio"),
        ("render_surreal_video", "assets"),
        ("assemble_surreal_video", "render"),
        ("validate_output", "qa"),
    ],
)
def test_each_stage_failure_is_recorded_and_the_failed_stage_reruns(world, capsys, failing_call, failed_stage):
    world.fail[failing_call] = RuntimeError(f"boom in {failing_call}")
    assert _run(world) == 1
    capsys.readouterr()
    assert _read_state(world)["stages"][failed_stage]["state"] == "failed"

    world.fail.clear()
    world.reset_calls()
    assert _run(world, "--resume", world.run_id()) == 0
    assert failed_stage in _started(world.run_dir())


def test_crash_after_stage_start_reruns_that_stage(world):
    # A hard stop (KeyboardInterrupt is not an Exception, so no failure is recorded) mid-render.
    world.fail["assemble_surreal_video"] = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        _run(world)
    run_dir = world.run_dir()
    assert _read_state(world)["stages"]["render"]["state"] == "running"
    since = _event_count(run_dir)

    world.fail.clear()
    world.reset_calls()
    assert _run(world, "--resume", world.run_id()) == 0

    assert world.calls == AFTER_ASSEMBLY  # narration and the surreal bed are reused
    assert _started(run_dir, since) == RENDER_AND_DOWNSTREAM


def test_intact_completed_work_is_reused_with_call_counters(world):
    run_id = _full_run(world)
    run_dir = world.run_dir()
    since = _event_count(run_dir)

    assert _run(world, "--resume", run_id) == 0

    assert world.calls == FULL_ORDER[FULL_ORDER.index("extract_cover"):]  # package and QA only
    assert world.calls.count("process_audio") == 0
    assert world.calls.count("render_surreal_video") == 0
    assert world.calls.count("assemble_surreal_video") == 0
    assert world.calls.count("generate_dynamic_story") == 0
    assert _started(run_dir, since) == ALWAYS_RERUN
    resumed = {event["stage"] for event in _events(run_dir)[since:] if event.get("event") == "stage_resumed"}
    assert resumed == {"trends", "scripts", "audio", "captions", "assets", "render"}


def test_changed_audio_config_reruns_audio_and_downstream_only(world, monkeypatch):
    run_id = _full_run(world)
    run_dir = world.run_dir()
    since = _event_count(run_dir)
    monkeypatch.setenv("PLOTFLICKS_TTS_VOICE", "a different narrator")

    assert _run(world, "--resume", run_id) == 0

    assert world.calls.count("generate_dynamic_story") == 0  # the script stays reused
    assert world.calls.count("process_audio") == 1
    assert world.calls.count("render_surreal_video") == 1
    assert _started(run_dir, since) == AUDIO_AND_DOWNSTREAM


def test_changed_render_config_reruns_render_and_downstream_only(world, monkeypatch):
    run_id = _full_run(world)
    run_dir = world.run_dir()
    since = _event_count(run_dir)
    monkeypatch.setattr(PipelineConfig, "video_preset", "fast")

    assert _run(world, "--resume", run_id) == 0

    assert world.calls.count("process_audio") == 0
    assert world.calls.count("render_surreal_video") == 0
    assert world.calls.count("assemble_surreal_video") == 1
    assert _started(run_dir, since) == RENDER_AND_DOWNSTREAM


def test_same_size_corruption_of_narration_reruns_audio_and_downstream(world):
    run_id = _full_run(world)
    run_dir = world.run_dir()
    narration = _narration(world)
    narration.write_bytes(b"NARRATION-AUDIO")  # same length as b"narration-audio"
    assert narration.stat().st_size == len(b"narration-audio")
    since = _event_count(run_dir)

    assert _run(world, "--resume", run_id) == 0

    assert world.calls.count("process_audio") == 1
    assert world.calls.count("assemble_surreal_video") == 1
    assert _started(run_dir, since) == AUDIO_AND_DOWNSTREAM


def test_same_size_corruption_of_render_output_reruns_render_and_downstream(world):
    run_id = _full_run(world)
    run_dir = world.run_dir()
    video = _render_output(world)
    original = video.read_bytes()
    video.write_bytes(bytes(b ^ 0xFF for b in original))  # same size, different bytes
    since = _event_count(run_dir)

    assert _run(world, "--resume", run_id) == 0

    assert world.calls.count("process_audio") == 0
    assert world.calls.count("assemble_surreal_video") == 1
    assert _started(run_dir, since) == RENDER_AND_DOWNSTREAM


def test_recorded_artifacts_are_run_owned_and_root_relative(world):
    _full_run(world)
    artifacts = [
        artifact
        for record in _read_state(world)["stages"].values()
        for artifact in record["artifacts"]
    ]
    assert artifacts
    for artifact in artifacts:
        assert artifact["root"] in {"scripts", "assets", "final"}, artifact
        assert not Path(artifact["path"]).is_absolute(), artifact
    bed = [a for a in artifacts if a["path"].endswith(f"surreal_visual_bed_{world.run_id()}.mp4")]
    assert len(bed) == 1 and bed[0]["root"] == "assets"


def test_shared_library_clip_is_copied_into_the_run_and_recorded_there(world):
    shared = world.root / "library" / "visuals" / "stock_clip.mp4"
    shared.parent.mkdir(parents=True)
    shared.write_bytes(b"library-clip-bytes")
    world.shared_clip = shared

    assert _run(world) == 0

    artifacts = _read_state(world)["stages"]["assets"]["artifacts"]
    clip = [a for a in artifacts if a["path"].endswith(".mp4")]
    assert len(clip) == 1
    assert clip[0]["root"] == "assets"
    assert clip[0]["path"] == "visuals/visual_01.mp4"
    copied = world.layout.assets_root / "runs" / world.run_id() / "visuals" / "visual_01.mp4"
    assert copied.read_bytes() == b"library-clip-bytes"
    assert shared.read_bytes() == b"library-clip-bytes"  # the shared library is never modified


def test_multi_asset_clips_outside_the_run_are_copied_and_kept_in_order(tmp_path):
    from pipeline.advanced_visual_assembler import ClipSegment

    run_assets = tmp_path / "run" / "assets"
    run_assets.mkdir(parents=True)
    roots = {"assets": run_assets, "final": tmp_path / "run" / "final"}
    own = run_assets / "surreal_visual_bed_run.mp4"
    own.write_bytes(b"own-bed")
    library = tmp_path / "library"
    library.mkdir()
    first, second = library / "a.mp4", library / "b.MOV"
    first.write_bytes(b"clip-a")
    second.write_bytes(b"clip-b")
    clips = [
        ClipSegment(path=str(first), start_time=0.0, duration=2.0, theme="t", intensity=2),
        ClipSegment(path=str(second), start_time=0.0, duration=3.0, theme="t", intensity=4),
        ClipSegment(path=str(own), start_time=0.0, duration=1.0, theme="t", intensity=1),
    ]

    adopted = run_pipeline._run_owned_visuals(clips, True, run_assets, roots)

    assert [Path(clip.path).name for clip in adopted] == ["visual_01.mp4", "visual_02.mov", "surreal_visual_bed_run.mp4"]
    assert all(Path(clip.path).resolve().is_relative_to(run_assets.resolve()) for clip in adopted)
    assert Path(adopted[1].path).read_bytes() == b"clip-b"
    assert [clip.duration for clip in adopted] == [2.0, 3.0, 1.0]
    assert first.read_bytes() == b"clip-a"


def test_moved_content_root_resumes_with_zero_work(world, monkeypatch):
    run_id = _full_run(world)
    moved = world.root / "MovedContent"
    shutil.move(str(world.content_root), str(moved))
    monkeypatch.setattr(PipelineConfig, "content_root", str(moved))
    world.content_root = moved
    world.layout = ContentLayout(moved)

    assert _run(world, "--resume", run_id) == 0

    assert world.calls.count("process_audio") == 0
    assert world.calls.count("render_surreal_video") == 0
    assert world.calls.count("assemble_surreal_video") == 0
    assert world.calls.count("generate_dynamic_story") == 0


def test_legacy_manifest_is_backed_up_and_not_trusted(world):
    _full_run(world)
    run_dir = world.run_dir()
    run_id = world.run_id()
    (run_dir / MANIFEST_FILENAME).unlink()  # pre-v2 folder: only a legacy manifest remains
    raw = _legacy_manifest(run_dir, run_id)

    assert _run(world, "--resume", run_id) == 0

    assert (run_dir / (LEGACY_MANIFEST_FILENAME + ".v1.bak")).read_bytes() == raw
    state = _read_state(world)
    assert state["migrated_from"]["backup"] == LEGACY_MANIFEST_FILENAME + ".v1.bak"
    # The lane's own stage order is kept, so the migrated run completes and every stage is validated.
    assert state["stage_order"] == ["trends", "scripts", "audio", "captions", "assets", "render", "package", "qa"]
    assert state["status"] == "complete"
    # Nothing recorded as completed in the legacy file is trusted: the whole run reruns.
    assert world.calls.count("process_audio") == 1
    assert world.calls.count("render_surreal_video") == 1
    assert world.calls.count("assemble_surreal_video") == 1
    assert world.calls.count("generate_dynamic_story") == PipelineConfig.story_candidate_count


def test_legacy_manifest_of_another_lane_is_refused_without_write(world, capsys):
    _full_run(world)
    run_dir = world.run_dir()
    run_id = world.run_id()
    (run_dir / MANIFEST_FILENAME).unlink()
    raw = _legacy_manifest(run_dir, run_id, mode="brief")

    assert _run(world, "--resume", run_id) == 1

    assert "belongs to lane 'brief'" in capsys.readouterr().out
    assert sorted(p.name for p in run_dir.iterdir() if p.is_file() and p.name.startswith(("manifest", "run_state"))) == [LEGACY_MANIFEST_FILENAME]
    assert (run_dir / LEGACY_MANIFEST_FILENAME).read_bytes() == raw
    assert world.calls == []


def test_future_version_state_is_rejected_without_write(world, capsys):
    run_id = _full_run(world)
    state_path = _state_path(world)
    data = json.loads(state_path.read_text(encoding="utf-8"))
    data["schema_version"] = 99
    raw = (json.dumps(data) + "\n").encode("utf-8")
    state_path.write_bytes(raw)

    assert _run(world, "--resume", run_id) == 1

    assert "unsupported run_state schema" in capsys.readouterr().out
    assert state_path.read_bytes() == raw
    assert world.calls == []


def test_wrong_lane_state_is_rejected_without_write(world, capsys):
    run_id = _full_run(world)
    state_path = _state_path(world)
    data = json.loads(state_path.read_text(encoding="utf-8"))
    data["lane"] = "brief"
    raw = (json.dumps(data) + "\n").encode("utf-8")
    state_path.write_bytes(raw)

    assert _run(world, "--resume", run_id) == 1

    assert "belongs to lane 'brief'" in capsys.readouterr().out
    assert state_path.read_bytes() == raw
    assert world.calls == []


def test_secrets_never_enter_run_state_or_events(world, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", FAKE_SECRET)
    monkeypatch.setenv("PLOTFLICKS_TTS_VOICE", "narrator")
    assert _run(world) == 0
    run_dir = world.run_dir()
    for name in ("run_state.json", "events.jsonl"):
        text = (run_dir / name).read_text(encoding="utf-8")
        assert FAKE_SECRET not in text, name


@pytest.mark.parametrize("failing_call", ["process_audio", "assemble_surreal_video"])
def test_failed_run_resumes_to_completion(world, failing_call):
    world.fail[failing_call] = RuntimeError("transient")
    assert _run(world) == 1
    run_id = world.run_id()
    world.fail.clear()
    world.reset_calls()

    assert _run(world, "--resume", run_id) == 0
    assert _read_state(world)["status"] == "complete"


# ---------------------------------------------------------------------------
# Review 1 findings. Each test fails on the code it was written against.
# ---------------------------------------------------------------------------


def _event_names(run_dir: Path) -> list[str]:
    return [event.get("event") for event in _events(run_dir)]


def _other_archetype() -> str:
    return next(item.name for item in run_pipeline.ARCHETYPES if item.name != "Banana HR")


def _rewrite_recorded_artifact(world: World, stage: str, path: Path, raw: bytes) -> None:
    """Write new bytes to a recorded artifact and update its recorded size and hash to match."""
    import hashlib

    path.write_bytes(raw)
    state = _read_state(world)
    for entry in state["stages"][stage]["artifacts"]:
        if str(entry.get("path", "")).endswith(path.name):
            entry["size"] = len(raw)
            entry["sha256"] = hashlib.sha256(raw).hexdigest()
    _state_path(world).write_text(json.dumps(state), encoding="utf-8")


# I1: a non-passing QA verdict fails the qa stage and never completes the run.


def test_failing_qa_verdict_fails_the_qa_stage_and_never_completes_the_run(world, capsys):
    world.content_passed = False
    assert _run(world) == 1
    capsys.readouterr()
    run_dir = world.run_dir()
    state = _read_state(world)
    assert state["stages"]["qa"]["state"] == "failed"
    assert state["status"] != "complete"
    assert "run_completed" not in _event_names(run_dir)
    assert (run_dir / "qa_report.json").is_file()  # the verdict itself stays in the report


def test_warn_only_failing_verdict_keeps_exit_zero_and_leaves_the_run_open(world, capsys):
    world.content_passed = False
    assert _run(world, "--qa-warn") == 0
    capsys.readouterr()
    state = _read_state(world)
    assert state["stages"]["qa"]["state"] == "failed"
    assert state["status"] != "complete"


def test_passing_qa_verdict_completes_the_qa_stage_and_the_run(world, capsys):
    assert _run(world) == 0
    capsys.readouterr()
    state = _read_state(world)
    assert state["stages"]["qa"]["state"] == "complete"
    assert state["status"] == "complete"
    assert _event_names(world.run_dir()).count("run_completed") == 1


# I2: trends, scripts and audio go through the shared executor; the others are inline.


def test_trends_and_audio_run_through_execute_stage(world, monkeypatch):
    seen: list[str] = []
    real_execute = run_pipeline.execute_stage

    def spy(state, name, work):
        seen.append(name)
        return real_execute(state, name, work)

    monkeypatch.setattr(run_pipeline, "execute_stage", spy)
    assert _run(world) == 0
    assert "trends" in seen
    assert "audio" in seen


# I3: an explicit --archetype that differs from the run's archetype is refused before any write.


def test_resume_with_a_different_explicit_archetype_is_refused_before_any_write(world, capsys):
    run_id = _full_run(world)
    run_dir = world.run_dir()
    before_state = _state_path(world).read_bytes()
    before_events = _event_count(run_dir)
    before_files = sorted(path.name for path in run_dir.iterdir())

    assert _run(world, "--resume", run_id, "--archetype", _other_archetype()) != 0
    out = capsys.readouterr().out

    assert "Resume archetype" in out
    assert world.calls == []
    assert _state_path(world).read_bytes() == before_state
    assert _event_count(run_dir) == before_events
    assert sorted(path.name for path in run_dir.iterdir()) == before_files
    assert world.run_dirs() == [run_dir]


def test_resume_with_the_same_explicit_archetype_reuses_the_recorded_work(world, capsys):
    run_id = _full_run(world)
    assert _run(world, "--resume", run_id, "--archetype", "Banana HR") == 0
    capsys.readouterr()
    assert "process_audio" not in world.calls
    assert "assemble_surreal_video" not in world.calls


def test_explicit_archetype_differing_from_recorded_trends_is_refused(world, capsys):
    # A crash between the trends artifact and the archetype metadata leaves no archetype to compare
    # with; the recorded trends artifact must still refuse a different explicit archetype.
    run_id = _full_run(world)
    state = _read_state(world)
    del state["metadata"]["archetype_name"]
    _state_path(world).write_text(json.dumps(state), encoding="utf-8")
    run_dir = world.run_dir()
    before_events = _event_count(run_dir)

    assert _run(world, "--resume", run_id, "--archetype", _other_archetype()) == 2
    capsys.readouterr()
    assert world.calls == []
    assert _event_count(run_dir) == before_events


def test_trends_and_scripts_fingerprints_include_the_archetype_request(world):
    stage_inputs = run_pipeline._fruit_stage_inputs(
        content_lane="surreal", candidate_count=1, legacy_render=False, qa_strict=True,
        archetype_request="Banana HR",
    )
    assert stage_inputs["trends"]["archetype_request"] == "Banana HR"
    assert stage_inputs["scripts"]["archetype_request"] == "Banana HR"


# I4: the audio sidecar's path survives a moved content root, checked by the real validator.


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is needed to make a real audio file")
def test_audio_reused_after_the_content_root_moves_uses_the_real_validator(world, monkeypatch, capsys):
    world.real_audio = True
    run_id = _full_run(world)
    moved = world.root / "MovedContent"
    shutil.move(str(world.content_root), str(moved))
    monkeypatch.setattr(PipelineConfig, "content_root", str(moved))
    world.content_root = moved
    world.layout = ContentLayout(moved)

    assert _run(world, "--resume", run_id) == 0
    out = capsys.readouterr().out

    assert "Audio file not found" not in out
    assert world.calls.count("validate_audio_artifact") == 1
    assert world.calls.count("process_audio") == 0
    assert world.calls.count("generate_dynamic_story") == 0


# M1: a metadata failure inside the audio stage is recorded as that stage's failure.


def test_metadata_failure_records_the_audio_stage_as_failed(world, monkeypatch, capsys):
    import pipeline.metadata_generator as metadata_generator

    def broken_metadata(*args, **kwargs):
        raise RuntimeError("metadata boom")

    monkeypatch.setattr(metadata_generator, "get_metadata", broken_metadata)
    assert _run(world) == 1
    capsys.readouterr()
    assert _read_state(world)["stages"]["audio"]["state"] == "failed"
    assert "audio" in [event.get("stage") for event in _events(world.run_dir())
                        if event.get("event") == "stage_failed"]


# M2: a metadata cache the current Metadata class cannot load is regenerated, not a crash.


def test_metadata_cache_with_unknown_fields_is_regenerated_not_crashing(world, capsys):
    run_id = _full_run(world)
    metadata_path = world.layout.scripts_root / run_id / "metadata.json"
    payload = json.loads(metadata_path.read_text(encoding="utf-8"))
    payload["field_from_a_newer_version"] = "x"
    raw = json.dumps(payload).encode("utf-8")
    _rewrite_recorded_artifact(world, "audio", metadata_path, raw)
    world.reset_calls()

    assert _run(world, "--resume", run_id) == 0
    capsys.readouterr()
    assert world.calls.count("process_audio") == 1  # the audio stage is not trusted with that cache
    assert _read_state(world)["stages"]["audio"]["state"] == "complete"


# M3: a run state that cannot be marked complete fails the run.


def test_run_state_that_cannot_be_marked_complete_fails_the_run(world, monkeypatch, capsys):
    from pipeline.run_state import RunState, RunStateError

    def refuse(self):
        raise RunStateError("stage 'audio' is not intact; run cannot be marked complete")

    monkeypatch.setattr(RunState, "mark_complete", refuse)
    assert _run(world) == 1
    out = capsys.readouterr().out
    assert "run cannot be marked complete" in out


def test_legacy_render_run_completes_with_an_empty_captions_record(world, capsys):
    # The legacy renderers bake their own captions, so the captions stage has no artifacts; the run
    # must still complete (a refused mark_complete now fails the run).
    assert _run(world, "--legacy-render") == 0
    capsys.readouterr()
    state = _read_state(world)
    assert state["stages"]["captions"]["state"] == "complete"
    assert state["stages"]["captions"]["artifacts"] == []
    assert state["status"] == "complete"


def test_missing_archetype_evidence_refuses_explicit_resume_without_writes(world, capsys):
    run_id = _full_run(world)
    state = _read_state(world)
    del state['metadata']['archetype_name']
    _state_path(world).write_text(json.dumps(state), encoding='utf-8')
    trends = world.layout.scripts_root / run_id / 'trends.json'
    trends.write_text('corrupt', encoding='utf-8')
    before = _state_path(world).read_bytes()
    events = _event_count(world.run_dir())
    assert _run(world, '--resume', run_id, '--archetype', _other_archetype()) == 2
    assert 'archetype cannot be verified' in capsys.readouterr().out.lower()
    assert _state_path(world).read_bytes() == before
    assert _event_count(world.run_dir()) == events
    assert not world.calls


def test_library_unavailable_and_empty_are_distinct(tmp_path):
    library = tmp_path / 'music'
    absent = run_pipeline._library_listing(library)
    assert absent == run_pipeline._library_listing(library)
    library.mkdir()
    assert run_pipeline._library_listing(library) != absent


def test_corrupt_trends_without_flag_reruns(world):
    run_id = _full_run(world)
    state = _read_state(world)
    del state['metadata']['archetype_name']
    _state_path(world).write_text(json.dumps(state), encoding='utf-8')
    (world.layout.scripts_root / run_id / 'trends.json').write_text('corrupt', encoding='utf-8')
    assert _run(world, '--resume', run_id) == 0
    assert 'trends' in _started(world.run_dir())


@pytest.mark.parametrize('recorded,flag,expected', [
    ('Banana HR', 'Banana HR', 0), ('Banana HR', 'Orange DMV', 2),
    (None, 'Banana HR', 2), (None, None, 0),
])
def test_legacy_archetype_precheck(world, capsys, recorded, flag, expected):
    run_id = _full_run(world)
    run_dir = world.run_dir()
    _state_path(world).unlink()
    _legacy_manifest(run_dir, run_id)
    manifest = run_dir / LEGACY_MANIFEST_FILENAME
    payload = json.loads(manifest.read_text())
    if recorded is None:
        del payload['inputs']['archetype_name']
    else:
        payload['inputs']['archetype_name'] = recorded
    manifest.write_text(json.dumps(payload))
    before = manifest.read_bytes()
    args = ['--resume', run_id] + (['--archetype', flag] if flag else [])
    assert _run(world, *args) == expected
    if expected:
        assert manifest.read_bytes() == before
        assert not _state_path(world).exists()
        assert not (run_dir / (LEGACY_MANIFEST_FILENAME + '.v1.bak')).exists()
        assert not world.calls
        assert 'archetype' in capsys.readouterr().out.lower()


def test_library_availability_changes_rerun_audio(world, monkeypatch, capsys, tmp_path):
    library = tmp_path / 'music'
    monkeypatch.setattr(run_pipeline, 'FRUIT_MUSIC_DIR', library)
    run_id = _full_run(world)
    assert _run(world, '--resume', run_id) == 0
    assert 'process_audio' not in world.calls
    world.reset_calls()
    library.mkdir()
    assert _run(world, '--resume', run_id) == 0
    assert 'process_audio' in world.calls
    assert 'music library availability changed' in capsys.readouterr().out.lower()
    world.reset_calls()
    library.rmdir()
    assert _run(world, '--resume', run_id) == 0
    assert 'process_audio' in world.calls
    assert 'music library availability changed' in capsys.readouterr().out.lower()


def test_tampered_valid_trends_cannot_supply_missing_archetype(world, capsys):
    run_id = _full_run(world)
    state = _read_state(world)
    del state['metadata']['archetype_name']
    _state_path(world).write_text(json.dumps(state), encoding='utf-8')
    trends = world.layout.scripts_root / run_id / 'trends.json'
    payload = json.loads(trends.read_text())
    payload['archetype_name'] = _other_archetype()
    trends.write_text(json.dumps(payload))
    before = _state_path(world).read_bytes()
    assert _run(world, '--resume', run_id, '--archetype', _other_archetype()) == 2
    assert 'archetype cannot be verified' in capsys.readouterr().out.lower()
    assert _state_path(world).read_bytes() == before
    assert not world.calls


def test_intact_trends_can_verify_missing_metadata(world):
    run_id = _full_run(world)
    state = _read_state(world)
    del state['metadata']['archetype_name']
    _state_path(world).write_text(json.dumps(state), encoding='utf-8')
    assert _run(world, '--resume', run_id, '--archetype', 'Banana HR') == 0
    assert 'process_audio' not in world.calls
