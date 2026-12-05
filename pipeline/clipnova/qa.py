"""ClipNova output QA gate — cheap ffprobe checks on the rendered clip."""

import shutil
import subprocess
import math
from pathlib import Path

from pipeline.qa.gates import GateContext, GateResult, Status
from pipeline.qa.admission import file_record


class NarrationOverrunError(RuntimeError):
    """Narration does not fit the planned edit and must be edited or extended."""


def narration_fits_edit(ctx: GateContext) -> GateResult:
    """Block narration that exceeds the measured timeline, failing closed on missing data."""
    values = ctx.extra
    try:
        narration = float(values["narration_duration_ms"])
        edit = float(values["edit_duration_ms"])
        tolerance = float(values.get("tolerance_ms", 50))
        extension = float(values.get("extension_ms", 0))
        timeline = float(values.get("timeline_duration_ms", edit))
        limit = float(values.get("max_duration_ms", 30_000))
        if not all(math.isfinite(x) and x >= 0 for x in (narration, edit, tolerance, extension, timeline, limit)):
            raise ValueError("duration measurement is invalid")
    except (KeyError, TypeError, ValueError) as exc:
        return GateResult("narration_fits_edit", Status.ERROR, f"Missing or invalid narration/edit measurement: {exc}", {}, True)
    has_extension = extension > 0 and timeline >= edit + extension - tolerance
    allowed = timeline if has_extension else edit
    if narration > allowed + tolerance or (has_extension and timeline > limit):
        message = f"Narration duration {narration:.0f}ms exceeds planned edit {allowed:.0f}ms"
        if values.get("raise_on_overrun"):
            raise NarrationOverrunError(message)
        return GateResult("narration_fits_edit", Status.FAIL, message,
                          {"narration_duration_ms": narration, "edit_duration_ms": edit,
                           "timeline_duration_ms": timeline, "max_duration_ms": limit}, True)
    return GateResult("narration_fits_edit", Status.PASS, "Narration fits planned edit",
                      {"narration_duration_ms": narration, "edit_duration_ms": edit,
                       "timeline_duration_ms": timeline}, True)


def package_files(video: Path) -> dict[str, Path]:
    """The three files a ClipNova output ships: the master, its cover and its metadata."""
    video = Path(video)
    return {
        "master.mp4": video,
        "cover.jpg": video.with_name(video.stem + "_thumbnail.jpg"),
        "metadata.txt": video.with_name(video.stem + "_metadata.txt"),
    }


def validate_cover(path: Path) -> None:
    """A cover must be a nonempty JPEG: it has to start with the SOI marker FF D8."""
    path = Path(path)
    if path.stat().st_size == 0:
        raise ValueError(f"cover.jpg is empty: {path.name}")
    with path.open("rb") as stream:
        if stream.read(2) != b"\xff\xd8":
            raise ValueError(f"cover is not a JPEG: {path.name}")


def validate_metadata_text(path: Path) -> None:
    """Metadata must be nonempty UTF-8 text."""
    data = Path(path).read_bytes()
    if not data.strip():
        raise ValueError(f"metadata.txt is empty: {Path(path).name}")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"metadata.txt is not UTF-8 text: {Path(path).name}") from exc


def clipnova_deliverables(video: Path) -> dict[str, dict]:
    """Validate the package of one output and record path, size and SHA-256 for all three files.

    Runs inside the QA gate, so a missing or invalid file becomes an ERROR result that blocks the report.
    """
    files = package_files(video)
    for name, path in files.items():
        if not path.is_file():
            raise ValueError(f"Missing deliverable: {name}")
    validate_cover(files["cover.jpg"])
    validate_metadata_text(files["metadata.txt"])
    return {name: file_record(path) for name, path in files.items()}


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
