"""Serialization helpers used to resume completed pipeline stages safely.

Status semantics: ``RunState.status`` is ``complete`` once ``mark_complete`` has verified every
recorded stage as intact and current. It means "every stage finished with validated outputs".
It does not carry a lane's own verdict (a QA pass or fail); lanes keep those in their reports.

Independent groups: pass ``independent_groups`` on every open; siblings do not block or
invalidate one another, while downstream stages require all siblings.

Fencing: ``complete_stage``/``fail_stage`` refuse to write when the instance no longer owns the
persisted running attempt. Fencing covers state transitions only, not side effects: a superseded
attempt may already have written its files, and the next integrity check is what catches them.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Collection, Literal, Mapping, Sequence

from core.atomic_io import atomic_write_json
from core.events import emit_event, scrub_text
from pipeline.artifacts import LEGACY_MANIFEST_FILENAME, lane_for_legacy_mode
from pipeline.story_generator import StoryBlueprint, StoryOutput
from pipeline.performance_plan import PerformancePlan
from pipeline.viral_strategy import ViralAudit

MANIFEST_SCHEMA_VERSION = 2
MANIFEST_FILENAME = "run_state.json"
LEGACY_BACKUP_SUFFIX = ".v1.bak"
_LEGACY_SHARED_SCHEMA_VERSION = 1
_LEGACY_SHARED_STAGE_STATUSES = ("pending", "running", "completed", "failed")
_LEGACY_SIDEPLOT_KEYS = ("run_id", "content_id", "status", "package", "package_sha256")
_HASH_CHUNK_BYTES = 1024 * 1024
_STAGE_STATES = ("running", "complete", "failed", "invalidated")
_RUN_STATUSES = ("running", "complete", "failed")
_STAGE_KEYS = ("state", "attempt", "operation_id", "error", "artifacts")
_MANIFEST_KEYS = ("schema_version", "lane", "inputs_fingerprint", "status", "stage_order", "stages")
# Pipeline order of each lane's stages. A migrated legacy manifest keeps its keys sorted, so the order
# comes from here. Each lane's own stage tuple must equal its entry (tests/test_run_state_migration.py).
LANE_STAGE_ORDERS: dict[str, tuple[str, ...]] = {
    "brief": ("brief", "scripts", "audio", "assets", "edit", "render", "package", "qa"),
}


class RunStateError(ValueError):
    """Base class for run-state refusals (a ``ValueError`` for backwards compatibility)."""


class RunStateCorrupt(RunStateError):
    """The manifest is unreadable, not an object, or missing required keys. Never overwritten."""


class RunStateIntegrityError(RunStateError):
    """A stage's recorded artifacts no longer match; the affected stages were invalidated."""


class StaleOperationError(RunStateError):
    """This instance does not own the persisted running attempt for the stage."""


class ArtifactOutsideRootError(RunStateError):
    """An artifact lies outside every named root, so it cannot be recorded relative to one."""


def serialize_story(story: StoryOutput) -> dict[str, Any]:
    """Convert a StoryOutput into JSON-safe, version-tolerant data."""
    return {
        "voice_script": story.voice_script,
        "subtitle_script": [list(item) for item in story.subtitle_script],
        "hook_line": story.hook_line,
        "duration_seconds": story.duration_seconds,
        "content_category": story.content_category,
        "mood": story.mood,
        "music_mood": story.music_mood,
        "visual_style": story.visual_style,
        "visual_mode": story.visual_mode,
        "blueprint": story.blueprint.to_dict() if story.blueprint else None,
        "stage_scores": story.stage_scores,
        "emotional_hook_type": story.emotional_hook_type,
        "comment_bait": story.comment_bait,
        "loop_trigger": story.loop_trigger,
        "concrete_detail": story.concrete_detail,
        "concept": story.concept,
        "audience_promise": story.audience_promise,
        "trend_topic": story.trend_topic,
        "visual_beats": story.visual_beats,
        "audio_direction": story.audio_direction,
        "self_critique": story.self_critique,
        "performance_plan": (
            story.performance_plan.to_dict() if story.performance_plan else None
        ),
        **(
            {
                "on_screen_hook": str(getattr(story, "on_screen_hook", "") or "").strip(),
            }
            if hasattr(story, "on_screen_hook")
            and str(getattr(story, "on_screen_hook", "") or "").strip()
            else {}
        ),
        **(
            {"contract_score": float(getattr(story, "contract_score"))}
            if getattr(story, "contract_score", None) is not None
            else {}
        ),
    }


def _deserialize_blueprint(payload: Mapping[str, Any] | None) -> StoryBlueprint | None:
    if not payload:
        return None
    stages = payload.get("stages", {})
    return StoryBlueprint(
        topic=str(payload.get("topic", "")),
        emotional_hook_type=str(payload.get("emotional_hook_type", "curiosity")),
        target_audience=str(payload.get("target_audience", "everyone")),
        declare=str(stages.get("declare", "")),
        assess=str(stages.get("assess", "")),
        isolate=str(stages.get("isolate", "")),
        process=str(stages.get("process", "")),
        build=str(stages.get("build", "")),
        reveal=str(stages.get("reveal", "")),
        concrete_detail=str(payload.get("concrete_detail", "")),
        comment_bait=str(payload.get("comment_bait", "")),
        loop_trigger=str(payload.get("loop_trigger", "")),
        archetype_name=str(payload.get("archetype_name", "")),
        content_category=str(payload.get("content_category", "mystery")),
        mood=str(payload.get("mood", "dark_cinematic")),
        music_mood=str(payload.get("music_mood", "tense")),
        visual_style=str(payload.get("visual_style", "atmospheric")),
    )


