"""Persistent registry of ClipNova clips that have already been rendered.

Auto-discovery filters against this registry so the same clip is never
picked twice across runs. Only successfully rendered clips are recorded.
"""

import json
from pathlib import Path

from pipeline.artifacts import atomic_write_json

from .models import ClipSource

_REGISTRY_NAME = "used_clips.json"
_SCHEMA_VERSION = 1


def used_clips_path(content_root: str | Path) -> Path:
    root = Path(content_root).expanduser()
    return root / "ClipNova" / _REGISTRY_NAME


def source_key(source: ClipSource) -> str:
    return source.download_url or str(source.local_path or "")


def load_used_clip_keys(content_root: str | Path) -> set[str]:
    path = used_clips_path(content_root)
    if not path.exists():
        return set()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        keys = payload.get("clips", [])
        return {str(item["key"]) for item in keys if isinstance(item, dict) and item.get("key")}
    except (AttributeError, OSError, ValueError, TypeError):
        return set()


def record_used_clip(content_root: str | Path, source: ClipSource) -> None:
    path = used_clips_path(content_root)
    path.parent.mkdir(parents=True, exist_ok=True)

    keys = load_used_clip_keys(content_root)
    key = source_key(source)
    if not key or key in keys:
        return
    keys.add(key)

    records = [{"key": key, "clip_id": source.clip_id, "title": source.title}]
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            records = list(existing.get("clips", []))
            existing_keys = {item.get("key") for item in records}
            if key not in existing_keys:
                records.append({"key": key, "clip_id": source.clip_id, "title": source.title})
        except (AttributeError, OSError, ValueError, TypeError):
            records = [{"key": key, "clip_id": source.clip_id, "title": source.title}]

    atomic_write_json(
        path,
        {"schema_version": _SCHEMA_VERSION, "clips": records},
    )
