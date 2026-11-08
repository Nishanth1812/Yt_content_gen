"""Run a validated Sideplot package through narration, edit, render, and QA."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time
import textwrap
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.config import SIDELPLOT_PROFILE, SideplotProfile
from pipeline.artifacts import atomic_write_json, atomic_write_text, file_hash, slugify
from pipeline.sideplot_media import (
    download_verified_url as _download,
)
from pipeline.sideplot_media import (
    manifest_url as _manifest_url,
)
from pipeline.sideplot_media import (
    probe_media,
    run_command as _run,
)
from pipeline.sideplot_package import load_package


def _ffconcat_quote(path: Path) -> str:
    return "'" + path.as_posix().replace("'", "'\\''") + "'"


def _filter_path(path: Path) -> str:
    return path.as_posix().replace("\\", "\\\\").replace(":", r"\:").replace("'", r"\'")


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
    assets = [asset for asset in package["assets"] if asset["id"] in required]

    def acquire_asset(asset: dict[str, Any]) -> tuple[str, Path, dict[str, Any]]:
        asset_id = asset["id"]
        cached_media = None
        cached_hash = None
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
                    cached_record = json.loads(sidecar.read_text(encoding="utf-8"))
                    if not isinstance(cached_record, dict):
                        raise ValueError("invalid asset cache record")
                    if "acquisition_record" in cached_record:
                        asset["acquisition_record"] = cached_record["acquisition_record"]
                        cached_media = cached_record.get("media")
                        cached_hash = cached_record.get("sha256")
                        if not isinstance(cached_media, dict):
                            cached_media = None
                    else:
                        asset["acquisition_record"] = cached_record
                except (OSError, TypeError, ValueError, json.JSONDecodeError):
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
        if not path.is_file():
            raise FileNotFoundError(f"Asset {asset_id}: file not found: {path}")
        if cached_media is not None and cached_hash == file_hash(path):
            media = cached_media
        else:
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
        if asset["acquisition"] != "supplied":
            atomic_write_json(sidecar, {"acquisition_record": asset.get("acquisition_record", {}), "media": media, "sha256": file_hash(path)})
        resolved[asset_id] = path
        record = {**{k: asset.get(k) for k in ("id", "type", "role", "license", "author", "provenance_note")}, **asset.get("acquisition_record", {})}
        source_url = record.get("source_url") or asset.get("source_url")
        if source_url:
            record["source_url"] = _manifest_url(str(source_url))
        return asset_id, path, {**record, "path": str(path), "sha256": file_hash(path), **media}

    from core.config import PipelineConfig

    workers = max(1, min(4, int(getattr(PipelineConfig, "asset_download_workers", 4) or 4)))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for asset_id, path, record in executor.map(acquire_asset, assets):
            resolved[asset_id] = path
            manifest.append(record)
    return resolved, manifest


def _delivery_script(package: dict[str, Any], text: str, style_tag: str) -> str:
    """The narration with a Fish delivery cue wherever a scene's emotion changes."""
    scenes = package.get("scenes", [])
    if " ".join(s["narration"] for s in scenes) != text:
        return f"[{style_tag}] {_add_prosody(text)}"
    parts, previous = [], None
    for scene in scenes:
        tag = scene.get("emotion") or style_tag
        narration = _add_prosody(scene["narration"])
        parts.append(narration if tag == previous else f"[{tag}] {narration}")
        previous = tag
    return " ".join(parts)


def _add_prosody(text: str) -> str:
    """Add conservative pause cues to TTS prose without changing a single word.

    Only the text handed to the synthesiser goes through this; captions and
    script.txt keep the original punctuation. Delivery cues used:
    - a run-on line is cut at its first ", and " / ", but " into two sentences
    - a short punchy first beat joins the next line with an em-dash pause
    """
    if re.search(r"\[[^\]]+\]", text):
        return text
    sentences = [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s]
    if not sentences:
        return text
    expanded: list[str] = []
    for sentence in sentences:
        match = re.search(r",\s+(and|but)\s+", sentence) if len(sentence.split()) > 12 else None
        if match is None:
            expanded.append(sentence)
            continue
        rest = sentence[match.end():]
        expanded.append(f"{sentence[:match.start()].rstrip()}.")
        expanded.append(rest[:1].upper() + rest[1:])
    parts = [expanded[0]]
    for previous, sentence in zip(expanded, expanded[1:]):
        if parts[-1] == previous and len(previous.split()) <= 5:
            parts[-1] = previous.rstrip(".!?…") + " \u2014"
            parts.append(sentence[:1].lower() + sentence[1:])
        else:
            parts.append(sentence)
    return " ".join(parts)


