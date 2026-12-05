"""End-to-end production path for a user-authored social video brief.

Stages run through the shared run state (``pipeline.run_state``) in the order of
``BRIEF_STAGES``. Each stage is fingerprinted with the inputs its output depends on, so a
changed input reruns that stage and everything after it, and nothing before it. Recorded
artifacts are run-owned files under three named roots (scripts, assets, final), stored
relative to those roots. A library clip is copied into the run's ``assets/visuals`` folder.

Status semantics: a run is ``complete`` in its ``run_state.json`` once every stage has finished
with validated outputs. The QA verdict is not part of that status. It is in ``qa_report.json``
and in the exit code (0 when QA passed, 1 otherwise).

Input rules: a setting that changes output is fingerprinted in ``_stage_inputs`` (or ``_global_inputs``).
Code-level constants (the mix defaults in ``core.config``, a changed algorithm) are not read at run
time, so changing one needs a bump of ``BRIEF_RUN_STATE_VERSION``, which reruns every stage.
A changed brief is refused before any write, on both a current and a legacy (pre-v2) run.
"""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from core.run_lock import run_lock
from core.paths import output_root
from core.config import (
    SIDEPLOT_DEFAULT_TTS_PROVIDER,
    PipelineConfig,
    sideplot_tts_provider,
)
from core.subprocess_runner import run_checked
from pipeline.artifacts import LEGACY_MANIFEST_FILENAME, ContentLayout, atomic_write_json, atomic_write_text
from pipeline.audio.elevenlabs_tts import ElevenLabsTTSConfig, elevenlabs_key
from pipeline.audio.openrouter_tts import OpenRouterTTSConfig
from pipeline.audio.scribe import captions_from_transcript, transcribe_audio, write_srt
from pipeline.audio.timeline import AudioTimeline
from pipeline.brief_story import build_brief_story
from pipeline.brief_visuals import get_brief_visuals
from pipeline.run_state import MANIFEST_FILENAME, RunState, inputs_fingerprint, serialize_story
from pipeline.stage_executor import execute_stage
from pipeline.video_brief import VideoBrief, load_video_brief


FISH_MODEL = "fish-audio/s2.1-pro-free:free"
BRIEF_STAGES = ("brief", "scripts", "audio", "assets", "edit", "render", "package", "qa")
BRIEF_LANE = "brief"
# Bump when a stage's output changes for the same inputs, so stale checkpoints rerun.
BRIEF_RUN_STATE_VERSION = 1
FISH_STYLE_INSTRUCTION = (
    "Natural, intimate story narration with grounded conversational rhythm, "
    "subtle pauses between sentences, restrained suspense, and a quiet final reveal. "
    "Avoid an announcer cadence or exaggerated drama."
)
# Non-secret environment switches that change narration or alignment output.
NARRATION_ENV_INPUTS = (
    "PLOTFLICKS_TTS_VOICE",
    "PLOTFLICKS_TTS_RATE",
    "PLOTFLICKS_TTS_PITCH",
    "PLOTFLICKS_ALIGNMENT_MODEL",
    "PLOTFLICKS_CHATTERBOX_FALLBACK",
)
# The library folders the narration mix reads by default (BackgroundMusicMixer and the SFX mixer).
MUSIC_LIBRARY_DIR = Path(__file__).resolve().parent / "assets" / "music"
SFX_LIBRARY_DIR = Path(__file__).resolve().parent / "assets" / "audio" / "sfx"
DEFAULT_CONTENT_ROOT = str(output_root() / "Content")


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass


def _narration_provider() -> str:
    """Narration provider for a brief video: env switch, else ElevenLabs."""
    return sideplot_tts_provider() or SIDEPLOT_DEFAULT_TTS_PROVIDER


def _narration_model(provider: str) -> str:
    """The model the selected provider will request, for reports and resume."""
    if provider == "elevenlabs":
        return ElevenLabsTTSConfig.from_env().model
    if provider == "openrouter":
        return FISH_MODEL
    return ""


