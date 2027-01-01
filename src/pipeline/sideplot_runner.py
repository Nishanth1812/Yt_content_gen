"""Run a validated Sideplot package through narration, edit, render, and QA."""

from __future__ import annotations

import hashlib
import dataclasses
import json
import math
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from core.run_lock import run_lock
from core.config import (
    SIDELPLOT_PROFILE,
    SIDEPLOT_DEFAULT_TTS_PROVIDER,
    SIDEPLOT_TTS_PROVIDERS,
    SideplotProfile,
    sideplot_tts_provider,
)
from pipeline.artifacts import atomic_write_json, atomic_write_text, file_hash, slugify
from pipeline.qa.gates import QaReport
from pipeline.run_state import RunState, StaleOperationError, inputs_fingerprint
from pipeline.stage_executor import execute_stage, execute_stages_parallel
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
from pipeline.sideplot_planner import short_hook


# Bump when output-affecting code constants or algorithms change.
SIDEPLOT_RUN_STATE_VERSION = 1


#: The whole-script ElevenLabs take is the only paid narration request, so one
#: narrator identity serves every scene. New packages use the user-selected Lily
#: voice on eleven_v3, whose supported inline directives carry the story's tone;
#: the voice settings then stay fixed. Legacy/non-v3 models get no bracketed
#: markup at all (Flash would read it aloud) and keep the older story-based
#: stability leaning *and* the pre-change service defaults, so their paid cache
#: entries resolve identically. The profile split itself lives in the TTS
#: module, keyed on the resolved model, not in this per-story leaning table.
_DELIVERY_STABILITY = {
    "calm": 0.45,
    "neutral": 0.45,
    "restrained": 0.45,
    "hushed": 0.56,
    "quiet": 0.56,
    "whisper": 0.56,
    "whispering": 0.56,
    "flat": 0.58,
    "chilling": 0.58,
    "final": 0.58,
    "uneasy": 0.38,
    "dread": 0.38,
    "tense": 0.38,
    "quickening": 0.34,
    "urgent": 0.34,
}
#: The channel brief caps a finished video at under 25s. The render profile's
#: 30s ceiling is a hard safety limit, not the editorial target: a CTA hold is
#: only granted when the whole edit, hold included, still fits the brief.
_CHANNEL_DURATION_CEILING_SECONDS = 25.0
#: Hold the final shot about two seconds after the payoff so a clear, readable
#: on-screen invitation can land. It never sits on narration and is skipped
#: entirely when the edit cannot fit it (loops, test renders, opt-outs, edits
#: already at the ceiling).
_CTA_HOLD_SECONDS = 2.0
#: Clean hold on the payoff visual when no sign-off card is shown.
_PAYOFF_HOLD_SECONDS = 1.0
_CTA_LEAD_SECONDS = 0.12
_CTA_MIN_SECONDS = 1.8
#: Target minimum narration slice. A slice shorter than this reads as a stutter
#: at a cut, but the floor is a preference, not a guarantee: when the whole take
#: is shorter than the slice count x 600ms, the real duration is shared
#: proportionally rather than padded with silence or dropping a line.
_MIN_NARRATION_SLICE_MS = 600
#: Safe-area geometry on the 1080x1920 reference master. The hook starts at or
#: below the top line and the sign-off ends at or above the bottom line; both
#: margins are scaled with frame height in ``_write_ass``.
_SAFE_TOP_Y = 250
_SAFE_BOTTOM_Y = 1250
_REFERENCE_HEIGHT = 1920


def _ffconcat_quote(path: Path) -> str:
    return "'" + path.as_posix().replace("'", "'\\''") + "'"


#: Delivery colour tags: limited-range bt709 yuv420p (earlier masters shipped yuvj420p full-range bt470bg).
_BT709_TAGS = ("-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv")
_BT709_FILTER = (
    "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
    "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
)


def _filter_path(path: Path) -> str:
    return path.as_posix().replace("\\", "\\\\").replace(":", r"\:").replace("'", r"\'")


def _asset_source_inputs(package: dict[str, Any]) -> list[dict[str, Any]]:
    """Fingerprint local sources with streaming SHA-256, regardless of size."""
    sources = []
    for asset in package.get("assets", []):
        record = {key: asset.get(key) for key in ("id", "type", "acquisition", "license", "author", "provider")}
        if asset.get("acquisition") == "supplied":
            path = Path(asset["resolved_path"]).resolve()
            stat = path.stat()
            record.update(path=str(path), size=stat.st_size)
            record["sha256"] = file_hash(path, chunk_size=1024 * 1024)
        else:
            raw = {key: asset.get(key) for key in ("source_url", "search_queries", "type", "acquisition")}
            record["cache_key"] = hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()
            for key in ("source_url", "page_url", "author_url"):
                if asset.get(key):
                    record[key] = _manifest_url(str(asset[key]))
        sources.append(record)
    return sources


def _verify_legacy_asset_evidence(work: Path, package: dict[str, Any]) -> None:
    """Refuse migration when the old run cannot prove its asset sources."""
    assets = package.get("assets", [])
    if not assets:
        return
    try:
        records = json.loads((work / "asset_manifest.json").read_text(encoding="utf-8"))["assets"]
        by_id = {record["id"]: record for record in records}
        for asset in assets:
            record = by_id[asset["id"]]
            source = Path(asset["resolved_path"] if asset.get("acquisition") == "supplied" else record["path"])
            if not source.is_file() or file_hash(source) != record["sha256"]:
                raise ValueError("source changed")
    except (OSError, KeyError, TypeError, ValueError) as error:
        raise ValueError("Cannot resume legacy run: asset source evidence is missing or unverifiable") from error


def _sideplot_stage_inputs(package: dict[str, Any], provider: str) -> dict[str, dict[str, Any]]:
    """Output inputs only; credentials and request timeouts are excluded."""
    voice = package.get("voice", {})
    narration = {"version": SIDEPLOT_RUN_STATE_VERSION, "provider": provider, "voice": voice,
                 "scenes": package.get("scenes", [])}
    if provider == "openrouter":
        from pipeline.audio.openrouter_tts import OpenRouterTTSConfig
        config = OpenRouterTTSConfig.from_env()
        reference = _reference_audio(package, config.reference_audio)
        reference_path = Path(reference) if reference else None
        narration.update(model=voice.get("model", config.model), voice_id=voice.get("voice", config.voice),
                         response_format=config.response_format, reference_text=voice.get("reference_text", config.reference_text),
                         reference_sha256=file_hash(reference_path) if reference_path and reference_path.is_file() else "")
    elif provider == "elevenlabs":
        config = _elevenlabs_config(package)
        narration["settings"] = {name: getattr(config, name) for name in (
            "voice_id", "model", "output_format", "stability", "similarity_boost", "use_speaker_boost",
            "language_code", "apply_text_normalization", "seed")}
    stage_values = {
        "assets": {"version": SIDEPLOT_RUN_STATE_VERSION, "sources": _asset_source_inputs(package)},
        "narration": narration,
        "audio": {"version": SIDEPLOT_RUN_STATE_VERSION, "sound_design": package.get("sound_design", {}), "loop": package.get("loop", {}),
                  "hook": package.get("hook", {}), "cta": package.get("cta", {}), "scenes": package.get("scenes", []),
                  "target_duration": package.get("target_duration"), "max_duration_seconds": SIDELPLOT_PROFILE.max_duration_seconds},
        "visuals": {"version": SIDEPLOT_RUN_STATE_VERSION, "scenes": package.get("scenes", []), "format": package.get("format", {}), "profile": repr(SIDELPLOT_PROFILE)},
        "render": {"version": SIDEPLOT_RUN_STATE_VERSION, "captions": package.get("captions", {}), "branding": package.get("branding", {}),
                   "hook": package.get("hook", {}), "cta": package.get("cta", {}), "cover": package.get("cover", {}),
                   "profile": repr(SIDELPLOT_PROFILE)},
    }

    logo = package.get("branding", {}).get("resolved_logo")
    timing = package.get("captions", {}).get("word_timing_file")
    for label, path in (("logo", Path(logo) if logo else None),
                        ("timing", Path(package.get("_package_path", ".")).parent / timing if timing else None)):
        if path and path.is_file():
            stage_values["render"][label + "_sha256"] = file_hash(path)
    return {name: {"digest": inputs_fingerprint(values)} for name, values in stage_values.items()}


_ASSET_CACHE_LOCKS: dict[str, threading.Lock] = {}
_ASSET_CACHE_LOCKS_GUARD = threading.Lock()


def _asset_cache_key(asset: Mapping[str, Any]) -> str:
    """Stable cache identity for a remote asset (source, queries, type, acquisition)."""
    raw = {k: asset.get(k) for k in ("source_url", "search_queries", "type", "acquisition")}
    return hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()


