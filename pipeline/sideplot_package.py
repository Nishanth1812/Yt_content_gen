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


def validate_package(
    data: Any, package_path: str | Path, *, check_files: bool = True
) -> list[str]:
    """Return all actionable structural errors before any paid or network work."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["package: expected a JSON object"]
    base = Path(package_path).expanduser().resolve().parent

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
            if asset.get("role") == "authentic_source" and not str(asset.get("provenance_note", "")).strip():
                errors.append(f"{prefix}.provenance_note: required for authentic source media")
        elif acquisition == "search":
            queries = asset.get("search_queries")
            allowed = asset.get("preferred_source", [])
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
        if scene.get("visual_asset_id") not in asset_ids:
            errors.append(f"{prefix}.visual_asset_id: unknown asset {scene.get('visual_asset_id')!r}")
        try:
            if float(scene.get("duration_hint", 0)) <= 0:
                raise ValueError
        except (TypeError, ValueError):
            errors.append(f"{prefix}.duration_hint: must be positive")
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
        if scene.get("visual_motion", "static") not in {"static", "slow_zoom", "slow_pan"}:
            errors.append(f"{prefix}.visual_motion: unsupported motion")

    for field in ("captions", "sound_design", "branding", "metadata"):
        if not isinstance(data.get(field), dict):
            errors.append(f"{field}: required object")
    captions = data.get("captions", {})
    if isinstance(captions, dict):
        if captions.get("style", "sideplot_default") != "sideplot_default":
            errors.append("captions.style: only sideplot_default is supported")
        try:
            words = int(captions.get("max_words", 5))
            if not 3 <= words <= 7:
                raise ValueError
        except (TypeError, ValueError):
            errors.append("captions.max_words: must be between 3 and 7")

    sound = data.get("sound_design", {})
    if isinstance(sound, dict):
        for kind in ("source_events", "silence_events"):
            events = sound.get(kind, [])
            if not isinstance(events, list):
                errors.append(f"sound_design.{kind}: expected a list")
                continue
            for index, event in enumerate(events):
                prefix = f"sound_design.{kind}[{index}]"
                try:
                    start, end = float(event["start"]), float(event["end"])
                    if start < 0 or end <= start:
                        raise ValueError
                except (TypeError, ValueError, KeyError):
                    errors.append(f"{prefix}: start/end must be a positive, ordered pair")
                if kind == "source_events" and event.get("asset_id") not in asset_ids:
                    errors.append(f"{prefix}.asset_id: unknown asset {event.get('asset_id')!r}")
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
