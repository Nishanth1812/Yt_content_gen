"""Run a validated Sideplot package through narration, edit, render, and QA."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import subprocess
import time
import textwrap
import urllib.parse
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pipeline.artifacts import atomic_write_json, atomic_write_text, file_hash, slugify
from pipeline.sideplot_package import load_package


def _run(command: list[str], *, timeout: int = 600) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    if result.returncode:
        detail = (result.stderr or result.stdout)[-1600:]
        raise RuntimeError(f"Command failed ({result.returncode}): {detail}")
    return result


def _ffconcat_quote(path: Path) -> str:
    return "'" + path.as_posix().replace("'", "'\\''") + "'"


def _filter_path(path: Path) -> str:
    return path.as_posix().replace("\\", "\\\\").replace(":", r"\:").replace("'", r"\'")


def probe_media(path: str | Path) -> dict[str, Any]:
    result = _run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", str(path)])
    info = json.loads(result.stdout)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    numerator, _, denominator = str(video.get("avg_frame_rate", "0/1")).partition("/")
    fps = float(numerator or 0) / max(float(denominator or 1), 1.0)
    return {
        "width": int(video.get("width", 0)), "height": int(video.get("height", 0)),
        "fps": fps, "duration_seconds": float(info.get("format", {}).get("duration", 0)),
        "video_duration_seconds": float(video.get("duration", info.get("format", {}).get("duration", 0))),
        "video_frames": int(video.get("nb_read_frames", video.get("nb_frames", 0)) or 0),
        "video_codec": video.get("codec_name", ""), "audio_codec": audio.get("codec_name", ""),
        "audio_present": bool(audio),
    }


def _public_https(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("Asset URL must use HTTPS")
    for result in socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM):
        address = result[4][0].split("%", 1)[0]
        import ipaddress
        ip = ipaddress.ip_address(address)
        if not ip.is_global:
            raise ValueError("Asset URL resolves to a non-public address")


def _manifest_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    return urllib.parse.urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _download(url: str, destination: Path, *, headers: dict[str, str] | None = None) -> None:
    temp = destination.with_suffix(destination.suffix + ".partial")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        opener = urllib.request.build_opener(_NoRedirect)
        for _ in range(6):
            _public_https(url)
            request = urllib.request.Request(url, headers=headers or {})
            try:
                response = opener.open(request, timeout=30)
            except urllib.error.HTTPError as error:
                if error.code in {301, 302, 303, 307, 308} and error.headers.get("Location"):
                    url = urllib.parse.urljoin(url, error.headers["Location"])
                    continue
                raise RuntimeError(f"Asset download returned HTTP {error.code}") from error
            with response, temp.open("wb") as output:
                total = 0
                while chunk := response.read(1024 * 1024):
                    total += len(chunk)
                    if total > 500 * 1024 * 1024:
                        raise RuntimeError("Asset download exceeds the 500 MiB limit")
                    output.write(chunk)
            break
        else:
            raise RuntimeError("Asset download exceeded redirect limit")
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def acquire_assets(package: dict[str, Any], work: Path, *, force: bool = False, cache_dir: Path | None = None) -> tuple[dict[str, Path], list[dict[str, Any]]]:
    resolved: dict[str, Path] = {}
    manifest: list[dict[str, Any]] = []
    sound = package.get("sound_design", {})
    required = {scene["visual_asset_id"] for scene in package["scenes"]}
    required.update(event["asset_id"] for event in sound.get("source_events", []))
    hook = package.get("hook") or {}
    if hook.get("audio_asset"):
        required.add(hook["audio_asset"])
    required.update(sound[key] for key in ("music_asset_id", "ambience_asset_id") if sound.get(key))
    for asset in package["assets"]:
        asset_id = asset["id"]
        if asset_id not in required:
            continue
        if asset["acquisition"] == "supplied":
            path = Path(asset["resolved_path"])
        else:
            cache_key = hashlib.sha256(json.dumps({k: asset.get(k) for k in ("source_url", "search_queries", "type", "acquisition")}, sort_keys=True).encode()).hexdigest()
            suffix = Path(urllib.parse.urlparse(str(asset.get("source_url", ""))).path).suffix.lower()
            extensions = {"video": {".mp4", ".mov", ".webm"}, "audio": {".wav", ".mp3", ".m4a", ".aac", ".ogg"}, "image": {".jpg", ".jpeg", ".png", ".webp"}}[asset["type"]]
            suffix = suffix if suffix in extensions else {"video": ".mp4", "audio": ".wav", "image": ".jpg"}[asset["type"]]
            path = (cache_dir or work / "asset_cache") / f"{cache_key}{suffix}"
            sidecar = path.with_suffix(path.suffix + ".json")
            if force:
                path.unlink(missing_ok=True)
                sidecar.unlink(missing_ok=True)
            if path.is_file() and sidecar.is_file():
                try:
                    asset["acquisition_record"] = json.loads(sidecar.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    path.unlink(missing_ok=True)
                    sidecar.unlink(missing_ok=True)
            elif path.exists():
                path.unlink()
            if not path.exists():
                url = asset.get("source_url", "")
                source = {"provider": "direct_url", "source_url": _manifest_url(url)}
                if asset["acquisition"] == "search":
                    api_key = os.getenv("PEXELS_API_KEY", "").strip()
                    if not api_key:
                        raise RuntimeError(f"Asset {asset_id}: PEXELS_API_KEY required for licensed stock search")
                    import requests
                    hit = None
                    for query in asset["search_queries"]:
                        response = requests.get("https://api.pexels.com/v1/videos/search", headers={"Authorization": api_key}, params={"query": query, "per_page": 5, "orientation": "portrait"}, timeout=20)
                        response.raise_for_status()
                        for candidate in response.json().get("videos", []):
                            files = sorted(candidate.get("video_files", []), key=lambda f: abs(int(f.get("height", 1920)) - 1920))
                            if files:
                                hit = (files[0]["link"], candidate)
                                break
                        if hit:
                            break
                    if not hit:
                        raise RuntimeError(f"Asset {asset_id}: Pexels returned no usable video for {asset['search_queries']!r}")
                    url, candidate = hit
                    source = {"provider": "pexels", "source_url": candidate.get("url", ""), "author": (candidate.get("user") or {}).get("name", ""), "author_url": (candidate.get("user") or {}).get("url", ""), "license": "Pexels License"}
                try:
                    _download(url, path)
                except Exception as error:
                    raise RuntimeError(f"Asset {asset_id}: acquisition failed: {error}") from error
                asset["acquisition_record"] = source
                atomic_write_json(sidecar, source)
        if not path.is_file():
            raise FileNotFoundError(f"Asset {asset_id}: file not found: {path}")
        try:
            media = probe_media(path) if asset["type"] != "image" else {"width": None, "height": None}
        except Exception as error:
            raise RuntimeError(f"Asset {asset_id}: media probe failed: {error}") from error
        if asset["type"] == "image":
            from PIL import Image
            try:
                with Image.open(path) as image:
                    media.update(width=image.width, height=image.height)
            except Exception as error:
                raise RuntimeError(f"Asset {asset_id}: image could not be decoded: {error}") from error
        if asset["type"] == "audio" and not media["audio_present"]:
            raise RuntimeError(f"Asset {asset_id}: expected an audio stream")
        resolved[asset_id] = path
        record = {**{k: asset.get(k) for k in ("id", "type", "role", "license", "author", "provenance_note")}, **asset.get("acquisition_record", {})}
        source_url = record.get("source_url") or asset.get("source_url")
        if source_url:
            record["source_url"] = _manifest_url(str(source_url))
        manifest.append({**record, "path": str(path), "sha256": file_hash(path), **media})
    return resolved, manifest


def _tts_segment(text: str, destination: Path, package: dict[str, Any], *, force: bool) -> tuple[Path, float, bool]:
    from pipeline.audio.openrouter_tts import OpenRouterTTSConfig, OpenRouterTTSProvider, measure_audio_duration
    voice_cfg = package.get("voice", {})
    config = OpenRouterTTSConfig.from_env()
    reference = voice_cfg.get("resolved_reference_audio", config.reference_audio)
    reference_hash = file_hash(reference) if reference and Path(reference).is_file() else ""
    config = OpenRouterTTSConfig(model=voice_cfg.get("model", config.model), voice=voice_cfg.get("voice", config.voice), response_format="wav", timeout_seconds=config.timeout_seconds, reference_audio=reference, reference_text=voice_cfg.get("reference_text", config.reference_text))
    requested_style = str(voice_cfg.get("style", "calm documentary")).casefold()
    style_tag = next((tag for tag in ("calm", "neutral", "serious", "whispering") if tag in requested_style), "calm")
    spoken_input = f"[{style_tag}] {text}"
    key = hashlib.sha256(json.dumps([text, config.model, config.voice, style_tag, reference_hash, config.reference_text], ensure_ascii=False).encode()).hexdigest()
    output = destination / f"{key}.wav"
    if output.is_file() and not force:
        try:
            return output, measure_audio_duration(output), True
        except Exception:
            output.unlink(missing_ok=True)
    provider = OpenRouterTTSProvider(os.getenv("OPENROUTER_API_KEY", ""), config)
    result = provider.synthesize(spoken_input, output)
    return result.path, result.duration_seconds, False


def _timeline(package: dict[str, Any], narration: list[tuple[Path, float]]) -> tuple[list[dict[str, Any]], float]:
    scenes, cursor = [], 0.0
    for spec, (audio_path, speech_duration) in zip(package["scenes"], narration):
        if spec.get("start") is not None:
            requested = float(spec["start"])
            if requested < cursor:
                raise ValueError(f"Scene {spec['id']} start overlaps the previous scene")
            cursor = requested
        start = cursor
        end = start + speech_duration
        if spec.get("end") is not None and end > float(spec["end"]):
            raise ValueError(f"Scene {spec['id']} narration ({speech_duration:.2f}s) will not fit its fixed end")
        hold = float(spec.get("hold_after", 0))
        explicit_end = float(spec["end"]) if spec.get("end") is not None else None
        visual_end = explicit_end if explicit_end is not None else end + hold
        scenes.append({"id": spec["id"], "start": start, "narration_end": end, "end": visual_end, "narration": spec["narration"], "visual_asset_id": spec["visual_asset_id"], "duration_hint": float(spec["duration_hint"]), "duration_hint_delta": round(float(spec["duration_hint"]) - speech_duration, 2), "transition": spec.get("transition", "cut"), "visual_motion": spec.get("visual_motion", "slow_zoom"), "overlays": spec.get("overlays", []), "narration_path": str(audio_path)})
        cursor = visual_end
    if cursor > 60:
        raise ValueError(f"Measured timeline is {cursor:.2f}s; Sideplot maximum is 60s")
    if cursor < 15:
        raise ValueError(f"Measured timeline is {cursor:.2f}s; Sideplot minimum is 15s")
    return scenes, cursor


def _resolve_audio_events(package: dict[str, Any], scenes: list[dict[str, Any]], duration: float, assets: dict[str, Path]) -> None:
    by_id = {scene["id"]: scene for scene in scenes}
    hook_asset = (package.get("hook") or {}).get("audio_asset")
    sound = package.get("sound_design", {})
    events = sound.setdefault("source_events", [])
    already_at_open = any(event.get("asset_id") == hook_asset and (float(event.get("start", -1)) == 0 if not event.get("scene_id") else event["scene_id"] == scenes[0]["id"] and float(event.get("offset_start", 0)) == 0) for event in events)
    if hook_asset and not already_at_open:
        media = probe_media(assets[hook_asset])
        events.append({"asset_id": hook_asset, "start": 0, "end": min(float(media["duration_seconds"]), scenes[0]["end"], duration), "gain_db": float((package.get("hook") or {}).get("audio_gain_db", -12))})
    for key in ("source_events", "silence_events"):
        for event in sound.get(key, []):
            if event.get("scene_id"):
                offset = float(event.get("offset_start", 0))
                scene = by_id[event["scene_id"]]
                base = scene["start"]
                event["start"] = base + offset
                event["end"] = base + float(event["offset_end"])
                if event["end"] > scene["end"]:
                    raise ValueError(f"sound_design.{key} event extends past scene {scene['id']}")
            if float(event["end"]) > duration:
                raise ValueError(f"sound_design.{key} event extends past the measured timeline")


def _mix_audio(package: dict[str, Any], scenes: list[dict[str, Any]], assets: dict[str, Path], duration: float, output: Path, narration_output: Path | None = None) -> Path:
    from pydub import AudioSegment
    mix = AudioSegment.silent(duration=round(duration * 1000), frame_rate=48000).set_channels(2)
    narration_bus = AudioSegment.silent(duration=round(duration * 1000), frame_rate=48000).set_channels(2)
    for scene in scenes:
        with Path(scene["narration_path"]).open("rb") as source_file:
            clip = AudioSegment.from_file(source_file).set_frame_rate(48000).set_channels(2)
        at = round(scene["start"] * 1000)
        narration_bus = narration_bus.overlay(clip, position=at)
    sound = package.get("sound_design", {})
    bed = AudioSegment.silent(duration=len(mix), frame_rate=48000).set_channels(2)
    for event in sound.get("source_events", []):
        asset_id = event["asset_id"]
        with assets[asset_id].open("rb") as source_file:
            clip = AudioSegment.from_file(source_file).set_frame_rate(48000).set_channels(2)
        begin = round(float(event.get("trim_start", 0)) * 1000)
        end = round(float(event.get("trim_end", len(clip) / 1000)) * 1000)
        if not event.get("trim_end"):
            end = min(end, begin + max(0, round((float(event["end"]) - float(event["start"])) * 1000)))
        clip = clip[begin:end].apply_gain(float(event.get("gain_db", -12)))
        if event.get("fade_in"):
            clip = clip.fade_in(round(float(event["fade_in"]) * 1000))
        if event.get("fade_out"):
            clip = clip.fade_out(round(float(event["fade_out"]) * 1000))
        bed = bed.overlay(clip, position=round(float(event["start"]) * 1000))
    for kind in ("music_asset_id", "ambience_asset_id"):
        if sound.get(kind):
            with assets[sound[kind]].open("rb") as source_file:
                clip = AudioSegment.from_file(source_file).set_frame_rate(48000).set_channels(2)
            clip = (clip * (len(bed) // max(1, len(clip)) + 1))[:len(bed)]
            bed = bed.overlay(clip.apply_gain(float(sound.get("music_gain_db" if kind.startswith("music") else "ambience_gain_db", -24))))
    # Narration ducks declared beds; a marked solo source intentionally replaces narration during its interval.
    duck_db = float(sound.get("duck_db", -12))
    for scene in scenes:
        begin = round(scene["start"] * 1000)
        end = round(scene["narration_end"] * 1000)
        bed = bed[:begin] + bed[begin:end].apply_gain(duck_db) + bed[end:]
    for event in sound.get("source_events", []):
        if event.get("solo"):
            begin, end = round(float(event["start"]) * 1000), round(float(event["end"]) * 1000)
            narration_bus = narration_bus[:begin] + AudioSegment.silent(duration=max(0, end - begin), frame_rate=48000).set_channels(2) + narration_bus[end:]
    for event in sound.get("silence_events", []):
        begin, end = round(float(event["start"]) * 1000), round(float(event["end"]) * 1000)
        if event.get("mute_layers", ["source", "music", "ambience"]):
            bed = bed[:begin] + AudioSegment.silent(duration=max(0, end - begin), frame_rate=48000).set_channels(2) + bed[end:]
    if narration_output:
        narration_output.parent.mkdir(parents=True, exist_ok=True)
        voice = narration_bus
        if voice.max_dBFS > -1.5:
            voice = voice.apply_gain(-1.5 - voice.max_dBFS)
        with voice.export(narration_output, format="wav"):
            pass
    mix = narration_bus.overlay(bed.apply_gain(float(sound.get("bed_gain_db", 0))))
    if package.get("loop", {}).get("enabled"):
        crossfade_ms = min(120, len(mix) // 4)
        head, tail = mix[:crossfade_ms], mix[-crossfade_ms:]
        bridge = tail.fade_out(crossfade_ms).overlay(head.fade_in(crossfade_ms))
        mix = mix[:-crossfade_ms] + bridge
    if mix.max_dBFS > -1.5:
        mix = mix.apply_gain(-1.5 - mix.max_dBFS)
    output.parent.mkdir(parents=True, exist_ok=True)
    with mix.export(output, format="wav"):
        pass
    return output


def _loop_boundary_delta(path: Path) -> float:
    from pydub import AudioSegment
    with path.open("rb") as source_file:
        audio = AudioSegment.from_file(source_file)
    samples = audio.get_array_of_samples()
    channels = audio.channels
    head = samples[:channels]
    tail = samples[-channels:]
    return max(abs(int(a) - int(b)) for a, b in zip(head, tail)) / float(1 << (8 * audio.sample_width - 1))


def _srt(captions: list[tuple[str, float, float]]) -> str:
    from pipeline.audio.scribe import format_srt_timestamp
    return "\n".join(f"{i}\n{format_srt_timestamp(start)} --> {format_srt_timestamp(end)}\n{text}\n" for i, (text, start, end) in enumerate(captions, 1))


def _ass_time(seconds: float) -> str:
    centiseconds = max(0, round(seconds * 100))
    hours, remainder = divmod(centiseconds, 360_000)
    minutes, remainder = divmod(remainder, 6_000)
    whole_seconds, centiseconds = divmod(remainder, 100)
    return f"{hours}:{minutes:02}:{whole_seconds:02}.{centiseconds:02}"


def _ass_text(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}").replace("\n", r"\N")


def _write_ass(captions: list[tuple[str, float, float]], overlays: list[tuple[str, float, float, str]], path: Path) -> None:
    styles = [
        "Style: Caption,Arial,48,&H00F4F1EA,&H000000FF,&H70000000,&H00000000,0,0,0,0,100,100,0,0,1,2,1,2,90,90,270,1",
        "Style: OverlayTop,Arial,64,&H00F4F1EA,&H000000FF,&H70000000,&H00000000,1,0,0,0,100,100,0,0,1,2,1,8,90,90,170,1",
        "Style: OverlayCenter,Arial,64,&H00F4F1EA,&H000000FF,&H70000000,&H00000000,1,0,0,0,100,100,0,0,1,2,1,5,90,90,90,1",
        "Style: OverlayBottom,Arial,64,&H00F4F1EA,&H000000FF,&H70000000,&H00000000,1,0,0,0,100,100,0,0,1,2,1,2,90,90,430,1",
    ]
    rows = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]", "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding", *styles, "", "[Events]", "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text"]
    for text, start, end in captions:
        rows.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Caption,,0,0,0,,{_ass_text(text)}")
    style = {"top": "OverlayTop", "center": "OverlayCenter", "bottom": "OverlayBottom"}
    for text, start, end, position in overlays:
        rows.append(f"Dialogue: 1,{_ass_time(start)},{_ass_time(end)},{style[position]},,0,0,0,,{_ass_text(text)}")
    atomic_write_text(path, "\n".join(rows) + "\n")


def _render_visuals(package: dict[str, Any], scenes: list[dict[str, Any]], assets: dict[str, Path], work: Path, duration: float) -> Path:
    segments = []
    for index, scene in enumerate(scenes):
        spec = next(s for s in package["scenes"] if s["id"] == scene["id"])
        source = assets[scene["visual_asset_id"]]
        target = work / f"scene_{index:03d}.mp4"
        length = scene["end"] - scene["start"]
        filters = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1,format=yuv420p"
        motion_type = spec.get("visual_motion", "slow_zoom")
        if motion_type in {"slow_zoom", "slow_pan"} and source.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            scale = "scale=1200:2134:force_original_aspect_ratio=increase"
            if motion_type == "slow_zoom":
                motion = f"{scale},crop=1080:1920:x=(in_w-out_w)/2:y=(in_h-out_h)/2,zoompan=z='min(zoom+0.0004,1.08)':d=1:s=1080x1920:fps=30,trim=duration={length:.3f},setpts=PTS-STARTPTS"
            else:
                motion = f"{scale},crop=1080:1920:x='(in_w-out_w)*on/{max(1, round(length * 30))}':y=(in_h-out_h)/2,fps=30"
            filters = motion + ",setsar=1,format=yuv420p"
        if scene["transition"] == "fade":
            filters += f",fade=t=out:st={max(0, length - .15):.3f}:d=0.15"
        if index and scenes[index - 1]["transition"] == "fade":
            filters += ",fade=t=in:st=0:d=0.15"
        command = ["ffmpeg", "-y", "-v", "error"]
        if source.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}:
            command += ["-loop", "1", "-framerate", "30", "-i", str(source)]
        else:
            command += ["-stream_loop", "-1", "-i", str(source)]
        command += ["-t", f"{length:.3f}", "-vf", filters, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-r", "30", "-movflags", "+faststart", str(target)]
        _run(command)
        segments.append(target)
    concat = work / "scenes.txt"
    concat.write_text("".join(f"file {_ffconcat_quote(p)}\n" for p in segments), encoding="utf-8")
    raw = work / "visual.mp4"
    _run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(raw)])
    return raw


def _caption_events(package: dict[str, Any], scenes: list[dict[str, Any]], duration: float, work: Path) -> list[tuple[str, float, float]]:
    captions_cfg = package.get("captions", {})
    if not captions_cfg.get("enabled", True):
        return []
    timing_file = captions_cfg.get("word_timing_file")
    if timing_file:
        path = (Path(package["_package_path"]).parent / timing_file).resolve()
        if not path.is_relative_to(Path(package["_package_path"]).parent.resolve()) or not path.is_file():
            raise ValueError("captions.word_timing_file must exist inside the package directory")
        transcript = json.loads(path.read_text(encoding="utf-8"))
        script = " ".join(s["narration"] for s in package["scenes"])
        captions, similarity = __import__("pipeline.audio.scribe", fromlist=["captions_from_transcript"]).captions_from_transcript(transcript, script, max_words=int(captions_cfg.get("max_words", 5)))
        if similarity < 0.7:
            raise RuntimeError(f"Caption transcript does not match narration (similarity {similarity:.2f})")
        return captions
    from pipeline.audio.scribe import captions_from_transcript, transcribe_audio
    audio = work / "narration_only.wav"
    transcript = transcribe_audio(audio, work / "transcripts")
    captions, similarity = captions_from_transcript(transcript, " ".join(s["narration"] for s in package["scenes"]), max_words=int(captions_cfg.get("max_words", 5)))
    if similarity < 0.7:
        raise RuntimeError(f"Caption transcript does not match narration (similarity {similarity:.2f})")
    return captions


def _write_cut_review(video: Path, scenes: list[dict[str, Any]], output: Path) -> None:
    from PIL import Image, ImageDraw
    frames = []
    for scene in scenes:
        time_s = scene["start"] + min(.12, max(0, scene["end"] - scene["start"]) / 3)
        frame_path = output.parent / f".review_{len(frames):03d}.jpg"
        _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{time_s:.3f}", "-i", str(video), "-frames:v", "1", "-q:v", "3", str(frame_path)])
        with Image.open(frame_path) as image:
            image.thumbnail((270, 480))
            frames.append((image.convert("RGB").copy(), time_s))
        frame_path.unlink(missing_ok=True)
    if not frames:
        return
    columns = min(4, len(frames))
    rows = (len(frames) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * 270, rows * 510), "#161616")
    draw = ImageDraw.Draw(sheet)
    for index, (image, timestamp) in enumerate(frames):
        x, y = index % columns * 270, index // columns * 510
        sheet.paste(image, (x, y))
        draw.text((x + 8, y + 486), f"{timestamp:.2f}s", fill="white")
    sheet.save(output, "JPEG", quality=88)


def run_sideplot(package_path: str | Path, *, force_refresh: bool = False, output_root: str | Path | None = None, resume_run_id: str | None = None) -> Path:
    if force_refresh and resume_run_id:
        raise ValueError("force refresh cannot be combined with resume")
    if resume_run_id and (Path(resume_run_id).name != resume_run_id or not resume_run_id.replace("_", "").replace("-", "").isalnum()):
        raise ValueError("resume_run_id must be a run ID, not a path")
    started = time.monotonic()
    package = load_package(package_path)
    missing = [name for name in ("ffmpeg", "ffprobe") if not shutil.which(name)]
    if missing:
        raise RuntimeError("Required media tools are missing from PATH: " + ", ".join(missing))
    needed_keys = []
    if not os.getenv("OPENROUTER_API_KEY", "").strip():
        needed_keys.append("OPENROUTER_API_KEY")
    captions = package.get("captions", {})
    if captions.get("enabled", True) and not captions.get("word_timing_file") and not os.getenv("ELEVENLABS_API_KEY", "").strip():
        needed_keys.append("ELEVENLABS_API_KEY (or supply word_timing_file)")
    if any(asset.get("acquisition") == "search" for asset in package["assets"]) and not os.getenv("PEXELS_API_KEY", "").strip():
        needed_keys.append("PEXELS_API_KEY")
    if needed_keys:
        raise RuntimeError("Missing required configuration before acquisition: " + ", ".join(needed_keys))
    package_dir = Path(package["_package_path"]).parent
    root = Path(output_root).expanduser().resolve() if output_root else package_dir / "output"
    run_id = resume_run_id or (datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f") + "_" + slugify(package["content_id"], 24))
    work = root / slugify(package["content_id"]) / run_id
    package_digest = file_hash(package["_package_path"])
    if resume_run_id:
        manifest_path = work / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"Cannot resume {run_id}: run manifest is missing")
        prior = json.loads(manifest_path.read_text(encoding="utf-8"))
        if prior.get("package_sha256") != package_digest:
            raise ValueError("Cannot resume: production package changed since the run started")
        if prior.get("status") in {"READY_FOR_REVIEW", "TEST_ONLY_RENDER"}:
            raise ValueError("Run is already complete; start a new run to render changes")
    else:
        work.mkdir(parents=True, exist_ok=False)
    atomic_write_json(work / "manifest.json", {"run_id": run_id, "content_id": package["content_id"], "status": "RUNNING", "package": package["_package_path"], "package_sha256": package_digest})
    report: dict[str, Any] = {"content_id": package["content_id"], "run_id": run_id, "stages": {}, "stage_seconds": {}, "status": "RUNNING", "warnings": []}
    current_stage = "asset_acquisition"
    try:
        phase_started = time.monotonic()
        assets, asset_manifest = acquire_assets(package, work, force=force_refresh, cache_dir=root / "cache" / "assets" / slugify(package["content_id"]))
        report["stages"]["assets"] = "complete"
        report["stage_seconds"]["assets"] = round(time.monotonic() - phase_started, 2)
        for asset in asset_manifest:
            if str(asset.get("license", "")).casefold() == "unknown":
                report["warnings"].append(f"Asset {asset['id']} has unknown license information; verify rights before publishing.")
        narration = []
        cache_hits = 0
        tts_dir = root / "cache" / "voice" / slugify(package["content_id"])
        current_stage = "voice_generation"
        phase_started = time.monotonic()
        for scene in package["scenes"]:
            path, duration, cached = _tts_segment(scene["narration"], tts_dir, package, force=force_refresh)
            cache_hits += int(cached)
            narration.append((path, duration))
        report["stages"]["voice"] = "complete"
        report["stage_seconds"]["voice"] = round(time.monotonic() - phase_started, 2)
        report["voice_cache_hits"] = cache_hits
        scenes, duration = _timeline(package, narration)
        if abs(duration - float(package["target_duration"])) > 3:
            report["warnings"].append(f"Measured duration {duration:.1f}s differs from target {float(package['target_duration']):.1f}s; target is advisory.")
        for scene in scenes:
            if abs(scene["duration_hint_delta"]) > 1:
                report["warnings"].append(f"Scene {scene['id']} duration hint differs from measured narration by {scene['duration_hint_delta']:+.1f}s.")
            for overlay in scene["overlays"]:
                if float(overlay.get("end", 1.5)) > scene["end"] - scene["start"]:
                    raise ValueError(f"Scene {scene['id']} overlay extends past its measured scene")
        _resolve_audio_events(package, scenes, duration, assets)
        if package.get("loop", {}).get("enabled"):
            loop_events = [event for event in package["sound_design"].get("source_events", []) if event.get("loop")]
            if len(loop_events) < 2 or abs(float(loop_events[-1]["end"]) - duration) > .5:
                raise ValueError("Loop audio events must match the same source at the start and end of the measured timeline")
            if loop_events[0]["start"] > .01:
                raise ValueError("Loop opening source audio must start at the beginning of the timeline")
        edit = {"schema_version": 1, "content_id": package["content_id"], "duration_seconds": duration, "scenes": scenes}
        atomic_write_json(work / "edl.json", edit)
        scratch = work / ".work"
        scratch.mkdir(exist_ok=True)
        current_stage = "audio_mix"
        phase_started = time.monotonic()
        _mix_audio(package, scenes, assets, duration, scratch / "narration.wav", scratch / "narration_only.wav")
        if package.get("loop", {}).get("enabled"):
            boundary_delta = _loop_boundary_delta(scratch / "narration.wav")
            report["loop_boundary_delta"] = round(boundary_delta, 4)
            if boundary_delta > .25:
                report["warnings"].append("Loop boundary has an audible sample jump; review the final buzz-to-opening transition.")
        report["stages"]["audio_mix"] = "complete"
        report["stage_seconds"]["audio_mix"] = round(time.monotonic() - phase_started, 2)
        current_stage = "captions"
        captions = _caption_events(package, scenes, duration, scratch)
        if any(start < 0 or end <= start or end > duration + .05 for _, start, end in captions):
            raise ValueError("Caption timings must stay within the measured video timeline")
        captions = [(text, max(0, start), min(duration, end)) for text, start, end in captions]
        overlays = []
        for scene in scenes:
            for event in scene["overlays"]:
                position = event.get("position", "center")
                overlays.append((str(event.get("text", "")), scene["start"] + float(event.get("start", 0)), scene["start"] + float(event.get("end", 1.5)), position))
        hook_text = (package.get("hook") or {}).get("overlay_text")
        if hook_text:
            overlays.append((str(hook_text), scenes[0]["start"], min(scenes[0]["end"], scenes[0]["start"] + 1.8), "top"))
        atomic_write_text(scratch / "captions.srt", _srt(captions))
        atomic_write_text(work / "captions.srt", _srt(captions))
        ass_path = scratch / "captions.ass"
        _write_ass(captions, overlays, ass_path)
        current_stage = "render"
        phase_started = time.monotonic()
        visuals = _render_visuals(package, scenes, assets, scratch, duration)
        master = work / "master.mp4"
        sub_path = _filter_path(ass_path)
        video_inputs = ["-i", str(visuals)]
        logo = package.get("branding", {}).get("resolved_logo")
        if logo:
            video_inputs += ["-loop", "1", "-framerate", "30", "-i", logo]
            position = package["branding"].get("logo_position", "top_left")
            x, y = ("w-overlay_w-80", "h-overlay_h-300") if position == "bottom_right" else ("80", "140")
        subtitles = f"ass='{sub_path}'" if captions or overlays else "null"
        if logo:
            filter_graph = f"[1:v]scale=w=180:h=100:force_original_aspect_ratio=decrease[logo];[0:v][logo]overlay=x={x}:y={y}:eof_action=repeat[brand];[brand]{subtitles}[v]"
            video_map = "[v]"
            audio_index = 2
        else:
            filter_graph = f"[0:v]{subtitles}[v]"
            video_map = "[v]"
            audio_index = 1
        _run(["ffmpeg", "-y", "-v", "error", *video_inputs, "-i", str(scratch / "narration.wav"), "-filter_complex", filter_graph, "-map", video_map, "-map", f"{audio_index}:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", str(master)])
        report["stages"]["render"] = "complete"
        report["stage_seconds"]["render"] = round(time.monotonic() - phase_started, 2)
        current_stage = "package"
        for name in ("instagram_reel.mp4", "youtube_short.mp4"):
            shutil.copyfile(master, work / name)
        cover_time = min(max(0.0, float(package.get("cover", {}).get("frame_time", 0.5))), max(0, duration - .1))
        cover = work / "cover.jpg"
        _run(["ffmpeg", "-y", "-v", "error", "-i", str(master), "-ss", f"{cover_time:.3f}", "-frames:v", "1", "-q:v", "2", str(cover)])
        _write_cut_review(master, scenes, work / "cut_review.jpg")
        cover_cfg = package.get("cover", {})
        if cover_cfg.get("text"):
            from PIL import Image, ImageDraw, ImageFont
            image = Image.open(cover).convert("RGB")
            draw = ImageDraw.Draw(image)
            font = ImageFont.truetype("arial.ttf", 70) if Path("C:/Windows/Fonts/arial.ttf").exists() else ImageFont.load_default()
            text = "\n".join(textwrap.wrap(str(cover_cfg["text"]), width=22))
            bbox = draw.multiline_textbbox((0, 0), text, font=font, align="center", spacing=8, stroke_width=2)
            x, y = (image.width - (bbox[2] - bbox[0])) // 2, image.height * 2 // 3
            draw.multiline_text((x, y), text, font=font, fill="#f4f1ea", align="center", spacing=8, stroke_width=2, stroke_fill="#151515")
            image.save(cover, quality=94)
        metadata = {"content_id": package["content_id"], "topic": package["topic"], "platforms": {p: package["metadata"] for p in package["platforms"]}, "research_sources": package.get("sources", []), "cover": "cover.jpg"}
        atomic_write_json(work / "metadata.json", metadata)
        atomic_write_json(work / "asset_manifest.json", {"assets": asset_manifest})
        probe = probe_media(master)
        current_stage = "qa"
        phase_started = time.monotonic()
        qa_errors = []
        if (probe["width"], probe["height"]) != (1080, 1920): qa_errors.append("unexpected output resolution")
        if abs(probe["fps"] - 30) > .02: qa_errors.append("unexpected output frame rate")
        if probe["video_duration_seconds"] < duration - .5: qa_errors.append("video stream is shorter than the edit timeline")
        if probe["video_frames"] < round(duration * 29): qa_errors.append("video stream has too few frames")
        if probe["video_codec"] != "h264" or probe["audio_codec"] != "aac" or not probe["audio_present"]: qa_errors.append("expected H.264 video and AAC audio")
        if abs(probe["duration_seconds"] - duration) > 1.0: qa_errors.append("render duration differs from edit timeline")
        if qa_errors:
            report.update({"status": "FAILED_QA", "qa_errors": qa_errors})
            atomic_write_json(work / "qa_report.json", {"status": "FAILED_QA", "media": probe, "errors": qa_errors})
            raise RuntimeError("QA failed: " + "; ".join(qa_errors))
        _run(["ffmpeg", "-v", "error", "-i", str(master), "-f", "null", "-"])
        report["stage_seconds"]["qa"] = round(time.monotonic() - phase_started, 2)
        report.update({"status": "TEST_ONLY_RENDER" if package.get("test_only") else "READY_FOR_REVIEW", "duration_seconds": probe["duration_seconds"], "media": probe, "qa": "passed", "output_files": ["master.mp4", "instagram_reel.mp4", "youtube_short.mp4", "cover.jpg", "cut_review.jpg", "metadata.json", "asset_manifest.json", "build_report.json", "qa_report.json", "edl.json", "captions.srt"], "tts_characters": sum(len(scene["narration"]) for scene in package["scenes"]), "tts_model": package.get("voice", {}).get("model", "fish-audio/s2.1-pro-free:free"), "elapsed_seconds": round(time.monotonic() - started, 2)})
        atomic_write_json(work / "qa_report.json", {"status": report["status"], "media": probe, "timeline_duration_seconds": duration, "scene_count": len(scenes), "caption_count": len(captions), "asset_count": len(asset_manifest), "errors": []})
        atomic_write_json(work / "manifest.json", {"run_id": run_id, "content_id": package["content_id"], "status": report["status"], "package": package["_package_path"], "package_sha256": package_digest})
        atomic_write_json(work / "build_report.json", report)
        shutil.rmtree(scratch, ignore_errors=True)
        return work
    except Exception as error:
        status = "FAILED_QA" if current_stage == "qa" else "FAILED_STAGE"
        report.update({"status": status, "failed_stage": current_stage, "error": str(error), "elapsed_seconds": round(time.monotonic() - started, 2)})
        if status == "FAILED_QA" and not (work / "qa_report.json").exists():
            atomic_write_json(work / "qa_report.json", {"status": status, "errors": [str(error)]})
        atomic_write_json(work / "manifest.json", {"run_id": run_id, "content_id": package["content_id"], "status": status, "failed_stage": current_stage, "package": package["_package_path"], "package_sha256": package_digest, "error": str(error)})
        atomic_write_json(work / "build_report.json", report)
        raise