def _cache_lock_for(cache_key: str) -> threading.Lock:
    """One lock per cache key so two workers cannot write the same cache/partial file."""
    with _ASSET_CACHE_LOCKS_GUARD:
        lock = _ASSET_CACHE_LOCKS.get(cache_key)
        if lock is None:
            lock = threading.Lock()
            _ASSET_CACHE_LOCKS[cache_key] = lock
        return lock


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

    # Collapse remote assets that share a cache key before the pool starts, so
    # two ids never download or write the same cache/partial file at once.
    unique_assets: list[dict[str, Any]] = []
    aliases: dict[str, list[dict[str, Any]]] = {}
    seen_keys: dict[str, str] = {}
    for asset in assets:
        if asset.get("acquisition") == "supplied":
            unique_assets.append(asset)
            continue
        cache_key = _asset_cache_key(asset)
        owner = seen_keys.get(cache_key)
        if owner is None:
            seen_keys[cache_key] = asset["id"]
            unique_assets.append(asset)
            aliases[asset["id"]] = []
        else:
            aliases.setdefault(owner, []).append(asset)

    def acquire_asset(asset: dict[str, Any]) -> tuple[str, Path, dict[str, Any]]:
        asset_id = asset["id"]
        cached_media = None
        cached_hash = None
        cache_key = None
        sidecar = None
        if asset["acquisition"] == "supplied":
            path = Path(asset["resolved_path"])
            lock = None
        else:
            cache_key = _asset_cache_key(asset)
            suffix = Path(urllib.parse.urlparse(str(asset.get("source_url", ""))).path).suffix.lower()
            extensions = {"video": {".mp4", ".mov", ".webm"}, "audio": {".wav", ".mp3", ".m4a", ".aac", ".ogg"}, "image": {".jpg", ".jpeg", ".png", ".webp"}}[asset["type"]]
            suffix = suffix if suffix in extensions else {"video": ".mp4", "audio": ".wav", "image": ".jpg"}[asset["type"]]
            path = (cache_dir or work / "asset_cache") / f"{cache_key}{suffix}"
            sidecar = path.with_suffix(path.suffix + ".json")
            lock = _cache_lock_for(cache_key)

        def _acquire_remote() -> None:
            nonlocal cached_media, cached_hash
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

        if lock is not None:
            with lock:
                _acquire_remote()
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
            payload = {"acquisition_record": asset.get("acquisition_record", {}), "media": media, "sha256": file_hash(path)}
            if lock is not None:
                with lock:
                    atomic_write_json(sidecar, payload)
            else:
                atomic_write_json(sidecar, payload)
        resolved[asset_id] = path
        record = {**{k: asset.get(k) for k in ("id", "type", "role", "license", "author", "provenance_note", "source_url", "page_url", "author_url", "provider")}, **asset.get("acquisition_record", {})}
        source_url = record.get("source_url") or asset.get("source_url")
        if source_url:
            record["source_url"] = _manifest_url(str(source_url))
        return asset_id, path, {**record, "path": str(path), "sha256": file_hash(path), **media}

    from core.config import PipelineConfig

    workers = max(1, min(4, int(getattr(PipelineConfig, "asset_download_workers", 4) or 4)))
    acquired: dict[str, tuple[Path, dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=workers) as executor:
        for asset_id, path, record in executor.map(acquire_asset, unique_assets):
            resolved[asset_id] = path
            acquired[asset_id] = (path, record)
            manifest.append(record)
    for owner_id, extras in aliases.items():
        path, owner_record = acquired[owner_id]
        for asset in extras:
            resolved[asset["id"]] = path
            record = {**{k: asset.get(k) for k in ("id", "type", "role", "license", "author", "provenance_note", "source_url", "page_url", "author_url", "provider")}, **{k: owner_record.get(k) for k in ("provider", "source_url", "author", "author_url", "license") if owner_record.get(k)}}
            source_url = record.get("source_url") or asset.get("source_url")
            if source_url:
                record["source_url"] = _manifest_url(str(source_url))
            media = {k: owner_record[k] for k in owner_record if k not in record and k not in {"id", "path", "sha256"}}
            manifest.append({**record, "path": str(path), "sha256": owner_record["sha256"], **media})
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


def _tts_input(model: str, package: dict[str, Any], text: str, style_tag: str, emotion: str | None) -> str:
    """Keep Fish-only direction tags away from TTS models that do not support them."""
    if not str(model).startswith("fish-audio/"):
        return text
    if emotion is not None:
        return f"[{emotion}] {_add_prosody(text)}"
    return _delivery_script(package, text, style_tag)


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


#: ElevenLabs v3 directives for the user-selected rising-tension take, anchored
#: to the story's own beat purposes so delivery follows the script's arc. These
#: are inline v3 markup and are never sent to any other model or provider.
_V3_BEAT_TAGS: dict[str, tuple[str, ...]] = {
    "hook": ("dramatic", "tense"),
    "setup": (),
    "escalation": ("emphasis",),
    "turn": ("emphasis",),
    "reveal": ("dramatic pause",),
    "reframe": (),
    "payoff": ("dramatic pause",),
}


def _v3_delivery_tags(package: dict[str, Any]) -> list[str]:
    """Directives this story *would* use, in beat order, with overrides honoured.

    This describes the beat map only. Run reports use :func:`_submitted_directives`
    instead, because the text actually sent can be untagged (a substituted
    script, disabled tags or a non-v3 model) even when this map is populated.
    """
    explicit = (package.get("voice") or {}).get("tags")
    if isinstance(explicit, str):
        explicit = [explicit]
    if explicit is not None:
        if not isinstance(explicit, (list, tuple)):
            return []
        return [str(tag).strip() for tag in explicit if str(tag).strip()]
    tags: list[str] = []
    for scene in package.get("scenes", []):
        for tag in _V3_BEAT_TAGS.get(str(scene.get("purpose", "")).casefold(), ()):
            if tag not in tags:
                tags.append(tag)
    return tags


def _submitted_directives(package: dict[str, Any], narrator: Any) -> list[str]:
    """The exact v3 directives in the text this package sends to ElevenLabs.

    Provenance must describe what was actually submitted, not a set inferred
    from beat purposes: the submitted script is rebuilt the same way
    :func:`_generate_narration` builds it, and non-v3 models are reported with
    no directives at all. This keeps per-beat controls honest.
    """
    from pipeline.audio.elevenlabs_tts import supports_emotion_tags

    if not supports_emotion_tags(narrator.model):
        return []
    script = " ".join(str(scene.get("narration", "")) for scene in package.get("scenes", []))
    return re.findall(r"\[[^\[\]]+\]", _elevenlabs_spoken_text(package, script, narrator))


def _elevenlabs_spoken_text(package: dict[str, Any], script: str, config: Any) -> str:
    """The exact text sent to ElevenLabs, carrying v3 directives only when supported.

    Captions, ``script.txt`` and word-timing stay on the clean scene narration.
    Only this request string is tagged; the provider hashes this same string
    into both the cache key and the cache metadata, so a tagged take can never
    be confused with an untagged one or with the caption script.
    """
    from pipeline.audio.elevenlabs_tts import (
        format_emotion_tags,
        supports_emotion_tags,
        with_emotion_tags,
    )

    plain = _add_prosody(script)
    if not supports_emotion_tags(config.model):
        return plain

    explicit = (package.get("voice") or {}).get("tags")
    if explicit is not None:
        # An explicit package/operator list is a flat prefix, mirroring the A/B
        # sample's submitted text. An empty list (or any non-list) disables tags.
        if isinstance(explicit, str):
            explicit = [explicit]
        return with_emotion_tags(plain, config.model, explicit)

    scenes = package.get("scenes", [])
    if " ".join(str(scene.get("narration", "")) for scene in scenes) != script:
        # No reliable beat map for a substituted script: keep the clean prose.
        return plain
    used: set[str] = set()
    parts: list[str] = []
    for scene in scenes:
        candidates = _V3_BEAT_TAGS.get(str(scene.get("purpose", "")).casefold(), ())
        fresh = [tag for tag in candidates if tag not in used]
        used.update(fresh)
        narration = _add_prosody(str(scene.get("narration", "")))
        parts.append(f"{format_emotion_tags(fresh)} {narration}" if fresh else narration)
    return " ".join(parts) if parts else plain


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


def _narration_provider(package: dict[str, Any]) -> str:
    """Narration provider for this package.

    ``SIDEPLOT_TTS_PROVIDER`` is the operator switch; otherwise the package's
    own ``voice.provider`` wins, and new packages default to ElevenLabs.
    """
    requested = sideplot_tts_provider()
    if requested:
        return requested
    configured = str((package.get("voice") or {}).get("provider") or "").strip().lower()
    if configured and configured not in SIDEPLOT_TTS_PROVIDERS:
        raise ValueError(
            f"voice.provider={configured!r} is not supported; "
            f"use one of {', '.join(SIDEPLOT_TTS_PROVIDERS)}"
        )
    return configured or SIDEPLOT_DEFAULT_TTS_PROVIDER


def _narration_model(package: dict[str, Any], provider: str) -> str:
    """The model the selected provider will request, for run reports."""
    voice = package.get("voice") or {}
    explicit = str(voice.get("model") or "").strip()
    package_provider = str(voice.get("provider") or "").strip().lower()
    if explicit and (not package_provider or package_provider == provider):
        return explicit
    if provider == "elevenlabs":
        from pipeline.audio.elevenlabs_tts import ElevenLabsTTSConfig

        # The report must name the model the Sideplot route really requests,
        # not the generic provider default used by brief/other callers.
        return ElevenLabsTTSConfig.for_sideplot_narration().model
    if provider == "openrouter":
        from pipeline.audio.openrouter_tts import OpenRouterTTSConfig

        return OpenRouterTTSConfig.from_env().model
    return ""


def _delivery_stability(package: dict[str, Any]) -> float:
    """The stability for this story's single whole-script narrator take.

    The dominant scene emotion decides the leaning (the most frequent word
    wins, ties go to the steadier delivery) so one early or late line cannot
    re-roll the whole performance. It stays within one narrator identity and is
    a documented ElevenLabs voice setting, not a claim about measured emotion.
    """
    from pipeline.audio.elevenlabs_tts import LEGACY_NARRATOR_STABILITY

    counts: Counter[str] = Counter()
    for scene in package.get("scenes", []):
        counts.update(re.findall(r"[a-z]+", str(scene.get("emotion", "")).casefold()))
    style_words = re.findall(
        r"[a-z]+", str((package.get("voice") or {}).get("style", "")).casefold()
    )
    ranked = sorted(
        counts,
        key=lambda token: (counts[token], _DELIVERY_STABILITY.get(token, 0.0)),
        reverse=True,
    )
    for word in [*ranked, *style_words]:
        if word in _DELIVERY_STABILITY:
            return _DELIVERY_STABILITY[word]
    # Neutral fallback for a legacy/non-v3 narrator; v3 packages never reach
    # this path (their stability comes from the fixed Lily profile).
    return LEGACY_NARRATOR_STABILITY


def _configured_number(value: Any, cast: Any) -> float | int | None:
    """Parse an explicit package setting, or None when it is absent/invalid."""
    if value is None or value == "":
        return None
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


def _configured_bool(value: Any) -> bool | None:
    """Parse an explicit package boolean, or None when it is absent/invalid."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    return None


def _elevenlabs_config(package: dict[str, Any]) -> Any:
    """The one narrator config used for synthesis and for the run report."""
    from pipeline.audio.elevenlabs_tts import (
        ElevenLabsTTSConfig,
        supports_emotion_tags,
    )

    voice = package.get("voice") or {}
    overrides = {
        field: str(voice[field]).strip()
        for field in ("voice_id", "model", "output_format")
        if isinstance(voice.get(field), str) and str(voice[field]).strip()
    }
    # v3 carries story tone in supported inline directives, so the user-selected
    # Lily settings stay fixed. Legacy/non-v3 models keep the older story-based
    # stability leaning, which is their only supported expressive control; the
    # remaining defaults are selected by the resolved model inside the TTS
    # config so their cache keys stay identical to the pre-change request.
    resolved_model = ElevenLabsTTSConfig.for_sideplot_narration(**overrides).model
    story_stability = (
        None if supports_emotion_tags(resolved_model) else _delivery_stability(package)
    )
    return ElevenLabsTTSConfig.for_sideplot_narration(
        **overrides,
        stability=_configured_number(voice.get("stability"), float),
        story_stability=story_stability,
        similarity_boost=_configured_number(voice.get("similarity_boost"), float),
        use_speaker_boost=_configured_bool(voice.get("use_speaker_boost")),
        seed=_configured_number(voice.get("seed"), int),
    )


def _generate_narration(package: dict[str, Any], destination: Path, *, force: bool) -> tuple[list[tuple[Path, float]], int]:
    scenes = package["scenes"]
    provider = _narration_provider(package)
    # Keep paid ElevenLabs to one request; other providers default to one
    # continuous take, with per-scene synthesis as an explicit opt-in.
    if provider == "elevenlabs" or package.get("voice", {}).get("single_take", True):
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


def _elevenlabs_segment(text: str, destination: Path, package: dict[str, Any]) -> tuple[Path, float, bool]:
    """One ElevenLabs request, cached in the provider's shared narration cache.

    ``force`` deliberately does not reach this path: a re-render must reuse the
    paid narration instead of buying it again. v3 gets bracketed delivery
    directives at story beats; every other model gets plain prose only, so
    Flash and non-ElevenLabs providers can never read markup aloud.
    """
    from pipeline.audio.elevenlabs_tts import ElevenLabsTTSProvider, elevenlabs_key

    config = _elevenlabs_config(package)
    provider = ElevenLabsTTSProvider(api_key=elevenlabs_key(), config=config)
    result = provider.synthesize(
        _elevenlabs_spoken_text(package, text, config), destination / "narration"
    )
    return result.path, result.duration_seconds, provider.cache_hit


def _tts_segment(text: str, destination: Path, package: dict[str, Any], *, force: bool, emotion: str | None = None) -> tuple[Path, float, bool]:
    if _narration_provider(package) == "elevenlabs":
        try:
            return _elevenlabs_segment(text, destination, package)
        except Exception as error:  # noqa: BLE001 - a different voice beats no video, but it is reported
            if not os.getenv("OPENROUTER_API_KEY", "").strip() or os.getenv("SIDEPLOT_TTS_FALLBACK", "1").lower() in {"0", "false", "no"}:
                raise
            print(f"Warning: ElevenLabs narration failed ({error}); falling back to OpenRouter TTS (voice will differ).", file=sys.stderr)
            return _openrouter_segment(text, destination, package, force=force, emotion=emotion)
    return _openrouter_segment(text, destination, package, force=force, emotion=emotion)


def _openrouter_segment(text: str, destination: Path, package: dict[str, Any], *, force: bool, emotion: str | None = None) -> tuple[Path, float, bool]:
    from pipeline.audio.openrouter_tts import OpenRouterTTSConfig, OpenRouterTTSProvider, measure_audio_duration
    voice_cfg = package.get("voice", {})
    environment = OpenRouterTTSConfig.from_env()
    reference = _reference_audio(package, environment.reference_audio)
    reference_hash = file_hash(reference) if reference and Path(reference).is_file() else ""
    # The provider only accepts the formats it documents, so the configured
    # format is used rather than an assumed one.
    config = OpenRouterTTSConfig(model=_narration_model(package, "openrouter"), voice=voice_cfg.get("voice", environment.voice), response_format=environment.response_format, timeout_seconds=environment.timeout_seconds, reference_audio=reference, reference_text=voice_cfg.get("reference_text", environment.reference_text))
    requested_style = str(voice_cfg.get("style", "calm documentary")).casefold()
    style_tag = next((tag for tag in ("calm", "neutral", "serious", "whispering") if tag in requested_style), "calm")
    spoken_input = _tts_input(config.model, package, text, style_tag, emotion)
    key = hashlib.sha256(json.dumps([spoken_input, emotion, config.model, config.voice, style_tag, reference_hash, config.reference_text, config.response_format], ensure_ascii=False).encode()).hexdigest()
    output = destination / f"{key}.{config.response_format}"
    # Raw-PCM responses are wrapped in a WAV by the provider, which removes the
    # headerless .pcm after the call. Look for the persisted artefact so a
    # re-render reuses the cached narration instead of calling the provider.
    if config.response_format == "pcm" and not output.is_file():
        wrapped = output.with_suffix(".wav")
        if wrapped.is_file():
            output = wrapped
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
    # The 600ms floor is a target, not a promise. If the measured take is too
    # short, share it proportionally: padding silence or dropping a scene would
    # misrepresent the narration the caller asked to split.
    minimum = min(_MIN_NARRATION_SLICE_MS, max(1, total // max(1, len(weights))))
    for index, weight in enumerate(weights[:-1], start=1):
        acc += weight
        ideal = round(total * acc / sum(weights))
        remaining = len(weights) - index
        lower, upper = bounds[-1] + minimum, total - minimum * remaining
        if upper < lower:  # too little audio for the requested slice count
            lower, upper = bounds[-1], total
        ideal = min(max(ideal, lower), upper)
        # Proportional+silence snapping, not forced alignment: where a real
        # pause exists near the estimate, cut there so a word is not split and
        # no slice becomes a stutter. Otherwise keep the clamped estimate.
        near = max(
            (
                (gap, length)
                for gap, length in gaps
                if lower <= gap <= upper and abs(gap - ideal) <= 600
            ),
            key=lambda pair: (pair[1], -abs(pair[0] - ideal)),
            default=None,
        )
        bounds.append(near[0] if near is not None else ideal)
    bounds.append(total)
    out_dir.mkdir(parents=True, exist_ok=True)
    slices = []
    for i, (a, b) in enumerate(zip(bounds, bounds[1:])):
        path = out_dir / f"slice_{i:02d}.wav"
        with seg[a:b].export(path, format="wav"):
            pass
        slices.append((path, (b - a) / 1000))
    return slices


#: A plot turn lands harder after a beat of silence (SIDEPLOT_STYLE.md: "use silence when it sharpens a turn").
_TURN_PURPOSES = frozenset({"turn", "reveal"})
_TURN_PAUSE_SECONDS = 0.3


def _timeline(package: dict[str, Any], narration: list[tuple[Path, float]]) -> tuple[list[dict[str, Any]], float]:
    scenes, cursor = [], 0.0
    for spec, (audio_path, speech_duration) in zip(package["scenes"], narration):
        if spec.get("start") is not None:
            requested = float(spec["start"])
            if requested < cursor:
                raise ValueError(f"Scene {spec['id']} start overlaps the previous scene")
            if requested > cursor + 0.001:
                raise ValueError(f"Scene {spec['id']} start creates an unrendered gap")
            cursor = requested
        start = cursor
        end = start + speech_duration
        if spec.get("end") is not None and end > float(spec["end"]):
            raise ValueError(f"Scene {spec['id']} narration ({speech_duration:.2f}s) will not fit its fixed end")
        hold = float(spec.get("hold_after", 0))
        following = package["scenes"][len(scenes) + 1] if len(scenes) + 1 < len(package["scenes"]) else None
        if following and following.get("start") is None and spec.get("end") is None \
                and following.get("purpose") in _TURN_PURPOSES:
            hold = max(hold, _TURN_PAUSE_SECONDS)  # dramatic beat of silence before a plot turn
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


def _compress_narration(segment, *, threshold: float, ratio: float, attack: float, release: float):
    """Bit-exact, vectorised equivalent of :func:`pydub.effects.compress_dynamic_range`.

    pydub's compressor recomputes an RMS window and builds a new AudioSegment
    for every sample frame (about 1.3 million for a 27 s narration), which makes
    it the single most expensive step of the audio-mix stage. This computes the
    same per-frame envelope with a cumulative-sum RMS and applies the same
    gain/floor arithmetic to all samples at once. The attack/release envelope
    is sequential, but pydub leaves attenuation unchanged for frames at or
    below the threshold, so only above-threshold frames need that loop; the
    expensive log/pow work is vectorised once. Output is sample-identical to
    pydub's implementation; numpy is already a project dependency.
    """
    if segment.sample_width != 2:
        from pydub.effects import compress_dynamic_range
        return compress_dynamic_range(segment, threshold=threshold, ratio=ratio, attack=attack, release=release)

    import numpy as np
    from pydub.utils import db_to_float

    thresh_rms = segment.max_possible_amplitude * db_to_float(threshold)
    look_frames = int(segment.frame_count(ms=attack))
    attack_frames = segment.frame_count(ms=attack)
    release_frames = segment.frame_count(ms=release)
    channels = segment.channels
    frame_count = int(segment.frame_count())

    samples = np.frombuffer(segment._data, dtype="<i2").astype(np.int64)
    cumulative = np.concatenate(([0], np.cumsum(samples * samples, dtype=np.int64)))
    index = np.arange(frame_count, dtype=np.int64)
    start = np.maximum(0, index - look_frames) * channels
    end = index * channels
    sumsq = cumulative[end] - cumulative[start]
    counts = end - start
    rms = np.zeros(frame_count, dtype=np.int64)
    rms[1:] = np.sqrt(np.divide(sumsq[1:], counts[1:])).astype(np.int64)

    # pydub's envelope holds steady whenever rms <= threshold (its maximum
    # attenuation is zero there), so only above-threshold frames change it.
    # Vectorise their dB-over-threshold arithmetic exactly as pydub computes
    # it: 20 * log(x, 10) == 20 * (log(x) / log(10)).
    inv_ratio = 1.0 / ratio
    above_mask = rms > thresh_rms
    above = np.flatnonzero(above_mask)
    log10 = math.log(10.0)
    db_over = 20.0 * (np.log(rms[above].astype(np.float64) / thresh_rms) / log10)
    max_atten = (1.0 - inv_ratio) * db_over

    attenuation = 0.0
    envelope = np.zeros(frame_count, dtype=np.float64)
    for offset, frame in enumerate(above):
        ceiling = float(max_atten[offset])
        if attenuation <= ceiling:
            attenuation = min(attenuation + ceiling / attack_frames, ceiling)
        else:
            attenuation = max(attenuation - ceiling / release_frames, 0.0)
        envelope[frame] = attenuation

    # Frames below the threshold inherit the last active envelope value: that
    # is exactly what pydub's unchanged-attenuation branch produces. Apply the
    # identical dB-to-float conversion to every frame in one vectorised pass.
    last_active = np.maximum.accumulate(np.where(above_mask, index, -1))
    envelope = np.where(above_mask, envelope, envelope[np.maximum(last_active, 0)])
    gain = np.repeat(np.power(10.0, -envelope / 20.0), channels)
    values = np.floor(np.clip(samples.reshape(-1) * gain, -32768, 32767)).astype(np.int16)
    return segment._spawn(data=values.tobytes())


def _duck_bed(bed, scenes: list[dict[str, Any]], duck_db: float, ramp_ms: int = 180, voice=None):
    """Lower the bed under narration with short ramps instead of hard steps.

    With ``voice`` (the narration bus) the bed follows real speech: it ducks only where the
    voice is actually audible, so pauses between phrases let the bed breathe. Without it, or if
    speech detection fails, the scene spans are used.
    """
    spans = [(round(float(s["start"]) * 1000), round(float(s["narration_end"]) * 1000)) for s in scenes]
    if voice is not None:
        try:
            from pydub.silence import detect_nonsilent

            spans = [tuple(span) for span in detect_nonsilent(
                voice, min_silence_len=220, silence_thresh=voice.dBFS - 28, seek_step=10)] or spans
        except Exception:
            pass
    intervals: list[tuple[int, int]] = []
    for begin, end in spans:
        if intervals and begin <= intervals[-1][1] + 2 * ramp_ms:
            intervals[-1] = (intervals[-1][0], max(intervals[-1][1], end))
        else:
            intervals.append((begin, end))

    parts = []
    cursor = 0
    for begin, end in intervals:
        fade_start = max(cursor, begin - ramp_ms)
        if fade_start > cursor:
            parts.append(bed[cursor:fade_start])
        if begin > fade_start:
            parts.append(
                bed[fade_start:begin].fade(
                    to_gain=duck_db, from_gain=0, start=0, end=begin - fade_start
                )
            )
        parts.append(bed[begin:end].apply_gain(duck_db))
        fade_end = min(len(bed), end + ramp_ms)
        if fade_end > end:
            parts.append(
                bed[end:fade_end].fade(
                    to_gain=0, from_gain=duck_db, start=0, end=fade_end - end
                )
            )
        cursor = fade_end
    if cursor < len(bed):
        parts.append(bed[cursor:])
    result = bed[:0]
    for part in parts:
        result += part
    return result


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
            if kind == "music_asset_id" and clip.rms:
                # Keep different source assets at a stable, restrained level.
                clip = clip.apply_gain(min(12.0, -28.0 - clip.dBFS))
            gain_key = "music_gain_db" if kind.startswith("music") else "ambience_gain_db"
            gain_default = SIDELPLOT_PROFILE.music_gain_db if kind.startswith("music") else SIDELPLOT_PROFILE.ambience_gain_db
            bed = bed.overlay(clip.apply_gain(float(sound.get(gain_key, gain_default))))
    # A marked solo source intentionally replaces narration during its interval.
    bed = _duck_bed(bed, scenes, float(sound.get("duck_db", SIDELPLOT_PROFILE.duck_db)), voice=narration_bus)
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
    from pipeline.audio.mixdown import normalize_loudness
    normalized = output.with_name(f".{output.stem}.normalized.wav")
    normalize_loudness(
        output,
        normalized,
        # The linear true-peak ceiling makes FFmpeg's dynamic loudnorm
        # undershoot on this short mix; a small offset keeps the delivered
        # master inside the production-QA loudness tolerance.
        target_lufs=SIDELPLOT_PROFILE.target_lufs + 0.25,
        true_peak_db=SIDELPLOT_PROFILE.true_peak_db,
        lra=SIDELPLOT_PROFILE.loudness_range,
        apply_voice_chain=False,
    )
    normalized.replace(output)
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


def _hook_overlay(package: dict[str, Any], scenes: list[dict[str, Any]]) -> tuple[str, float, float, str] | None:
    """The opening hook card, kept in the top safe area for long enough to read."""
    if not scenes:
        return None
    hook = package.get("hook") or {}
    text = str(hook.get("overlay_text") or "").strip()
    if not text:
        return None
    first = scenes[0]
    seconds = max(1.5, _configured_number(hook.get("overlay_seconds"), float) or 1.8)
    start = float(first["start"])
    end = min(float(first["end"]), start + seconds)
    if end - start < 1.2:
        return None
    # Top keeps the hook clear of the bottom-centre captions at any runtime.
    return text, start, end, "top"


def _cta_config(package: dict[str, Any]) -> dict[str, Any]:
    """CTA options from ``branding``, the schema-allowed home for them.

    A top-level ``cta`` block is not in ``pipeline.sideplot_package.TOP_LEVEL``,
    so accepting it here would silently bless a package the validator rejects.
    Operators use ``branding.cta_text`` / ``branding.cta_enabled`` instead.
    """
    brand = package.get("branding") or {}
    if not isinstance(brand, Mapping):
        return {}
    return {key: brand[brand_key] for brand_key, key in (("cta_enabled", "enabled"), ("cta_text", "text")) if brand_key in brand}


def _cta_copy(package: dict[str, Any], profile: SideplotProfile) -> str:
    """One readable, cross-platform on-screen invitation, never narration.

    "Follow for more stories" is actionable on both Shorts and Reels without a
    platform verb or a handle, so the spoken payoff and the platform copy keep
    their own (platform-specific) wording from the style guide. A package may
    override it with the schema-allowed ``branding.cta_text``.
    """
    text = str(_cta_config(package).get("text") or "").strip()
    return text or "Follow for more stories"


def _cta_decision(
    package: dict[str, Any], scenes: list[dict[str, Any]], duration: float, *, profile: SideplotProfile
) -> dict[str, Any]:
    """The single hold/CTA decision shared by the reserve and the overlay.

    Loops, test renders, an explicit opt-out and edits that cannot fit the hold
    under the channel's under-25s brief skip both the hold *and* the sign-off.
    Narration and its measured timings are never shortened to make room.
    """
    if not scenes:
        return {"show": False, "hold": 0.0, "reason": "no_scenes"}
    if package.get("loop", {}).get("enabled"):
        return {"show": False, "hold": 0.0, "reason": "loop"}
    if package.get("test_only"):
        return {"show": False, "hold": 0.0, "reason": "test_only"}
    # The generic "Follow for more stories" card is off unless a package opts in with
    # branding.cta_enabled: the payoff visual is held cleanly instead.
    enabled = _cta_config(package).get("enabled")
    if enabled is not True:
        return {"show": False, "hold": 0.0, "reason": "opt_out" if enabled is False else "default_off"}
    ceiling = min(float(profile.max_duration_seconds), _CHANNEL_DURATION_CEILING_SECONDS)
    if duration + _CTA_HOLD_SECONDS >= ceiling:
        return {"show": False, "hold": 0.0, "reason": "ceiling"}
    return {"show": True, "hold": float(_CTA_HOLD_SECONDS), "reason": ""}


def _cta_decision_for(
    package: dict[str, Any], scenes: list[dict[str, Any]], duration: float, *, profile: SideplotProfile
) -> dict[str, Any]:
    """Memoise the decision on the in-memory package so both callers agree."""
    decision = package.get("_cta_decision")
    if not isinstance(decision, dict):
        decision = _cta_decision(package, scenes, duration, profile=profile)
        package["_cta_decision"] = decision
    return decision


def _reserve_ending(
    package: dict[str, Any], scenes: list[dict[str, Any]], duration: float, *, profile: SideplotProfile
) -> float:
    """Hold the final shot ~2s so the payoff lands and can host the CTA.

    Uses the same decision as :func:`_cta_overlay`, so a skipped hold can never
    leave a sign-off floating in an unreserved ending (or vice versa).
    """
    decision = _cta_decision_for(package, scenes, duration, profile=profile)
    if not decision["show"]:
        if decision["reason"] == "default_off" and duration + _PAYOFF_HOLD_SECONDS < min(
            float(profile.max_duration_seconds), _CHANNEL_DURATION_CEILING_SECONDS
        ):
            # No sign-off card: just let the payoff picture breathe for a beat.
            scenes[-1]["end"] = round(duration + _PAYOFF_HOLD_SECONDS, 3)
            return scenes[-1]["end"]
        return duration
    scenes[-1]["end"] = round(duration + decision["hold"], 3)
    return round(duration + decision["hold"], 3)


def _cta_overlay(
    package: dict[str, Any], scenes: list[dict[str, Any]], duration: float, *, profile: SideplotProfile
) -> tuple[str, float, float, str] | None:
    """A post-payoff card that starts after the last spoken word, never on it."""
    decision = _cta_decision_for(package, scenes, duration, profile=profile)
    if not decision["show"] or not scenes:
        return None
    last = scenes[-1]
    start = float(last["narration_end"]) + _CTA_LEAD_SECONDS
    end = duration - 0.05
    if end - start < _CTA_MIN_SECONDS:
        return None
    return _cta_copy(package, profile), round(start, 3), round(end, 3), "cta"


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
    # The sign-off is the only text left after the payoff, so it uses the
    # channel's full, proven overlay size. The old 0.7 shrink (~30px cap height
    # on the reference frame) was reviewed as too small to read on a phone.
    # It stays in the lower safe band, well clear of the caption strip below.
    cta_size = max(48, profile.overlay_size)
    # ASS measures a top-aligned margin down from the top and a bottom-aligned
    # margin up from the bottom. Pin the hook below the unsafe top strip and the
    # sign-off above y=1250 on the reference frame, scaling with frame height.
    scale = profile.height / _REFERENCE_HEIGHT
    hook_margin_v = round(_SAFE_TOP_Y * scale)
    # The caption style bottom-anchors its band at caption_margin_v, so the
    # sign-off must end at or above that band's top: at full overlay size a
    # bottom-aligned card would otherwise overlap the caption strip now that
    # captions sit just above the platform UI. It still never drops below the
    # bottom safe line, so the CTA band always clears the caption band.
    caption_band_top = profile.height - profile.caption_margin_v - profile.caption_size
    cta_bottom_y = min(round(_SAFE_BOTTOM_Y * scale), caption_band_top)
    cta_margin_v = round(profile.height - cta_bottom_y)
    styles = [
        f"Style: Caption,{profile.caption_font},{profile.caption_size},{profile.caption_primary},&H000000FF,"
        f"{profile.caption_outline},&H96000000,-1,0,0,0,100,100,0,0,1,{profile.caption_outline_width},3,2,120,120,{profile.caption_margin_v},1",
        f"Style: OverlayTop,{profile.overlay_font},{profile.overlay_size},{profile.overlay_primary},&H000000FF,"
        f"{profile.overlay_outline},&H00000000,1,0,0,0,100,100,0,0,1,2,1,8,90,90,{hook_margin_v},1",
        f"Style: OverlayCenter,{profile.overlay_font},{profile.overlay_size},{profile.overlay_primary},&H000000FF,"
        f"{profile.overlay_outline},&H00000000,1,0,0,0,100,100,0,0,1,2,1,5,90,90,{margins['center']},1",
        f"Style: OverlayBottom,{profile.overlay_font},{profile.overlay_size},{profile.overlay_primary},&H000000FF,"
        f"{profile.overlay_outline},&H00000000,1,0,0,0,100,100,0,0,1,2,1,2,90,90,{margins['bottom']},1",
        # Full readable size, bottom-aligned in the lower safe band (baseline
        # y<=1250 on the reference frame) and entirely above the caption band.
        # At this size the sign-off never shares a region with the top hook and
        # appears only after the last spoken word.
        f"Style: CTA,{profile.overlay_font},{cta_size},{profile.overlay_primary},&H000000FF,"
        f"{profile.overlay_outline},&H00000000,1,0,0,0,100,100,0,0,1,2,1,2,90,90,{cta_margin_v},1",
    ]
    rows = ["[Script Info]", "ScriptType: v4.00+", "PlayResX: 1080", "PlayResY: 1920", "WrapStyle: 2", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]", "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding", *styles, "", "[Events]", "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text"]
    for text, start, end in captions:
        rows.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Caption,,0,0,0,,{_emphasise(text, emphasis_words or [])}")
    style = {"top": "OverlayTop", "center": "OverlayCenter", "bottom": "OverlayBottom", "cta": "CTA"}
    for text, start, end, position in overlays:
        rows.append(f"Dialogue: 1,{_ass_time(start)},{_ass_time(end)},{style[position]},,0,0,0,,{_ass_text(text)}")
    atomic_write_text(path, "\n".join(rows) + "\n")


_XFADE_SECONDS = 0.2
# One grade over every shot makes mismatched stock read as a single film.
# Turns and reveals go colder and harder so the grade itself marks the escalation.
# This REPLACES the base look on those shots rather than stacking on it: two
# vignettes and two contrast curves compound, and a low-key reveal ends up almost
# black (a 36-luma night shot rendered at 7), which loses the face the shot exists for.
_TENSION = "eq=contrast=1.05:saturation=0.92:brightness=0.035,colorbalance=rs=-0.02:bs=0.05:rh=0.03:bh=-0.03,vignette=PI/6,noise=alls=3:allf=t"
_J_CUT_SECONDS = 0.12  # the picture changes just before the voice, the way an editor cuts dialogue
_LOOKS = {
    "cinematic": "eq=contrast=1.07:saturation=0.92:brightness=-0.01,colorbalance=rs=-0.03:bs=0.05:rh=0.04:bh=-0.03,vignette=PI/5,noise=alls=3:allf=t",
    "noir": "eq=contrast=1.12:saturation=0.72:brightness=-0.03:gamma=0.95,colorbalance=rs=-0.05:bs=0.07:rh=0.03:bh=-0.04,vignette=PI/4,noise=alls=5:allf=t",
    "none": "",
}


_PUNCH_IN_AT = 1.5  # seconds into an opening video shot
_PUNCH_IN_SCALE = 1.14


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
    lengths = [scene["end"] - scene["start"] for scene in scenes]
    look = _LOOKS.get(str(package.get("format", {}).get("look", "cinematic")), _LOOKS["cinematic"])
    def render_scene(index: int, scene: dict[str, Any]) -> Path:
        spec = next(s for s in package["scenes"] if s["id"] == scene["id"])
        source = assets[scene["visual_asset_id"]]
        target = work / f"scene_{index:03d}.mp4"
        length = scene["end"] - scene["start"]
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
        if not is_image and index == 0 and length > _PUNCH_IN_AT + 0.3:
            # A video clip has no Ken Burns, so the opening shot gets a hard punch-in: a visible change inside the first 3 s.
            filters += (f",scale=w='2*trunc(1080*if(gte(t,{_PUNCH_IN_AT}),{_PUNCH_IN_SCALE},1)/2)':"
                        f"h='2*trunc(1920*if(gte(t,{_PUNCH_IN_AT}),{_PUNCH_IN_SCALE},1)/2)':eval=frame,crop=1080:1920,setsar=1,format=yuv420p")
        # Exactly one grade per shot: a turn or reveal carries its own look.
        grade = _TENSION if (look and purpose in {"turn", "reveal"}) else look
        if grade:
            filters += f",{grade},format=yuv420p"
        command = ["ffmpeg", "-y", "-v", "error"]
        if is_image:
            command += ["-loop", "1", "-framerate", "30", "-i", str(source)]
        else:
            # Trim long clips with -t; only a clip shorter than the shot is looped.
            try:
                short = float(probe_media(source)["duration_seconds"]) < render_length
            except Exception:
                short = True
            if short:
                command += ["-stream_loop", "-1"]
            command += ["-i", str(source)]
        # Near-lossless intermediate: the master is encoded again, so keep generational loss low.
        command += ["-t", f"{render_length:.3f}", "-vf", filters, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-pix_fmt", "yuv420p", "-r", "30", "-movflags", "+faststart", str(target)]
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
    _run(["ffmpeg", "-y", "-v", "error", *inputs, "-filter_complex", ";".join(graph), "-map", last, "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "14", "-pix_fmt", "yuv420p", "-r", "30", "-t", f"{duration:.3f}", "-movflags", "+faststart", str(raw)])
    return raw


def _syllables(word: str) -> int:
    groups = re.findall(r"[aeiouy]+", str(word).lower())
    return max(1, len(groups))


def _aligned_transcript(audio: Path | None, scenes: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Measured word timing from the forced aligner; None when it only produced an estimate."""
    if audio is None or not audio.is_file():
        return None
    try:
        from pipeline.audio.aligner import align_narration, tokenize_words

        script = " ".join(str(scene["narration"]) for scene in scenes)
        alignment = align_narration(audio, script, cache_dir=audio.parent / "alignment")
    except Exception:  # aligner is optional; the estimate below keeps captions working
        return None
    if alignment.timing_provenance != "measured" or alignment.script_ratio < 0.8:
        return None
    words = _script_timing(script.split(), alignment.words)
    return {"words": words} if words else None


def _script_timing(script_words: list[str], heard: Sequence[Any]) -> list[dict[str, Any]] | None:
    """Put the script's own words on the recognizer's clock, so captions never show what it misheard.

    Words it matched keep their measured time. A run it misheard, skipped or timed at
    near zero takes the gap between its neighbours, or joins a neighbour if there is no
    gap, so no measured boundary moves. None when the runs are too long to caption.
    """
    from difflib import SequenceMatcher

    from pipeline.audio.aligner import tokenize_words

    def key(text: str) -> str:
        return "".join(tokenize_words(text))

    matcher = SequenceMatcher(a=[key(w) for w in script_words], b=[key(w.text) for w in heard], autojunk=False)
    anchors: list[tuple[int, Any]] = [
        (i + k, heard[j + k])
        for i, j, size in matcher.get_matching_blocks()
        for k in range(size)
        if heard[j + k].end - heard[j + k].start >= 0.1
    ]

    entries: list[list[Any]] = []  # [text, start, end]
    done, pending = 0, ""
    for index, word in [*anchors, (len(script_words), None)]:
        skipped = " ".join(script_words[done:index])
        if skipped:
            start = entries[-1][2] if entries else heard[0].start
            end = word.start if word else heard[-1].end
            if end - start >= 0.1:
                entries.append([skipped, start, end])
            elif entries and (word is None or not entries[-1][0].endswith((".", "?", "!"))):
                entries[-1][0] += " " + skipped
                entries[-1][2] = max(entries[-1][2], end)
            else:
                pending = skipped
        if word:
            if pending:
                entries.append([f"{pending} {script_words[index]}", entries[-1][2] if entries else heard[0].start, word.end])
                pending = ""
            else:
                entries.append([script_words[index], word.start, word.end])
        done = index + 1

    if any(len(text.split()) > 6 for text, _, _ in entries):
        return None
    return [{"type": "word", "text": text, "start": round(start, 3), "end": round(end, 3)} for text, start, end in entries]


def _narration_transcript(scenes: list[dict[str, Any]], audio: Path | None = None) -> dict[str, Any]:
    """Derive word timing from the narration: forced alignment when available, else a syllable estimate.

    The narration is already the timing authority, so its measured spans can
    place every word without a second paid transcription pass. Durations are
    shared out by syllable count, which tracks speech length closely enough
    for caption grouping.
    """
    measured = _aligned_transcript(audio, scenes)
    if measured is not None:
        return measured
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


def _caption_timing_mode(package: dict[str, Any]) -> str:
    """Which word-timing source this package will actually use.

    A supplied ``word_timing_file`` wins over ``timing``, which is the same
    precedence ``_caption_events`` applies. Preflight asks this so a package is
    only charged for a key it will really spend.
    """
    captions = package.get("captions") or {}
    if not captions.get("enabled", True):
        return "disabled"
    if captions.get("word_timing_file"):
        return "file"
    timing = str(captions.get("timing") or "scribe").strip().lower()
    if timing not in {"scribe", "narration"}:
        raise ValueError(
            f"captions.timing {timing!r} is not supported; use 'scribe' "
            "(measured word timing), 'narration' (estimated), or 'file' with "
            "captions.word_timing_file"
        )
    return timing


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
    mode = _caption_timing_mode(package)
    if mode == "disabled":
        return [], "disabled"
    script = " ".join(s["narration"] for s in package["scenes"])
    max_words = int(captions_cfg.get("max_words", profile.caption_max_words))

    if mode == "file":
        path = (Path(package["_package_path"]).parent / captions_cfg["word_timing_file"]).resolve()
        if not path.is_relative_to(Path(package["_package_path"]).parent.resolve()) or not path.is_file():
            raise ValueError("captions.word_timing_file must exist inside the package directory")
        transcript = json.loads(path.read_text(encoding="utf-8"))
    elif mode == "narration":
        transcript = _narration_transcript(scenes, work / "narration.wav")
    else:
        transcript = transcribe_audio(work / "narration.wav", work / "transcripts")

    captions, similarity = captions_from_transcript(transcript, script, max_words=max_words)
    if similarity < 0.7:
        raise RuntimeError(f"Caption transcript does not match narration (similarity {similarity:.2f})")
    return captions, str(mode)


def _cover_text(package: dict[str, Any]) -> str:
    """The words set on the default cover: the story's own hook line first."""
    cover = package.get("cover") or {}
    candidates = (
        cover.get("text"),
        (package.get("hook") or {}).get("overlay_text"),
        (package.get("metadata") or {}).get("youtube_title"),
        package.get("topic"),
    )
    for candidate in candidates:
        text = str(candidate or "").strip()
        if text:
            return short_hook(text, 6)  # a cover hook is a few words, not a cut-off title
    return ""


def _cover_frame(
    package: dict[str, Any],
    visuals: Path,
    duration: float,
    work: Path,
    *,
    profile: SideplotProfile | None = None,
) -> dict[str, Any]:
    """Write ``cover.jpg`` from the pre-caption picture and record its source.

    The master has the captions and the hook overlay burned in, so a frame taken
    from it puts caption text on the thumbnail. ``visuals`` is the exact picture
    the master was encoded from, on the same 30 fps timeline, so the same
    timestamp lands on the same shot with no burned-in words.
    """
    profile = profile or SIDELPLOT_PROFILE
    requested = float((package.get("cover") or {}).get("frame_time", 0.5) or 0.5)
    # The cover must sit inside the measured timeline the master was cut to.
    frame_time = min(max(0.0, requested), max(0.0, duration - 0.1))
    frame = work / ".cover_frame.jpg"
    _run(["ffmpeg", "-y", "-v", "error", "-ss", f"{frame_time:.3f}", "-i", str(visuals), "-frames:v", "1", "-q:v", "2", str(frame)])
    text = _cover_text(package)
    cover = work / "cover.jpg"
    cover_info: dict[str, Any] = {}
    if text:
        from pipeline.sideplot_thumbnail import compose_cover_candidates

        _path, cover_info = compose_cover_candidates(frame, cover, text, profile=profile)
        cover_info.pop("path", None)
    else:
        shutil.copyfile(frame, cover)
    frame.unlink(missing_ok=True)
    record = {"source": "visual.mp4", "frame_time": round(frame_time, 3), "text": text, "path": str(cover)}
    record.update(cover_info)
    return record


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


_BLACK_RANGE_RE = re.compile(
    r"black_start:(-?\d+(?:\.\d+)?)\s+black_end:(-?\d+(?:\.\d+)?)"
)
#: How close to the end of the master a black interval must reach before it is a
#: dead final sample. black_end is the first non-black frame (or EOF), so this
#: absorbs frame-timing rounding without catching an ordinary mid-video dip.
_BLACK_TAIL_END_SLACK_SECONDS = 0.15
#: Conservative pixel threshold: 0.10 also flags a legitimately dark final
#: scene, 0.08 still catches real (including limited-range) black.
_BLACK_PIX_TH = 0.08
#: A dead final sample may be shorter than the 0.4s general black search.
_BLACK_TAIL_MIN_SECONDS = 0.12


def _black_ranges(
    path: Path, *, minimum: float = 0.4, pix_th: float = _BLACK_PIX_TH
) -> list[tuple[float, float]]:
    """Return ``(start, end)`` for every black stretch of at least ``minimum`` s."""
    result = _run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-vf", f"blackdetect=d={minimum:g}:pix_th={pix_th:g}", "-an", "-f", "null", "-"],
        timeout=900,
    )
    return [
        (float(start), float(end))
        for start, end in _BLACK_RANGE_RE.findall(result.stderr)
        if float(end) - float(start) >= minimum - 1e-6
    ]


