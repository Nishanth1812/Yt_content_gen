"""Brief lane contract for the shared run state (P2 Task 7, fix round 1).

Part 1 characterises the existing ``run_brief_pipeline`` entry point with every heavy
stage mocked: stage order, arguments, outputs and error propagation must not change.

Part 2 proves the durable restart behaviour: a crash after a stage starts reruns it,
intact completed work is reused, changed configuration reruns the affected stages and their
downstream only, same-size corruption reruns the corrupted stage and downstream, legacy state is
backed up and migrated, future or wrong-lane state is refused without being overwritten, and
recorded artifacts are run-owned and root-relative so a moved content root resumes without work.
"""

from __future__ import annotations

import json
import shutil
import sys
import types
from pathlib import Path

import pytest

import pipeline.run_state as run_state_module
from core.config import PipelineConfig
from pipeline import brief_runner
from pipeline.advanced_visual_assembler import ClipSegment
from pipeline.artifacts import ContentLayout, LEGACY_MANIFEST_FILENAME
from pipeline.edit_timeline import EditBeat, EditTimeline
from pipeline.run_state import MANIFEST_FILENAME, RunStateError

BRIEF_SCRIPT = (
    "Every morning starts with a small decision. Pick the light, pour the coffee, "
    "and take one slow breath before the day begins. That quiet minute changes everything."
)

FULL_ORDER = [
    "process_audio",
    "get_brief_visuals",
    "transcribe_audio",
    "captions_from_transcript",
    "build_edit_timeline",
    "assemble_advanced_video",
    "extract_thumbnail",
    "_package_metadata",
    "_probe_video",
    "_make_cut_review",
]

OUTPUT_FILES = (
    "scripts/brief.json",
    "scripts/selected_script.json",
    "scripts/performance_plan.json",
    "assets/edit/master.srt",
    "assets/edit/edl.json",
    "assets/edit/project.md",
    "final/final.mp4",
    "final/thumbnail.jpg",
    "final/youtube.json",
    "final/instagram.json",
    "final/metadata.txt",
    "final/qa_report.json",
)

ALL_STAGES = list(brief_runner.BRIEF_STAGES)
AUDIO_AND_DOWNSTREAM = ["audio", "assets", "edit", "render", "package", "qa"]
RENDER_AND_DOWNSTREAM = ["render", "package", "qa"]