def deserialize_story(payload: Mapping[str, Any]) -> StoryOutput:
    """Restore a StoryOutput written by ``serialize_story``."""
    subtitles = [tuple(item) for item in payload.get("subtitle_script", [])]
    story = StoryOutput(
        voice_script=str(payload.get("voice_script", "")),
        subtitle_script=subtitles,
        hook_line=str(payload.get("hook_line", "")),
        duration_seconds=float(payload.get("duration_seconds", 0.0)),
        content_category=str(payload.get("content_category", "mystery")),
        mood=str(payload.get("mood", "dark_cinematic")),
        music_mood=str(payload.get("music_mood", "tense")),
        visual_style=payload.get("visual_style"),
        visual_mode=str(payload.get("visual_mode", "stock")),
        blueprint=_deserialize_blueprint(payload.get("blueprint")),
        stage_scores=payload.get("stage_scores"),
        emotional_hook_type=str(payload.get("emotional_hook_type", "")),
        comment_bait=str(payload.get("comment_bait", "")),
        loop_trigger=str(payload.get("loop_trigger", "")),
        concrete_detail=str(payload.get("concrete_detail", "")),
        concept=str(payload.get("concept", "")),
        audience_promise=str(payload.get("audience_promise", "")),
        trend_topic=str(payload.get("trend_topic", "")),
        visual_beats=list(payload.get("visual_beats", [])),
        audio_direction=str(payload.get("audio_direction", "")),
        self_critique=dict(payload.get("self_critique", {})),
        performance_plan=PerformancePlan.from_dict(payload.get("performance_plan")),
    )
    if "on_screen_hook" in payload:
        overlay = str(payload.get("on_screen_hook", "") or "").strip()
        if overlay:
            setattr(story, "on_screen_hook", overlay)
    if "contract_score" in payload:
        setattr(story, "contract_score", float(payload.get("contract_score", 0.0)))
    return story


def serialize_audit(audit: ViralAudit) -> dict[str, Any]:
    return asdict(audit)


def deserialize_audit(payload: Mapping[str, Any]) -> ViralAudit:
    return ViralAudit(
        score=float(payload.get("score", 0.0)),
        grade=str(payload.get("grade", "F")),
        subscores=dict(payload.get("subscores", {})),
        metrics=dict(payload.get("metrics", {})),
        strengths=list(payload.get("strengths", [])),
        risks=list(payload.get("risks", [])),
        recommendations=list(payload.get("recommendations", [])),
    )


def serialize_visual_result(result: Any, multi_asset: bool) -> dict[str, Any]:
    if not multi_asset:
        return {"multi_asset": False, "path": str(result)}
    return {
        "multi_asset": True,
        "clips": [asdict(clip) for clip in result],
    }


def deserialize_visual_result(payload: Mapping[str, Any]) -> tuple[Any, bool]:
    if payload.get("multi_asset"):
        from pipeline.advanced_visual_assembler import ClipSegment

        return [ClipSegment(**clip) for clip in payload.get("clips", [])], True
    return payload.get("path"), False