def _preflight(provider: str) -> None:
    required = ["PEXELS_API_KEY", "NVIDIA_API_KEY"]
    if provider == "elevenlabs":
        if not elevenlabs_key():
            required.append("ELEVENLABS_API_KEY")
    elif provider == "openrouter":
        required.append("OPENROUTER_API_KEY")
    missing = [key for key in required if not os.getenv(key, "").strip()]
    tools = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
    problems = []
    if missing:
        problems.append("missing environment keys: " + ", ".join(missing))
    if tools:
        problems.append("missing media tools on PATH: " + ", ".join(tools))
    if problems:
        raise RuntimeError("Brief pipeline preflight failed: " + "; ".join(problems))


def _content_layout() -> ContentLayout:
    root = getattr(PipelineConfig, "content_root", "") or os.getenv(
        "CONTENT_ROOT", DEFAULT_CONTENT_ROOT
    )
    return ContentLayout.from_value(root)


def _probe_video(path: Path) -> dict[str, Any]:
    result = run_checked(
        [
            "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)
        ],
        timeout_s=300, label="probe video",
    )
    payload = json.loads(result.stdout)
    streams = payload.get("streams", [])
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), {})
    audio = next((stream for stream in streams if stream.get("codec_type") == "audio"), {})
    rate = str(video.get("avg_frame_rate", "0/1"))
    try:
        numerator, denominator = rate.split("/", 1)
        fps = float(numerator) / max(float(denominator), 1.0)
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    return {
        "width": int(video.get("width", 0)),
        "height": int(video.get("height", 0)),
        "fps": fps,
        "duration_seconds": float(payload.get("format", {}).get("duration", 0.0)),
        "video_codec": video.get("codec_name", ""),
        "audio_codec": audio.get("codec_name", ""),
        "audio_present": bool(audio),
    }