class World:
    """Filesystem and recorded calls for one brief run, with every heavy stage faked."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.content_root = root / "Content"
        self.layout = ContentLayout(self.content_root)
        self.brief_path = root / "brief.json"
        self.calls: list[str] = []
        self.args: dict[str, dict] = {}
        self.probe = {
            "width": 1080,
            "height": 1920,
            "fps": 30.0,
            "duration_seconds": 11.0,
            "video_codec": "h264",
            "audio_codec": "aac",
            "audio_present": True,
        }
        self.audio_duration = 11.0
        self.visual_error: Exception | None = None
        self.visual_source: Path | None = None  # a library clip outside the run folder
        self.fail: dict[str, Exception] = {}  # stage name -> exception raised by its work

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

    def maybe_fail(self, stage: str) -> None:
        error = self.fail.get(stage)
        if error is not None:
            raise error


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    state = World(tmp_path)
    (tmp_path / "shot.mp4").write_bytes(b"stock-video")
    state.brief_path.write_text(
        json.dumps(
            {
                "topic": "Quiet morning routines",
                "script": BRIEF_SCRIPT,
                "brand": {
                    "name": "Sideplot",
                    "handle": "@sideplot",
                    "primary_color": "#112233",
                    "accent_color": "#445566",
                    "font": "Arial",
                },
                "visuals": ["shot.mp4"],
                "cta": "Follow for more",
            }
        ),
        encoding="utf-8",
    )
    _install_fakes(monkeypatch, state, tmp_path)
    return state


def _install_fakes(monkeypatch, state: World, tmp_path: Path) -> None:
    for name in (
        "SIDEPLOT_TTS_PROVIDER",
        "ELEVENLABS_TTS_VOICE_ID",
        "ELEVENLABS_TTS_MODEL",
        "ELEVENLABS_TTS_STABILITY",
        "ELEVENLABS_TTS_TIMEOUT",
        "PLOTFLICKS_TTS_VOICE",
        "PLOTFLICKS_TTS_RATE",
        "PLOTFLICKS_TTS_PITCH",
        "PLOTFLICKS_ALIGNMENT_MODEL",
        "PLOTFLICKS_CHATTERBOX_FALLBACK",
        "OPENROUTER_TTS_VOICE",
        "OPENROUTER_TTS_REFERENCE_TEXT",
        "OPENROUTER_TTS_TIMEOUT",
        "OPENROUTER_TTS_ENDPOINT",
        "PEXELS_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    # Library folders the narration mix reads; empty here, changed by the library rows.
    music_dir = tmp_path / "library-music"
    sfx_dir = tmp_path / "library-sfx"
    music_dir.mkdir()
    sfx_dir.mkdir()
    # raising=False: HEAD's brief_runner has no library constants, so the characterisation tests
    # must also run against it unchanged (the patch is then inert there).
    monkeypatch.setattr(brief_runner, "MUSIC_LIBRARY_DIR", music_dir, raising=False)
    monkeypatch.setattr(brief_runner, "SFX_LIBRARY_DIR", sfx_dir, raising=False)
    monkeypatch.setattr(brief_runner, "_load_dotenv", lambda: None)
    monkeypatch.setattr(brief_runner, "_preflight", lambda provider: None)
    monkeypatch.setattr(brief_runner, "_content_layout", lambda: state.layout)

    def fake_process_audio(text, archetype_name, duration, **kwargs):
        state.calls.append("process_audio")
        state.args["process_audio"] = {
            "text": text,
            "archetype_name": archetype_name,
            "duration": duration,
            "tts_provider": kwargs["tts_provider"],
            "required_tts_model": kwargs["required_tts_model"],
            "output_dir": kwargs["output_dir"],
        }
        state.maybe_fail("audio")
        output = Path(kwargs["output_dir"]) / "narration.mp3"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"narration-audio")
        timeline = {
            "duration_seconds": state.audio_duration,
            "segments": [
                {"id": "s1", "start": 0.0, "end": 5.5, "emotion": "calm", "beat_role": "setup"},
                {"id": "s2", "start": 5.5, "end": 11.0, "emotion": "warm", "beat_role": "close"},
            ],
        }
        stages = {
            "tts_model": kwargs["required_tts_model"],
            "tts_provider": kwargs["tts_provider"],
            "audio_timeline": timeline,
            "fallback_used": False,
        }
        return str(output), state.audio_duration, stages

    def fake_visuals(brief, duration, output_dir):
        state.calls.append("get_brief_visuals")
        state.args["get_brief_visuals"] = {"duration": duration, "output_dir": str(output_dir)}
        if state.visual_error is not None:
            raise state.visual_error
        state.maybe_fail("assets")
        directory = Path(output_dir)
        directory.mkdir(parents=True, exist_ok=True)
        if state.visual_source is not None:
            clip_file = state.visual_source  # chosen from a shared library, outside the run
        else:
            clip_file = directory / "clip_01.mp4"
            clip_file.write_bytes(b"clip-bytes")
        clips = [
            ClipSegment(path=str(clip_file), start_time=0.0, duration=duration, theme="morning", intensity=3)
        ]
        sources = [
            {
                "provider": "pexels",
                "title": "Morning light",
                "video_url": "https://example.test/clip.mp4",
                "author": "Example Creator",
            }
        ]
        return clips, sources

    def fake_transcribe(audio_path, cache_dir):
        state.calls.append("transcribe_audio")
        return {"words": []}

    def fake_captions(transcript, script, **kwargs):
        state.calls.append("captions_from_transcript")
        return [("Every morning starts", 0.0, 2.0), ("with a small decision", 2.0, 4.0)], 0.97

    def fake_edit_timeline(story, audio_timeline, clip_paths):
        state.calls.append("build_edit_timeline")
        beats = (
            EditBeat(start=0.0, end=5.5, asset_path=clip_paths[0], direction="open",
                     query="morning", transition="cut", effect="none", caption_style="plain"),
            EditBeat(start=5.5, end=11.0, asset_path=clip_paths[0], direction="close",
                     query="morning", transition="cut", effect="none", caption_style="plain"),
        )
        return EditTimeline(duration_seconds=11.0, beats=beats)

    def fake_assemble(story, clips, output_path, audio_path, archetype_name, **kwargs):
        state.calls.append("assemble_advanced_video")
        state.args["assemble_advanced_video"] = {
            "output_path": str(output_path),
            "audio_path": str(audio_path),
            "archetype_name": archetype_name,
            "branding": kwargs["branding"],
            "clip_paths": [clip.path for clip in clips],
        }
        state.maybe_fail("render")
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_bytes(b"rendered-video")

    def fake_thumbnail(video_path, thumbnail_path, timestamp=0.5):
        state.calls.append("extract_thumbnail")
        state.maybe_fail("package")
        Path(thumbnail_path).write_bytes(b"jpeg")
        return True

    original_package = brief_runner._package_metadata

    def recording_package(brief, sources, final_dir):
        state.calls.append("_package_metadata")
        return original_package(brief, sources, final_dir)

    def fake_probe(path):
        state.calls.append("_probe_video")
        state.maybe_fail("qa")
        return dict(state.probe)

    def fake_cut_review(video_path, edit_path, cut_times):
        state.calls.append("_make_cut_review")
        Path(edit_path).mkdir(parents=True, exist_ok=True)
        (Path(edit_path) / "cut_review.jpg").write_bytes(b"sheet")
        return [{"timestamp": 0.0, "sharpness": 1.0}]

    import pipeline.audio.processor as processor
    import pipeline.advanced_visual_assembler as assembler
    import pipeline.edit_timeline as edit_timeline

    monkeypatch.setattr(processor, "process_audio", fake_process_audio)
    monkeypatch.setattr(brief_runner, "get_brief_visuals", fake_visuals)
    monkeypatch.setattr(brief_runner, "transcribe_audio", fake_transcribe)
    monkeypatch.setattr(brief_runner, "captions_from_transcript", fake_captions)
    monkeypatch.setattr(edit_timeline, "build_edit_timeline", fake_edit_timeline)
    monkeypatch.setattr(assembler, "assemble_advanced_video", fake_assemble)
    monkeypatch.setattr(brief_runner, "_package_metadata", recording_package)
    monkeypatch.setattr(brief_runner, "_probe_video", fake_probe)
    monkeypatch.setattr(brief_runner, "_make_cut_review", fake_cut_review)
    monkeypatch.setitem(
        sys.modules, "run_pipeline", types.SimpleNamespace(extract_thumbnail=fake_thumbnail)
    )


def _run(world: World, resume: str | None = None) -> int:
    return brief_runner.run_brief_pipeline(world.brief_path, resume)


def _events(run_dir: Path) -> list[dict]:
    path = run_dir / "events.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _started(run_dir: Path, since: int) -> list[str]:
    """Stages whose work started after ``since`` events: the exact rerun set of a resume."""
    return [event["stage"] for event in _events(run_dir)[since:] if event.get("event") == "stage_started"]


def test_existing_cli_stage_order_and_outputs(world, capsys):
    exit_code = _run(world)

    assert exit_code == 0
    assert world.calls == FULL_ORDER

    for relative in OUTPUT_FILES:
        assert _stage_file(world, relative).is_file(), relative

    audio = world.args["process_audio"]
    assert audio["text"] == BRIEF_SCRIPT
    assert audio["archetype_name"] == "Sideplot"
    assert audio["tts_provider"] == "elevenlabs"
    assert audio["required_tts_model"] == brief_runner._narration_model("elevenlabs")
    assert world.args["get_brief_visuals"]["duration"] == 11.0
    render = world.args["assemble_advanced_video"]
    assert render["archetype_name"] == "Sideplot"
    assert render["branding"]["handle"] == "@sideplot"
    assert render["branding"]["cta"] == "Follow for more"
    assert render["output_path"].endswith("final.mp4")

    qa = json.loads(_stage_file(world, "final/qa_report.json").read_text(encoding="utf-8"))
    assert qa["passed"] is True
    assert qa["technical"]["passed"] is True
    assert qa["captions"]["caption_count"] == 2
    assert f"Brief video complete: {_stage_file(world, 'final/final.mp4')}" in capsys.readouterr().out


def test_existing_cli_error_paths_unchanged(world, capsys):
    world.visual_error = RuntimeError("no stock footage")
    assert _run(world) == 1
    assert "Brief video failed during assets: no stock footage" in capsys.readouterr().out
    assert "assemble_advanced_video" not in world.calls

    # A second, fresh run: failing QA is reported (complete line) and still returns 1.
    world.visual_error = None
    world.reset_calls()
    world.probe = {**world.probe, "width": 720}
    assert _run(world) == 1
    assert "Brief video complete:" in capsys.readouterr().out
    reports = list(world.layout.final_root.glob("*/qa_report.json"))
    assert len(reports) == 1
    assert json.loads(reports[0].read_text(encoding="utf-8"))["passed"] is False

    with pytest.raises(FileNotFoundError, match="Manifest not found for run 'missing-run'"):
        _run(world, resume="missing-run")


@pytest.mark.parametrize("stage", ["audio", "render", "package", "qa"])
def test_each_stage_failure_is_reported_and_recorded(world, capsys, stage):
    world.fail[stage] = RuntimeError(f"boom in {stage}")

    assert _run(world) == 1

    assert f"Brief video failed during {stage}: boom in {stage}" in capsys.readouterr().out
    state = _read_state(world)
    assert state["stages"][stage]["state"] == "failed"
    assert any(event.get("event") == "stage_failed" and event.get("stage") == stage
               for event in _events(world.run_dir()))


def test_audio_over_thirty_seconds_is_recorded_and_never_resynthesised(world, capsys):
    world.audio_duration = 31.0

    assert _run(world) == 1
    first_calls = list(world.calls)
    world.reset_calls()
    assert _run(world, resume=world.run_id()) == 1
    output = capsys.readouterr().out

    assert "Brief video failed during audio: Measured narration is 31.0s; maximum is 30s" in output
    assert _read_state(world)["stages"]["audio"]["state"] == "complete"
    assert first_calls.count("process_audio") == 1
    assert world.calls.count("process_audio") == 0


def _stage_file(world: World, relative: str) -> Path:
    """Map a logical output (``scripts/…``, ``assets/…``, ``final/…``) to its real location."""
    top, _, rest = relative.partition("/")
    roots = {
        "scripts": world.layout.scripts_root,
        "assets": world.layout.assets_root / "runs",
        "final": world.layout.final_root,
    }
    return roots[top] / world.run_id() / rest


def _state_path(world: World) -> Path:
    return world.run_dir() / MANIFEST_FILENAME


def _read_state(world: World) -> dict:
    return json.loads(_state_path(world).read_text(encoding="utf-8"))


def _narration_path(world: World) -> Path:
    return world.layout.assets_root / "runs" / world.run_id() / "narration.mp3"


def test_restart_changed_config_and_corrupt_artifact(world, monkeypatch):
    assert _run(world) == 0
    run_id = world.run_id()
    run_dir = world.run_dir()

    # Unchanged and intact: a resume reuses every completed stage and runs no heavy work.
    world.reset_calls()
    mark = len(_events(run_dir))
    assert _run(world, resume=run_id) == 0
    assert world.calls == []
    assert _started(run_dir, mark) == []

    # Same-size corruption of the final render: render and everything downstream rerun,
    # while brief, scripts, audio, assets and edit stay reused.
    final_video = _stage_file(world, "final/final.mp4")
    final_video.write_bytes(b"R" * len(final_video.read_bytes()))
    world.reset_calls()
    mark = len(_events(run_dir))
    assert _run(world, resume=run_id) == 0
    assert world.calls == FULL_ORDER[FULL_ORDER.index("assemble_advanced_video"):]
    assert _started(run_dir, mark) == RENDER_AND_DOWNSTREAM
    assert final_video.read_bytes() == b"rendered-video"

    # Changed narration voice: audio reruns and so does everything after it in the stage order.
    # Brief and scripts are untouched. Assets reruns too: its clip lengths come from the
    # measured narration duration, so the stage order (not a finer rule) must invalidate it.
    monkeypatch.setenv("ELEVENLABS_TTS_VOICE_ID", "a-different-voice")
    world.reset_calls()
    mark = len(_events(run_dir))
    assert _run(world, resume=run_id) == 0
    assert _started(run_dir, mark) == AUDIO_AND_DOWNSTREAM
    assert _read_state(world)["status"] == "complete"


def test_same_size_corruption_of_narration_reruns_all_downstream(world):
    assert _run(world) == 0
    run_id = world.run_id()
    narration = _narration_path(world)
    narration.write_bytes(b"N" * len(narration.read_bytes()))

    world.reset_calls()
    assert _run(world, resume=run_id) == 0
    assert world.calls == FULL_ORDER


def test_same_size_corrupted_brief_snapshot_reruns_brief_and_downstream(world):
    assert _run(world) == 0
    run_id = world.run_id()
    run_dir = world.run_dir()
    snapshot = _stage_file(world, "scripts/brief.json")
    original = snapshot.read_bytes()
    corrupted = original.replace(b"Quiet morning", b"Quiet mornin#")
    assert corrupted != original and len(corrupted) == len(original)
    snapshot.write_bytes(corrupted)

    world.reset_calls()
    mark = len(_events(run_dir))
    assert _run(world, resume=run_id) == 0

    # The corrupted snapshot is not a changed brief: brief reruns, nothing is refused.
    assert _started(run_dir, mark) == ALL_STAGES
    assert world.calls == FULL_ORDER
    assert snapshot.read_bytes() == original


@pytest.mark.parametrize(
    "label, route, change, expected",
    [
        ("elevenlabs voice id", None, ("env", "ELEVENLABS_TTS_VOICE_ID", "another-voice"), AUDIO_AND_DOWNSTREAM),
        ("elevenlabs stability", None, ("env", "ELEVENLABS_TTS_STABILITY", "0.4"), AUDIO_AND_DOWNSTREAM),
        ("chatterbox fallback switch", None, ("env", "PLOTFLICKS_CHATTERBOX_FALLBACK", "0"), AUDIO_AND_DOWNSTREAM),
        ("alignment model", None, ("env", "PLOTFLICKS_ALIGNMENT_MODEL", "other-align"), AUDIO_AND_DOWNSTREAM),
        ("plotflicks voice", None, ("env", "PLOTFLICKS_TTS_VOICE", "warm"), AUDIO_AND_DOWNSTREAM),
        ("music library file added", None, ("library", "music"), AUDIO_AND_DOWNSTREAM),
        ("sfx library file added", None, ("library", "sfx"), AUDIO_AND_DOWNSTREAM),
        ("background music volume", None, ("attr", "background_music_volume", 0.3), AUDIO_AND_DOWNSTREAM),
        ("music fade in", None, ("attr", "music_fade_in", 1.5), AUDIO_AND_DOWNSTREAM),
        ("music fade out", None, ("attr", "music_fade_out", 2.5), AUDIO_AND_DOWNSTREAM),
        ("render target fps", None, ("attr", "target_fps", 60), RENDER_AND_DOWNSTREAM),
        ("elevenlabs timeout (no output effect)", None, ("env", "ELEVENLABS_TTS_TIMEOUT", "90"), []),
        ("pexels key rotation", None, ("env", "PEXELS_API_KEY", "rotated-key"), []),
        ("openrouter voice", "openrouter", ("env", "OPENROUTER_TTS_VOICE", "other-voice"), AUDIO_AND_DOWNSTREAM),
        ("openrouter reference text", "openrouter", ("env", "OPENROUTER_TTS_REFERENCE_TEXT", "ref"), AUDIO_AND_DOWNSTREAM),
        ("openrouter timeout (no output effect)", "openrouter", ("env", "OPENROUTER_TTS_TIMEOUT", "90"), []),
        ("openrouter endpoint (no output effect)", "openrouter", ("env", "OPENROUTER_TTS_ENDPOINT", "https://example.test/v1"), []),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_changed_fingerprinted_input_reruns_exactly_the_expected_stages(
    world, monkeypatch, label, route, change, expected
):
    """Stage -> rerun-set table over the fingerprinted env keys, library folders and render settings."""
    if route:
        monkeypatch.setenv("SIDEPLOT_TTS_PROVIDER", route)
    assert _run(world) == 0
    run_id = world.run_id()
    run_dir = world.run_dir()

    kind = change[0]
    if kind == "env":
        monkeypatch.setenv(change[1], change[2])
    elif kind == "library":
        folder = brief_runner.MUSIC_LIBRARY_DIR if change[1] == "music" else brief_runner.SFX_LIBRARY_DIR
        (folder / "new-cue.wav").write_bytes(b"cue")
    elif kind == "attr":
        monkeypatch.setattr(PipelineConfig, change[1], change[2])

    mark = len(_events(run_dir))
    _run(world, resume=run_id)  # the exit code is not the point of this table
    assert _started(run_dir, mark) == expected, label


def test_changed_brief_still_refuses_resume_without_write(world):
    assert _run(world) == 0
    run_id = world.run_id()
    before = _state_path(world).read_bytes()
    data = json.loads(world.brief_path.read_text(encoding="utf-8"))
    data["script"] = data["script"] + " A new closing line."
    world.brief_path.write_text(json.dumps(data), encoding="utf-8")

    world.reset_calls()
    with pytest.raises(ValueError, match="start a new run"):
        _run(world, resume=run_id)
    assert world.calls == []
    assert _state_path(world).read_bytes() == before


def test_every_recorded_artifact_is_root_relative_and_run_owned(world):
    assert _run(world) == 0
    raw = _state_path(world).read_text(encoding="utf-8")
    assert str(world.content_root) not in raw and str(world.root) not in raw

    stages = _read_state(world)["stages"]
    entries = [entry for record in stages.values() for entry in record["artifacts"]]
    assert entries
    for entry in entries:
        assert entry["root"] in {"scripts", "assets", "final"}
        assert not Path(entry["path"]).is_absolute()


def test_moved_content_root_resumes_with_zero_work(world, tmp_path):
    assert _run(world) == 0
    run_id = world.run_id()
    moved_root = tmp_path / "relocated" / "Content"
    moved_root.parent.mkdir()
    shutil.move(str(world.content_root), str(moved_root))
    world.layout = ContentLayout(moved_root)
    run_dir = world.run_dir()
    assert run_dir.name == run_id

    world.reset_calls()
    mark = len(_events(run_dir))
    assert _run(world, resume=run_id) == 0
    assert world.calls == []
    assert _started(run_dir, mark) == []


def test_library_clip_is_copied_into_run_owned_visuals(world, tmp_path):
    library = tmp_path / "library" / "stock.mp4"
    library.parent.mkdir()
    library.write_bytes(b"library-clip")
    world.visual_source = library

    assert _run(world) == 0

    rendered = world.args["assemble_advanced_video"]["clip_paths"]
    assert len(rendered) == 1
    clip = Path(rendered[0])
    assert clip.is_relative_to(world.layout.assets_root / "runs" / world.run_id())
    assert clip.read_bytes() == b"library-clip"
    # The run owns its copy: changing the shared library file does not change the run.
    library.write_bytes(b"changed-in-library")
    world.reset_calls()
    assert _run(world, resume=world.run_id()) == 0
    assert world.calls == []


def test_full_resume_hashes_each_artifact_at_most_once(world, monkeypatch):
    assert _run(world) == 0
    calls: dict[str, int] = {}
    real = run_state_module._file_size_and_sha256

    def counting(path):
        key = str(Path(path).resolve())
        calls[key] = calls.get(key, 0) + 1
        return real(path)

    monkeypatch.setattr(run_state_module, "_file_size_and_sha256", counting)
    world.reset_calls()
    assert _run(world, resume=world.run_id()) == 0

    assert world.calls == []
    assert len(calls) >= 15
    assert max(calls.values()) == 1


def test_legacy_manifest_is_backed_up_and_rerun(world):
    assert _run(world) == 0
    run_dir = world.run_dir()
    run_id = run_dir.name
    brief_hash = json.loads(
        (world.layout.scripts_root / run_id / "brief.json").read_text(encoding="utf-8")
    )["input_hash"]
    _state_path(world).unlink()  # a pre-v2 run: only the legacy manifest remains
    legacy = {
        "schema_version": 1,
        "run_id": run_id,
        "created_at": "2026-12-01T00:00:00+00:00",
        "updated_at": "2026-12-01T00:00:00+00:00",
        "inputs": {"mode": "brief", "brief_hash": brief_hash, "tts_model": "elevenlabs"},
        "stages": {
            name: {"status": "completed", "artifact": {"path": "x"}, "cache_hit": False,
                   "duration_seconds": 1.0, "error": None}
            for name in brief_runner.BRIEF_STAGES
        },
    }
    legacy_bytes = json.dumps(legacy, indent=2).encode("utf-8")
    (run_dir / LEGACY_MANIFEST_FILENAME).write_bytes(legacy_bytes)

    world.reset_calls()
    assert _run(world, resume=run_id) == 0

    assert (run_dir / "manifest.json.v1.bak").read_bytes() == legacy_bytes
    assert (run_dir / LEGACY_MANIFEST_FILENAME).is_file()
    migrated = _read_state(world)
    assert migrated["schema_version"] == 2
    assert migrated["lane"] == "brief"
    assert migrated["migrated_from"]["backup"] == "manifest.json.v1.bak"
    # Legacy outputs carry no size or hash, so nothing is trusted: every stage reruns.
    assert world.calls == FULL_ORDER


def test_legacy_manifest_with_changed_brief_is_refused_without_write(world):
    """A pre-v2 run must not bypass the brief guard: a changed brief is refused before migration."""
    assert _run(world) == 0
    run_dir = world.run_dir()
    run_id = run_dir.name
    brief_hash = json.loads(_stage_file(world, "scripts/brief.json").read_text(encoding="utf-8"))["input_hash"]
    _state_path(world).unlink()  # a pre-v2 run: only the legacy manifest remains
    legacy = {
        "schema_version": 1,
        "run_id": run_id,
        "inputs": {"mode": "brief", "brief_hash": brief_hash, "tts_model": "elevenlabs"},
        "stages": {
            name: {"status": "completed", "artifact": {"path": "x"}, "cache_hit": False,
                   "duration_seconds": 1.0, "error": None}
            for name in brief_runner.BRIEF_STAGES
        },
    }
    legacy_bytes = json.dumps(legacy, indent=2).encode("utf-8")
    (run_dir / LEGACY_MANIFEST_FILENAME).write_bytes(legacy_bytes)
    snapshot_bytes = _stage_file(world, "scripts/brief.json").read_bytes()
    data = json.loads(world.brief_path.read_text(encoding="utf-8"))
    data["script"] = data["script"] + " A new closing line."
    world.brief_path.write_text(json.dumps(data), encoding="utf-8")

    world.reset_calls()
    with pytest.raises(ValueError, match="start a new run"):
        _run(world, resume=run_id)
    assert world.calls == []
    assert not (run_dir / "manifest.json.v1.bak").exists()
    assert not _state_path(world).exists()
    assert (run_dir / LEGACY_MANIFEST_FILENAME).read_bytes() == legacy_bytes
    assert _stage_file(world, "scripts/brief.json").read_bytes() == snapshot_bytes


def _drop_metadata(world: World) -> None:
    """Make the run look like one created before the brief hash was recorded in metadata."""
    data = _read_state(world)
    data.pop("metadata")
    _state_path(world).write_text(json.dumps(data), encoding="utf-8")


def test_pre_metadata_run_with_corrupted_snapshot_and_changed_brief_is_refused_without_write(world):
    assert _run(world) == 0
    run_id = world.run_id()
    _drop_metadata(world)
    snapshot = _stage_file(world, "scripts/brief.json")
    snapshot.write_bytes(snapshot.read_bytes().replace(b"Quiet morning", b"Quiet mornin#"))
    state_before = _state_path(world).read_bytes()
    data = json.loads(world.brief_path.read_text(encoding="utf-8"))
    data["script"] = data["script"] + " A new closing line."
    world.brief_path.write_text(json.dumps(data), encoding="utf-8")

    world.reset_calls()
    with pytest.raises(ValueError, match="start a new run"):
        _run(world, resume=run_id)
    assert world.calls == []
    assert _state_path(world).read_bytes() == state_before


def test_pre_metadata_run_with_corrupted_snapshot_and_unchanged_brief_reruns_brief(world):
    assert _run(world) == 0
    run_id = world.run_id()
    _drop_metadata(world)
    snapshot = _stage_file(world, "scripts/brief.json")
    snapshot.write_bytes(snapshot.read_bytes().replace(b"Quiet morning", b"Quiet mornin#"))

    world.reset_calls()
    assert _run(world, resume=run_id) == 0
    assert world.calls == FULL_ORDER
    assert _read_state(world)["metadata"]["brief_input_hash"]  # recorded again on the rerun


def test_brief_input_hash_is_recorded_in_run_state_metadata(world):
    assert _run(world) == 0
    expected = json.loads(_stage_file(world, "scripts/brief.json").read_text(encoding="utf-8"))["input_hash"]
    assert _read_state(world)["metadata"] == {"brief_input_hash": expected}


def test_corrupted_brief_snapshot_with_changed_brief_is_refused_without_write(world):
    """The recorded brief hash survives snapshot corruption, so a real change is still refused."""
    assert _run(world) == 0
    run_id = world.run_id()
    snapshot = _stage_file(world, "scripts/brief.json")
    original = snapshot.read_bytes()
    snapshot.write_bytes(original.replace(b"Quiet morning", b"Quiet mornin#"))
    corrupted = snapshot.read_bytes()
    assert corrupted != original and len(corrupted) == len(original)
    state_before = _state_path(world).read_bytes()
    data = json.loads(world.brief_path.read_text(encoding="utf-8"))
    data["script"] = data["script"] + " A new closing line."
    world.brief_path.write_text(json.dumps(data), encoding="utf-8")

    world.reset_calls()
    with pytest.raises(ValueError, match="start a new run"):
        _run(world, resume=run_id)
    assert world.calls == []
    assert _state_path(world).read_bytes() == state_before
    assert snapshot.read_bytes() == corrupted


def test_crash_after_stage_start_reruns_that_stage(world, monkeypatch):
    import pipeline.stage_executor as stage_executor

    with monkeypatch.context() as hard_kill:
        # A hard kill leaves the attempt persisted as running: no failure record is written.
        hard_kill.setattr(stage_executor, "_record_failure", lambda state, name, exc: None)
        world.visual_error = KeyboardInterrupt()
        with pytest.raises(KeyboardInterrupt):
            _run(world)

    run_id = world.run_id()
    assert _read_state(world)["stages"]["assets"]["state"] == "running"

    world.visual_error = None
    world.reset_calls()
    assert _run(world, resume=run_id) == 0
    # Completed brief, scripts and narration are reused; assets and everything after rerun.
    assert world.calls == FULL_ORDER[1:]


def test_future_version_state_is_rejected_without_write(world):
    assert _run(world) == 0
    run_id = world.run_id()
    data = _read_state(world)
    data["schema_version"] = 3
    raw = json.dumps(data).encode("utf-8")
    _state_path(world).write_bytes(raw)

    world.reset_calls()
    with pytest.raises(RunStateError, match="unsupported run_state schema"):
        _run(world, resume=run_id)
    assert _state_path(world).read_bytes() == raw
    assert world.calls == []


def test_wrong_lane_state_is_rejected_without_write(world):
    assert _run(world) == 0
    run_id = world.run_id()
    data = _read_state(world)
    data["lane"] = "sideplot"
    raw = json.dumps(data).encode("utf-8")
    _state_path(world).write_bytes(raw)

    world.reset_calls()
    with pytest.raises(RunStateError, match="belongs to lane 'sideplot'"):
        _run(world, resume=run_id)
    assert _state_path(world).read_bytes() == raw
    assert world.calls == []


def test_wrong_lane_legacy_manifest_is_refused_without_backup(world):
    assert _run(world) == 0
    run_dir = world.run_dir()
    run_id = run_dir.name
    _state_path(world).unlink()
    legacy = {
        "schema_version": 1,
        "run_id": run_id,
        "inputs": {"mode": "shorts"},
        "stages": {"brief": {"status": "completed", "artifact": None}},
    }
    raw = json.dumps(legacy).encode("utf-8")
    (run_dir / LEGACY_MANIFEST_FILENAME).write_bytes(raw)

    world.reset_calls()
    with pytest.raises(RunStateError, match="belongs to lane 'plotflicks'"):
        _run(world, resume=run_id)
    assert not (run_dir / "manifest.json.v1.bak").exists()
    assert not _state_path(world).exists()
    assert (run_dir / LEGACY_MANIFEST_FILENAME).read_bytes() == raw
    assert world.calls == []


def test_secrets_never_enter_run_state_or_events(world, monkeypatch):
    secret = "sk-test-secret-value-7731"
    monkeypatch.setenv("ELEVENLABS_API_KEY", secret)
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)
    monkeypatch.setenv("PEXELS_API_KEY", secret)
    assert _run(world) == 0
    run_dir = world.run_dir()
    run_id = run_dir.name
    events = run_dir / "events.jsonl"
    assert events.is_file()
    assert "stage_completed" in events.read_text(encoding="utf-8")
    for path in (run_dir / MANIFEST_FILENAME, events):
        assert secret not in path.read_text(encoding="utf-8"), path.name

    # The key is not an input: rotating it reuses the completed run.
    monkeypatch.setenv("ELEVENLABS_API_KEY", "sk-rotated-value-0042")
    world.reset_calls()
    assert _run(world, resume=run_id) == 0
    assert world.calls == []


def test_openrouter_route_is_fingerprinted_and_resumes(world, monkeypatch):
    monkeypatch.setenv("SIDEPLOT_TTS_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_TTS_VOICE", "warm-voice")
    assert _run(world) == 0
    run_id = world.run_id()
    assert world.args["process_audio"]["tts_provider"] == "openrouter"
    assert world.args["process_audio"]["required_tts_model"] == brief_runner.FISH_MODEL

    world.reset_calls()
    assert _run(world, resume=run_id) == 0
    assert world.calls == []

    monkeypatch.setenv("OPENROUTER_TTS_VOICE", "other-voice")
    world.reset_calls()
    assert _run(world, resume=run_id) == 0
    assert world.calls == FULL_ORDER


def test_legacy_manifest_written_by_run_manifest_resumes_to_completion(world):
    """The real legacy writer (RunManifest, sorted keys) must migrate in pipeline order and resume."""
    from pipeline.artifacts import RunManifest

    assert _run(world) == 0
    run_dir = world.run_dir()
    run_id = run_dir.name
    brief_hash = json.loads(
        (world.layout.scripts_root / run_id / "brief.json").read_text(encoding="utf-8")
    )["input_hash"]
    _state_path(world).unlink()  # a pre-v2 run: only the legacy manifest remains
    manifest = RunManifest.create(
        run_id, world.layout, {"mode": "brief", "brief_hash": brief_hash, "tts_model": "elevenlabs"},
        stages=brief_runner.BRIEF_STAGES,
    )
    for name in brief_runner.BRIEF_STAGES:
        manifest.finish_stage(name, None)
    manifest.write()
    legacy_bytes = (run_dir / LEGACY_MANIFEST_FILENAME).read_bytes()

    world.reset_calls()
    assert _run(world, resume=run_id) == 0

    assert (run_dir / "manifest.json.v1.bak").read_bytes() == legacy_bytes
    migrated = _read_state(world)
    assert migrated["stage_order"] == list(brief_runner.BRIEF_STAGES)
    assert world.calls == FULL_ORDER