def _reference_audio(package: dict[str, Any], configured: str) -> str:
    voice_cfg = package.get("voice", {})
    if voice_cfg.get("resolved_reference_audio"):
        return str(voice_cfg["resolved_reference_audio"])
    pool = sorted(Path("assets/voice").glob("reference_*.wav"))
    pool += sorted(Path("assets/voice").glob("reference_*.mp3"))
    pool += sorted(Path("assets/voice").glob("reference_*.flac"))
    pool.sort()
    if pool:
        index = int(hashlib.sha256(str(package.get("content_id", "")).encode()).hexdigest(), 16) % len(pool)
        return str(pool[index])
    return configured


def _generate_narration(package: dict[str, Any], destination: Path, *, force: bool) -> tuple[list[tuple[Path, float]], int]:
    scenes = package["scenes"]
    if package.get("voice", {}).get("single_take", False):
        full_path, _, cached = _tts_segment(" ".join(s["narration"] for s in scenes), destination, package, force=force)
        return _split_narration(full_path, [s["narration"] for s in scenes], destination / "slices" / full_path.stem), int(cached)
    style_tag = next((tag for tag in ("calm", "neutral", "serious", "whispering") if tag in str(package.get("voice", {}).get("style", "calm documentary")).casefold()), "calm")
    segments, hits = [], 0
    for scene in scenes:
        try:
            path, duration, cached = _tts_segment(scene["narration"], destination, package, force=force, emotion=scene.get("emotion") or style_tag)
        except Exception as error:  # noqa: BLE001 - include scene identity in the raised error
            raise RuntimeError(f"TTS failed for scene {scene['id']}: {error}") from error
        segments.append((path, duration))
        hits += int(cached)
    return segments, hits


def _tts_segment(text: str, destination: Path, package: dict[str, Any], *, force: bool, emotion: str | None = None) -> tuple[Path, float, bool]:
    from pipeline.audio.openrouter_tts import OpenRouterTTSConfig, OpenRouterTTSProvider, measure_audio_duration
    voice_cfg = package.get("voice", {})
    environment = OpenRouterTTSConfig.from_env()
    reference = _reference_audio(package, environment.reference_audio)
    reference_hash = file_hash(reference) if reference and Path(reference).is_file() else ""
    # The provider only accepts the formats it documents, so the configured
    # format is used rather than an assumed one.
    config = OpenRouterTTSConfig(model=voice_cfg.get("model", environment.model), voice=voice_cfg.get("voice", environment.voice), response_format=environment.response_format, timeout_seconds=environment.timeout_seconds, reference_audio=reference, reference_text=voice_cfg.get("reference_text", environment.reference_text))
    requested_style = str(voice_cfg.get("style", "calm documentary")).casefold()
    style_tag = next((tag for tag in ("calm", "neutral", "serious", "whispering") if tag in requested_style), "calm")
    spoken_input = _delivery_script(package, text, style_tag)
    if emotion is not None:
        spoken_input = f"[{emotion}] {_add_prosody(text)}"
    key = hashlib.sha256(json.dumps([spoken_input, emotion, config.model, config.voice, style_tag, reference_hash, config.reference_text, config.response_format], ensure_ascii=False).encode()).hexdigest()
    output = destination / f"{key}.{config.response_format}"
    if output.is_file() and not force:
        try:
            return output, measure_audio_duration(output), True
        except Exception:
            output.unlink(missing_ok=True)
    provider = OpenRouterTTSProvider(os.getenv("OPENROUTER_API_KEY", ""), config)
    result = provider.synthesize(spoken_input, output)
    return result.path, result.duration_seconds, False