def _canonical_value(value: Any, where: str) -> Any:
    """Map run inputs onto JSON types; anything else is a ``TypeError``."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):  # tuple and list hash identically by design
        return [_canonical_value(item, where) for item in value]
    if isinstance(value, Mapping):
        canonical = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"fingerprint keys must be str, got {type(key).__name__} at {where}")
            canonical[key] = _canonical_value(item, f"{where}.{key}")
        return canonical
    raise TypeError(f"unsupported fingerprint value {type(value).__name__} at {where}")


def inputs_fingerprint(inputs: Mapping[str, Any]) -> str:
    """SHA-256 of the canonical JSON form of the run inputs.

    Keys are sorted, so key order does not matter. Tuples hash like lists.
    Non-``str`` keys and non-JSON values (Path, set, object, ...) raise ``TypeError``.
    """
    canonical = json.dumps(
        _canonical_value(dict(inputs), "inputs"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class RunState:
    """Durable, lane-tagged stage manifest that gates resumption.

    Operation-id fencing protects state writes, not external side effects.

    Assumptions:

    - Single writer per run directory. An instance remembers the attempts it began;
      ``complete_stage``/``fail_stage`` re-read the persisted manifest and raise
      ``StaleOperationError`` when another attempt has superseded it. There is no file
      lock, so two writers racing inside one read-modify-write window can still interleave.
    - Artifact paths without ``roots`` (legacy behaviour): an artifact inside ``run_dir`` is
      recorded relative to it; one outside is recorded as an absolute path. A relative entry
      that escapes ``run_dir`` (for example ``../x``) is never intact.
    - Artifact paths with ``roots`` (name -> directory): each artifact must lie inside one root
      and is recorded as ``{"root": name, "path": <relative posix path>}``, with no absolute path.
      An artifact inside no root raises ``ArtifactOutsideRootError``. A root that is not supplied
      on resume makes its artifacts unverifiable, so those stages rerun.
    - Fingerprints: ``inputs`` is the run-wide fingerprint (global inputs). ``stage_inputs`` maps
      a stage name to that stage's own inputs. A stage's fingerprint is SHA-256 over the run-wide
      fingerprint and that stage's inputs, recorded when the stage begins. A changed stage
      fingerprint invalidates that stage and everything after it; upstream stages are reused.
      A stage record without a ``fingerprint`` (written before per-stage fingerprints) is accepted
      whenever the run-wide fingerprint matches. Only fingerprints are persisted, never inputs.
    - Hashing: each artifact is hashed at most once per instance, cached by (path, mtime_ns,
      size). A rewrite that restores both mtime and size during one instance's lifetime is not
      detected by the cache; a new instance (a new process) always re-hashes.
    - ``complete_stage(name, [])`` is allowed and records ``"artifacts": []``. Such a stage
      has no artifact integrity check, but it is still tied to the inputs fingerprint and
      to upstream stages.
    - Legacy state: when ``run_state.json`` is absent but a pre-v2 ``manifest.json`` exists,
      ``load_or_create`` validates it against the caller's lane, backs it up to
      ``manifest.json.v1.bak`` and writes a v2 state whose stages are all ``invalidated``.
      Other refusals (future schema, wrong lane, malformed) never write. The ``guard`` does NOT
      run on this migration: a lane that must refuse on a legacy value checks it first with
      ``peek_legacy`` (read-only), before calling ``load_or_create``.
    - Read-only checks: ``peek`` (a v2 state) and ``peek_legacy`` (a pre-v2 manifest) never write.
    - Metadata: ``set_metadata``/``metadata`` hold run-level, non-secret values a lane needs even when
      an artifact is corrupted (for example a brief hash). They are not fingerprints and never invalidate.
    - Roots: a lane must pass the same ``roots`` on every resume. A root left out makes its artifacts
      unverifiable, so those stages rerun.
    - Status and fencing semantics are described in the module docstring.
    """

    def __init__(
        self,
        run_dir: Path,
        data: dict[str, Any],
        *,
        stage_inputs: Mapping[str, Mapping[str, Any]] | None = None,
        roots: Mapping[str, Path] | None = None,
        independent_groups: Sequence[Collection[str]] = (),
        stage_order: Sequence[str] | None = None,
    ) -> None:
        self._preferred_stage_order = tuple(stage_order or ())
        self._independent_groups = tuple(frozenset(group) for group in independent_groups)
        if any(not group or any(not isinstance(name, str) or not name for name in group) for group in self._independent_groups):
            raise ValueError("independent groups must contain stage names")
        if sum(map(len, self._independent_groups)) != len(set().union(*self._independent_groups)):
            raise ValueError("independent groups may not overlap")
        self._run_dir = Path(run_dir)
        self._data = data
        self._stage_inputs = {name: dict(values) for name, values in (stage_inputs or {}).items()}
        self._roots = {name: Path(path) for name, path in (roots or {}).items()}
        # stage name -> (operation_id, attempt) of the attempt this instance began.
        self._active: dict[str, tuple[str, int]] = {}
        # stage name -> monotonic start time of the attempt this instance began (for events).
        self._started: dict[str, float] = {}
        # (resolved path, mtime_ns, size) -> (size, sha256); one hash per artifact per instance.
        self._digests: dict[tuple[str, int, int], tuple[int, str]] = {}

    @property
    def _path(self) -> Path:
        return self._run_dir / MANIFEST_FILENAME

    @classmethod
    def load_or_create(
        cls,
        run_dir: Path,
        *,
        lane: str,
        inputs: Mapping[str, Any],
        stage_inputs: Mapping[str, Mapping[str, Any]] | None = None,
        roots: Mapping[str, Path] | None = None,
        guard: Callable[["RunState"], None] | None = None,
        stage_order: Sequence[str] | None = None,
        independent_groups: Sequence[Collection[str]] = (),
    ) -> "RunState":
        """Open or create the state. ``guard`` runs on the stored state before any write.

        ``stage_order`` is the lane's stage sequence, used only when a legacy manifest is migrated: the
        legacy file sorts its keys, so its recorded order is not the pipeline order. It defaults to
        ``LANE_STAGE_ORDERS[lane]``. Names the lane does not list follow in recorded order.

        A lane uses it to refuse a resume (raise from ``guard``) without the invalidation that a
        changed fingerprint would otherwise persist. The guard sees this same instance, so its
        integrity checks share the artifact hash cache.
        """
        run_dir = Path(run_dir)
        run_dir.mkdir(parents=True, exist_ok=True)
        stage_inputs = _checked_stage_inputs(stage_inputs)
        roots = _checked_roots(roots)
        data = {
            "schema_version": MANIFEST_SCHEMA_VERSION,
            "lane": lane,
            "inputs_fingerprint": inputs_fingerprint(inputs),
            "status": "running",
            "stage_order": [],
            "stages": {},
            "metadata": {},
        }
        state = cls(run_dir, data, stage_inputs=stage_inputs, roots=roots, independent_groups=independent_groups, stage_order=stage_order)
        if not state._path.exists():
            legacy_path = run_dir / LEGACY_MANIFEST_FILENAME
            if legacy_path.is_file():
                # Pre-v2 state: back it up and start from untrusted stages (see _migrate_legacy).
                state._data = _migrate_legacy(
                    run_dir, legacy_path, lane=lane, inputs_fingerprint=data["inputs_fingerprint"],
                    stage_order=stage_order,
                )
                return state
            atomic_write_json(state._path, data)
            return state
        stored = _parse_manifest(state._path)
        _check_manifest(stored, state._path, lane=lane)
        state._data = stored
        if guard is not None:
            guard(state)
        if stored["inputs_fingerprint"] != data["inputs_fingerprint"]:
            # Changed run inputs invalidate every stage; reuse is never inferred.
            stored["inputs_fingerprint"] = data["inputs_fingerprint"]
            state._invalidate_from(0, reason="inputs_changed")
        return state

    @classmethod
    def peek(
        cls,
        run_dir: Path,
        *,
        lane: str,
        roots: Mapping[str, Path] | None = None,
    ) -> "RunState | None":
        """Read-only view of the persisted state: never writes, never invalidates.

        Returns ``None`` when no ``run_state.json`` exists. Lanes use it to decide a refusal
        before ``load_or_create`` runs; lane and schema refusals raise as in ``load_or_create``.
        """
        run_dir = Path(run_dir)
        path = run_dir / MANIFEST_FILENAME
        if not path.exists():
            return None
        stored = _parse_manifest(path)
        _check_manifest(stored, path, lane=lane)
        return cls(run_dir, stored, roots=_checked_roots(roots))

    @classmethod
    def peek_legacy(cls, run_dir: Path, *, lane: str) -> dict[str, Any] | None:
        """Read-only view of the pre-v2 ``manifest.json`` that ``load_or_create`` would migrate.

        Returns the parsed legacy object after the same lane and shape checks, or ``None`` when
        ``run_state.json`` already exists or there is no legacy manifest. Writes nothing and makes
        no backup. A lane names its refusal here, before migration can write anything.
        """
        run_dir = Path(run_dir)
        legacy_path = run_dir / LEGACY_MANIFEST_FILENAME
        if (run_dir / MANIFEST_FILENAME).exists() or not legacy_path.is_file():
            return None
        _, legacy = _read_legacy(legacy_path)
        _adapt_legacy(legacy, legacy_path, lane=lane)
        return legacy

    @property
    def run_fingerprint(self) -> str:
        """The stored run-wide inputs fingerprint (a hash; the inputs themselves are not kept)."""
        return self._data["inputs_fingerprint"]

    @property
    def metadata(self) -> dict[str, Any]:
        """Run-level, non-secret values a lane records (for example a brief hash). A copy."""
        return copy.deepcopy(self._data.get("metadata", {}))

    def set_metadata(self, key: str, value: Any) -> None:
        """Persist one run-level value. It never invalidates a stage and is not a fingerprint.

        Use it for facts a lane must still know when an artifact it depends on is corrupted.
        Values must be JSON-serialisable and must never be secrets.
        """
        if not isinstance(key, str) or not key:
            raise ValueError("metadata key must be a non-empty string")
        new = copy.deepcopy(self._data)
        new.setdefault("metadata", {})[key] = value
        atomic_write_json(self._path, new)
        self._data = new

    def begin_stage(self, name: str) -> None:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("stage name must be a non-empty string")
        new = copy.deepcopy(self._data)
        if name not in new["stages"]:
            new["stage_order"].append(name)
            if self._preferred_stage_order:
                new["stage_order"] = _ordered_like(new["stage_order"], self._preferred_stage_order)
        previous = self._data["stages"].get(name, {}).get("artifacts", [])
        for entry in previous:
            self._forget_digest(self._resolve_entry(entry))
        record = new["stages"].setdefault(
            name, {"state": "pending", "attempt": 0, "operation_id": None,
                   "error": None, "artifacts": []}
        )
        record.update(
            state="running",
            attempt=record["attempt"] + 1,
            operation_id=uuid.uuid4().hex,
            error=None,
            artifacts=[],
            fingerprint=self._expected_stage_fingerprint(name),
        )
        # Regenerating a stage makes everything derived from it stale.
        before = self._data
        self._invalidate_data(new, new["stage_order"].index(name) + 1, preserve_group_of=name)
        new["status"] = "running"
        atomic_write_json(self._path, new)
        self._data = new
        self._active[name] = (record["operation_id"], record["attempt"])
        self._started[name] = time.monotonic()
        self._emit("stage_started", stage=name, operation_id=record["operation_id"],
                   attempt=record["attempt"])
        self._emit_invalidated(before, new, reason="upstream_restarted", caused_by=name)

    def complete_stage(
        self,
        name: str,
        artifacts: Sequence[Path],
        *,
        usage: Mapping[str, Any] | None = None,
        cost_usd: float | None = None,
    ) -> None:
        """Record ``artifacts`` (size + SHA-256) as the output of the running attempt.

        Raises ``FileNotFoundError`` if an artifact is missing, ``ArtifactOutsideRootError`` if
        roots are configured and an artifact lies in none of them (the attempt stays running),
        and ``StaleOperationError`` if this instance no longer owns the running attempt.
        ``usage``/``cost_usd`` are optional and only appear in the emitted event.
        """
        self._require_stage(name)
        new = copy.deepcopy(self._fenced_manifest(name))
        record = new["stages"][name]
        records = []
        for artifact in artifacts:
            path = Path(artifact)
            if not path.is_file():
                raise FileNotFoundError(f"artifact missing for stage {name!r}: {path}")
            records.append(self._record_for(path))
        record.update(state="complete", artifacts=records)
        atomic_write_json(self._path, new)
        self._data = new
        duration = self._finish_timer(name)
        self._active.pop(name, None)
        self._emit("stage_completed", stage=name, operation_id=record["operation_id"],
                   attempt=record["attempt"], duration_s=duration,
                   artifact_count=len(records),
                   artifacts=[{"name": Path(r["path"]).name, "size": r["size"]} for r in records],
                   usage=usage, cost_usd=cost_usd)

    def fail_stage(
        self,
        name: str,
        error: str,
        *,
        error_type: str | None = None,
        usage: Mapping[str, Any] | None = None,
        cost_usd: float | None = None,
    ) -> None:
        """Record a failed attempt. ``error`` is best-effort scrubbed (see core.events)."""
        self._require_stage(name)
        new = copy.deepcopy(self._fenced_manifest(name))
        record = new["stages"][name]
        error_text = scrub_text(str(error))
        record.update(state="failed", error=error_text, artifacts=[])
        new["status"] = "failed"
        atomic_write_json(self._path, new)
        self._data = new
        duration = self._finish_timer(name)
        self._active.pop(name, None)
        self._emit("stage_failed", stage=name, operation_id=record["operation_id"],
                   attempt=record["attempt"], duration_s=duration, error=error_text,
                   error_type=error_type, usage=usage, cost_usd=cost_usd)

    def record_resumed(self, name: str) -> None:
        """Emit ``stage_resumed`` for a stage whose recorded artifacts were validated and reused."""
        self._require_stage(name)
        record = self._data["stages"][name]
        self._emit("stage_resumed", stage=name, operation_id=record["operation_id"],
                   attempt=record["attempt"], artifact_count=len(record["artifacts"]))

    def has_stage(self, name: str) -> bool:
        return name in self._data["stages"]

    def stage_is_intact(self, name: str) -> bool:
        """True when the stage is complete and every recorded artifact still matches. Read-only."""
        self._require_stage(name)
        return self._stage_intact(name)

    def artifact_paths(self, name: str) -> list[Path]:
        """Resolved artifact paths of a ``complete`` stage, in recorded order."""
        self._require_stage(name)
        record = self._data["stages"][name]
        if record["state"] != "complete":
            raise RunStateError(f"stage {name!r} has no completed artifacts")
        paths = [self._resolve_entry(entry) for entry in record["artifacts"]]
        return [path for path in paths if path is not None]

    def attempt_of(self, name: str) -> int:
        """How many attempts of ``name`` have begun (0 before its first). Read-only."""
        self._require_stage(name)
        return int(self._data["stages"][name]["attempt"])

    def can_resume_stage(self, name: str) -> bool:
        self._require_stage(name)
        order = self._data["stage_order"]
        index = order.index(name)
        for position, stage in enumerate(order[: index + 1]):
            if stage != name and self._siblings(stage, name):
                continue
            if not self._stage_intact(stage):
                self._invalidate_from(position, preserve_group_of=stage)
                return False
            if not self._fingerprint_matches(stage):
                self._invalidate_from(position, reason="stage_inputs_changed", preserve_group_of=stage)
                return False
        return True

    @property
    def status(self) -> Literal["running", "complete", "failed"]:
        return self._data["status"]

    def mark_complete(self) -> None:
        order = self._data["stage_order"]
        if not order:
            raise RunStateError("cannot mark run complete: no stages recorded")
        for position, stage in enumerate(order):
            if not self._stage_intact(stage):
                # Stale or missing outputs: drop them from here on, persist, refuse.
                self._invalidate_from(position, preserve_group_of=stage)
                raise RunStateIntegrityError(
                    f"stage {stage!r} is not intact; run cannot be marked complete"
                )
            if not self._fingerprint_matches(stage):
                self._invalidate_from(position, reason="stage_inputs_changed", preserve_group_of=stage)
                raise RunStateIntegrityError(
                    f"stage {stage!r} was recorded with different inputs; run cannot be marked complete"
                )
        new = copy.deepcopy(self._data)
        new["status"] = "complete"
        atomic_write_json(self._path, new)
        self._data = new
        self._emit("run_completed", stage_count=len(order))

    def _stage_intact(self, name: str) -> bool:
        record = self._data["stages"][name]
        if record["state"] != "complete":
            return False
        for entry in record["artifacts"]:
            path = self._resolve_entry(entry)
            if path is None or not path.is_file():
                return False
            size, digest = self._digest(path)
            if size != entry["size"] or digest != entry["sha256"]:
                return False
        return True

    def _expected_stage_fingerprint(self, name: str) -> str:
        return inputs_fingerprint(
            {"run": self._data["inputs_fingerprint"], "stage": self._stage_inputs.get(name, {})}
        )

    def _fingerprint_matches(self, name: str) -> bool:
        recorded = self._data["stages"][name].get("fingerprint")
        if recorded is None:
            # Written before per-stage fingerprints; the run-wide fingerprint already matched.
            return True
        return recorded == self._expected_stage_fingerprint(name)

    def _siblings(self, left: str, right: str) -> bool:
        return any(left in group and right in group for group in self._independent_groups)

    def _invalidate_data(self, data: dict[str, Any], position: int, *, preserve_group_of: str | None = None) -> dict[str, Any]:
        stale = [name for name in data["stage_order"][position:]
                 if not (preserve_group_of and name != preserve_group_of and self._siblings(name, preserve_group_of))]
        for name in stale:
            data["stages"][name].update(state="invalidated", artifacts=[], error=None)
        if stale:
            data["status"] = "running"
        return data

    def _invalidate_from(self, position: int, reason: str = "integrity", *, preserve_group_of: str | None = None) -> None:
        before = self._data
        new = self._invalidate_data(copy.deepcopy(self._data), position, preserve_group_of=preserve_group_of)
        if new == self._data:
            return  # nothing changed: do not rewrite the manifest
        atomic_write_json(self._path, new)
        self._data = new
        self._emit_invalidated(before, new, reason=reason)

    def _emit(self, event: str, **fields: Any) -> None:
        # emit_event never raises, so event output cannot change run-state behaviour.
        emit_event(self._run_dir, event, **fields)

    def _finish_timer(self, name: str) -> float | None:
        started = self._started.pop(name, None)
        return None if started is None else round(time.monotonic() - started, 3)

    def _emit_invalidated(
        self, before: dict[str, Any], after: dict[str, Any], *, reason: str, **extra: Any
    ) -> None:
        stages = [
            stage
            for stage in after["stage_order"]
            if after["stages"][stage]["state"] == "invalidated"
            and before["stages"].get(stage, {}).get("state") != "invalidated"
        ]
        if stages:
            self._emit("stage_invalidated", stages=stages, reason=reason, **extra)

    def _fenced_manifest(self, name: str) -> dict[str, Any]:
        """Re-read the persisted manifest and confirm this instance still owns the attempt."""
        owned = self._active.get(name)
        persisted = _parse_manifest(self._path)
        _check_manifest(persisted, self._path, lane=None)
        record = persisted["stages"].get(name, {})
        if owned is None or (record.get("operation_id"), record.get("attempt")) != owned:
            raise StaleOperationError(
                f"stage {name!r}: this instance does not own the persisted running attempt"
            )
        if record.get("state") != "running":
            raise RunStateError(f"stage {name!r} is not running")
        return persisted

    def _require_stage(self, name: str) -> None:
        if name not in self._data["stages"]:
            raise ValueError(f"unknown stage: {name!r}")

    def _record_for(self, path: Path) -> dict[str, Any]:
        """Manifest entry for one artifact: location (root-relative or legacy) plus size and hash."""
        size, digest = self._digest(path)
        return {**self._locate(path), "size": size, "sha256": digest}

    def _locate(self, path: Path) -> dict[str, str]:
        resolved = Path(path).resolve()
        if not self._roots:
            return {"path": self._relative(resolved)}
        best: tuple[str, str, int] | None = None
        for name, root in self._roots.items():
            root_resolved = root.resolve()
            try:
                relative = resolved.relative_to(root_resolved)
            except ValueError:
                continue
            depth = len(root_resolved.parts)
            if best is None or depth > best[2]:
                best = (name, relative.as_posix(), depth)
        if best is None:
            raise ArtifactOutsideRootError(
                f"artifact {resolved} lies outside every named root: {sorted(self._roots)}"
            )
        return {"root": best[0], "path": best[1]}

    def _relative(self, path: Path) -> str:
        resolved = Path(path).resolve()
        try:
            return resolved.relative_to(self._run_dir.resolve()).as_posix()
        except ValueError:
            return str(resolved)

    def _resolve_entry(self, entry: Mapping[str, Any]) -> Path | None:
        if "root" in entry:
            root = self._roots.get(entry["root"])
            relative = entry.get("path", "")
            if root is None or Path(relative).is_absolute():
                return None  # root not supplied on resume: cannot be verified
            resolved = (root / relative).resolve()
            try:
                resolved.relative_to(root.resolve())
            except ValueError:
                return None
            return resolved
        return self._resolve(entry["path"])

    def _resolve(self, stored: str) -> Path | None:
        """Absolute entries are paths recorded outside run_dir; relative ones must stay inside."""
        candidate = Path(stored)
        if candidate.is_absolute():
            return candidate
        resolved = (self._run_dir / candidate).resolve()
        try:
            resolved.relative_to(self._run_dir.resolve())
        except ValueError:
            return None  # escapes run_dir: never intact
        return resolved

    def _digest(self, path: Path) -> tuple[int, str]:
        resolved = Path(path).resolve()
        status = resolved.stat()
        key = (str(resolved), status.st_mtime_ns, status.st_size)
        cached = self._digests.get(key)
        if cached is None:
            cached = _file_size_and_sha256(resolved)
            self._digests[key] = cached
        return cached

    def _forget_digest(self, path: Path | None) -> None:
        if path is None:
            return
        target = str(path)
        for key in [key for key in self._digests if key[0] == target]:
            del self._digests[key]


def _checked_stage_inputs(stage_inputs: Mapping[str, Mapping[str, Any]] | None) -> dict[str, dict[str, Any]]:
    """Validate per-stage inputs now: names must be strings and every value must be JSON-able."""
    if stage_inputs is None:
        return {}
    checked: dict[str, dict[str, Any]] = {}
    for name, values in stage_inputs.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("stage input names must be non-empty strings")
        if not isinstance(values, Mapping):
            raise TypeError(f"stage inputs for {name!r} must be a mapping")
        inputs_fingerprint(values)  # raises TypeError for keys or values that are not JSON
        checked[name] = dict(values)
    return checked


def _checked_roots(roots: Mapping[str, Path] | None) -> dict[str, Path]:
    if roots is None:
        return {}
    checked: dict[str, Path] = {}
    for name, root in roots.items():
        if not isinstance(name, str) or name in ("", ".", "..") or "/" in name or "\\" in name:
            raise ValueError(f"invalid root name {name!r}")
        checked[name] = Path(root)
    return checked


def _parse_manifest(path: Path) -> dict[str, Any]:
    """Read the manifest as a JSON object; anything else raises ``RunStateCorrupt``."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RunStateCorrupt(f"run_state at {path} is not valid JSON; left untouched") from exc
    if not isinstance(data, dict):
        raise RunStateCorrupt(f"run_state at {path} is not a JSON object; left untouched")
    return data


