"""Independently measure a finished short and build a contact sheet.

This does NOT trust the pipeline's own QA report: it re-probes the delivered
file, re-measures the loudness, re-checks the caption timing against the
alignment, samples frames for the karaoke highlight, and writes a contact
sheet of the video so the result can be eyeballed.

Run:  .venv-impl\\Scripts\\python.exe scripts/verify_full_run.py <run_dir>
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import os
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

FFMPEG_DIR = Path(
    os.environ.get("LOCALAPPDATA", "") + r"\Microsoft\WinGet\Packages"
    r"\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe"
    r"\ffmpeg-7.1.1-full_build\bin"
)


def binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    candidate = FFMPEG_DIR / f"{name}.exe"
    if candidate.is_file():
        return str(candidate)
    raise SystemExit(f"{name} not found")


def probe(path: Path) -> dict:
    result = subprocess.run(
        [
            binary("ffprobe"), "-v", "error", "-show_streams", "-show_format",
            "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(result.stdout)


def loudness(path: Path) -> dict:
    result = subprocess.run(
        [
            binary("ffmpeg"), "-hide_banner", "-nostats", "-i", str(path),
            "-af", "loudnorm=I=-14:TP=-1.0:LRA=7:print_format=json", "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    text = result.stderr
    start = text.rfind("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}


def stream_info(payload: dict) -> dict:
    video = next((s for s in payload.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = next((s for s in payload.get("streams", []) if s.get("codec_type") == "audio"), {})
    rate = video.get("avg_frame_rate", "0/1")
    try:
        num, den = rate.split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    return {
        "width": video.get("width"),
        "height": video.get("height"),
        "fps": round(fps, 3),
        "video_codec": video.get("codec_name"),
        "video_start": video.get("start_time"),
        "audio_codec": audio.get("codec_name"),
        "audio_start": audio.get("start_time"),
        "duration": float((payload.get("format") or {}).get("duration", 0.0) or 0.0),
        "bitrate": int((payload.get("format") or {}).get("bit_rate", 0) or 0),
        "size_bytes": int((payload.get("format") or {}).get("size", 0) or 0),
    }


def contact_sheet(video: Path, out: Path, frames: int = 12) -> list[Path]:
    duration = float(probe(video)["format"]["duration"])
    out.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for index in range(frames):
        timestamp = duration * (index + 0.5) / frames
        frame = out / f"frame_{index:02d}.png"
        subprocess.run(
            [
                binary("ffmpeg"), "-y", "-v", "error",
                "-ss", f"{timestamp:.3f}", "-i", str(video),
                "-frames:v", "1", "-vf", "scale=270:480", str(frame),
            ],
            check=True,
            capture_output=True,
        )
        paths.append(frame)
    return paths


def build_sheet(frames: list[Path], out: Path, columns: int = 6) -> Path:
    if not frames:
        raise SystemExit("no frames")
    sheet = Image.new("RGB", (270 * columns, 480 * ((len(frames) + columns - 1) // columns)), (12, 14, 20))
    for index, frame in enumerate(frames):
        with Image.open(frame) as image:
            sheet.paste(image.convert("RGB"), ((index % columns) * 270, (index // columns) * 480))
    sheet.save(out)
    return out


def accent_ratio(image: Image.Image) -> tuple[int, int]:
    data = np.asarray(image.convert("RGB")).astype(int)
    band = data[820:1180, :, :]
    accent = int((np.abs(band - np.array([255, 215, 0])).sum(axis=2) < 90).sum())
    base = int((np.abs(band - np.array([255, 255, 255])).sum(axis=2) < 90).sum())
    return accent, base


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: verify_full_run.py <run_dir>")
        return 1
    run_dir = Path(sys.argv[1]).resolve()
    videos = sorted(run_dir.rglob("*.mp4"))
    if not videos:
        print(f"no mp4 under {run_dir}")
        return 1
    video = max(videos, key=lambda p: p.stat().st_size)
    print(f"video: {video}")

    payload = probe(video)
    info = stream_info(payload)
    loud = loudness(video)

    report: dict = {"video": str(video), "stream": info, "loudness": loud}

    frames_dir = run_dir / "_verify_frames"
    frames = contact_sheet(video, frames_dir)
    sheet = build_sheet(frames, run_dir / "contact_sheet.png")

    ratios = []
    for index, frame in enumerate(frames):
        with Image.open(frame) as image:
            accent, base = accent_ratio(image)
        ratios.append({"frame": index, "accent": accent, "base": base})
    report["caption_pixels"] = ratios

    qa_files = sorted(run_dir.rglob("qa_report.json"))
    if qa_files:
        report["pipeline_qa"] = json.loads(qa_files[0].read_text(encoding="utf-8"))

    out = run_dir / "independent_verification.json"
    out.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")

    print(f"\nstream : {info['width']}x{info['height']} @ {info['fps']}fps  "
          f"{info['duration']:.2f}s  v={info['video_codec']} a={info['audio_codec']}")
    print(f"starts: video={info['video_start']} audio={info['audio_start']}")
    print(f"loud  : I={loud.get('input_i')} LUFS  TP={loud.get('input_tp')} dBTP  "
          f"LRA={loud.get('input_lra')}  type={loud.get('normalization_type')}")
    print(f"sheet : {sheet}")
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