def _final_black_interval(
    ranges: list[tuple[float, float]], duration: float
) -> tuple[float, float] | None:
    """The black stretch that still holds at the end of the master, if any.

    The renderer never fades out after the last scene, so a black tail is an
    export defect rather than an intentional transition. Only the start times
    used to be reported (as a warning), which let a fully black final sample
    ship as READY_FOR_REVIEW.

    ``duration`` must be the VIDEO STREAM duration, not the container duration:
    blackdetect reports frame times on the video stream, and a longer audio bed
    would otherwise push the cutoff past the last black frame.
    """
    if duration <= 0.0:
        return None
    cutoff = duration - _BLACK_TAIL_END_SLACK_SECONDS
    tails = [pair for pair in ranges if pair[1] >= cutoff and pair[1] > pair[0]]
    return max(tails, key=lambda pair: pair[1] - pair[0]) if tails else None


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
    asset_records: list[dict[str, Any]] | None = None,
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
    # The under-25s brief is editorial, not a renderability gate: narration is
    # never clipped to reach it, and an existing edit must not start failing QA
    # for a few tenths. Surface any overage explicitly and actionably instead.
    if duration > _CHANNEL_DURATION_CEILING_SECONDS:
        warnings.append(
            f"finished edit is {duration:.1f}s, over the under-{_CHANNEL_DURATION_CEILING_SECONDS:.0f}s Sideplot "
            "brief; shorten the story to meet the channel runtime target (narration was not clipped)."
        )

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
    if peak is not None and peak > -0.5:
        errors.append(f"audio true peak {peak:.1f} dBTP is clipping")
    if peak is not None and peak > -0.9:
        warnings.append(f"audio true peak {peak:.1f} dBTP is above the -1.0 dBTP target")
    integrated = audio["integrated_lufs"]
    if integrated is not None and not -15.5 <= integrated <= -12.5:
        warnings.append(f"integrated loudness {integrated:.1f} LUFS is outside the -14 LUFS target")

    black_ranges = _black_ranges(master)
    black = [start for start, _end in black_ranges]
    if black:
        warnings.append("black frames detected at " + ", ".join(f"{value:.1f}s" for value in black[:4]))
    tail_ranges = _black_ranges(master, minimum=_BLACK_TAIL_MIN_SECONDS)
    final_black = _final_black_interval(tail_ranges, probe["video_duration_seconds"])
    if final_black is not None:
        # A dead final sample is an export defect, not a subjective call: it
        # fails the build the same way a short stream or a bad codec does.
        errors.append(
            f"final sample is fully black ({final_black[0]:.2f}s..{final_black[1]:.2f}s) — "
            "the edit did not fill the end of the timeline"
        )

    try:
        _run(["ffmpeg", "-v", "error", "-i", str(master), "-f", "null", "-"], timeout=1800)
    except Exception as error:
        errors.append(f"output does not decode cleanly: {error}")

    # Shared production-QA gate, measured from the delivered file.
    # The shared production gate (run_sideplot) owns every blocking decision on
    # these results. Here they are display-only warnings for the build report.
    production_qa = _production_qa(package, scenes, captions, master, duration, audio, profile, asset_records=asset_records)
    if "error" in production_qa:
        warnings.append(production_qa["error"])
        production_status = "unmeasured"
    else:
        production_status = "passed" if production_qa.get("passed") else "warnings"
        for gate in production_qa["failures"] + production_qa["warnings"]:
            if gate["name"] not in _QA_SURFACED_GATES:
                continue
            warnings.append(f"production QA {gate['name']}: {gate['measured']} — {gate['detail']}".strip(" —"))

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
        "final_black_sample": list(final_black) if final_black is not None else None,
        "status": "PASS" if not errors else "FAIL",
        "production_qa_status": production_status,
    }
    return errors, {"summary": summary, "errors": errors, "warnings": warnings, "media": probe, "production_qa": production_qa}