def _split_narration(full_audio: Path, texts: list[str], out_dir: Path) -> list[tuple[Path, float]]:
    from pydub import AudioSegment
    from pydub.silence import detect_silence
    with full_audio.open("rb") as handle:
        seg = AudioSegment.from_file(handle).set_frame_rate(48000).set_channels(2)
    total = len(seg)
    weights = [len(t) + 1 for t in texts]
    gaps = [((a + b) // 2, b - a) for a, b in detect_silence(seg, min_silence_len=80, silence_thresh=seg.dBFS - 16)]
    bounds, acc = [0], 0
    for weight in weights[:-1]:
        acc += weight
        ideal = round(total * acc / sum(weights))
        # The longest pause near the estimate is the sentence break; a short one is just a breath inside a line.
        near = max(((g, n) for g, n in gaps if abs(g - ideal) <= 600), key=lambda gn: gn[1] - abs(gn[0] - ideal) / 4, default=(ideal, 0))[0]
        # shortcut: proportional+silence snapping, no forced alignment; upgrade if a boundary lands mid-word
        bounds.append(near if near - bounds[-1] >= 300 and total - near >= 300 else ideal)
    bounds.append(total)
    out_dir.mkdir(parents=True, exist_ok=True)
    slices = []
    for i, (a, b) in enumerate(zip(bounds, bounds[1:])):
        path = out_dir / f"slice_{i:02d}.wav"
        with seg[a:b].export(path, format="wav"):
            pass
        slices.append((path, (b - a) / 1000))
    return slices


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
        scenes.append({"id": spec["id"], "start": start, "narration_end": end, "end": visual_end, "narration": spec["narration"], "visual_asset_id": spec["visual_asset_id"], "duration_hint": float(spec["duration_hint"]), "duration_hint_delta": round(float(spec["duration_hint"]) - speech_duration, 2), "transition": spec.get("transition", "cut"), "purpose": spec.get("purpose", "setup"), "visual_motion": spec.get("visual_motion", "slow_zoom"), "overlays": spec.get("overlays", []), "narration_path": str(audio_path)})
        cursor = visual_end
    if cursor > SIDELPLOT_PROFILE.max_duration_seconds:
        raise ValueError(
            f"Measured timeline is {cursor:.2f}s; Sideplot maximum is "
            f"{SIDELPLOT_PROFILE.max_duration_seconds:.0f}s"
        )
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
    from pydub.effects import compress_dynamic_range
    mix = AudioSegment.silent(duration=round(duration * 1000), frame_rate=48000).set_channels(2)
    narration_bus = AudioSegment.silent(duration=round(duration * 1000), frame_rate=48000).set_channels(2)
    for scene in scenes:
        with Path(scene["narration_path"]).open("rb") as source_file:
            clip = AudioSegment.from_file(source_file).set_frame_rate(48000).set_channels(2)
        at = round(scene["start"] * 1000)
        narration_bus = narration_bus.overlay(clip, position=at)
    # Cut rumble, then level the voice so whispers stay audible next to the loud lines.
    narration_bus = compress_dynamic_range(narration_bus.high_pass_filter(80), threshold=-22.0, ratio=3.0, attack=5.0, release=60.0)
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


def _emphasise(text: str, words: list[str]) -> str:
    """Bold only the words the planner marked, never every word."""
    if not words:
        return _ass_text(text)
    pattern = re.compile(r"(\b(?:%s)\b)" % "|".join(re.escape(word) for word in words), re.IGNORECASE)
    pieces: list[str] = []
    cursor = 0
    for match in pattern.finditer(text):
        pieces.append(_ass_text(text[cursor : match.start()]))
        pieces.append(r"{\b1}" + _ass_text(match.group(0)) + r"{\b0}")
        cursor = match.end()
    pieces.append(_ass_text(text[cursor:]))
    return "".join(pieces)


def _write_ass(
    captions: list[tuple[str, float, float]],
    overlays: list[tuple[str, float, float, str]],
    path: Path,
    *,
    emphasis_words: list[str] | None = None,
    profile: SideplotProfile | None = None,
) -> None:
    profile = profile or SIDELPLOT_PROFILE
    margins = profile.overlay_margin_v
    styles = [
        f"Style: Caption,{profile.caption_font},{profile.caption_size},{profile.caption_primary},&H000000FF,"
        f"{profile.caption_outline},&H00000000,0,0,0,0,100,100,0,0,1,2,1,2,90,90,{profile.caption_margin_v},1",
        f"Style: OverlayTop,{profile.overlay_font},{profile.overlay_size},{profile.overlay_primary},&H000000FF,"
        f"{profile.overlay_outline},&H00000000,1,0,0,0,100,100,0,0,1,2,1,8,90,90,{margins['top']},1",
        f"Style: OverlayCenter,{profile.overlay_font},{profile.overlay_size},{profile.overlay_primary},&H000000FF,"
        f"{profile.overlay_outline},&H00000000,1,0,0,0,100,100,0,0,1,2,1,5,90,90,{margins['center']},1",
        f"Style: OverlayBottom,{profile.overlay_font},{profile.overlay_size},{profile.overlay_primary},&H000000FF,"
        f"{profile.overlay_outline},&H00000000,1,0,0,0,100,100,0,0,1,2,1,2,90,90,{margins['bottom']},1",
    ]
    rows = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]", "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding", *styles, "", "[Events]", "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text"]
    for text, start, end in captions:
        rows.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Caption,,0,0,0,,{_emphasise(text, emphasis_words or [])}")
    style = {"top": "OverlayTop", "center": "OverlayCenter", "bottom": "OverlayBottom"}
    for text, start, end, position in overlays:
        rows.append(f"Dialogue: 1,{_ass_time(start)},{_ass_time(end)},{style[position]},,0,0,0,,{_ass_text(text)}")
    atomic_write_text(path, "\n".join(rows) + "\n")


_XFADE_SECONDS = 0.2
# One grade over every shot makes mismatched stock read as a single film.
# Turns and reveals go colder and harder so the grade itself marks the escalation.
_TENSION = "eq=contrast=1.1:saturation=0.8:brightness=-0.03,colorbalance=bs=0.04:bm=0.03"
_J_CUT_SECONDS = 0.12  # the picture changes just before the voice, the way an editor cuts dialogue
_LOOKS = {
    "cinematic": "eq=contrast=1.07:saturation=0.92:brightness=-0.01,colorbalance=rs=-0.03:bs=0.05:rh=0.04:bh=-0.03,vignette=PI/5,noise=alls=3:allf=t",
    "noir": "eq=contrast=1.12:saturation=0.72:brightness=-0.03:gamma=0.95,colorbalance=rs=-0.05:bs=0.07:rh=0.03:bh=-0.04,vignette=PI/4,noise=alls=5:allf=t",
    "none": "",
}


def _motion_filter(motion: str, purpose: str, index: int, frames: int) -> str:
    """Ken Burns on a 1.5x upscale so zoompan has sub-pixel room; direction alternates scene to scene."""
    up = "scale=1620:2880:force_original_aspect_ratio=increase,crop=1620:2880"
    if purpose == "turn":  # handheld shake, no zoom
        return "scale=1200:2134:force_original_aspect_ratio=increase,crop=1080:1920:x='60+9*sin(n*1.9)':y='107+9*cos(n*2.3)'"
    if motion == "slow_pan":
        direction = "(in_w-out_w)*n/%d" % frames if index % 2 == 0 else "(in_w-out_w)*(1-n/%d)" % frames
        return f"scale=1200:2134:force_original_aspect_ratio=increase,crop=1080:1920:x='{direction}':y=(in_h-out_h)/2"
    peak = 1.22 if purpose == "reveal" else 1.1
    step = (peak - 1) / max(1, frames)
    zoom = f"min(zoom+{step:.6f},{peak})" if (index % 2 == 0 or purpose == "reveal") else f"if(eq(on,0),{peak},max(zoom-{step:.6f},1.0))"
    return f"{up},zoompan=z='{zoom}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s=1080x1920:fps=30"


def _render_visuals(package: dict[str, Any], scenes: list[dict[str, Any]], assets: dict[str, Path], work: Path, duration: float) -> Path:
    segments: list[Path] = []
    lengths: list[float] = []
    look = _LOOKS.get(str(package.get("format", {}).get("look", "cinematic")), _LOOKS["cinematic"])
    def render_scene(index: int, scene: dict[str, Any]) -> Path:
        spec = next(s for s in package["scenes"] if s["id"] == scene["id"])
        source = assets[scene["visual_asset_id"]]
        target = work / f"scene_{index:03d}.mp4"
        length = scene["end"] - scene["start"]
        lengths.append(length)
        # Every scene runs on under the next dissolve, and later scenes start early for the J-cut.
        render_length = length + (_XFADE_SECONDS if index < len(scenes) - 1 else 0.0) + (_J_CUT_SECONDS if index else 0.0)
        is_image = source.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
        purpose = scene.get("purpose", "setup")
        filters = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,setsar=1,format=yuv420p"
        motion_type = spec.get("visual_motion", "slow_zoom")
        if motion_type == "static":
            motion_type = "slow_zoom"  # frozen stills read as a slideshow
        if is_image and (motion_type in {"slow_zoom", "slow_pan"} or purpose == "turn"):
            frames = max(1, round(render_length * 30))
            filters = _motion_filter(motion_type, purpose, index, frames) + (",trim=duration=%.3f,setpts=PTS-STARTPTS" % render_length) + ",fps=30,setsar=1,format=yuv420p"
        if look:
            filters += f",{look},format=yuv420p"
        if purpose in {"turn", "reveal"} and look:
            filters += f",{_TENSION},format=yuv420p"
        command = ["ffmpeg", "-y", "-v", "error"]
        if is_image:
            command += ["-loop", "1", "-framerate", "30", "-i", str(source)]
        else:
            command += ["-stream_loop", "-1", "-i", str(source)]
        command += ["-t", f"{render_length:.3f}", "-vf", filters, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-r", "30", "-movflags", "+faststart", str(target)]
        try:
            _run(command)
        except Exception as error:  # noqa: BLE001 - preserve the scene identity on worker failures
            raise RuntimeError(f"Scene {scene['id']} render failed: {error}") from error
        return target

    from core.config import PipelineConfig

    workers = max(1, min(4, len(scenes), int(getattr(PipelineConfig, "asset_download_workers", 4) or 4)))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        segments = list(executor.map(render_scene, range(len(scenes)), scenes))
    raw = work / "visual.mp4"
    if len(segments) == 1:
        shutil.copyfile(segments[0], raw)
        return raw
    graph, offset, last = [], 0.0, "[0:v]"
    for k in range(1, len(segments)):
        offset += lengths[k - 1]
        hard = scenes[k - 1].get("transition", "cut") in {"hard_cut", "cut"}
        # A reveal arrives out of black; everything else is a straight cut unless the script asked for a fade.
        dip = scenes[k].get("purpose") == "reveal"
        name, span = ("fadeblack", 0.25) if dip else ("fade", 0.04 if hard else _XFADE_SECONDS)
        label = f"[x{k}]"
        graph.append(f"{last}[{k}:v]xfade=transition={name}:duration={span}:offset={max(0.0, offset - _J_CUT_SECONDS):.3f}{label}")
        last = label
    inputs = [arg for seg in segments for arg in ("-i", str(seg))]
    _run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(graph), "-map", last, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p", "-r", "30", "-t", f"{duration:.3f}", "-movflags", "+faststart", str(raw)])
    return raw


def _syllables(word: str) -> int:
    groups = re.findall(r"[aeiouy]+", str(word).lower())
    return max(1, len(groups))


def _narration_transcript(scenes: list[dict[str, Any]]) -> dict[str, Any]:
    """Derive word timing from the measured narration itself.

    The narration is already the timing authority, so its measured spans can
    place every word without a second paid transcription pass. Durations are
    shared out by syllable count, which tracks speech length closely enough
    for caption grouping.
    """
    words: list[dict[str, Any]] = []
    for scene in scenes:
        tokens = str(scene["narration"]).split()
        if not tokens:
            continue
        span = max(0.2, float(scene["narration_end"]) - float(scene["start"]))
        weights = [max(1, _syllables(token)) for token in tokens]
        total = sum(weights)
        cursor = float(scene["start"])
        for token, weight in zip(tokens, weights):
            length = span * weight / total
            words.append({"type": "word", "text": token, "start": round(cursor, 3), "end": round(cursor + length, 3)})
            cursor += length
    return {"words": words}


def _caption_events(
    package: dict[str, Any],
    scenes: list[dict[str, Any]],
    duration: float,
    work: Path,
    *,
    profile: SideplotProfile | None = None,
) -> tuple[list[tuple[str, float, float]], str]:
    """Return caption events and the timing source that produced them."""
    from pipeline.audio.scribe import captions_from_transcript, transcribe_audio

    profile = profile or SIDELPLOT_PROFILE
    captions_cfg = package.get("captions", {})
    if not captions_cfg.get("enabled", True):
        return [], "disabled"
    script = " ".join(s["narration"] for s in package["scenes"])
    max_words = int(captions_cfg.get("max_words", profile.caption_max_words))
    mode = captions_cfg.get("word_timing_file") and "file" or captions_cfg.get("timing", "scribe")

    if mode == "file":
        path = (Path(package["_package_path"]).parent / captions_cfg["word_timing_file"]).resolve()
        if not path.is_relative_to(Path(package["_package_path"]).parent.resolve()) or not path.is_file():
            raise ValueError("captions.word_timing_file must exist inside the package directory")
        transcript = json.loads(path.read_text(encoding="utf-8"))
    elif mode == "narration":
        transcript = _narration_transcript(scenes)
    else:
        transcript = transcribe_audio(work / "narration_only.wav", work / "transcripts")

    captions, similarity = captions_from_transcript(transcript, script, max_words=max_words)
    if similarity < 0.7:
        raise RuntimeError(f"Caption transcript does not match narration (similarity {similarity:.2f})")
    return captions, str(mode)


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


def _loudness(path: Path) -> dict[str, float | None]:
    """Measure integrated loudness and true peak of the finished mix."""
    result = _run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", "loudnorm=print_format=json", "-f", "null", "-"],
        timeout=900,
    )
    output = result.stdout + result.stderr
    block = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", output, re.DOTALL)
    if not block:
        return {"integrated_lufs": None, "true_peak_db": None}
    values = json.loads(block.group(0))
    return {
        "integrated_lufs": float(values["input_i"]) if values.get("input_i") not in {None, "-inf"} else None,
        "true_peak_db": float(values["input_tp"]) if values.get("input_tp") not in {None, "-inf"} else None,
    }


def _black_intervals(path: Path, *, minimum: float = 0.4) -> list[float]:
    """Return the start time of every unplanned-looking black stretch."""
    result = _run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vf", f"blackdetect=d={minimum}:pix_th=0.10", "-an", "-f", "null", "-"],
        timeout=900,
    )
    return [float(value) for value in re.findall(r"black_start:([0-9.]+)", result.stderr)]