def _check_manifest(data: dict[str, Any], path: Path, lane: str | None) -> None:
    """Refuse other schemas or lanes (no overwrite); reject malformed shapes as corrupt."""
    if "schema_version" not in data:
        raise RunStateCorrupt(f"run_state at {path} has no schema_version; left untouched")
    if data["schema_version"] != MANIFEST_SCHEMA_VERSION:
        raise RunStateError(
            f"unsupported run_state schema {data.get('schema_version')!r} in {path}; "
            "refusing to overwrite"
        )
    if lane is not None and data.get("lane") != lane:
        raise RunStateError(
            f"run_state at {path} belongs to lane {data.get('lane')!r}, not {lane!r}; "
            "refusing to overwrite"
        )
    missing = [key for key in _MANIFEST_KEYS if key not in data]
    if missing:
        raise RunStateCorrupt(f"run_state at {path} is missing keys {missing}; left untouched")
    if not isinstance(data.get("metadata", {}), dict):
        raise RunStateCorrupt(f"run_state at {path} has malformed metadata; left untouched")
    stages = data["stages"]
    order = data["stage_order"]
    if data["status"] not in _RUN_STATUSES or not isinstance(order, list) or not isinstance(stages, dict):
        raise RunStateCorrupt(f"run_state at {path} has malformed status or stages; left untouched")
    for name in order:
        record = stages.get(name) if isinstance(name, str) else None
        if not isinstance(record, dict) or any(key not in record for key in _STAGE_KEYS):
            raise RunStateCorrupt(f"run_state at {path} has a malformed stage record; left untouched")
        if record["state"] not in _STAGE_STATES or not isinstance(record["artifacts"], list):
            raise RunStateCorrupt(f"run_state at {path} has a malformed stage record; left untouched")