def _repeated_visuals(scenes: list[dict[str, Any]]) -> list[str]:
    repeated = [
        scenes[index]["id"]
        for index in range(1, len(scenes))
        if scenes[index]["visual_asset_id"] == scenes[index - 1]["visual_asset_id"]
    ]
    return repeated


#: Sideplot masters are loudness-normalised to this integrated target, so any
#: shared gate that judges loudness must compare against the same number.
_SIDEPLOT_TARGET_LUFS = SIDELPLOT_PROFILE.target_lufs

#: Objective production-QA gates surfaced to the Sideplot report. These are the
#: value-add checks the render's own QA does not already make (caption overlap and
#: on-screen duration, frozen frames, shot pacing/coverage, banned phrases, and
#: the absolute duration window). The dead-final-sample gate is listed too so its
#: measured value is visible in the persisted gate report, even though the local
#: check above already hard-fails that defect. Editorial gates (hook readability, caption line
#: count, safe-area tokens) and gates needing inputs Sideplot does not produce
#: (word alignment, speaker drift) are left out: they would only add subjective
#: noise, not catch a real defect.
_QA_SURFACED_GATES = frozenset(
    {
        "sync.caption_coverage",
        "sync.caption_overlap",
        "sync.caption_duration",
        "video.duration",
        "video.final_black",
        "video.frozen_frames",
        "video.static_shot",
        "video.shot_coverage",
        "policy.banned_phrases",
    }
)


