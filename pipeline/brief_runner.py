"""End-to-end production path for a user-authored social video brief."""

from __future__ import annotations

import json
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from core.paths import output_root
from core.config import (
    SIDEPLOT_DEFAULT_TTS_PROVIDER,
    PipelineConfig,
    sideplot_tts_provider,
)
from core.subprocess_runner import run_checked
from pipeline.artifacts import ContentLayout, RunManifest, atomic_write_json, atomic_write_text
from pipeline.audio.elevenlabs_tts import ElevenLabsTTSConfig, elevenlabs_key
from pipeline.audio.openrouter_tts import OpenRouterTTSConfig
from pipeline.audio.scribe import captions_from_transcript, transcribe_audio, write_srt
from pipeline.audio.timeline import AudioTimeline
from pipeline.brief_story import build_brief_story
from pipeline.brief_visuals import get_brief_visuals
from pipeline.run_state import serialize_story
from pipeline.video_brief import VideoBrief, load_video_brief


FISH_MODEL = "fish-audio/s2.1-pro-free:free"
BRIEF_STAGES = ("brief", "scripts", "audio", "assets", "edit", "render", "package", "qa")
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


def _write_manifest(manifest: RunManifest) -> None:
    manifest.write()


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


def run_brief_pipeline(brief_path: str | Path, resume_run_id: str | None = None) -> int:
    """Generate a branded vertical video and platform packages from one brief."""
    _load_dotenv()
    provider = _narration_provider()
    tts_model = _narration_model(provider)
    _preflight(provider)
    brief = load_video_brief(brief_path)
    layout = _content_layout()
    if resume_run_id:
        manifest_path = layout.manifest_path(resume_run_id)
        if not manifest_path.is_file():
            raise FileNotFoundError(f"Manifest not found for run '{resume_run_id}'")
        manifest = RunManifest.load(manifest_path)
        if manifest.data.get("inputs", {}).get("brief_hash") != brief.input_hash:
            raise ValueError("The brief or one of its media files changed; start a new run")
        run_id = manifest.run_id
        paths = layout.ensure_run(run_id)
    else:
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        paths = layout.ensure_run(run_id)
        manifest = RunManifest.create(
            run_id,
            layout,
            {"mode": "brief", "brief_hash": brief.input_hash, "tts_model": tts_model},
            stages=BRIEF_STAGES,
        )
        atomic_write_json(paths["scripts"] / "brief.json", brief.to_dict())
        _write_manifest(manifest)

    edit_dir = paths["assets"] / "edit"
    edit_dir.mkdir(parents=True, exist_ok=True)
    final_dir = paths["final"]
    final_video = final_dir / "final.mp4"
    active_stage = "brief"
    started: dict[str, float] = {}

    def begin(stage: str) -> None:
        nonlocal active_stage
        active_stage = stage
        started[stage] = time.perf_counter()
        manifest.start_stage(stage)

    def finish(stage: str, artifact: Any, cache_hit: bool = False) -> None:
        manifest.finish_stage(
            stage,
            artifact,
            cache_hit=cache_hit,
            duration_seconds=time.perf_counter() - started.get(stage, time.perf_counter()),
        )
        _write_manifest(manifest)

    try:
        if not manifest.is_complete("brief"):
            begin("brief")
            _write_manifest(manifest)
            finish("brief", {"path": str(paths["scripts"] / "brief.json")})

        active_stage = "scripts"
        story, archetype = build_brief_story(brief)
        if not 0.0 < story.duration_seconds <= 30.0:
            raise ValueError("The supplied script must fit a 30-second short")
        if not manifest.is_complete("scripts"):
            begin("scripts")
            atomic_write_json(paths["scripts"] / "selected_script.json", serialize_story(story))
            atomic_write_json(paths["scripts"] / "performance_plan.json", story.performance_plan.to_dict())
            finish("scripts", {"path": str(paths["scripts"] / "selected_script.json")})

        audio_stage = manifest.data["stages"]["audio"]
        active_stage = "audio"
        audio_resumable = (
            manifest.is_audio_resumable()
            and isinstance(audio_stage.get("artifact"), dict)
            and audio_stage["artifact"].get("tts_model") == tts_model
        )
        if audio_resumable:
            audio_artifact = audio_stage["artifact"]
            audio_path = Path(audio_artifact["path"])
            audio_duration = float(audio_artifact["duration_seconds"])
            audio_timeline = AudioTimeline.from_dict(audio_artifact.get("audio_timeline"))
            if not audio_timeline or not audio_timeline.segments:
                raise RuntimeError("Narration resume artifact has no measured segment timing")
            audio_provider = audio_artifact.get("tts_provider") or provider
            story.duration_seconds = audio_duration
        else:
            begin("audio")
            from pipeline.audio.processor import process_audio

            if provider == "elevenlabs":
                # One whole-script request from the pre-made George voice. The
                # brand reference clip cannot be used by ElevenLabs synthesis,
                # so it is not passed: a reference here would only make drift
                # QA compare two different voices.
                tts_config = None
                audio_prompt = None
            else:
                from dataclasses import replace

                tts_config = replace(
                    OpenRouterTTSConfig.from_env(),
                    model=FISH_MODEL,
                    style_instruction=(
                        "Natural, intimate story narration with grounded conversational rhythm, "
                        "subtle pauses between sentences, restrained suspense, and a quiet final reveal. "
                        "Avoid an announcer cadence or exaggerated drama."
                    ),
                    response_format="mp3",
                    reference_audio=(
                        str(brief.brand.voice_reference)
                        if brief.brand.voice_reference
                        else OpenRouterTTSConfig.from_env().reference_audio
                    ),
                    reference_text=(
                        brief.brand.voice_reference_text
                        or OpenRouterTTSConfig.from_env().reference_text
                    ),
                )
                audio_prompt = (
                    str(brief.brand.voice_reference)
                    if brief.brand.voice_reference
                    else None
                )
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
            audio_path = Path(audio_path_str)
            audio_timeline = AudioTimeline.from_dict(audio_stages.get("audio_timeline"))
            if not audio_timeline or not audio_timeline.segments:
                raise RuntimeError(f"{provider} narration did not produce measured segment timing")
            audio_provider = audio_stages.get("tts_provider") or provider
            story.duration_seconds = audio_duration
            finish(
                "audio",
                {
                    "path": str(audio_path),
                    "duration_seconds": audio_duration,
                    "audio_timeline": audio_timeline.to_dict(),
                    "tts_provider": audio_provider,
                    "tts_model": tts_model,
                    "fallback_used": bool(audio_stages.get("fallback_used", False)),
                },
            )

        if audio_duration > 30.0:
            raise ValueError(f"Measured narration is {audio_duration:.1f}s; maximum is 30s")

        asset_stage = manifest.data["stages"]["assets"]
        active_stage = "assets"
        asset_artifact = asset_stage.get("artifact")
        if manifest.is_resumable("assets") and isinstance(asset_artifact, dict):
            from pipeline.advanced_visual_assembler import ClipSegment

            clips = [ClipSegment(**item) for item in asset_artifact.get("clips", [])]
            sources = asset_artifact.get("sources", [])
        else:
            begin("assets")
            clips, sources = get_brief_visuals(brief, audio_duration, paths["assets"] / "visuals")
            finish(
                "assets",
                {
                    "clips": [
                        {
                            "path": clip.path,
                            "start_time": clip.start_time,
                            "duration": clip.duration,
                            "theme": clip.theme,
                            "intensity": clip.intensity,
                        }
                        for clip in clips
                    ],
                    "sources": sources,
                },
            )

        if not clips:
            raise RuntimeError("No relevant visuals were available for this brief")

        edit_stage = manifest.data["stages"]["edit"]
        active_stage = "edit"
        edit_artifact = edit_stage.get("artifact")
        if manifest.is_resumable("edit") and isinstance(edit_artifact, dict):
            edit_payload = json.loads(Path(edit_artifact["path"]).read_text(encoding="utf-8"))
            captions = [tuple(item) for item in edit_payload.get("captions", [])]
            similarity = float(edit_payload.get("script_audio_similarity", 1.0))
            story.subtitle_script = captions
            story.precise_caption_timing = True
            from pipeline.edit_timeline import EditTimeline, EditBeat
            timeline_data = edit_payload["timeline"]
            edit_timeline = EditTimeline(
                duration_seconds=float(timeline_data["duration_seconds"]),
                beats=tuple(EditBeat(**beat) for beat in timeline_data["beats"]),
            )
        else:
            begin("edit")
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
            write_srt(captions, edit_dir / "master.srt")
            from pipeline.edit_timeline import build_edit_timeline

            edit_timeline = build_edit_timeline(
                story,
                audio_timeline,
                [clip.path for clip in clips],
            )
            edit_payload = {
                "version": 1,
                "topic": brief.topic,
                "sources": sources,
                "captions": [list(item) for item in captions],
                "script_audio_similarity": similarity,
                "timeline": edit_timeline.to_dict(),
            }
            atomic_write_json(edit_dir / "edl.json", edit_payload)
            atomic_write_text(
                edit_dir / "project.md",
                f"# {brief.brand.name} — {brief.topic}\n\n"
                f"**Strategy:** Narrate the supplied script over topic-matched portrait stock.\n"
                f"**Sources:** {len(sources)} selected visual assets.\n"
                f"**Caption match:** {similarity:.1%}.\n",
            )
            finish("edit", {"path": str(edit_dir / "edl.json")})

        render_stage = manifest.data["stages"]["render"]
        active_stage = "render"
        render_artifact = render_stage.get("artifact")
        if manifest.is_resumable("render") and isinstance(render_artifact, dict):
            final_video = Path(render_artifact["path"])
        else:
            begin("render")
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
            finish("render", {"path": str(final_video)})

        package_stage = manifest.data["stages"]["package"]
        active_stage = "package"
        package_artifact = package_stage.get("artifact")
        if manifest.is_resumable("package") and isinstance(package_artifact, dict):
            package = package_artifact
        else:
            begin("package")
            from run_pipeline import extract_thumbnail

            thumbnail_path = final_dir / "thumbnail.jpg"
            if not extract_thumbnail(str(final_video), str(thumbnail_path), timestamp=0.5):
                raise RuntimeError("Could not extract a cover image from the rendered video")
            package = _package_metadata(brief, sources, final_dir)
            package["thumbnail"] = str(thumbnail_path)
            finish("package", package)

        active_stage = "qa"
        if manifest.is_resumable("qa"):
            qa_report = json.loads((final_dir / "qa_report.json").read_text(encoding="utf-8"))
        else:
            begin("qa")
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
            atomic_write_json(final_dir / "qa_report.json", qa_report)
            finish("qa", {"path": str(final_dir / "qa_report.json"), "passed": qa_report["passed"]})

        manifest.data["outputs"] = {
            "video": str(final_video),
            "thumbnail": str(final_dir / "thumbnail.jpg"),
            "youtube_metadata": str(final_dir / "youtube.json"),
            "instagram_metadata": str(final_dir / "instagram.json"),
            "captions": str(edit_dir / "master.srt"),
            "edit_plan": str(edit_dir / "edl.json"),
            "qa_report": str(final_dir / "qa_report.json"),
        }
        _write_manifest(manifest)
        print(f"Brief video complete: {final_video}")
        return 0 if qa_report.get("passed") else 1
    except Exception as error:
        try:
            manifest.fail_stage(
                active_stage,
                str(error),
                duration_seconds=time.perf_counter() - started.get(active_stage, time.perf_counter()),
            )
            _write_manifest(manifest)
        except Exception:
            pass
        print(f"Brief video failed during {active_stage}: {error}")
        return 1
