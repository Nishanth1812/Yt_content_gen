"""Resumable artifact storage for staged video generation runs.

The pipeline writes user-facing artifacts outside the source tree and records
enough metadata to resume a run without repeating expensive work.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


STAGES = ("trends", "scripts", "audio", "assets", "render", "qa", "package")

# Filename of the pre-v2 manifest written by RunManifest (and the Sideplot runner).
LEGACY_MANIFEST_FILENAME = "manifest.json"

# Lane for each ``inputs.mode`` value that RunManifest records at creation. This explicit
# field is the only lane signal in a schema_version 1 manifest; it is never guessed from names.
LEGACY_MODE_LANES = {"shorts": "plotflicks", "brief": "brief", "clipnova": "clipnova"}


def lane_for_legacy_mode(mode: Any) -> str | None:
    """Return the lane for a legacy ``inputs.mode`` value, or None when it is not recognised."""
    return LEGACY_MODE_LANES.get(mode) if isinstance(mode, str) else None


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def slugify(value: str, limit: int = 64) -> str:
    """Return a stable, filesystem-safe slug for a user-facing name."""
    text = re.sub(r"[^A-Za-z0-9]+", "-", (value or "run").strip()).strip("-")
    return (text or "run")[:limit].lower()


def content_hash(*values: Any) -> str:
    """Hash structured values deterministically for cache keys."""
    normalized: list[Any] = []
    for value in values:
        if isinstance(value, bytes):
            normalized.append({"__bytes__": value.hex()})
        elif isinstance(value, Path):
            normalized.append({"__path__": str(value)})
        else:
            normalized.append(value)
    payload = json.dumps(normalized, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def file_hash(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    """Hash a file without loading the complete media file into memory."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as source:
        while chunk := source.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_text(path: str | Path, text: str) -> Path:
    """Write text atomically so interrupted stages do not leave partial JSON."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{destination.stem}.", suffix=".tmp", dir=destination.parent
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp_name, destination)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return destination


def atomic_write_json(path: str | Path, payload: Mapping[str, Any]) -> Path:
    return atomic_write_text(
        path,
        json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
    )


def artifact_paths_exist(artifact: Any) -> bool:
    """Validate recorded artifact paths without requiring media decoding."""
    path_keys = {
        "path", "directory", "video", "thumbnail", "metadata", "visual",
        "audio", "scripts", "assets", "final",
    }
    if isinstance(artifact, Mapping):
        for key, value in artifact.items():
            if key in path_keys and isinstance(value, str) and value:
                if not Path(value).exists():
                    return False
            elif isinstance(value, (Mapping, list, tuple)) and not artifact_paths_exist(value):
                return False
        return True
    if isinstance(artifact, (list, tuple)):
        return all(artifact_paths_exist(item) for item in artifact)
    return True


@dataclass(frozen=True)
class ContentLayout:
    """Filesystem layout for the external Content workspace."""

    root: Path

    @classmethod
    def from_value(cls, value: str | Path) -> "ContentLayout":
        return cls(Path(value).expanduser())

    @property
    def scripts_root(self) -> Path:
        return self.root / "Scripts"

    @property
    def assets_root(self) -> Path:
        return self.root / "Assets"

    @property
    def final_root(self) -> Path:
        return self.root / "Final Videos"

    @property
    def asset_library(self) -> Path:
        return self.assets_root / "library"

    @property
    def asset_music(self) -> Path:
        return self.asset_library / "music"

    @property
    def asset_sfx(self) -> Path:
        return self.asset_library / "audio" / "sfx"

    @property
    def asset_visuals(self) -> Path:
        return self.asset_library / "visuals"

    @property
    def asset_cache(self) -> Path:
        return self.assets_root / "cache"

    def ensure_base(self) -> dict[str, Path]:
        paths = {
            "scripts_root": self.scripts_root,
            "assets_root": self.assets_root,
            "final_root": self.final_root,
            "asset_library": self.asset_library,
            "asset_music": self.asset_music,
            "asset_sfx": self.asset_sfx,
            "asset_visuals": self.asset_visuals,
            "asset_cache": self.asset_cache,
        }
        for path in paths.values():
            path.mkdir(parents=True, exist_ok=True)
        return paths

    def ensure_run(self, run_id: str) -> dict[str, Path]:
        self.ensure_base()
        paths = {
            "scripts": self.scripts_root / run_id,
            "assets": self.assets_root / "runs" / run_id,
            "final": self.final_root / run_id,
        }
        for path in paths.values():
            path.mkdir(parents=True, exist_ok=True)
        return paths

    def manifest_path(self, run_id: str) -> Path:
        return self.final_root / run_id / LEGACY_MANIFEST_FILENAME


class RunManifest:
    """Persistent state and timings for one resumable pipeline run."""

    def __init__(self, run_id: str, layout: ContentLayout, data: dict[str, Any]):
        self.run_id = run_id
        self.layout = layout
        self.data = data

    @classmethod
    def create(
        cls,
        run_id: str,
        layout: ContentLayout,
        inputs: Mapping[str, Any] | None = None,
        stages: tuple[str, ...] | None = None,
    ) -> "RunManifest":
        layout.ensure_run(run_id)
        stage_names = stages or STAGES
        stages_data = {
            name: {
                "status": "pending",
                "artifact": None,
                "cache_hit": False,
                "duration_seconds": None,
                "error": None,
            }
            for name in stage_names
        }
        return cls(
            run_id,
            layout,
            {
                "schema_version": 1,
                "run_id": run_id,
                "created_at": utc_now(),
                "updated_at": utc_now(),
                "inputs": dict(inputs or {}),
                "stages": stages_data,
            },
        )

    @classmethod
    def load(cls, path: str | Path) -> "RunManifest":
        manifest_path = Path(path)
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        layout = ContentLayout(manifest_path.parents[2])
        return cls(data["run_id"], layout, data)

    def start_stage(self, stage: str) -> None:
        self._stage(stage)["status"] = "running"
        self._stage(stage)["started_at"] = utc_now()
        self._stage(stage)["error"] = None
        self.data["updated_at"] = utc_now()

    def finish_stage(
        self,
        stage: str,
        artifact: Any = None,
        *,
        cache_hit: bool = False,
        duration_seconds: float | None = None,
    ) -> None:
        record = self._stage(stage)
        record.update(
            {
                "status": "completed",
                "artifact": artifact,
                "cache_hit": cache_hit,
                "duration_seconds": duration_seconds,
                "finished_at": utc_now(),
                "error": None,
            }
        )
        self.data["updated_at"] = utc_now()

    def fail_stage(self, stage: str, error: str, duration_seconds: float | None = None) -> None:
        record = self._stage(stage)
        record.update(
            {
                "status": "failed",
                "error": error,
                "duration_seconds": duration_seconds,
                "finished_at": utc_now(),
            }
        )
        self.data["updated_at"] = utc_now()

    def is_complete(self, stage: str) -> bool:
        return self._stage(stage).get("status") == "completed"

    def is_resumable(self, stage: str) -> bool:
        record = self._stage(stage)
        return record.get("status") == "completed" and artifact_paths_exist(
            record.get("artifact")
        )

    def is_audio_resumable(self) -> bool:
        """Reuse audio only when new runs also persisted measured timing.

        Manifests created before segmented narration had no timing key. Those
        legacy one-track artifacts remain resumable for backward compatibility.
        """
        if not self.is_resumable("audio"):
            return False
        artifact = self.data["stages"]["audio"].get("artifact")
        if not isinstance(artifact, Mapping):
            return False
        if "audio_timeline" not in artifact:
            return True
        timeline = artifact.get("audio_timeline")
        if not isinstance(timeline, Mapping):
            return False
        try:
            duration = float(timeline.get("duration_seconds", 0.0))
        except (TypeError, ValueError):
            return False
        return duration > 0.0 and isinstance(timeline.get("segments"), list)

    def write(self) -> Path:
        path = self.layout.manifest_path(self.run_id)
        return atomic_write_json(path, self.data)

    def _stage(self, stage: str) -> dict[str, Any]:
        if stage not in self.data["stages"]:
            raise KeyError(f"Unknown pipeline stage: {stage}")
        return self.data["stages"][stage]


class CacheStore:
    """Small JSON cache with corruption tolerance and stable keys."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def key_for(self, *values: Any) -> str:
        return content_hash(*values)

    def path_for(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get_json(self, key: str) -> Any | None:
        path = self.path_for(key)
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, TypeError):
            return None

    def put_json(self, key: str, payload: Any) -> Path:
        return atomic_write_json(self.path_for(key), payload if isinstance(payload, dict) else {"value": payload})

    def get_value(self, key: str) -> Any | None:
        payload = self.get_json(key)
        if not isinstance(payload, dict):
            return payload
        return payload.get("value", payload)