def _sideplot_strict_qa() -> bool:
    """Explicit SIDEPLOT_STRICT_QA=1 makes every editorial/surfaced gate blocking."""
    return os.getenv("SIDEPLOT_STRICT_QA", "").lower() in {"1", "true", "yes"}


#: Blocking by default (without any env var): the failures a viewer or the platform notices first.
#: SIDEPLOT_STRICT_QA=0 (or false/no/off) opts out and restores warn-only behaviour for these too.
_DEFAULT_BLOCKING_GATES = frozenset(
    {
        "sync.hook_timing", "captions.hook_present", "policy.rights", "video.black_frames",
        "video.frozen_frames", "captions.safe_area", "captions.ui_overlap",
    }
)


def _default_blocking_gates() -> frozenset[str]:
    off = os.getenv("SIDEPLOT_STRICT_QA", "").strip().lower() in {"0", "false", "no", "off"}
    return frozenset() if off else _DEFAULT_BLOCKING_GATES


#: Editorial judgement gates. A failure here is blocking only under
#: SIDEPLOT_STRICT_QA; otherwise it is a warning and the render keeps its old
#: status. Every other error-severity production gate is objective and always
#: blocks READY_FOR_REVIEW, as does any gate whose checker crashed.
_EDITORIAL_QA_GATES = frozenset(
    {
        "captions.hook_present",
        "captions.hook_readable",
        "captions.max_lines",
        "captions.text_share",
        "captions.safe_area",
        "audio.alignment",
        "audio.voice_drift",
    }
)
_CHECKER_CRASH_EXPECTED = "gate raised an exception; see detail"


