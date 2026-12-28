"""Validation and path resolution for the Sideplot JSON production contract."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


PLATFORMS = {"instagram_reels", "youtube_shorts"}
ASSET_TYPES = {"video", "image", "audio"}
ACQUISITIONS = {"supplied", "direct_url", "search"}
ROLES = {"authentic_source", "illustrative", "graphic", "music", "ambience"}
TOP_LEVEL = {"schema_version", "content_id", "series", "topic", "platforms", "target_duration", "format", "hook", "scenes", "assets", "captions", "sound_design", "branding", "metadata", "cover", "loop", "test_only", "sources", "voice", "intent"}


def validate_package(
    data: Any, package_path: str | Path, *, check_files: bool = True
) -> list[str]:
    """Return all actionable structural errors before any paid or network work."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["package: expected a JSON object"]
    base = Path(package_path).expanduser().resolve().parent
    for key in sorted(set(data) - TOP_LEVEL):
        errors.append(f"{key}: unknown field in schema version 1")

    def required(key: str, expected: type) -> Any:
        value = data.get(key)
        if not isinstance(value, expected) or (expected is str and not value.strip()):
            errors.append(f"{key}: required {expected.__name__}")
            return None
        return value

    if data.get("schema_version") != 1:
        errors.append("schema_version: expected 1")
    required("content_id", str)
    required("series", str)
    required("topic", str)
    platforms = required("platforms", list)
    if platforms is not None:
        if not platforms or any(p not in PLATFORMS for p in platforms):
            errors.append("platforms: choose instagram_reels and/or youtube_shorts")
    try:
        duration = float(data.get("target_duration"))
        if not 15 <= duration <= 60:
            errors.append("target_duration: must be between 15 and 60 seconds")
    except (TypeError, ValueError):
        errors.append("target_duration: required number between 15 and 60")

    fmt = data.get("format")
    if not isinstance(fmt, dict) or fmt.get("resolution") != "1080x1920" or fmt.get("fps") != 30:
        errors.append("format: Sideplot requires resolution 1080x1920 and fps 30")

    assets = data.get("assets")
    if not isinstance(assets, list) or not assets:
        errors.append("assets: expected a non-empty list")
        assets = []
    asset_ids: set[str] = set()
    for index, asset in enumerate(assets):
        prefix = f"assets[{index}]"
        if not isinstance(asset, dict):
            errors.append(f"{prefix}: expected an object")
            continue
        asset_id = str(asset.get("id", "")).strip()
        if not asset_id or asset_id in asset_ids:
            errors.append(f"{prefix}.id: required and unique")
        asset_ids.add(asset_id)
        if asset.get("type") not in ASSET_TYPES:
            errors.append(f"{prefix}.type: expected video, image, or audio")
        if asset.get("acquisition") not in ACQUISITIONS:
            errors.append(f"{prefix}.acquisition: expected supplied, direct_url, or search")
        if asset.get("role") not in ROLES:
            errors.append(f"{prefix}.role: unsupported asset role")
        if not str(asset.get("license", "")).strip():
            errors.append(f"{prefix}.license: required; use 'unknown' when not documented")
        if asset.get("role") == "authentic_source" and not str(asset.get("provenance_note", "")).strip():
            errors.append(f"{prefix}.provenance_note: required for authentic source media")
        acquisition = asset.get("acquisition")
        if acquisition == "supplied":
            raw = str(asset.get("path", "")).strip()
            if not raw:
                errors.append(f"{prefix}.path: required for supplied assets")
            else:
                resolved = (base / raw).resolve()
                if not resolved.is_relative_to(base):
                    errors.append(f"{prefix}.path: escapes the package directory")
                elif check_files and not resolved.is_file():
                    errors.append(f"{prefix}.path: file does not exist: {raw}")
                else:
                    asset["resolved_path"] = str(resolved)
        elif acquisition == "direct_url":
            parsed = urlparse(str(asset.get("source_url", "")))
            if parsed.scheme != "https" or not parsed.hostname:
                errors.append(f"{prefix}.source_url: must be an HTTPS URL")
            elif parsed.username or parsed.password:
                errors.append(f"{prefix}.source_url: embedded credentials are not allowed")
            if asset.get("role") == "authentic_source" and not str(asset.get("provenance_note", "")).strip():
                errors.append(f"{prefix}.provenance_note: required for authentic source media")
        elif acquisition == "search":
            queries = asset.get("search_queries")
            allowed = asset.get("preferred_source", [])
            if asset.get("type") != "video":
                errors.append(f"{prefix}.type: automatic Pexels search currently supports video assets")
            if not isinstance(queries, list) or not any(str(q).strip() for q in queries):
                errors.append(f"{prefix}.search_queries: required for search assets")
            if not isinstance(allowed, list) or "licensed_stock" not in allowed:
                errors.append(f"{prefix}.preferred_source: search assets must permit licensed_stock")
            if asset.get("role") == "authentic_source":
                errors.append(f"{prefix}.role: authentic_source cannot use stock search")

    scenes = data.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        errors.append("scenes: expected a non-empty list")
        scenes = []
    scene_ids: set[str] = set()
    for index, scene in enumerate(scenes):
        prefix = f"scenes[{index}]"
        if not isinstance(scene, dict):
            errors.append(f"{prefix}: expected an object")
            continue
        scene_id = str(scene.get("id", "")).strip()
        if not scene_id or scene_id in scene_ids:
            errors.append(f"{prefix}.id: required and unique")
        scene_ids.add(scene_id)
        if not str(scene.get("narration", "")).strip():
            errors.append(f"{prefix}.narration: required")
        visual = next((asset for asset in assets if isinstance(asset, dict) and asset.get("id") == scene.get("visual_asset_id")), None)
        if visual is None:
            errors.append(f"{prefix}.visual_asset_id: unknown asset {scene.get('visual_asset_id')!r}")
        elif visual.get("type") not in {"video", "image"}:
            errors.append(f"{prefix}.visual_asset_id: scene visual must be an image or video")
        try:
            if float(scene.get("duration_hint", 0)) <= 0:
                raise ValueError
        except (TypeError, ValueError):
            errors.append(f"{prefix}.duration_hint: must be positive")
        try:
            if float(scene.get("hold_after", 0)) < 0:
                raise ValueError
        except (TypeError, ValueError):
            errors.append(f"{prefix}.hold_after: must be zero or positive")
        try:
            has_hold = float(scene.get("hold_after", 0) or 0) > 0
        except (TypeError, ValueError):
            has_hold = False
        if scene.get("end") is not None and has_hold:
            errors.append(f"{prefix}: use either a fixed end or hold_after, not both")
        try:
            start, end = scene.get("start"), scene.get("end")
            if (start is None) != (end is None):
                raise ValueError
            if start is not None and (float(start) < 0 or float(end) <= float(start)):
                raise ValueError
        except (TypeError, ValueError):
            errors.append(f"{prefix}: start/end must be a positive, ordered pair")
        if scene.get("transition", "cut") not in {"cut", "fade"}:
            errors.append(f"{prefix}.transition: expected cut or fade")
        if scene.get("visual_motion", "slow_zoom") not in {"static", "slow_zoom", "slow_pan"}:
            errors.append(f"{prefix}.visual_motion: unsupported motion")
        overlays = scene.get("overlays", [])
        if not isinstance(overlays, list):
            errors.append(f"{prefix}.overlays: expected a list")
        else:
            for n, overlay in enumerate(overlays):
                try:
                    if not str(overlay.get("text", "")).strip() or float(overlay.get("start", 0)) < 0 or float(overlay.get("end", 0)) <= float(overlay.get("start", 0)):
                        raise ValueError
                except (AttributeError, TypeError, ValueError):
                    errors.append(f"{prefix}.overlays[{n}]: require text and positive start/end times")
                if isinstance(overlay, dict) and overlay.get("position", "center") not in {"top", "center", "bottom"}:
                    errors.append(f"{prefix}.overlays[{n}].position: expected top, center, or bottom")

    hook = data.get("hook")
    if hook is not None:
        if not isinstance(hook, dict):
            errors.append("hook: expected an object")
        elif scenes and isinstance(scenes[0], dict):
            if hook.get("narration") and hook["narration"] != scenes[0].get("narration"):
                errors.append("hook.narration: must match the first scene narration")
            if hook.get("audio_asset") and hook["audio_asset"] not in asset_ids:
                errors.append(f"hook.audio_asset: unknown asset {hook['audio_asset']!r}")
            elif hook.get("audio_asset"):
                hook_asset = next((asset for asset in assets if isinstance(asset, dict) and asset.get("id") == hook["audio_asset"]), None)
                if hook_asset and hook_asset.get("type") != "audio":
                    errors.append("hook.audio_asset: must reference an audio asset")

    for field in ("captions", "sound_design", "branding", "metadata"):
        if not isinstance(data.get(field), dict):
            errors.append(f"{field}: required object")
    brand = data.get("branding", {})
    if isinstance(brand, dict) and brand.get("logo_position", "top_left") not in {"top_left", "bottom_right"}:
        errors.append("branding.logo_position: expected top_left or bottom_right")
    if isinstance(brand, dict) and brand.get("logo"):
        logo = (base / str(brand["logo"])).resolve()
        if not logo.is_relative_to(base):
            errors.append("branding.logo: path escapes the package directory")
        elif check_files and not logo.is_file():
            errors.append(f"branding.logo: file does not exist: {brand['logo']}")
        else:
            brand["resolved_logo"] = str(logo)
    voice = data.get("voice", {})
    if voice and not isinstance(voice, dict):
        errors.append("voice: expected an object")
    elif isinstance(voice, dict) and voice.get("reference_audio"):
        reference = (base / str(voice["reference_audio"])).resolve()
        if not reference.is_relative_to(base):
            errors.append("voice.reference_audio: path escapes the package directory")
        elif check_files and not reference.is_file():
            errors.append(f"voice.reference_audio: file does not exist: {voice['reference_audio']}")
        else:
            voice["resolved_reference_audio"] = str(reference)
    captions = data.get("captions", {})
    if isinstance(captions, dict):
        if captions.get("style", "sideplot_default") != "sideplot_default":
            errors.append("captions.style: only sideplot_default is supported")
        if captions.get("timing", "scribe") not in {"scribe", "narration", "file"}:
            errors.append("captions.timing: expected scribe, narration, or file")
        if captions.get("timing") == "file" and not captions.get("word_timing_file"):
            errors.append("captions.timing: 'file' requires captions.word_timing_file")
        try:
            words = int(captions.get("max_words", 5))
            if not 3 <= words <= 7:
                raise ValueError
        except (TypeError, ValueError):
            errors.append("captions.max_words: must be between 3 and 7")
        emphasis = captions.get("emphasis_words", [])
        if not isinstance(emphasis, list) or any(not isinstance(word, str) for word in emphasis):
            errors.append("captions.emphasis_words: expected a list of words")
        elif len(emphasis) > 8:
            errors.append("captions.emphasis_words: at most 8 words")
        if captions.get("word_timing_file"):
            timing_path = (base / str(captions["word_timing_file"])).resolve()
            if not timing_path.is_relative_to(base):
                errors.append("captions.word_timing_file: path escapes the package directory")
            elif check_files and not timing_path.is_file():
                errors.append(f"captions.word_timing_file: file does not exist: {captions['word_timing_file']}")

    sound = data.get("sound_design", {})
    if isinstance(sound, dict):
        if sound.get("room_tone") and not sound.get("ambience_asset_id"):
            errors.append("sound_design.room_tone: supply ambience_asset_id when room_tone is enabled")
        for kind in ("source_events", "silence_events"):
            events = sound.get(kind, [])
            if not isinstance(events, list):
                errors.append(f"sound_design.{kind}: expected a list")
                continue
            for index, event in enumerate(events):
                prefix = f"sound_design.{kind}[{index}]"
                if event.get("scene_id"):
                    try:
                        if event["scene_id"] not in scene_ids or float(event.get("offset_start", 0)) < 0 or float(event["offset_end"]) <= float(event.get("offset_start", 0)):
                            raise ValueError
                    except (TypeError, ValueError, KeyError):
                        errors.append(f"{prefix}: scene_id must exist and offset_start/offset_end must be positive and ordered")
                else:
                    try:
                        start, end = float(event["start"]), float(event["end"])
                        if start < 0 or end <= start:
                            raise ValueError
                        if end > (float(data.get("target_duration")) if isinstance(data.get("target_duration"), (int, float)) else 30):
                            errors.append(f"{prefix}.end: exceeds target_duration")
                    except (TypeError, ValueError, KeyError):
                        errors.append(f"{prefix}: start/end must be a positive, ordered pair")
                if kind == "source_events" and event.get("asset_id") not in asset_ids:
                    errors.append(f"{prefix}.asset_id: unknown asset {event.get('asset_id')!r}")
                elif kind == "source_events":
                    source_asset = next((asset for asset in assets if isinstance(asset, dict) and asset.get("id") == event.get("asset_id")), None)
                    if source_asset and source_asset.get("type") != "audio":
                        errors.append(f"{prefix}.asset_id: source event asset must be audio")
        for field in ("music_asset_id", "ambience_asset_id"):
            asset_id = sound.get(field)
            if asset_id:
                selected = next((asset for asset in assets if isinstance(asset, dict) and asset.get("id") == asset_id), None)
                if selected is None or selected.get("type") != "audio":
                    errors.append(f"sound_design.{field}: must reference an audio asset")
    loop = data.get("loop", {})
    if loop and not isinstance(loop, dict):
        errors.append("loop: expected an object")
    elif isinstance(loop, dict) and loop.get("enabled"):
        if loop.get("method", "audio_match") != "audio_match":
            errors.append("loop.method: only audio_match is supported")
        source_events = (data.get("sound_design") or {}).get("source_events", [])
        repeated = [event for event in source_events if isinstance(event, dict) and event.get("loop")]
        try:
            first_scene_id = scenes[0].get("id") if scenes and isinstance(scenes[0], dict) else None
            begins_at_zero = float(repeated[0].get("start", -1)) == 0 if repeated and not repeated[0].get("scene_id") else bool(repeated and repeated[0].get("scene_id") == first_scene_id and float(repeated[0].get("offset_start", 0)) == 0)
            valid_loop = len(repeated) >= 2 and repeated[0].get("asset_id") == repeated[-1].get("asset_id") and begins_at_zero
        except (TypeError, ValueError):
            valid_loop = False
        if not valid_loop:
            errors.append("loop: declare matching source_events at the opening and ending with loop=true")
    # `intent` is optional so older, hand-authored packages keep working. When
    # present it must declare a real boolean: the runner forwards this value to
    # metadata.json and the upload relies on it for the fiction disclosure, so
    # a string or a truthy object could silently drop a mandatory label.
    if "intent" in data:
        intent = data["intent"]
        if not isinstance(intent, dict):
            errors.append("intent: expected an object")
        elif "fiction" not in intent or not isinstance(intent["fiction"], bool):
            errors.append("intent.fiction: required boolean")
    metadata = data.get("metadata", {})
    if isinstance(metadata, dict):
        requested_metadata = {
            "youtube_shorts": ("youtube_title", "youtube_description"),
            "instagram_reels": ("instagram_caption", "instagram_alt_text"),
        }
        for platform in platforms or []:
            for key in requested_metadata.get(platform, ()):
                if not str(metadata.get(key, "")).strip():
                    errors.append(f"metadata.{key}: required when {platform} is requested")
    if "test_only" in data and not isinstance(data["test_only"], bool):
        errors.append("test_only: expected true or false")
    return errors


def load_package(path: str | Path, *, check_files: bool = True) -> dict[str, Any]:
    package_path = Path(path).expanduser().resolve()
    try:
        data = json.loads(package_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Could not read production package {package_path}: {error}") from error
    errors = validate_package(data, package_path, check_files=check_files)
    if errors:
        raise ValueError("Invalid Sideplot package:\n- " + "\n- ".join(errors))
    data["_package_path"] = str(package_path)
    return data
