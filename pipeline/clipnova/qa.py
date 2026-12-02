"""ClipNova output QA gate — cheap ffprobe checks on the rendered clip."""

import shutil
import subprocess
import math
from pathlib import Path

from pipeline.qa.gates import GateContext, GateResult, Status


def validate_clipnova_output(
    video_path: Path,
    max_duration: float = 30.0,
    target_resolution: tuple[int, int] = (1080, 1920),
    target_fps: float = 30.0,
) -> dict:
    """Validate a rendered clip and return a QA record.

    Returns a dict with ``passed``, ``reason``, and the measured
    ``duration``/``resolution``/``fps``/``audio`` values (None when unknown).
    """
    video_path = Path(video_path)
    if not video_path.exists():
        return {
            "passed": False,
            "reason": f"Video file not found: {video_path}",
            "duration": None,
            "resolution": None,
            "fps": None,
            "audio": False,
        }

    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {
            "passed": False,
            "reason": "ffprobe not found on PATH",
            "duration": None,
            "resolution": None,
            "fps": None,
            "audio": False,
        }

    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate:format=duration",
            "-of",
            "csv=p=0",
            str(video_path),
        ],
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", errors="replace").strip()
        return {
            "passed": False,
            "reason": f"ffprobe failed: {message}",
            "duration": None,
            "resolution": None,
            "fps": None,
            "audio": False,
        }

    lines = result.stdout.decode("utf-8", errors="replace").strip().splitlines()
    duration = None
    resolution = None
    fps = None
    for line in lines:
        fields = line.split(",")
        if len(fields) >= 3:
            try:
                resolution = (int(fields[0]), int(fields[1]))
                parts = fields[2].split("/")
                if len(parts) == 2:
                    fps = float(parts[0]) / float(parts[1])
                elif len(parts) == 1:
                    fps = float(parts[0])
            except (ValueError, ZeroDivisionError):
                pass
        elif len(fields) == 1:
            try:
                duration = float(fields[0])
            except ValueError:
                pass

    audio_result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name",
            "-of",
            "csv=p=0",
            str(video_path),
        ],
        capture_output=True,
        check=False,
    )
    audio = audio_result.returncode == 0 and bool(
        audio_result.stdout.decode("utf-8", errors="replace").strip()
    )

    reasons: list[str] = []
    if duration is None or not math.isfinite(duration) or duration <= 0:
        reasons.append("Invalid or missing duration")
    if fps is None or not math.isfinite(fps) or fps <= 0:
        reasons.append("Invalid or missing frame rate")
    if resolution is None or any(value <= 0 for value in resolution):
        reasons.append("Invalid or missing resolution")
    if duration is not None and duration > max_duration:
        reasons.append(f"Video too long: {duration:.1f}s (max {max_duration:.1f}s)")
    if resolution is not None and tuple(resolution) != tuple(target_resolution):
        reasons.append(
            f"Expected resolution {target_resolution[0]}x{target_resolution[1]}, "
            f"got {resolution[0]}x{resolution[1]}"
        )
    if fps is not None and fps < target_fps - 0.5:
        reasons.append(f"Frame rate too low: {fps:.1f}fps (target {target_fps:.1f})")
    if not audio:
        reasons.append("No audio stream detected")

    return {
        "passed": not reasons,
        "reason": "; ".join(reasons) if reasons else "All validations passed",
        "duration": duration,
        "resolution": resolution,
        "fps": fps,
        "audio": audio,
    }


def clipnova_gate(ctx: GateContext) -> GateResult:
    options = dict(ctx.extra)
    validator = options.pop("validator", validate_clipnova_output)
    record = validator(ctx.video_path, **options)
    return GateResult("clipnova", Status.PASS if record["passed"] else Status.FAIL,
                      record["reason"], record, True)