def _quality_report(
    package: dict[str, Any],
    scenes: list[dict[str, Any]],
    captions: list[tuple[str, float, float]],
    assets: dict[str, Path],
    probe: dict[str, Any],
    master: Path,
    duration: float,
    *,
    caption_source: str,
    profile: SideplotProfile | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """Check the finished file the way a reviewer would, then report every fact."""
    profile = profile or SIDELPLOT_PROFILE
    errors: list[str] = []
    warnings: list[str] = []

    if (probe["width"], probe["height"]) != (profile.width, profile.height):
        errors.append("unexpected output resolution")
    if abs(probe["fps"] - profile.fps) > 0.02:
        errors.append("unexpected output frame rate")
    if probe["video_duration_seconds"] < duration - 0.5:
        errors.append("video stream is shorter than the edit timeline")
    if probe["video_frames"] < round(duration * (profile.fps - 1)):
        errors.append("video stream has too few frames")
    if probe["video_codec"] != "h264" or probe["audio_codec"] != "aac" or not probe["audio_present"]:
        errors.append("expected H.264 video and AAC audio")
    if abs(probe["duration_seconds"] - duration) > 1.0:
        errors.append("render duration differs from edit timeline")

    empty_scenes = [scene["id"] for scene in scenes if float(scene["end"]) - float(scene["start"]) <= 0.0]
    if empty_scenes:
        errors.append("zero-duration scenes: " + ", ".join(empty_scenes))
    repeated = _repeated_visuals(scenes)
    if repeated:
        warnings.append("same visual used back to back in: " + ", ".join(repeated))
    missing_assets = [asset_id for asset_id, path in assets.items() if not Path(path).is_file()]
    if missing_assets:
        errors.append("asset files missing: " + ", ".join(sorted(missing_assets)))

    covered = sum(max(0.0, end - start) for _, start, end in captions)
    narration_seconds = sum(max(0.0, float(s["narration_end"]) - float(s["start"])) for s in scenes)
    coverage = round(covered / narration_seconds * 100, 1) if narration_seconds else 0.0
    if coverage < 80.0:
        warnings.append(f"captions cover only {coverage:.1f}% of the spoken timeline")

    audio = _loudness(master)
    peak = audio["true_peak_db"]
    if peak is not None and peak > -1.0:
        errors.append(f"audio true peak {peak:.1f} dBTP is clipping")
    if peak is not None and peak > -1.5:
        warnings.append(f"audio true peak {peak:.1f} dBTP is above the -1.5 dBTP target")
    integrated = audio["integrated_lufs"]
    if integrated is not None and not -18.0 <= integrated <= -14.0:
        warnings.append(f"integrated loudness {integrated:.1f} LUFS is outside the -16 LUFS target")

    black = _black_intervals(master)
    if black:
        warnings.append("black frames detected at " + ", ".join(f"{value:.1f}s" for value in black[:4]))

    try:
        _run(["ffmpeg", "-v", "error", "-i", str(master), "-f", "null", "-"], timeout=1800)
    except Exception as error:
        errors.append(f"output does not decode cleanly: {error}")

    summary = {
        "duration": round(probe["duration_seconds"], 2),
        "resolution": f"{probe['width']}x{probe['height']}",
        "fps": round(probe["fps"], 2),
        "scenes": len(scenes),
        "assets": len(assets),
        "caption_coverage_percent": coverage,
        "caption_timing": caption_source,
        "peak_audio_dbtp": peak,
        "integrated_lufs": integrated,
        "black_intervals": black,
        "status": "PASS" if not errors else "FAIL",
    }
    return errors, {"summary": summary, "errors": errors, "warnings": warnings, "media": probe}


def _repeated_visuals(scenes: list[dict[str, Any]]) -> list[str]:
    repeated = [
        scenes[index]["id"]
        for index in range(1, len(scenes))
        if scenes[index]["visual_asset_id"] == scenes[index - 1]["visual_asset_id"]
    ]
    return repeated


KEPT_OUTPUTS = {"master.mp4", "cover.jpg", "metadata.json"}


def _prune_outputs(work: Path) -> None:
    # Keep only the deliverables after a successful run unless debugging reports are requested.
    if os.getenv("SIDEPLOT_KEEP_REPORTS", "").lower() in {"1", "true", "yes"}:
        return
    for child in work.iterdir():
        if child.name in KEPT_OUTPUTS:
            continue
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)