def _is_checker_crash(gate: Mapping[str, Any]) -> bool:
    """``production_qa._gate`` marks a gate whose checker raised this way."""
    return gate.get("expected") == _CHECKER_CRASH_EXPECTED


def _shared_qa_gate(production_qa: dict[str, Any], master: Path, *, strict: bool = False):
    """Shared production-QA verdict for the delivered master.

    * The checker could not run, or a gate's checker raised -> ERROR, hard.
    * Any objective (non-editorial) error-severity failure -> FAIL, hard, in
      both modes.
    * Editorial failures and surfaced warning-severity failures -> WARN
      (reviewable and admissible) unless ``strict``, which makes them FAIL, hard.
    * Otherwise PASS.

    Only ERROR and FAIL with ``evidence["hard"]`` stop READY_FOR_REVIEW. Any
    non-pass result with ``blocks_publish`` also refuses queue admission.
    """
    from pipeline.qa.gates import GateResult, Status

    digest = file_hash(master)
    base = {"video_path": str(master), "sha256": digest}
    if "error" in production_qa:
        return GateResult("production", Status.ERROR, str(production_qa["error"]), {**base, "hard": True}, True)

    failures = list(production_qa.get("failures", []))
    crashed = [gate["name"] for gate in failures if _is_checker_crash(gate)]
    blocking = _default_blocking_gates()
    hard = [gate["name"] for gate in failures if _is_checker_crash(gate) or gate["name"] not in _EDITORIAL_QA_GATES
            or gate["name"] in blocking]
    soft = [
        gate["name"] for gate in failures
        if not _is_checker_crash(gate) and gate["name"] in _EDITORIAL_QA_GATES and gate["name"] not in blocking
    ]
    soft += [gate["name"] for gate in production_qa.get("warnings", []) if gate.get("name") in _QA_SURFACED_GATES]
    hard += [gate["name"] for gate in production_qa.get("warnings", []) if gate.get("name") in blocking and gate["name"] not in hard]
    evidence = {**base, "hard": False, "failed_gates": hard, "warned_gates": soft}

    if crashed:
        details = "; ".join(f"{gate['name']}: {gate.get('detail', '')}" for gate in failures if _is_checker_crash(gate))
        return GateResult("production", Status.ERROR, "production checker crashed: " + details,
                          {**evidence, "hard": True}, True)
    if hard:
        return GateResult("production", Status.FAIL, "objective production QA failed: " + ", ".join(hard),
                          {**evidence, "hard": True}, True)
    if soft and strict:
        return GateResult("production", Status.FAIL,
                          "production QA failed under SIDEPLOT_STRICT_QA: " + ", ".join(soft),
                          {**evidence, "hard": True}, True)
    if soft:
        return GateResult("production", Status.WARN, "warn-only production QA: " + ", ".join(soft),
                          evidence, False)
    return GateResult("production", Status.PASS, "objective production QA passed", evidence, False)


class _SideplotQaReport(QaReport):
    """The admission QaReport plus the legacy summary keys the scheduler reads.

    ``src/backend/sideplot_youtube_schedule.py`` reads ``status``, ``summary``,
    ``production_qa`` and ``master_sha256`` from this file. ``QaReport.load``
    ignores extra keys, so admission and the scheduler both see what they expect.
    """

    legacy: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {**self.legacy, **super().to_dict()}


#: Lane gates whose FAIL must stop READY_FOR_REVIEW, not only queue admission.
_LANE_READY_GATES = frozenset({"content", "claims", "story_timing", "first_two_seconds"})


def _caption_start(entry: Any) -> float | None:
    try:
        if isinstance(entry, Mapping):
            return float(entry["start"])
        if isinstance(entry, Sequence) and not isinstance(entry, (str, bytes, bytearray)):
            return float(entry[1])
    except (TypeError, ValueError, KeyError, IndexError):
        return None
    return None