def _invalidated(data: dict[str, Any], position: int) -> dict[str, Any]:
    """Mark every stage from ``position`` onward as invalidated, in place."""
    stale = data["stage_order"][position:]
    for stage in stale:
        data["stages"][stage].update(state="invalidated", artifacts=[], error=None)
    if stale:
        data["status"] = "running"
    return data


def _migrate_legacy(
    run_dir: Path, legacy_path: Path, *, lane: str, inputs_fingerprint: str,
    stage_order: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Migrate a pre-v2 ``manifest.json`` into a v2 ``run_state.json`` for ``lane``.

    Order matters: every refusal happens before anything is written. The original bytes are
    then kept in ``<manifest>.v1.bak``, and only after that is the v2 state written atomically.
    Legacy outputs carry no size or hash, so every recorded stage starts ``invalidated`` and
    nothing is resumable; the legacy manifest itself is left in place for the legacy CLIs.
    """
    raw, legacy = _read_legacy(legacy_path)
    preferred = stage_order if stage_order is not None else LANE_STAGE_ORDERS.get(lane)
    stage_names = _ordered_like(_adapt_legacy(legacy, legacy_path, lane=lane), preferred)
    migrated = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "lane": lane,
        "inputs_fingerprint": inputs_fingerprint,
        "status": "running",
        "stage_order": list(stage_names),
        "stages": {
            name: {"state": "invalidated", "attempt": 0, "operation_id": None, "error": None, "artifacts": []}
            for name in stage_names
        },
        "metadata": {},
        "migrated_from": {
            "file": LEGACY_MANIFEST_FILENAME,
            "backup": LEGACY_MANIFEST_FILENAME + LEGACY_BACKUP_SUFFIX,
            "sha256": hashlib.sha256(raw).hexdigest(),
        },
    }
    _write_legacy_backup(legacy_path, raw)
    atomic_write_json(run_dir / MANIFEST_FILENAME, migrated)
    return migrated


def _ordered_like(names: list[str], preferred: Sequence[str] | None) -> list[str]:
    """Legacy stage names in the lane's order; names the lane does not list keep their recorded order at the end."""
    if not preferred:
        return names
    rank = {name: index for index, name in enumerate(preferred)}
    known = sorted((name for name in names if name in rank), key=rank.__getitem__)
    return known + [name for name in names if name not in rank]


def _read_legacy(legacy_path: Path) -> tuple[bytes, dict[str, Any]]:
    """Original bytes and parsed object of a legacy manifest; anything else is corrupt."""
    raw = legacy_path.read_bytes()
    try:
        legacy = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RunStateCorrupt(f"legacy manifest at {legacy_path} is not valid JSON; left untouched") from exc
    if not isinstance(legacy, dict):
        raise RunStateCorrupt(f"legacy manifest at {legacy_path} is not a JSON object; left untouched")
    return raw, legacy


def _adapt_legacy(legacy: dict[str, Any], path: Path, *, lane: str) -> list[str]:
    """Validate a legacy manifest for ``lane`` and return its stage names in recorded order."""
    if "schema_version" not in legacy:
        if all(key in legacy for key in _LEGACY_SIDEPLOT_KEYS):
            return _adapt_sideplot(legacy, path, lane=lane)
        raise RunStateCorrupt(f"legacy manifest at {path} has no recognised shape; left untouched")
    version = legacy["schema_version"]
    if isinstance(version, bool) or version != _LEGACY_SHARED_SCHEMA_VERSION:
        raise RunStateError(
            f"unsupported legacy manifest schema {version!r} in {path}; refusing to migrate"
        )
    return _adapt_shared(legacy, path, lane=lane)


def _adapt_shared(legacy: dict[str, Any], path: Path, *, lane: str) -> list[str]:
    """Shape written by ``artifacts.RunManifest``: lane comes only from ``inputs.mode``."""
    for key in ("run_id", "inputs", "stages"):
        if key not in legacy:
            raise RunStateCorrupt(f"legacy manifest at {path} is missing {key!r}; left untouched")
    if not isinstance(legacy["run_id"], str) or not isinstance(legacy["inputs"], dict):
        raise RunStateCorrupt(f"legacy manifest at {path} is malformed; left untouched")
    if not isinstance(legacy["stages"], dict):
        raise RunStateCorrupt(f"legacy manifest at {path} has malformed stages; left untouched")
    attributed = lane_for_legacy_mode(legacy["inputs"].get("mode"))
    if attributed is None:
        raise RunStateError(
            f"legacy manifest at {path} has no recognised lane (inputs.mode); refusing to migrate"
        )
    if attributed != lane:
        raise RunStateError(
            f"legacy manifest at {path} belongs to lane {attributed!r}, not {lane!r}; "
            "refusing to migrate"
        )
    names: list[str] = []
    for name, record in legacy["stages"].items():
        if not name.strip():
            raise RunStateCorrupt(f"legacy manifest at {path} has an empty stage name; left untouched")
        if not isinstance(record, dict) or record.get("status") not in _LEGACY_SHARED_STAGE_STATUSES:
            raise RunStateCorrupt(f"legacy manifest at {path} has a malformed stage record; left untouched")
        names.append(name)
    return names


def _adapt_sideplot(legacy: dict[str, Any], path: Path, *, lane: str) -> list[str]:
    """Flat shape written by ``sideplot_runner``: no lane field, so only the caller's lane fits."""
    if not all(isinstance(legacy[key], str) for key in _LEGACY_SIDEPLOT_KEYS):
        raise RunStateCorrupt(f"legacy manifest at {path} is malformed; left untouched")
    if lane != "sideplot":
        raise RunStateError(
            f"legacy sideplot manifest at {path} cannot be attributed to lane {lane!r}; "
            "refusing to migrate"
        )
    return []  # this shape records no stage names, so nothing can be resumed


def _write_legacy_backup(legacy_path: Path, raw: bytes) -> Path:
    """Keep the original bytes at ``<manifest>.v1.bak``. An identical backup is reused; a different one is never overwritten."""
    backup = legacy_path.with_name(legacy_path.name + LEGACY_BACKUP_SUFFIX)
    if backup.exists():
        _require_identical_backup(backup, raw, legacy_path)
        return backup
    fd, staged_name = tempfile.mkstemp(dir=str(legacy_path.parent), prefix=".v1bak-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(staged_name, backup)  # atomic, and fails rather than overwriting
        except FileExistsError:
            _require_identical_backup(backup, raw, legacy_path)
    finally:
        os.unlink(staged_name)
    return backup


def _require_identical_backup(backup: Path, raw: bytes, legacy_path: Path) -> None:
    if backup.read_bytes() != raw:
        raise RunStateError(
            f"backup {backup} already exists with different bytes; refusing to migrate {legacy_path}"
        )


def _file_size_and_sha256(path: Path) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b""):
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()
