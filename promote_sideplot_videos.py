"""Promote a finished fruit-pipeline run into the standard Sideplot review layout.

Read-only over Content\\Final Videos, Content\\Assets and Content\\Scripts. Writes
exactly 13 files into Content\\Sideplot\\Videos\\<slug>\\<run_id>\\.

Usage:
    .venv-impl\\Scripts\\python.exe promote_sideplot_videos.py <run_id>
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

CONTENT = Path(r"H:\Personal\Yt videos\Content")
FINAL_VIDEOS = CONTENT / "Final Videos"
ASSETS_RUNS = CONTENT / "Assets" / "runs"
SCRIPTS = CONTENT / "Scripts"
SIDELPLOT_VIDEOS = CONTENT / "Sideplot" / "Videos"

EXPECTED_FILES = [
    "asset_manifest.json",
    "build_report.json",
    "captions.srt",
    "cover.jpg",
    "cut_review.jpg",
    "edl.json",
    "manifest.json",
    "master.mp4",
    "metadata.json",
    "preview.mp4",
    "qa_report.json",
    "research_report.json",
    "thumbnail.jpg",
]

MAX_DURATION_SECONDS = 30.0
MIN_DURATION_SECONDS = 5.0
TARGET_WIDTH, TARGET_HEIGHT, TARGET_FPS = 1080, 1920, 30.0


# --------------------------------------------------------------------------- #
# small shell helpers
# --------------------------------------------------------------------------- #
def run(command: list[str], *, timeout: int = 900) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        detail = (result.stderr or result.stdout)[-2000:]
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(command)}\n{detail}")
    return result


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def probe(path: Path) -> dict:
    """ffprobe the decoded stream facts we report."""
    result = run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", str(path)])
    info = json.loads(result.stdout)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    numerator, _, denominator = str(video.get("avg_frame_rate", "0/1")).partition("/")
    fps = float(numerator or 0) / max(float(denominator or 1), 1.0)
    duration = float(info.get("format", {}).get("duration", 0) or 0)
    return {
        "path": str(path),
        "width": int(video.get("width", 0) or 0),
        "height": int(video.get("height", 0) or 0),
        "fps": fps,
        "avg_frame_rate": str(video.get("avg_frame_rate", "")),
        "r_frame_rate": str(video.get("r_frame_rate", "")),
        "duration_seconds": duration,
        "video_duration_seconds": float(video.get("duration", duration) or duration),
        "video_frames": int(video.get("nb_read_frames", video.get("nb_frames", 0)) or 0),
        "video_codec": video.get("codec_name", ""),
        "audio_codec": audio.get("codec_name", ""),
        "audio_present": bool(audio),
        "audio_sample_rate": int(audio.get("sample_rate", 0) or 0),
        "audio_channels": int(audio.get("channels", 0) or 0),
        "size_bytes": int(info.get("format", {}).get("size", 0) or 0),
    }


def loudness(path: Path) -> dict:
    """Integrated loudness and true peak of the finished mix."""
    result = run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "loudnorm=print_format=json", "-f", "null", "-"]
    )
    output = result.stdout + result.stderr
    block = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", output, re.DOTALL)
    if not block:
        return {"integrated_lufs": None, "true_peak_db": None}
    values = json.loads(block.group(0))

    def number(key: str) -> float | None:
        raw = values.get(key)
        return None if raw in {None, "-inf", "inf"} else float(raw)

    return {"integrated_lufs": number("input_i"), "true_peak_db": number("input_tp")}


def black_intervals(path: Path, *, minimum: float = 0.4) -> list[float]:
    result = run(
        [
            "ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
            "-vf", f"blackdetect=d={minimum}:pix_th=0.10", "-an", "-f", "null", "-",
        ]
    )
    return [float(value) for value in re.findall(r"black_start:([0-9.]+)", result.stderr)]


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def fmt_srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    milliseconds = int(round(seconds * 1000))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    secs, milliseconds = divmod(milliseconds, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{milliseconds:03d}"


# --------------------------------------------------------------------------- #
# cut review contact sheet (mirrors pipeline/sideplot_runner.py::_write_cut_review)
# --------------------------------------------------------------------------- #
def write_cut_review(video: Path, scenes: list[dict], output: Path, work: Path) -> None:
    from PIL import Image, ImageDraw

    frames = []
    for index, scene in enumerate(scenes):
        time_s = scene["start"] + min(0.12, max(0, scene["end"] - scene["start"]) / 3)
        frame_path = work / f".review_{index:03d}.jpg"
        run([
            "ffmpeg", "-y", "-v", "error", "-ss", f"{time_s:.3f}", "-i", str(video),
            "-frames:v", "1", "-q:v", "3", str(frame_path),
        ])
        with Image.open(frame_path) as image:
            image.thumbnail((270, 480))
            frames.append((image.convert("RGB").copy(), time_s))
        frame_path.unlink(missing_ok=True)
    if not frames:
        raise RuntimeError("No scenes to build a cut review from")
    columns = min(4, len(frames))
    rows = math.ceil(len(frames) / columns)
    sheet = Image.new("RGB", (columns * 270, rows * 510), "#161616")
    draw = ImageDraw.Draw(sheet)
    for index, (image, timestamp) in enumerate(frames):
        x, y = index % columns * 270, index // columns * 510
        sheet.paste(image, (x, y))
        draw.text((x + 8, y + 486), f"{timestamp:.2f}s", fill="white")
    sheet.save(output, "JPEG", quality=88)


# --------------------------------------------------------------------------- #
def main() -> int:
    if len(sys.argv) != 2:
        print("usage: promote_sideplot_videos.py <run_id>", file=sys.stderr)
        return 2
    run_id = sys.argv[1].strip()
    started = time.perf_counter()
    stage_seconds: dict[str, float] = {}

    def timed(name: str, fn):
        mark = time.perf_counter()
        value = fn()
        stage_seconds[name] = round(time.perf_counter() - mark, 3)
        return value

    sr = FINAL_VIDEOS / run_id
    ar = ASSETS_RUNS / run_id
    sc = SCRIPTS / run_id
    for directory in (sr, ar, sc):
        if not directory.is_dir():
            print(f"ERROR: missing source directory {directory}", file=sys.stderr)
            return 3

    # --- read the sources -------------------------------------------------- #
    source_manifest_path = sr / "manifest.json"
    source_manifest = json.loads(source_manifest_path.read_text(encoding="utf-8"))
    source_qa_path = sr / "qa_report.json"
    source_qa = json.loads(source_qa_path.read_text(encoding="utf-8"))
    post_metadata_path = sr / "post_metadata.json"
    post_metadata = json.loads(post_metadata_path.read_text(encoding="utf-8"))
    selected = json.loads((sc / "selected_script.json").read_text(encoding="utf-8"))["selected"]

    archetype = source_manifest["inputs"]["archetype_name"]
    stages = source_manifest["stages"]
    audio_artifact = stages["audio"]["artifact"]
    segments = audio_artifact["audio_timeline"]["segments"]
    bed_path = Path(stages["assets"]["artifact"]["path"])
    mix_path = Path(audio_artifact["path"])
    narration = [segment["text"] for segment in selected["performance_plan"]["segments"]]

    if len(narration) != len(segments):
        print(
            f"ERROR: narration segments ({len(narration)}) != audio timeline segments ({len(segments)})",
            file=sys.stderr,
        )
        return 4
    for label, path in (("bed", bed_path), ("mix", mix_path)):
        if not path.is_file():
            print(f"ERROR: {label} does not exist on disk: {path}", file=sys.stderr)
            return 5

    videos = sorted(sr.glob("*.mp4"))
    if len(videos) != 1:
        print(f"ERROR: expected exactly one mp4 in {sr}, found {[v.name for v in videos]}", file=sys.stderr)
        return 6
    source_video = videos[0]
    slug = source_video.stem
    source_thumbnail = sr / f"{slug}_thumbnail.jpg"
    if not source_thumbnail.is_file():
        print(f"ERROR: thumbnail missing: {source_thumbnail}", file=sys.stderr)
        return 7

    # --- 30 second hard gate, checked on the source before we write anything #
    source_probe = probe(source_video)
    if source_probe["duration_seconds"] > MAX_DURATION_SECONDS:
        print(
            f"ERROR: master exceeds the {MAX_DURATION_SECONDS}s cap "
            f"({source_probe['duration_seconds']:.3f}s) for {run_id}",
            file=sys.stderr,
        )
        return 8

    output = SIDELPLOT_VIDEOS / slug / run_id
    output.mkdir(parents=True, exist_ok=True)

    # --- master.mp4 (byte copy) -------------------------------------------- #
    def copy_master() -> None:
        shutil.copyfile(source_video, output / "master.mp4")
        if sha256_of(source_video) != sha256_of(output / "master.mp4"):
            raise RuntimeError("master.mp4 is not a byte-for-byte copy of the source video")

    timed("master", copy_master)
    master = output / "master.mp4"
    master_probe = probe(master)
    duration = master_probe["duration_seconds"]
    if duration > MAX_DURATION_SECONDS:
        print(f"ERROR: master duration {duration:.3f}s exceeds the 30s cap", file=sys.stderr)
        return 8
    if duration < MIN_DURATION_SECONDS:
        print(f"ERROR: master duration {duration:.3f}s is under {MIN_DURATION_SECONDS}s", file=sys.stderr)
        return 8

    # --- preview.mp4 -------------------------------------------------------- #
    timed("preview", lambda: run([
        "ffmpeg", "-y", "-v", "error", "-i", str(master),
        "-vf", "scale=540:960", "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(output / "preview.mp4"),
    ]))

    # --- thumbnail.jpg + cover.jpg (byte copies) --------------------------- #
    def copy_cover() -> None:
        shutil.copyfile(source_thumbnail, output / "thumbnail.jpg")
        shutil.copyfile(output / "thumbnail.jpg", output / "cover.jpg")
        if sha256_of(output / "thumbnail.jpg") != sha256_of(output / "cover.jpg"):
            raise RuntimeError("cover.jpg does not match thumbnail.jpg")

    timed("cover", copy_cover)

    # --- scenes / edl ------------------------------------------------------- #
    scenes = []
    for index, segment in enumerate(segments):
        start = float(segment["start"])
        end = float(segment["end"])
        scenes.append({
            "id": segment["id"],
            "start": start,
            "end": end,
            "narration_end": end,
            "narration": narration[index],
            "beat_role": segment["beat_role"],
            "visual_asset_id": "visual_01",
            "transition": "cut",
        })

    # --- cut_review.jpg ----------------------------------------------------- #
    with tempfile.TemporaryDirectory(prefix="promote_cutreview_") as temp:
        timed("cut_review", lambda: write_cut_review(master, scenes, output / "cut_review.jpg", Path(temp)))

    # --- captions.srt ------------------------------------------------------- #
    def write_captions() -> None:
        blocks = []
        for index, scene in enumerate(scenes, start=1):
            start = min(max(scene["start"], 0.0), duration)
            end = min(max(scene["end"], 0.0), duration)
            if end <= start:
                end = min(start + 0.001, duration)
            blocks.append(
                f"{index}\n{fmt_srt_time(start)} --> {fmt_srt_time(end)}\n{scene['narration']}\n"
            )
        (output / "captions.srt").write_text("\n".join(blocks), encoding="utf-8")

    timed("captions", write_captions)

    # --- edl.json ----------------------------------------------------------- #
    timed("edl", lambda: write_json(output / "edl.json", {
        "schema_version": 1,
        "content_id": slug,
        "run_id": run_id,
        "duration_seconds": duration,
        "source_bed": str(bed_path),
        "source_mix": str(mix_path),
        "scenes": scenes,
    }))

    # --- real QA on master.mp4 --------------------------------------------- #
    qa_state: dict = {}

    def run_qa() -> None:
        timings_and_audio = loudness(master)
        intervals = black_intervals(master)
        qa_state["loudness"] = timings_and_audio
        qa_state["black_intervals"] = intervals

    timed("qa", run_qa)

    lufs = qa_state["loudness"]["integrated_lufs"]
    peak = qa_state["loudness"]["true_peak_db"]
    intervals = qa_state["black_intervals"]

    errors: list[str] = []
    warnings: list[str] = []
    if (master_probe["width"], master_probe["height"]) != (TARGET_WIDTH, TARGET_HEIGHT):
        errors.append(f"resolution {master_probe['width']}x{master_probe['height']} is not {TARGET_WIDTH}x{TARGET_HEIGHT}")
    if abs(master_probe["fps"] - TARGET_FPS) > 0.1:
        errors.append(f"frame rate {master_probe['fps']:.3f} is not within 0.1 of {TARGET_FPS}")
    if duration > MAX_DURATION_SECONDS:
        errors.append(f"duration {duration:.3f}s exceeds the {MAX_DURATION_SECONDS}s cap")
    if duration < MIN_DURATION_SECONDS:
        errors.append(f"duration {duration:.3f}s is under {MIN_DURATION_SECONDS}s")
    if master_probe["video_codec"] != "h264":
        errors.append(f"video codec is {master_probe['video_codec']!r}, expected 'h264'")
    if master_probe["audio_codec"] != "aac":
        errors.append(f"audio codec is {master_probe['audio_codec']!r}, expected 'aac'")
    if peak is not None and peak > -1.5:
        warnings.append(f"true peak {peak:.2f} dBTP is above -1.5 dBTP")
    if lufs is not None and not (-18.0 <= lufs <= -14.0):
        warnings.append(f"integrated loudness {lufs:.2f} LUFS is outside -18..-14 LUFS")
    if intervals:
        warnings.append(f"black intervals detected at {intervals}")

    covered = sum(1 for scene in scenes if 0.0 <= scene["end"] <= duration + 0.05 and scene["end"] > scene["start"])
    coverage = covered / len(scenes) * 100 if scenes else 0.0
    status = "FAILED_QA" if errors else "READY_FOR_REVIEW"
    report = {
        "status": status,
        "summary": {
            "duration": duration,
            "resolution": f"{master_probe['width']}x{master_probe['height']}",
            "fps": master_probe["fps"],
            "scenes": len(scenes),
            "assets": 3,
            "caption_coverage_percent": coverage,
            "caption_timing": "narration",
            "peak_audio_dbtp": peak,
            "integrated_lufs": lufs,
            "black_intervals": intervals,
            "status": "FAIL" if errors else "PASS",
        },
        "errors": errors,
        "warnings": warnings,
        "media": master_probe,
        "source_qa": source_qa,
    }
    timed("qa_report", lambda: write_json(output / "qa_report.json", report))

    # --- asset_manifest.json + research_report.json -------------------------- #
    bed_probe = probe(bed_path)
    mix_probe = probe(mix_path)
    cover_probe = probe(output / "cover.jpg")

    asset_entries = [
        {
            "id": "visual_01",
            "type": "video",
            "role": "visual",
            "provider": "fruit_pipeline_procedural",
            "license": "procedurally_generated",
            "path": str(bed_path),
            "sha256": sha256_of(bed_path),
            "width": bed_probe["width"],
            "height": bed_probe["height"],
            "fps": bed_probe["fps"],
            "duration_seconds": bed_probe["duration_seconds"],
            "found": True,
            "source_url": None,
        },
        {
            "id": "final_audio_mix",
            "type": "audio",
            "role": "narration_mix",
            "provider": "fruit_pipeline_tts",
            "license": "generated",
            "path": str(mix_path),
            "sha256": sha256_of(mix_path),
            "duration_seconds": mix_probe["duration_seconds"],
            "sample_rate": mix_probe["audio_sample_rate"],
            "channels": mix_probe["audio_channels"],
            "found": True,
            "source_url": None,
        },
        {
            "id": "cover",
            "type": "image",
            "role": "cover",
            "provider": "fruit_pipeline_procedural",
            "license": "generated",
            "path": str(source_thumbnail),
            "sha256": sha256_of(source_thumbnail),
            "width": cover_probe["width"],
            "height": cover_probe["height"],
            "found": True,
            "source_url": None,
        },
    ]
    for entry in asset_entries:
        candidate = Path(entry["path"])
        if not candidate.is_file():
            raise RuntimeError(f"asset path does not exist on disk: {candidate}")
        if sha256_of(candidate) != entry["sha256"]:
            raise RuntimeError(f"asset sha256 mismatch for {candidate}")

    timed("asset_manifest", lambda: write_json(output / "asset_manifest.json", {"assets": asset_entries}))
    timed("research_report", lambda: write_json(output / "research_report.json", {
        "content_id": slug,
        "run_id": run_id,
        "status": "NOT_APPLICABLE",
        "reason": (
            "The fruit pipeline renders a procedural surreal visual bed and synthesised TTS narration; "
            "it performs no external research, stock search or rights-cleared sourcing."
        ),
        "assets": asset_entries,
        "recommendations": [],
        "warnings": [
            "No external sourcing was performed; provenance is the pipeline's own procedural bed, "
            "TTS narration and generated thumbnail."
        ],
    }))

    # --- metadata.json ------------------------------------------------------- #
    def social_copy() -> dict:
        return {
            "youtube_title": post_metadata["title"],
            "youtube_description": post_metadata["description"],
            "youtube_tags": post_metadata["tags"],
            "instagram_caption": post_metadata["hook_line"],
            "instagram_hashtags": [f"#{tag}" for tag in post_metadata["tags"]],
            "instagram_alt_text": f"Vertical animated short: {post_metadata['title']}",
        }

    timed("metadata", lambda: write_json(output / "metadata.json", {
        "content_id": slug,
        "run_id": run_id,
        "topic": archetype,
        "platforms": {"instagram_reels": social_copy(), "youtube_shorts": social_copy()},
        "research_sources": [],
        "cover": "cover.jpg",
        "source": str(post_metadata_path),
    }))

    # --- manifest.json ------------------------------------------------------- #
    timed("manifest", lambda: write_json(output / "manifest.json", {
        "run_id": run_id,
        "content_id": slug,
        "status": "READY_FOR_REVIEW",
        "promoted": True,
        "source": {
            "final_videos_dir": str(sr),
            "assets_run_dir": str(ar),
            "scripts_run_dir": str(sc),
            "source_video": str(source_video),
            "source_manifest": str(source_manifest_path),
        },
        "promoted_at": datetime.now(timezone.utc).isoformat(),
    }))

    # --- build_report.json --------------------------------------------------- #
    source_stages = {
        name: {"status": data.get("status"), "duration_seconds": data.get("duration_seconds")}
        for name, data in stages.items()
    }
    elapsed = round(time.perf_counter() - started, 3)
    build_stages = {
        "promote": "complete",
        "master": "complete",
        "preview": "complete",
        "thumbnail": "complete",
        "cover": "complete",
        "cut_review": "complete",
        "captions": "complete",
        "edl": "complete",
        "qa": "complete",
        "metadata": "complete",
        "asset_manifest": "complete",
        "research_report": "complete",
        "research": "not_applicable",
    }
    build_warnings = list(warnings)
    if bed_probe["width"] != TARGET_WIDTH or bed_probe["height"] != TARGET_HEIGHT:
        build_warnings.append(
            f"visual bed resolution {bed_probe['width']}x{bed_probe['height']} differs from the expected 1080x1920"
        )
    if abs(bed_probe["fps"] - TARGET_FPS) > 0.1:
        build_warnings.append(f"visual bed fps {bed_probe['fps']:.3f} differs from the expected {TARGET_FPS}")
    if mix_probe["audio_sample_rate"] != 48000:
        build_warnings.append(f"mix sample rate is {mix_probe['audio_sample_rate']}, expected 48000")
    if mix_probe["audio_channels"] != 2:
        build_warnings.append(f"mix channel count is {mix_probe['audio_channels']}, expected 2")

    timed("build_report", lambda: write_json(output / "build_report.json", {
        "content_id": slug,
        "run_id": run_id,
        "status": "READY_FOR_REVIEW",
        "stages": build_stages,
        "stage_seconds": stage_seconds,
        "media": master_probe,
        "output_files": sorted(EXPECTED_FILES),
        "warnings": build_warnings,
        "source_stages": source_stages,
        "elapsed_seconds": elapsed,
    }))

    # --- verify the directory holds exactly the 13 files --------------------- #
    actual = sorted(p.name for p in output.iterdir())
    if actual != sorted(EXPECTED_FILES):
        print(f"ERROR: unexpected output contents in {output}:\n  actual  :{actual}\n  expected:{sorted(EXPECTED_FILES)}", file=sys.stderr)
        return 9

    print(f"PROMOTED {run_id} -> {output}")
    print(f"  content_id={slug} archetype={archetype!r} duration={duration:.3f}s "
          f"{master_probe['width']}x{master_probe['height']}@{master_probe['fps']:.3f}fps status={status}")
    for name in EXPECTED_FILES:
        print(f"  {name:22s} {(output / name).stat().st_size:>10d} bytes")
    if errors:
        print(f"  ERRORS: {errors}")
    if warnings:
        print(f"  WARNINGS: {warnings}")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    sys.exit(main())