def _make_cut_review(video_path: Path, edit_path: Path, cut_times: list[float]) -> list[dict]:
    from PIL import Image, ImageDraw
    from moviepy.editor import VideoFileClip
    from pipeline.visual_quality import measure_frame_quality

    clip = VideoFileClip(str(video_path))
    records = []
    frames = []
    try:
        for timestamp in cut_times:
            time_s = min(max(0.0, timestamp), max(0.0, clip.duration - 0.04))
            frame = clip.get_frame(time_s)
            quality = measure_frame_quality(frame)
            records.append({"timestamp": time_s, **quality.to_dict()})
            image = Image.fromarray(frame).convert("RGB")
            image.thumbnail((270, 480))
            frames.append((image.copy(), time_s))
    finally:
        clip.close()
    if frames:
        columns = min(4, len(frames))
        rows = (len(frames) + columns - 1) // columns
        sheet = Image.new("RGB", (columns * 270, rows * 510), "#141414")
        draw = ImageDraw.Draw(sheet)
        for index, (image, timestamp) in enumerate(frames):
            x, y = (index % columns) * 270, (index // columns) * 510
            sheet.paste(image, (x, y))
            draw.text((x + 8, y + 484), f"{timestamp:.2f}s", fill="white")
        sheet.save(edit_path / "cut_review.jpg", quality=88)
    return records


def _package_metadata(brief: VideoBrief, sources: list[dict], final_dir: Path) -> dict:
    from pipeline.social_metadata import build_social_metadata

    metadata = build_social_metadata(
        brief, sources, contract=getattr(brief, "contract", None)
    )
    from pipeline.sideplot_upload import build_metadata_txt

    metadata["youtube"]["video_file"] = "final.mp4"
    metadata["instagram"]["video_file"] = "final.mp4"
    atomic_write_json(final_dir / "youtube.json", metadata["youtube"])
    atomic_write_json(final_dir / "instagram.json", metadata["instagram"])
    # Share the upload path's copy-ready renderer so headings, hashtags and
    # source/rights credits are identical whichever package produced the run.
    flat = {
        "youtube_title": metadata["youtube"]["title"],
        "youtube_description": metadata["youtube"]["description"],
        "youtube_tags": metadata["youtube"]["tags"],
        "instagram_caption": metadata["instagram"]["caption"],
        "instagram_hashtags": metadata["instagram"]["hashtags"],
        "instagram_alt_text": metadata["instagram"]["alt_text"],
    }
    atomic_write_text(final_dir / "metadata.txt", build_metadata_txt(flat, sources=sources))
    return metadata


def _openrouter_tts_config(brief: VideoBrief) -> OpenRouterTTSConfig:
    """The OpenRouter narration request for this brief (also the source of its fingerprint)."""
    from dataclasses import replace

    base = OpenRouterTTSConfig.from_env()
    return replace(
        base,
        model=FISH_MODEL,
        style_instruction=FISH_STYLE_INSTRUCTION,
        response_format="mp3",
        reference_audio=(
            str(brief.brand.voice_reference)
            if brief.brand.voice_reference
            else base.reference_audio
        ),
        reference_text=brief.brand.voice_reference_text or base.reference_text,
    )


def _narration_request(provider: str, brief: VideoBrief) -> tuple[Any, str | None]:
    """The ``(tts_config, audio_prompt)`` pair passed to ``process_audio`` for ``provider``."""
    if provider == "elevenlabs":
        # One whole-script request from the pre-made George voice. The
        # brand reference clip cannot be used by ElevenLabs synthesis,
        # so it is not passed: a reference here would only make drift
        # QA compare two different voices.
        return None, None
    audio_prompt = str(brief.brand.voice_reference) if brief.brand.voice_reference else None
    return _openrouter_tts_config(brief), audio_prompt


def _library_listing(directory: Path) -> list[list[Any]]:
    """Sorted ``[relative name, size]`` of a library folder. Missing folder: empty listing."""
    if not directory.is_dir():
        return []
    return [
        [path.relative_to(directory).as_posix(), path.stat().st_size]
        for path in sorted(p for p in directory.rglob("*") if p.is_file())
    ]


def _global_inputs(brief: VideoBrief) -> dict[str, Any]:
    """Run-wide inputs: every stage depends on these."""
    return {
        "pipeline_version": BRIEF_RUN_STATE_VERSION,
        # Covers the topic, script, brand, CTA, visual list, logo and voice reference bytes.
        "brief_input_hash": brief.input_hash,
    }


def _stage_inputs(brief: VideoBrief, provider: str, tts_model: str) -> dict[str, dict[str, Any]]:
    """Per-stage inputs, each limited to what that stage's output depends on.

    Never place keys, tokens or raw config objects here: only these values are fingerprinted.
    ``brief`` and ``scripts`` take no stage inputs; they depend on the run-wide inputs only.
    """
    narration: dict[str, Any] = {"provider": provider, "model": tts_model}
    if provider == "elevenlabs":
        narration["elevenlabs"] = ElevenLabsTTSConfig.from_env().synthesis_settings()
    else:
        config = _openrouter_tts_config(brief)
        narration["openrouter"] = {
            "model": config.model,
            "voice": config.voice,
            "style_instruction": config.style_instruction,
            "response_format": config.response_format,
            "reference_audio": config.reference_audio,
            "reference_text": config.reference_text,
        }
    # The narration master mixes the music bed and SFX from these libraries, so they belong to audio.
    libraries = {
        "music": _library_listing(MUSIC_LIBRARY_DIR),
        "sfx": _library_listing(SFX_LIBRARY_DIR),
    }
    render = {
        "target_resolution": list(PipelineConfig.target_resolution),
        "target_fps": PipelineConfig.target_fps,
        "video_preset": getattr(PipelineConfig, "video_preset", ""),
        "audio_preset": getattr(PipelineConfig, "audio_preset", ""),
        "max_duration_seconds": PipelineConfig.max_duration,
    }
    # The music bed is mixed at these levels and fades (processor reads them from the config).
    mix = {
        "background_music_volume": getattr(PipelineConfig, "background_music_volume", 0.18),
        "music_fade_in": getattr(PipelineConfig, "music_fade_in", 0.5),
        "music_fade_out": getattr(PipelineConfig, "music_fade_out", 1.2),
    }
    return {
        "audio": {
            "narration": narration,
            "env": {name: os.getenv(name, "") for name in NARRATION_ENV_INPUTS},
            "libraries": libraries,
            "mix": mix,
        },
        "assets": {},
        "edit": {},
        "render": {"render": render, "libraries": libraries},
        "package": {},
        "qa": {
            "expected_resolution": list(PipelineConfig.target_resolution),
            "expected_fps": float(getattr(PipelineConfig, "target_fps", 30)),
        },
    }


def _run_roots(paths: dict[str, Path]) -> dict[str, Path]:
    """Named roots for artifact locations; every recorded artifact lives under one of these."""
    return {"scripts": paths["scripts"], "assets": paths["assets"], "final": paths["final"]}


_CHANGED_BRIEF_MESSAGE = "The brief or one of its media files changed; start a new run"
_UNVERIFIED_BRIEF_MESSAGE = "The brief for this run cannot be verified; start a new run"


def _snapshot_brief_hash(paths: dict[str, Path]) -> str | None:
    try:
        return json.loads((paths["scripts"] / "brief.json").read_text(encoding="utf-8"))["input_hash"]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _refuse_changed_brief(stored: RunState, paths: dict[str, Path], brief: VideoBrief) -> None:
    """Guard for a resume: refuse a real change to the brief. Runs before any write.

    The hash recorded in run metadata is authoritative, so a corrupted snapshot cannot hide a
    change. A run created before that metadata existed is judged by its intact snapshot. When the
    brief record cannot be checked at all, only an unchanged run-wide fingerprint (same brief, same
    ``BRIEF_RUN_STATE_VERSION``) proves the brief is the same; otherwise the run is refused. A
    corrupted artifact with an unchanged brief still reruns instead of refusing.
    """
    recorded = stored.metadata.get("brief_input_hash")
    if recorded is None:
        if stored.has_stage("brief") and stored.stage_is_intact("brief"):
            recorded = _snapshot_brief_hash(paths)
        else:
            if stored.run_fingerprint != inputs_fingerprint(_global_inputs(brief)):
                raise ValueError(_UNVERIFIED_BRIEF_MESSAGE)
            return
    if recorded != brief.input_hash:
        raise ValueError(_CHANGED_BRIEF_MESSAGE)


def _refuse_changed_legacy_brief(run_dir: Path, brief: VideoBrief) -> None:
    """Refuse a legacy (pre-v2) brief run whose recorded brief differs. Read-only: runs before migration.

    ``load_or_create`` migrates a legacy manifest without calling the guard, so this check is the
    brief lane's only refusal for that case. It matches the hash HEAD recorded in ``inputs.brief_hash``.
    """
    legacy = RunState.peek_legacy(run_dir, lane=BRIEF_LANE)
    if legacy is None:
        return
    inputs = legacy.get("inputs")
    recorded = inputs.get("brief_hash") if isinstance(inputs, dict) else None
    if recorded != brief.input_hash:
        raise ValueError(_CHANGED_BRIEF_MESSAGE)


def _read_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _run_relative(path: str | Path, base: Path) -> str:
    """Store ``path`` relative to ``base`` when it lies inside it; otherwise keep it as given."""
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except ValueError:
        return str(path)


def _from_run_relative(stored: str, base: Path) -> str:
    return stored if Path(stored).is_absolute() else str(base / stored)


def _adopt_visual(clip: ClipSegment, visuals_dir: Path, index: int) -> ClipSegment:
    """Copy a clip that lives outside the run into ``visuals_dir``, so the run owns its inputs."""
    from dataclasses import replace

    source = Path(clip.path).resolve()
    if source.parent == visuals_dir.resolve():
        return clip
    visuals_dir.mkdir(parents=True, exist_ok=True)
    target = visuals_dir / f"visual_{index:02d}{source.suffix.lower()}"
    shutil.copy2(source, target)
    return replace(clip, path=str(target))


def run_brief_pipeline(brief_path: str | Path, resume_run_id: str | None = None) -> int:
    """Generate a branded vertical video and platform packages from one brief.

    Each stage runs through the shared run state. On resume a completed stage is reused only
    while its recorded artifacts still verify and its stage fingerprint still matches; otherwise
    it reruns with everything after it.
    """
    _load_dotenv()
    provider = _narration_provider()
    tts_model = _narration_model(provider)
    _preflight(provider)
    brief = load_video_brief(brief_path)
    layout = _content_layout()
    if resume_run_id:
        run_dir = layout.final_root / resume_run_id
        if not (
            (run_dir / MANIFEST_FILENAME).is_file()
            or (run_dir / LEGACY_MANIFEST_FILENAME).is_file()
        ):
            raise FileNotFoundError(f"Manifest not found for run '{resume_run_id}'")
        paths = layout.ensure_run(resume_run_id)
    else:
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        paths = layout.ensure_run(run_id)
    _refuse_changed_legacy_brief(paths["final"], brief)
    previous = RunState.peek(paths["final"], lane=BRIEF_LANE, roots=_run_roots(paths))
    if previous:
        _refuse_changed_brief(previous, paths, brief)
    with run_lock(paths["final"]):
        _refuse_changed_legacy_brief(paths["final"], brief)
        state = RunState.load_or_create(
            paths["final"],
            lane=BRIEF_LANE,
            inputs=_global_inputs(brief),
            stage_inputs=_stage_inputs(brief, provider, tts_model),
            roots=_run_roots(paths),
            guard=lambda stored: _refuse_changed_brief(stored, paths, brief),
        )
        if state.metadata.get("brief_input_hash") != brief.input_hash:
            # Recorded after the guard passed: the hash no longer depends on the snapshot file.
            state.set_metadata("brief_input_hash", brief.input_hash)

        edit_dir = paths["assets"] / "edit"
        edit_dir.mkdir(parents=True, exist_ok=True)
        visuals_dir = paths["assets"] / "visuals"
        final_dir = paths["final"]
        final_video = final_dir / "final.mp4"
        active_stage = "brief"

        try:
            from pipeline.advanced_visual_assembler import ClipSegment

            def brief_work() -> list[Path]:
                snapshot = paths["scripts"] / "brief.json"
                atomic_write_json(snapshot, brief.to_dict())
                return [snapshot]

            execute_stage(state, "brief", brief_work)

            active_stage = "scripts"
            story, archetype = build_brief_story(brief)
            if not 0.0 < story.duration_seconds <= 30.0:
                raise ValueError("The supplied script must fit a 30-second short")

            def scripts_work() -> list[Path]:
                selected = paths["scripts"] / "selected_script.json"
                plan = paths["scripts"] / "performance_plan.json"
                atomic_write_json(selected, serialize_story(story))
                atomic_write_json(plan, story.performance_plan.to_dict())
                return [selected, plan]

            execute_stage(state, "scripts", scripts_work)

            active_stage = "audio"
            narration_meta = paths["assets"] / "narration.json"

            def audio_work() -> list[Path]:
                from pipeline.audio.processor import process_audio

                tts_config, audio_prompt = _narration_request(provider, brief)
                audio_path_str, audio_duration, audio_stages = process_audio(
                    story.voice_script,
                    archetype.name,
                    story.duration_seconds,
                    config=PipelineConfig,
                    audio_prompt_path=audio_prompt,
                    music_mood=story.music_mood,
                    output_dir=str(paths["assets"]),
                    performance_plan=story.performance_plan,
                    required_tts_model=tts_model,
                    tts_config=tts_config,
                    tts_provider=provider,
                )
                if not audio_path_str or audio_stages.get("tts_model") != tts_model:
                    raise RuntimeError(f"{provider} did not produce the required narration")
                timeline = AudioTimeline.from_dict(audio_stages.get("audio_timeline"))
                if not timeline or not timeline.segments:
                    raise RuntimeError(f"{provider} narration did not produce measured segment timing")
                # The 30 s limit is checked after this artifact is recorded (see below), so a
                # resume reuses the narration instead of synthesising it again.
                atomic_write_json(
                    narration_meta,
                    {
                        "duration_seconds": audio_duration,
                        "audio_timeline": timeline.to_dict(),
                        "tts_provider": audio_stages.get("tts_provider") or provider,
                        "tts_model": tts_model,
                        "fallback_used": bool(audio_stages.get("fallback_used", False)),
                    },
                )
                return [Path(audio_path_str), narration_meta]

            narration_paths = execute_stage(state, "audio", audio_work)
            audio_path = Path(narration_paths[0])
            narration = _read_json(narration_paths[1])
            audio_duration = float(narration["duration_seconds"])
            audio_timeline = AudioTimeline.from_dict(narration["audio_timeline"])
            audio_provider = narration["tts_provider"]
            story.duration_seconds = audio_duration
            if audio_duration > 30.0:
                raise ValueError(f"Measured narration is {audio_duration:.1f}s; maximum is 30s")

            active_stage = "assets"
            visuals_meta = paths["assets"] / "visuals.json"

            def assets_work() -> list[Path]:
                clips, sources = get_brief_visuals(brief, audio_duration, visuals_dir)
                if not clips:
                    raise RuntimeError("No relevant visuals were available for this brief")
                owned = [
                    _adopt_visual(clip, visuals_dir, index)
                    for index, clip in enumerate(clips, start=1)
                ]
                atomic_write_json(
                    visuals_meta,
                    {
                        "clips": [
                            {
                                "path": _run_relative(clip.path, paths["assets"]),
                                "start_time": clip.start_time,
                                "duration": clip.duration,
                                "theme": clip.theme,
                                "intensity": clip.intensity,
                            }
                            for clip in owned
                        ],
                        "sources": sources,
                    },
                )
                return [visuals_meta, *(Path(clip.path) for clip in owned)]

            visual_paths = execute_stage(state, "assets", assets_work)
            visuals = _read_json(visual_paths[0])
            clips = [
                ClipSegment(**{**item, "path": _from_run_relative(item["path"], paths["assets"])})
                for item in visuals["clips"]
            ]
            sources = visuals["sources"]

            active_stage = "edit"

            def edit_work() -> list[Path]:
                transcript_dir = layout.asset_cache / "transcripts"
                transcript = transcribe_audio(audio_path, transcript_dir)
                captions, similarity = captions_from_transcript(transcript, brief.script)
                if not captions:
                    raise RuntimeError("Parakeet produced no captions")
                if similarity < 0.9:
                    raise RuntimeError(
                        f"Narration differs too much from the supplied script ({similarity:.1%})"
                    )
                story.subtitle_script = captions
                story.precise_caption_timing = True
                srt_path = edit_dir / "master.srt"
                write_srt(captions, srt_path)
                from pipeline.edit_timeline import build_edit_timeline

                edit_timeline = build_edit_timeline(
                    story,
                    audio_timeline,
                    [clip.path for clip in clips],
                )
                timeline_payload = edit_timeline.to_dict()
                for beat in timeline_payload["beats"]:
                    beat["asset_path"] = _run_relative(beat["asset_path"], paths["assets"])
                edl_path = edit_dir / "edl.json"
                atomic_write_json(
                    edl_path,
                    {
                        "version": 1,
                        "topic": brief.topic,
                        "sources": sources,
                        "captions": [list(item) for item in captions],
                        "script_audio_similarity": similarity,
                        "timeline": timeline_payload,
                    },
                )
                project_path = edit_dir / "project.md"
                atomic_write_text(
                    project_path,
                    f"# {brief.brand.name} — {brief.topic}\n\n"
                    f"**Strategy:** Narrate the supplied script over topic-matched portrait stock.\n"
                    f"**Sources:** {len(sources)} selected visual assets.\n"
                    f"**Caption match:** {similarity:.1%}.\n",
                )
                return [srt_path, edl_path, project_path]

            edit_paths = execute_stage(state, "edit", edit_work)
            edit_payload = _read_json(edit_paths[1])
            captions = [tuple(item) for item in edit_payload["captions"]]
            similarity = float(edit_payload["script_audio_similarity"])
            story.subtitle_script = captions
            story.precise_caption_timing = True
            from pipeline.edit_timeline import EditBeat, EditTimeline

            timeline_data = edit_payload["timeline"]
            edit_timeline = EditTimeline(
                duration_seconds=float(timeline_data["duration_seconds"]),
                beats=tuple(
                    EditBeat(**{**beat, "asset_path": _from_run_relative(beat["asset_path"], paths["assets"])})
                    for beat in timeline_data["beats"]
                ),
            )

            active_stage = "render"

            def render_work() -> list[Path]:
                from pipeline.advanced_visual_assembler import assemble_advanced_video

                branding = {
                    "handle": brief.brand.handle,
                    "primary_color": brief.brand.primary_color,
                    "accent_color": brief.brand.accent_color,
                    "font": brief.brand.font,
                    "logo": str(brief.brand.logo) if brief.brand.logo else "",
                    "cta": brief.cta,
                }
                assemble_advanced_video(
                    story,
                    clips,
                    str(final_video),
                    str(audio_path),
                    archetype.name,
                    edit_timeline=edit_timeline,
                    branding=branding,
                )
                return [final_video]

            final_video = Path(execute_stage(state, "render", render_work)[0])

            active_stage = "package"
            thumbnail_path = final_dir / "thumbnail.jpg"

            def package_work() -> list[Path]:
                from run_pipeline import extract_thumbnail

                if not extract_thumbnail(str(final_video), str(thumbnail_path), timestamp=0.5):
                    raise RuntimeError("Could not extract a cover image from the rendered video")
                _package_metadata(brief, sources, final_dir)
                return [
                    thumbnail_path,
                    final_dir / "youtube.json",
                    final_dir / "instagram.json",
                    final_dir / "metadata.txt",
                ]

            execute_stage(state, "package", package_work)

            active_stage = "qa"
            qa_path = final_dir / "qa_report.json"

            def qa_work() -> list[Path]:
                probed = _probe_video(final_video)
                dimensions_ok = (probed["width"], probed["height"]) == tuple(PipelineConfig.target_resolution)
                expected_fps = float(
                    getattr(PipelineConfig, "target_fps", PipelineConfig.get_video_preset().fps)
                )
                fps_ok = abs(probed["fps"] - expected_fps) <= 1.0
                duration_ok = 0.0 < probed["duration_seconds"] <= 30.0
                audio_ok = probed["audio_present"]
                caption_bounds_ok = all(
                    start >= 0.0 and end > start and end <= audio_duration + 0.25
                    for _text, start, end in story.subtitle_script
                )
                cut_times = [beat.end for beat in edit_timeline.beats[:-1]]
                frame_checks = _make_cut_review(final_video, edit_dir, [0.0, *cut_times, max(0.0, probed["duration_seconds"] - 0.1)])
                qa_report = {
                    "passed": dimensions_ok and fps_ok and duration_ok and audio_ok and caption_bounds_ok,
                    "technical": {
                        "passed": dimensions_ok and fps_ok and duration_ok and audio_ok,
                        **probed,
                        "expected_resolution": list(PipelineConfig.target_resolution),
                        "expected_fps": expected_fps,
                        "fps_tolerance": 1.0,
                    },
                    "audio": {
                        "passed": audio_ok,
                        "tts_provider": audio_provider,
                        "tts_model": tts_model,
                        "duration_seconds": audio_duration,
                    },
                    "captions": {
                        "passed": caption_bounds_ok,
                        "script_audio_similarity": similarity,
                        "caption_count": len(story.subtitle_script),
                    },
                    "visual": {"samples": frame_checks, "cut_review": "cut_review.jpg"},
                    "sources": sources,
                }
                atomic_write_json(qa_path, qa_report)
                artifacts = [qa_path]
                cut_sheet = edit_dir / "cut_review.jpg"
                if cut_sheet.is_file():
                    artifacts.append(cut_sheet)
                return artifacts

            qa_paths = execute_stage(state, "qa", qa_work)
            qa_report = _read_json(qa_paths[0])

            # Every stage has validated outputs, so the run is complete. The QA verdict is in
            # qa_report.json and in the exit code, as before.
            state.mark_complete()
            print(f"Brief video complete: {final_video}")
            return 0 if qa_report.get("passed") else 1
        except Exception as error:
            print(f"Brief video failed during {active_stage}: {error}")
            return 1