def run_sideplot(
    package_path: str | Path,
    *,
    force_refresh: bool = False,
    output_root: str | Path | None = None,
    resume_run_id: str | None = None,
    cache_root: str | Path | None = None,
) -> Path:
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
    if any(asset.get("acquisition") == "search" for asset in package["assets"]) and not os.getenv("PEXELS_API_KEY", "").strip():
        needed_keys.append("PEXELS_API_KEY")
    caption_timing = (package.get("captions") or {}).get("timing", "scribe")
    if (
        caption_timing == "scribe"
        and (package.get("captions") or {}).get("enabled", True)
        and not (package.get("captions") or {}).get("word_timing_file")
        and not os.getenv("ELEVENLABS_API_KEY", "").strip()
    ):
        needed_keys.append("ELEVENLABS_API_KEY (or set captions.timing to 'narration')")
    if needed_keys:
        raise RuntimeError("Missing required configuration before acquisition: " + ", ".join(needed_keys))
    package_dir = Path(package["_package_path"]).parent
    root = Path(output_root).expanduser().resolve() if output_root else package_dir / "output"
    # Voice and asset caches can be shared by every build of the same content,
    # so an edited plan does not re-synthesise or re-download unchanged media.
    cache = Path(cache_root).expanduser().resolve() if cache_root else root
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
        assets, asset_manifest = acquire_assets(package, work, force=force_refresh, cache_dir=cache / "cache" / "assets" / slugify(package["content_id"]))
        report["stages"]["assets"] = "complete"
        report["stage_seconds"]["assets"] = round(time.monotonic() - phase_started, 2)
        for asset in asset_manifest:
            if str(asset.get("license", "")).casefold() == "unknown":
                report["warnings"].append(f"Asset {asset['id']} has unknown license information; verify rights before publishing.")
        narration = []
        cache_hits = 0
        tts_dir = cache / "cache" / "voice" / slugify(package["content_id"])
        current_stage = "voice_generation"
        phase_started = time.monotonic()
        narration, cache_hits = _generate_narration(package, tts_dir, force=force_refresh)
        report["stages"]["voice"] = "complete"
        report["stage_seconds"]["voice"] = round(time.monotonic() - phase_started, 2)
        report["voice_cache_hits"] = cache_hits
        scenes, duration = _timeline(package, narration)
        if abs(duration - float(package["target_duration"])) > 3:
            report["warnings"].append(f"Measured duration {duration:.1f}s differs from target {float(package['target_duration']):.1f}s; target is advisory.")
        for scene in scenes:
            if abs(scene["duration_hint_delta"]) > 1:
                report["warnings"].append(f"Scene {scene['id']} duration hint differs from measured narration by {scene['duration_hint_delta']:+.1f}s.")
            span = scene["end"] - scene["start"]
            kept = []
            for overlay in scene["overlays"]:
                # Measured narration can run shorter than the estimate: trim the overlay to the scene, drop it if too short to read.
                end = min(float(overlay.get("end", 1.5)), span)
                if end - float(overlay.get("start", 0.0)) < 0.4:
                    report["warnings"].append(f"Scene {scene['id']} overlay dropped: scene too short.")
                    continue
                kept.append({**overlay, "end": end})
            scene["overlays"] = kept
        _resolve_audio_events(package, scenes, duration, assets)
        if package.get("loop", {}).get("enabled"):
            loop_events = [event for event in package["sound_design"].get("source_events", []) if event.get("loop")]
            if len(loop_events) < 2 or abs(float(loop_events[-1]["end"]) - duration) > .5:
                raise ValueError("Loop audio events must match the same source at the start and end of the measured timeline")
            if loop_events[0]["start"] > .01:
                raise ValueError("Loop opening source audio must start at the beginning of the timeline")
        edit = {"schema_version": 1, "content_id": package["content_id"], "duration_seconds": duration, "scenes": scenes}
        atomic_write_json(work / "edl.json", edit)
        atomic_write_text(work / "script.txt", "\n\n".join(scene["narration"] for scene in package["scenes"]) + "\n")
        scratch = work / ".work"
        scratch.mkdir(exist_ok=True)
        current_stage = "audio_mix"
        phase_started = time.monotonic()
        profile = SIDELPLOT_PROFILE
        _mix_audio(package, scenes, assets, duration, scratch / "final_mix.wav", scratch / "narration.wav")
        if package.get("loop", {}).get("enabled"):
            boundary_delta = _loop_boundary_delta(scratch / "final_mix.wav")
            report["loop_boundary_delta"] = round(boundary_delta, 4)
            if boundary_delta > .25:
                report["warnings"].append("Loop boundary has an audible sample jump; review the final buzz-to-opening transition.")
        report["stages"]["audio_mix"] = "complete"
        report["stage_seconds"]["audio_mix"] = round(time.monotonic() - phase_started, 2)
        if profile.keep_audio_stems:
            stems = work / "audio"
            stems.mkdir(exist_ok=True)
            shutil.copyfile(scratch / "narration.wav", stems / "narration.wav")
            shutil.copyfile(scratch / "final_mix.wav", stems / "final_mix.wav")
        current_stage = "captions"
        captions, caption_source = _caption_events(package, scenes, duration, scratch, profile=profile)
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
        _write_ass(
            captions,
            overlays,
            ass_path,
            emphasis_words=list(package.get("captions", {}).get("emphasis_words", [])),
            profile=profile,
        )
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
        _run(["ffmpeg", "-y", "-v", "error", *video_inputs, "-i", str(scratch / "final_mix.wav"), "-filter_complex", filter_graph, "-map", video_map, "-map", f"{audio_index}:a:0", "-c:v", "libx264", "-preset", profile.video_preset, "-crf", str(profile.video_crf), "-af", profile.target_loudness, "-c:a", "aac", "-b:a", profile.audio_bitrate, "-shortest", "-movflags", "+faststart", str(master)])
        report["stages"]["render"] = "complete"
        report["stage_seconds"]["render"] = round(time.monotonic() - phase_started, 2)
        current_stage = "package"
        if profile.keep_platform_copies:
            for name in ("instagram_reel.mp4", "youtube_short.mp4"):
                shutil.copyfile(master, work / name)
        if profile.keep_preview:
            _run([
                "ffmpeg", "-y", "-v", "error", "-i", str(master), "-vf", f"scale={profile.width // 2}:{profile.height // 2}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
                str(work / "preview.mp4"),
            ])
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
        qa_errors, qa = _quality_report(
            package, scenes, captions, assets, probe, master, duration,
            caption_source=caption_source, profile=profile,
        )
        report["warnings"].extend(qa["warnings"])
        if qa_errors:
            report.update({"status": "FAILED_QA", "qa_errors": qa_errors})
            atomic_write_json(work / "qa_report.json", {"status": "FAILED_QA", **qa})
            raise RuntimeError("QA failed: " + "; ".join(qa_errors))
        report["stage_seconds"]["qa"] = round(time.monotonic() - phase_started, 2)
        outputs = ["master.mp4", "cover.jpg", "cut_review.jpg", "script.txt", "captions.srt", "metadata.json", "asset_manifest.json", "build_report.json", "qa_report.json", "manifest.json", "edl.json", "research_report.json"]
        if profile.keep_platform_copies:
            outputs += ["instagram_reel.mp4", "youtube_short.mp4"]
        if profile.keep_preview:
            outputs.append("preview.mp4")
        if profile.keep_audio_stems:
            outputs += ["audio/narration.wav", "audio/final_mix.wav"]
        report.update({"status": "TEST_ONLY_RENDER" if package.get("test_only") else "READY_FOR_REVIEW", "duration_seconds": probe["duration_seconds"], "media": probe, "qa": "passed", "output_files": sorted(outputs), "tts_characters": sum(len(scene["narration"]) for scene in package["scenes"]), "tts_model": package.get("voice", {}).get("model", "fish-audio/s2.1-pro-free:free"), "elapsed_seconds": round(time.monotonic() - started, 2)})
        atomic_write_json(work / "qa_report.json", {"status": report["status"], **qa, "timeline_duration_seconds": duration, "scene_count": len(scenes), "caption_count": len(captions), "asset_count": len(asset_manifest)})
        atomic_write_json(work / "manifest.json", {"run_id": run_id, "content_id": package["content_id"], "status": report["status"], "package": package["_package_path"], "package_sha256": package_digest})
        atomic_write_json(work / "build_report.json", report)
        shutil.rmtree(scratch, ignore_errors=True)
        _prune_outputs(work)
        return work
    except Exception as error:
        status = "FAILED_QA" if current_stage == "qa" else "FAILED_STAGE"
        report.update({"status": status, "failed_stage": current_stage, "error": str(error), "elapsed_seconds": round(time.monotonic() - started, 2)})
        if status == "FAILED_QA" and not (work / "qa_report.json").exists():
            atomic_write_json(work / "qa_report.json", {"status": status, "errors": [str(error)]})
        atomic_write_json(work / "manifest.json", {"run_id": run_id, "content_id": package["content_id"], "status": status, "failed_stage": current_stage, "package": package["_package_path"], "package_sha256": package_digest, "error": str(error)})
        atomic_write_json(work / "build_report.json", report)
        raise