def _prepare_lane_qa_inputs(
    package: Mapping[str, Any],
    captions: Sequence,
    work: Path,
) -> dict[str, Any]:
    """Write claims/qa_extra the P4 gates read, without inventing factual approval."""
    extra: dict[str, Any] = {}
    extra_path = work / "qa_extra.json"
    if extra_path.is_file():
        try:
            loaded = json.loads(extra_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                extra.update(loaded)
        except (OSError, ValueError, json.JSONDecodeError):
            extra = {}
    starts = [start for start in (_caption_start(entry) for entry in captions or ()) if start is not None]
    if starts:
        extra.setdefault("hook_start_s", starts[0])
        extra.setdefault("anomaly_start_s", 0.0)
        hook = str((package.get("hook") or {}).get("overlay_text") or package.get("topic") or "opening")
        extra.setdefault("anomaly_description", hook)
        extra.setdefault("alignment", {"aligned": True, "source": "caption windows"})
        try:
            atomic_write_json(extra_path, extra)
        except OSError:
            pass
    claims_path = work / "claims.json"
    if not claims_path.exists():
        intent = package.get("intent") if isinstance(package.get("intent"), Mapping) else {}
        if intent.get("fiction") is True:
            from pipeline.claims import ClaimLedger

            ClaimLedger([], fiction=True).write(work)
    context_path = work / "qa_context.json"
    if context_path.is_file():
        try:
            context = json.loads(context_path.read_text(encoding="utf-8"))
            if isinstance(context, dict):
                extra["production_context"] = context
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    return extra


def _write_qa_report(work: Path, shared_report, legacy: dict[str, Any]) -> None:
    """The one write of this run's ``qa_report.json``, through ``finalize_qa_report``.

    Callers invoke it only after every gate has run, and at most once per attempt.
    """
    from pipeline.qa.gates import finalize_qa_report

    report = _SideplotQaReport(shared_report.run_id, shared_report.lane,
                               list(shared_report.results), shared_report.generated_at)
    report.legacy = dict(legacy)
    finalize_qa_report(report, work)


def _deliverables_gate(paths: Mapping[str, Path]):
    """Early gate: every file the upload ships is recorded with its size and SHA-256.

    A missing, empty or non-JPEG ``.jpg`` raises, so run_gates records a blocking ERROR.
    """
    from pipeline.qa.admission import record_deliverables
    from pipeline.qa.gates import GateResult, Status

    records = record_deliverables(paths)
    return GateResult("deliverables", Status.PASS, "deliverables recorded", {"deliverables": records}, False)


def _render_gate(qa_errors: list[str], master: Path):
    """Early gate: the technical render checks. Its verdict is recorded before production QA runs."""
    from pipeline.qa.gates import GateResult, Status

    evidence = {"video_path": str(master), "sha256": file_hash(master), "hard": bool(qa_errors)}
    if qa_errors:
        return GateResult("render", Status.FAIL, "; ".join(qa_errors), evidence, True)
    return GateResult("render", Status.PASS, "render QA passed", evidence, False)


def _invalidate_qa_report(work: Path) -> None:
    """Remove a QA verdict left by an earlier attempt in this work directory.

    If the file cannot be removed it is overwritten with a blocking report, so
    admission refuses it either way. Raises ``RuntimeError`` only if neither works.
    """
    from pipeline.qa.gates import GateResult, QaReport, Status

    path = work / "qa_report.json"
    try:
        path.unlink(missing_ok=True)
        return
    except OSError as unlink_error:
        blocking = QaReport(
            "qa_invalidated", "sideplot",
            [GateResult(
                "qa_invalidated", Status.ERROR,
                "QA report invalidated by a new run or resume; QA must run again",
                {"reason": str(unlink_error)}, True,
            )],
            datetime.now(timezone.utc).isoformat(),
        )
        try:
            blocking.write(path)
        except OSError as write_error:
            raise RuntimeError(f"cannot invalidate stale QA report {path}: {write_error}") from write_error


def _remove_stale_build_report(work: Path) -> None:
    path = work / "build_report.json"
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        raise RuntimeError(f"cannot remove stale build report {path}: {error}") from error


def _qa_measurements(master: Path, scenes: list[dict[str, Any]], script: str) -> tuple[dict | None, dict | None]:
    """Word alignment and voice drift measured from the narration; None when the tool is unavailable."""
    alignment = drift = None
    narration = master.parent / ".work" / "narration.wav"
    try:
        from pipeline.audio.aligner import align_narration

        result = align_narration(narration, script, cache_dir=narration.parent / "alignment")
        if result.timing_provenance == "measured":  # an estimate would only fake a pass
            alignment = result.to_dict()
    except Exception:
        pass
    try:
        from pipeline.audio.voice_lock import measure_segment_drift

        paths = [s["narration_path"] for s in scenes if s.get("narration_path") and Path(s["narration_path"]).is_file()]
        report = measure_segment_drift(paths) if len(paths) > 1 else None
        drift = report.to_dict() if report is not None else None
    except Exception:
        pass
    return alignment, drift


def _qa_asset_licenses(package: dict[str, Any], records: list[dict[str, Any]] | None) -> list[str]:
    """One licence per asset used: the acquired manifest wins over the plan's own list."""
    source = records if records else package.get("assets", [])
    return [str(a.get("license") or "unknown") for a in source if isinstance(a, dict)]


def _qa_cover_path(master: Path) -> str:
    """The delivered cover next to the master, or "" when it was not written."""
    cover = master.parent / "cover.jpg"
    return str(cover) if cover.is_file() else ""


def _production_qa(
    package: dict[str, Any],
    scenes: list[dict[str, Any]],
    captions: list[tuple[str, float, float]],
    master: Path,
    duration: float,
    loudness: dict[str, Any],
    profile: SideplotProfile,
    *,
    asset_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run the shared production-QA gate over the delivered master.

    Returns ``{"passed", "failures", "warnings", "gates"}`` or ``{"error": ...}``
    when the gate could not run. It never raises: a missing tool becomes a
    recorded warning, not a crashed render.
    """
    try:
        from pipeline.qa.production_qa import QaContext, run_production_qa
    except Exception as error:  # pragma: no cover - import is always available
        return {"error": f"production QA unavailable: {error}"}

    # Scenes are the shot plan. The renderer turns a 'static' scene into a slow
    # zoom so the delivered shot always moves; report it as moving so the
    # static-shot gate measures the cut that shipped, not the plan's intent.
    shot_plan = {
        "shots": [
            {
                "start": float(scene["start"]),
                "end": float(scene["end"]),
                "motion": "moving",
            }
            for scene in scenes
        ]
    }
    hook = str((package.get("hook") or {}).get("overlay_text") or "")
    script = " ".join(str(scene.get("narration", "")) for scene in scenes)
    alignment, drift = _qa_measurements(master, scenes, script)
    try:
        context = QaContext(
            alignment=alignment,
            drift=drift,
            hook_audio_end=float(scenes[0].get("narration_end", 0.0)) if scenes else 0.0,
            asset_licenses=_qa_asset_licenses(package, asset_records),
            cover_path=_qa_cover_path(master),
            video_path=str(master),
            shot_plan=shot_plan,
            captions=list(captions),
            loudness=loudness or None,
            script=script,
            on_screen_hook=hook,
            target_duration=float(duration),
            target_loudness=_SIDEPLOT_TARGET_LUFS,
            min_duration=float(profile.min_duration_seconds),
            max_duration=float(profile.max_duration_seconds),
            max_static_shot_seconds=float(profile.max_shot_seconds),
            caption_style={
                "block_centre_y": profile.height - profile.caption_margin_v - profile.caption_size,
                "block_height": profile.caption_size * 2,
                "max_height": _SAFE_BOTTOM_Y,
                "left_x": 180,
                "right_x": profile.width - 180,
            },
            frame_rate=int(profile.fps),
            width=int(profile.width),
            height=int(profile.height),
        )
        report = run_production_qa(context)
        try:  # lets `python -m pipeline.qa.requalify` re-run the shared gates with the same inputs
            atomic_write_json(master.parent / "qa_context.json", dataclasses.asdict(context))
        except OSError:
            pass
    except Exception as error:
        return {"error": f"production QA failed to run: {error}"}

    return {
        "passed": report.passed,
        "failures": [gate.to_dict() for gate in report.failures()],
        "warnings": [gate.to_dict() for gate in report.warnings()],
        "gates": [gate.to_dict() for gate in report.gates],
    }


# Review artifacts a person needs to accept or reject a cut. They stay in the
# work directory; only the upload folder is minimal (publish_upload copies
# master.mp4, cover.jpg and metadata.txt into Video_N).
KEPT_OUTPUTS = frozenset(
    {
        "master.mp4",
        "cover.jpg",
        "metadata.json",
        "cut_review.jpg",
        "script.txt",
        "captions.srt",
        "asset_manifest.json",
        "build_report.json",
        "qa_report.json",
        "qa_context.json",
        "qa_extra.json",
        "claims.json",
        "claims_approval.json",
        "manifest.json",
        "manifest.json.v1.bak",
        "run_state.json",
        ".run.lock",
        ".checkpoints",
        "events.jsonl",
        "edl.json",
        "research_report.json",
    }
)


def _prune_outputs(work: Path) -> None:
    # Drop only the large intermediates (preview, platform copies, audio stems,
    # scratch). The review record stays in the work directory; the upload folder
    # is the minimal deliverable. SIDEPLOT_KEEP_REPORTS=1 keeps everything.
    if os.getenv("SIDEPLOT_KEEP_REPORTS", "").lower() in {"1", "true", "yes"}:
        return
    for child in work.iterdir():
        if child.name in KEPT_OUTPUTS:
            continue
        if child.is_dir():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)


_FICTION_DISCLOSURE = "A work of fiction."


def _platform_metadata(package: Mapping[str, Any], *, fiction: bool | None) -> dict[str, Any]:
    """Flat platform copy with a mandatory fiction disclosure restored.

    Metadata overrides may replace generated copy, but they cannot remove the
    intent a validated package declared. When that intent is fiction the
    disclosure is re-asserted in both descriptions before the upload sees them;
    factual and legacy packages keep their copy byte for byte.
    """
    copy = dict(package["metadata"])
    if not fiction:
        return copy
    for key in ("youtube_description", "instagram_caption"):
        text = str(copy.get(key) or "").strip()
        if not text or _FICTION_DISCLOSURE.casefold() in text.casefold():
            continue
        copy[key] = f"{text}\n\n{_FICTION_DISCLOSURE}"
    return copy


def _metadata_payload(package: Mapping[str, Any]) -> dict[str, Any]:
    """Build the run's metadata.json, carrying the validated package intent."""
    intent = package.get("intent")
    fiction = intent.get("fiction") if isinstance(intent, Mapping) else None
    payload: dict[str, Any] = {
        "content_id": package["content_id"],
        "topic": package["topic"],
        "platforms": {name: _platform_metadata(package, fiction=fiction) for name in package["platforms"]},
        "research_sources": package.get("sources", []),
        "cover": "cover.jpg",
    }
    if isinstance(fiction, bool):
        payload["fiction"] = fiction
    return payload


def _ledger_candidate(package: Mapping[str, Any]) -> dict[str, str]:
    """Title, premise and hook of this package, as the topic ledger compares them."""
    copy = next(iter(_metadata_payload(package)["platforms"].values()), {})
    return {
        "title": str(copy.get("youtube_title") or ""),
        "premise": str(package.get("topic") or ""),
        "hook": str((package.get("hook") or {}).get("overlay_text") or ""),
    }


def _refuse_duplicate_topic(package: Mapping[str, Any]) -> None:
    """Refuse a package whose title/premise/hook near-duplicates an earlier video (a re-run of itself is fine)."""
    from pipeline.topic_ledger import check

    verdict = check(_ledger_candidate(package), lane="sideplot")
    others = [m for m in verdict.matches if m.get("entry_id") != package["content_id"]]
    if others:
        raise ValueError(
            "Near-duplicate of an earlier video; regenerate the plan with a new angle: "
            + "; ".join(f"{m['field']} {m['similarity']:.2f} ~ {m['against']!r}" for m in others[:3])
        )


def _record_topic(package: Mapping[str, Any], run_id: str, arms: Mapping[str, str], manifest: list[dict[str, Any]]) -> None:
    """Remember this build in the topic ledger. Never fails a finished render."""
    from pipeline.topic_ledger import record

    try:
        record({
            "id": package["content_id"], "lane": "sideplot", "run_id": run_id, **_ledger_candidate(package),
            "assets": [str(a.get("source_url") or a.get("id")) for a in manifest if isinstance(a, dict) and (a.get("source_url") or a.get("id"))],
            "status": "generated", "arm_labels": dict(arms),
        })
    except Exception:  # noqa: BLE001 - bookkeeping only
        pass


def _run_analytics_block(cues: Any | None = None) -> dict[str, Any]:
    """Sanitized local planning evidence for the build report.

    Every call path (CLI, ``build_from_script`` and a direct ``run_sideplot``)
    gets the same advisory block because it is written by the runner itself,
    in the report it already persists. The local report is read only: no
    refresh or other network call is made here. A caller that already read the
    evidence may pass ``cues`` so the printed and recorded views cannot drift;
    otherwise the default reader is used. Evidence is advisory and never
    changes the package, its fingerprint or any paid cache key.
    """
    from pipeline.sideplot_feedback import analytics_block, planning_cues, unavailable

    try:
        resolved = cues if cues is not None else planning_cues()
        return analytics_block(resolved)
    except Exception as error:  # noqa: BLE001 - analytics must never fail a render
        return analytics_block(unavailable(f"analytics unavailable: {error}", status="unavailable"))


def run_sideplot(
    package_path: str | Path,
    *,
    force_refresh: bool = False,
    output_root: str | Path | None = None,
    resume_run_id: str | None = None,
    cache_root: str | Path | None = None,
    cues: Any | None = None,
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
    provider = _narration_provider(package)
    if provider == "elevenlabs":
        from pipeline.audio.elevenlabs_tts import elevenlabs_key

        if not elevenlabs_key():
            needed_keys.append("ELEVENLABS_API_KEY")
    elif provider == "openrouter" and not os.getenv("OPENROUTER_API_KEY", "").strip():
        needed_keys.append("OPENROUTER_API_KEY")
    if any(asset.get("acquisition") == "search" for asset in package["assets"]) and not os.getenv("PEXELS_API_KEY", "").strip():
        needed_keys.append("PEXELS_API_KEY")
    if _caption_timing_mode(package) == "scribe" and not os.getenv("NVIDIA_API_KEY", "").strip():
        # Measured word timing is transcribed by NVIDIA Parakeet, not ElevenLabs;
        # narration timing and a supplied word_timing_file need no key at all.
        needed_keys.append("NVIDIA_API_KEY (or set captions.timing to 'narration')")
    if needed_keys:
        raise RuntimeError("Missing required configuration before acquisition: " + ", ".join(needed_keys))
    if not resume_run_id and not package.get("test_only"):
        _refuse_duplicate_topic(package)
    package_dir = Path(package["_package_path"]).parent
    root = Path(output_root).expanduser().resolve() if output_root else package_dir / "output"
    # Voice and asset caches can be shared by every build of the same content,
    # so an edited plan does not re-synthesise or re-download unchanged media.
    cache = Path(cache_root).expanduser().resolve() if cache_root else root
    run_id = resume_run_id or (datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f") + "_" + slugify(package["content_id"], 24))
    work = root / slugify(package["content_id"]) / run_id
    package_digest = file_hash(package["_package_path"])
    global_inputs = {"version": SIDEPLOT_RUN_STATE_VERSION, "package_sha256": package_digest}
    def check_resume() -> None:
        # Validate any shared checkpoint before touching reports or legacy state.
        previous_state = RunState.peek(work, lane="sideplot")
        if previous_state:
            stored_hash = previous_state.metadata.get("package_sha256")
            if stored_hash is None:
                verified = previous_state.run_fingerprint == inputs_fingerprint(global_inputs)
            else:
                verified = stored_hash == package_digest
            if not verified:
                raise ValueError("Cannot resume: production package changed or cannot be verified")
        manifest_path = work / "manifest.json"
        if manifest_path.is_file():
            prior = json.loads(manifest_path.read_text(encoding="utf-8"))
            if prior.get("package_sha256") != package_digest:
                raise ValueError("Cannot resume: production package changed since the run started")
            if prior.get("status") in {"READY_FOR_REVIEW", "TEST_ONLY_RENDER"}:
                raise ValueError("Run is already complete; start a new run to render changes")
        elif previous_state is None:
            raise ValueError(f"Cannot resume {run_id}: run manifest is missing")
        elif previous_state.status == "complete":
            raise ValueError("Run is already complete; start a new run to render changes")
        if previous_state is None:
            RunState.peek_legacy(work, lane="sideplot")
            _verify_legacy_asset_evidence(work, package)
    if resume_run_id:
        check_resume()
    else:
        work.mkdir(parents=True, exist_ok=False)
    with run_lock(work):
        # The first read is advisory: recheck once ownership is acquired.
        if resume_run_id:
            check_resume()
        state = RunState.load_or_create(
            work, lane="sideplot",
            inputs=global_inputs,
            stage_inputs=_sideplot_stage_inputs(package, provider),
            roots={"work": work},
            independent_groups=({"audio", "visuals"},),
        )
        state.set_metadata("package_sha256", package_digest)
        # Guards passed: this attempt replaces any verdict an earlier attempt left.
        try:
            _invalidate_qa_report(work)
        finally:
            _remove_stale_build_report(work)
        atomic_write_json(work / "manifest.json", {"run_id": run_id, "content_id": package["content_id"], "status": "RUNNING", "package": package["_package_path"], "package_sha256": package_digest})
        report: dict[str, Any] = {"content_id": package["content_id"], "run_id": run_id, "stages": {}, "stage_seconds": {}, "status": "RUNNING", "warnings": [], "analytics": _run_analytics_block(cues)}
        current_stage = "asset_acquisition"
        qa_verdict_written = False
        active_checkpoint = None
        try:
            phase_started = time.monotonic()
            checkpoint = work / ".checkpoints" / "assets"
            def acquire_work() -> list[Path]:
                resolved, records = acquire_assets(package, work, force=force_refresh, cache_dir=cache / "cache" / "assets" / slugify(package["content_id"]))
                checkpoint.mkdir(parents=True, exist_ok=True)
                paths = {}
                artifacts = []
                for index, (asset_id, source) in enumerate(resolved.items()):
                    destination = checkpoint / (str(index) + Path(source).suffix)
                    shutil.copyfile(source, destination)
                    paths[asset_id] = destination.name
                    artifacts.append(destination)
                snapshot = checkpoint / "assets.json"
                atomic_write_json(snapshot, {"paths": paths, "manifest": records})
                return [snapshot, *artifacts]
            execute_stage(state, "assets", acquire_work)
            snapshot_data = json.loads((checkpoint / "assets.json").read_text(encoding="utf-8"))
            assets = {key: checkpoint / name for key, name in snapshot_data["paths"].items()}
            asset_manifest = snapshot_data["manifest"]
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
            narration_dir = work / ".checkpoints" / "narration"
            def narration_work() -> list[Path]:
                segments, hits = _generate_narration(package, tts_dir, force=force_refresh)
                narration_dir.mkdir(parents=True, exist_ok=True)
                recorded = []
                entries = []
                for index, (source, seconds) in enumerate(segments):
                    target = narration_dir / (str(index) + Path(source).suffix)
                    shutil.copyfile(source, target)
                    recorded.append(target)
                    entries.append({"path": target.name, "duration": seconds})
                snapshot = narration_dir / "narration.json"
                atomic_write_json(snapshot, {"segments": entries, "cache_hits": hits})
                return [snapshot, *recorded]
            execute_stage(state, "narration", narration_work)
            narration_data = json.loads((narration_dir / "narration.json").read_text(encoding="utf-8"))
            narration = [(narration_dir / entry["path"], entry["duration"]) for entry in narration_data["segments"]]
            cache_hits = narration_data["cache_hits"]
            report["stages"]["voice"] = "complete"
            report["stage_seconds"]["voice"] = round(time.monotonic() - phase_started, 2)
            report["voice_cache_hits"] = cache_hits
            report["voice_provider"] = provider
            report["voice_model"] = _narration_model(package, provider)
            if provider == "elevenlabs":
                # ``cache_hit`` is a reliable per-request flag (set inside the cache
                # lock): a hit reused the paid take, a miss bought a new one. Report
                # that fact only; never infer a price from the character count.
                report["voice_request"] = "cached" if cache_hits else "paid"
                narrator = _elevenlabs_config(package)
                report["voice_identity"] = {
                    "voice_id": narrator.voice_id,
                    "model": narrator.model,
                    "voice_settings": narrator.voice_settings(),
                    "seed": narrator.seed,
                    # Provenance: only the directives actually present in the text
                    # that was submitted (and paid for), not a beat-map inference.
                    "delivery_tags": _submitted_directives(package, narrator),
                }
            scenes, duration = _timeline(package, narration)
            if abs(duration - float(package["target_duration"])) > 3:
                report["warnings"].append(f"Measured duration {duration:.1f}s differs from target {float(package['target_duration']):.1f}s; target is advisory.")
            duration = _reserve_ending(package, scenes, duration, profile=SIDELPLOT_PROFILE)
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
            # Workers produce files only; state changes are serialized by the executor.
            current_stage = "audio_mix"
            phase_started = time.monotonic()
            profile = SIDELPLOT_PROFILE
            parallel_dir = work / ".checkpoints" / "media"
            parallel_dir.mkdir(parents=True, exist_ok=True)
            visual_error = []

            def audio_work() -> list[Path]:
                mix = parallel_dir / "final_mix.wav"
                stem = parallel_dir / "narration.wav"
                _mix_audio(package, scenes, assets, duration, mix, stem)
                return [mix, stem]

            def visuals_work() -> list[Path]:
                try:
                    source = _render_visuals(package, scenes, assets, scratch, duration)
                    target = parallel_dir / "visuals.mp4"
                    shutil.copyfile(source, target)
                    return [target]
                except BaseException as error:
                    visual_error.append(error)
                    raise

            try:
                media = execute_stages_parallel(state, {"audio": audio_work, "visuals": visuals_work}, max_workers=2)
            except BaseException as error:
                if visual_error and error is visual_error[0]:
                    current_stage = "render"
                raise
            shutil.copyfile(media["audio"][0], scratch / "final_mix.wav")
            shutil.copyfile(media["audio"][1], scratch / "narration.wav")
            visuals = media["visuals"][0]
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
            hook = _hook_overlay(package, scenes)
            if hook:
                overlays.append(hook)
            cta = _cta_overlay(package, scenes, duration, profile=profile)
            if cta:
                overlays.append(cta)
                report["cta"] = {"text": cta[0], "start": cta[1], "end": cta[2], "position": cta[3], "visible_seconds": round(cta[2] - cta[1], 3)}
            elif package.get("_cta_decision", {}).get("reason") == "ceiling":
                report["warnings"].append(
                    f"CTA omitted: the measured edit is {duration:.1f}s, so adding the {_CTA_HOLD_SECONDS:.1f}s "
                    f"sign-off hold would breach the under-{_CHANNEL_DURATION_CEILING_SECONDS:.0f}s Sideplot brief; "
                    f"narration and its measured timings were left unchanged. Shorten the script (or the final "
                    f"scene's hold) by at least {_CTA_HOLD_SECONDS:.1f}s to restore the sign-off, or keep the "
                    f"invitation in platform copy."
                )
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
            master = work / "master.mp4"
            sub_path = _filter_path(ass_path)
            video_inputs = ["-i", str(visuals)]
            logo = package.get("branding", {}).get("resolved_logo")
            if logo:
                video_inputs += ["-loop", "1", "-framerate", "30", "-i", logo]
                position = package["branding"].get("logo_position", "top_left")
                x, y = ("w-overlay_w-80", "h-overlay_h-300") if position == "bottom_right" else ("80", "140")
            fonts_dir = Path(__file__).resolve().parents[2] / "assets" / "fonts"
            subtitles = (f"ass='{sub_path}'" + (f":fontsdir='{_filter_path(fonts_dir)}'" if fonts_dir.is_dir() else "")
                         if captions or overlays else "null") + "," + _BT709_FILTER
            if logo:
                filter_graph = f"[1:v]scale=w=180:h=100:force_original_aspect_ratio=decrease[logo];[0:v][logo]overlay=x={x}:y={y}:eof_action=repeat:shortest=1[brand];[brand]{subtitles}[v]"
                video_map = "[v]"
                audio_index = 2
            else:
                filter_graph = f"[0:v]{subtitles}[v]"
                video_map = "[v]"
                audio_index = 1
            render_metadata = work / ".checkpoints" / "render.json"
            def render_work() -> list[Path]:
                _run(["ffmpeg", "-y", "-v", "error", *video_inputs, "-i", str(scratch / "final_mix.wav"), "-filter_complex", filter_graph, "-map", video_map, "-map", f"{audio_index}:a:0", "-c:v", "libx264", "-preset", profile.video_preset, "-crf", str(profile.video_crf), "-maxrate", "8M", "-bufsize", "16M", *_BT709_TAGS, "-ar", "48000", "-c:a", "aac", "-b:a", profile.audio_bitrate, "-shortest", "-movflags", "+faststart", str(master)])
                cover_record = _cover_frame(package, visuals, duration, work, profile=profile)
                atomic_write_json(render_metadata, cover_record)
                return [master, work / "cover.jpg", render_metadata]
            execute_stage(state, "render", render_work)
            report["cover"] = json.loads(render_metadata.read_text(encoding="utf-8"))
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
            _write_cut_review(master, scenes, work / "cut_review.jpg")
            metadata = _metadata_payload(package)
            from pipeline.topic_ledger import stamp_arm_labels

            arms = stamp_arm_labels(
                metadata, title=_ledger_candidate(package)["title"], hook=_ledger_candidate(package)["hook"],
                cover_layout="text_overlay" if _cover_text(package) else "frame_only", pacing=profile.name,
            )
            report["experiment_arms"] = arms
            atomic_write_json(work / "metadata.json", metadata)
            atomic_write_json(work / "asset_manifest.json", {"assets": asset_manifest})
            probe = probe_media(master)
            current_stage = "qa"
            phase_started = time.monotonic()
            state.begin_stage("qa")
            active_checkpoint = "qa"
            qa_errors, qa = _quality_report(
                package, scenes, captions, assets, probe, master, duration,
                caption_source=caption_source, profile=profile, asset_records=asset_manifest,
            )
            from pipeline.qa.gates import GateContext, Status, gates_for_lane, run_gates
            strict_qa = _sideplot_strict_qa()
            lane_extra = _prepare_lane_qa_inputs(package, captions, work)
            # Production stays on the Sideplot shared verdict; content, claims
            # and story_timing still have to run before READY_FOR_REVIEW.
            lane_gates = [
                (gate_id, gate) for gate_id, gate in gates_for_lane("sideplot") if gate_id != "production"
            ]
            # Every gate runs here; the verdict is written once, after the last one.
            shared_report = run_gates(
                [
                    ("render", lambda ctx: _render_gate(qa_errors, master)),
                    ("deliverables", lambda ctx: _deliverables_gate({
                        "master.mp4": master,
                        "cover.jpg": work / "cover.jpg",
                        "metadata.json": work / "metadata.json",
                        "asset_manifest.json": work / "asset_manifest.json",
                    })),
                    ("production", lambda ctx: _shared_qa_gate(qa["production_qa"], master, strict=strict_qa)),
                    *lane_gates,
                ],
                GateContext(run_id, "sideplot", work, master, lane_extra),
            )
            report["warnings"].extend(qa["warnings"])
            # Hard = checker ERROR (incl. exception) or a FAIL that strict mode made
            # blocking. Lane content/claims/story_timing FAILs also stop READY.
            # A warn-only FAIL is still reviewable; it is only refused queue admission.
            hard_failures = [
                result for result in shared_report.results
                if result.status == Status.ERROR
                or (result.status == Status.FAIL and result.evidence.get("hard"))
                or (
                    result.gate_id in _LANE_READY_GATES
                    and result.status == Status.FAIL
                    and result.blocks_publish
                )
            ]
            if hard_failures:
                messages = [result.message for result in hard_failures]
                report.update({"status": "FAILED_QA", "qa_errors": messages})
                _write_qa_report(work, shared_report, {"status": "FAILED_QA", **qa})
                qa_verdict_written = True
                raise RuntimeError("QA failed: " + "; ".join(messages))
            if shared_report.blocks_publish:
                report["warnings"].append(
                    "Warn-only production QA failure: the render stays reviewable but is not queue-admissible."
                )
            report["stage_seconds"]["qa"] = round(time.monotonic() - phase_started, 2)
            current_stage = "finalize"
            outputs = ["master.mp4", "cover.jpg", "cut_review.jpg", "script.txt", "captions.srt", "metadata.json", "asset_manifest.json", "build_report.json", "qa_report.json", "manifest.json", "edl.json", "research_report.json"]
            if profile.keep_platform_copies:
                outputs += ["instagram_reel.mp4", "youtube_short.mp4"]
            if profile.keep_preview:
                outputs.append("preview.mp4")
            if profile.keep_audio_stems:
                outputs += ["audio/narration.wav", "audio/final_mix.wav"]
            report.update({"status": "TEST_ONLY_RENDER" if package.get("test_only") else "READY_FOR_REVIEW", "duration_seconds": probe["duration_seconds"], "media": probe, "qa": qa["summary"]["production_qa_status"], "output_files": sorted(outputs), "tts_characters": sum(len(scene["narration"]) for scene in package["scenes"]), "tts_model": _narration_model(package, provider), "elapsed_seconds": round(time.monotonic() - started, 2)})
            _write_qa_report(work, shared_report, {
                "status": report["status"], **qa, "master_sha256": file_hash(master),
                "timeline_duration_seconds": duration, "scene_count": len(scenes),
                "caption_count": len(captions), "asset_count": len(asset_manifest),
            })
            qa_verdict_written = True
            state.complete_stage("qa", [work / "qa_report.json"])
            active_checkpoint = None
            state.begin_stage("build")
            active_checkpoint = "build"
            atomic_write_json(work / "manifest.json", {"run_id": run_id, "content_id": package["content_id"], "status": report["status"], "package": package["_package_path"], "package_sha256": package_digest})
            atomic_write_json(work / "build_report.json", report)
            state.complete_stage("build", [work / "build_report.json", work / "metadata.json", work / "asset_manifest.json"])
            active_checkpoint = None
            state.mark_complete()
            shutil.rmtree(scratch, ignore_errors=True)
            _prune_outputs(work)
            if not package.get("test_only"):
                _record_topic(package, run_id, arms, asset_manifest)
            return work
        except StaleOperationError:
            # A newer attempt owns the state; never overwrite its reports.
            raise
        except Exception as error:
            if active_checkpoint:
                try:
                    state.fail_stage(active_checkpoint, str(error), error_type=type(error).__name__)
                except StaleOperationError:
                    raise  # Do not write reports after another attempt takes ownership.
                except Exception:
                    pass  # Preserve the original failure when failure recording itself fails.
            status = "FAILED_QA" if current_stage == "qa" else "FAILED_STAGE"
            report.update({"status": status, "failed_stage": current_stage, "error": str(error), "elapsed_seconds": round(time.monotonic() - started, 2)})
            if status == "FAILED_QA" and not qa_verdict_written:
                # QA failed before its gates produced a verdict: one blocking ERROR report, written once.
                from pipeline.qa.gates import GateResult, Status

                incomplete = QaReport(run_id, "sideplot", [GateResult(
                    "qa", Status.ERROR, f"QA could not complete: {error}", {"hard": True}, True)],
                    datetime.now(timezone.utc).isoformat())
                _write_qa_report(work, incomplete, {"status": status, "errors": [str(error)]})
                qa_verdict_written = True
            if status == "FAILED_STAGE":
                try:
                    _invalidate_qa_report(work)
                except RuntimeError as invalidate_error:
                    report["qa_invalidation_error"] = str(invalidate_error)
            atomic_write_json(work / "manifest.json", {"run_id": run_id, "content_id": package["content_id"], "status": status, "failed_stage": current_stage, "package": package["_package_path"], "package_sha256": package_digest, "error": str(error)})
            atomic_write_json(work / "build_report.json", report)
            raise
