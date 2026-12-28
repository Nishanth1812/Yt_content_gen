"""JSON/artifact-backed run state with validated transitions, leases and resume.

Mirrors the manifest-per-stage pattern in ``src/pipeline/artifacts.py`` and the
locked-state pattern in ``src/backend/queue_manager.py``; it does not modify either.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from filelock import FileLock

from pipeline.artifacts import atomic_write_json

from intelligence.contracts import RunState, StepRecord

STEP_ORDER = ("prepare", "research", "strategy", "finalize")
DONE = "done"


class CheckpointCorrupt(RuntimeError):
    """A checkpoint file exists but cannot be read or validated as state."""


class CheckpointExists(RuntimeError):
    """A checkpoint already exists; creating state again would discard progress."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_now() -> str:
    return _now().isoformat()


class CheckpointStore:
    """Persist stage outputs before advancing state; resume from last valid step."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, run_id: str) -> Path:
        target = (self.root / run_id).resolve()
        if target.parent != self.root:
            raise ValueError("run_id must be a single path segment")
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _path(self, run_id: str) -> Path:
        return self._dir(run_id) / "state.json"

    def _lock(self, run_id: str) -> FileLock:
        return FileLock(str(self._dir(run_id) / "state.lock"))

    def new_state(
        self, run_id: str, production_id: str, mode: str = "legacy"
    ) -> RunState:
        """Create state for a new run; never replace an existing checkpoint.

        A valid checkpoint holds completed steps, so overwriting it would re-run
        billed work; an unreadable one must stay in place for inspection. Both
        cases refuse creation: the unreadable case raises ``CheckpointCorrupt``.
        """
        with self._lock(run_id):
            if self._path(run_id).is_file():
                self.load(run_id)
                raise CheckpointExists(f"checkpoint already exists for run {run_id!r}")
            state = RunState(
                run_id=run_id,
                production_id=production_id,
                mode=mode,
                status="queued",
                next_step=STEP_ORDER[0],
                updated_at=_utc_now(),
            )
            self._write(state)
            return state

    def _write(self, state: RunState) -> None:
        """Write while the caller already holds the run lock."""
        atomic_write_json(self._path(state.run_id), state.model_dump())

    def save(self, state: RunState) -> None:
        with self._lock(state.run_id):
            self._write(state)

    def load(self, run_id: str) -> RunState | None:
        """Return ``None`` only when absent; raise on unreadable/invalid state."""
        path = self._path(run_id)
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return RunState.model_validate(payload)
        except (ValueError, OSError, TypeError) as exc:
            raise CheckpointCorrupt(f"unreadable checkpoint for run {run_id!r}") from exc

    def record_failure(
        self, run_id: str, status: str, error: str
    ) -> RunState | None:
        """Persist a bounded failure count with the terminal/retryable status."""
        with self._lock(run_id):
            state = self.load(run_id)
            if state is None:
                return None
            state.failure_count += 1
            state.status = status  # type: ignore[assignment]
            state.error = error
            state.updated_at = _utc_now()
            self._write(state)
            return state

    def save_budget(self, run_id: str, snapshot: dict[str, Any]) -> RunState | None:
        """Persist accounting so a resumed run keeps the same shared ceiling."""
        with self._lock(run_id):
            state = self.load(run_id)
            if state is None:
                return None
            state.budget_snapshot = snapshot
            state.updated_at = _utc_now()
            self._write(state)
            return state

    def renew_lease(self, run_id: str, owner: str, ttl_seconds: int) -> bool:
        """Extend the trusted worker's lease; refuse if ownership was lost."""
        with self._lock(run_id):
            state = self.load(run_id)
            if state is None or state.lease_owner != owner:
                return False
            state.lease_expires_at = (
                _now() + timedelta(seconds=ttl_seconds)
            ).isoformat()
            state.updated_at = _utc_now()
            self._write(state)
            return True

    def update_status(
        self, run_id: str, status: str, error: str | None = None
    ) -> RunState | None:
        with self._lock(run_id):
            state = self.load(run_id)
            if state is None:
                return None
            state.status = status  # type: ignore[assignment]
            state.error = error
            state.updated_at = _utc_now()
            self._write(state)
            return state

    def record_step(
        self,
        run_id: str,
        step_name: str,
        *,
        artifact_id: str,
        artifact_hash: str,
        output: dict[str, Any] | None = None,
    ) -> RunState | None:
        if step_name not in STEP_ORDER:
            raise ValueError(f"unknown step: {step_name}")
        with self._lock(run_id):
            state = self.load(run_id)
            if state is None:
                return None
            record = StepRecord(
                step_name=step_name,
                artifact_id=artifact_id,
                artifact_hash=artifact_hash,
                output=output or {},
                recorded_at=_utc_now(),
            )
            state.completed_steps[step_name] = record
            index = STEP_ORDER.index(step_name)
            state.next_step = (
                STEP_ORDER[index + 1] if index + 1 < len(STEP_ORDER) else DONE
            )
            state.status = "queued"
            state.error = None
            state.updated_at = _utc_now()
            self._write(state)
            return state

    def invalidate_from(self, run_id: str, step_name: str) -> RunState | None:
        if step_name not in STEP_ORDER:
            raise ValueError(f"unknown step: {step_name}")
        with self._lock(run_id):
            state = self.load(run_id)
            if state is None:
                return None
            index = STEP_ORDER.index(step_name)
            for step in STEP_ORDER[index:]:
                state.completed_steps.pop(step, None)
            state.next_step = step_name
            state.status = "failed_retryable"
            state.updated_at = _utc_now()
            self._write(state)
            return state

    def invalidate_if_hash_changed(
        self, run_id: str, step_name: str, artifact_hash: str
    ) -> bool:
        state = self.load(run_id)
        if state is None or step_name not in state.completed_steps:
            return False
        if state.completed_steps[step_name].artifact_hash == artifact_hash:
            return False
        self.invalidate_from(run_id, step_name)
        return True

    def acquire_lease(
        self, run_id: str, owner: str, ttl_seconds: int = 60
    ) -> bool:
        with self._lock(run_id):
            state = self.load(run_id)
            if state is None:
                return False
            now = _now()
            if state.lease_owner and state.lease_expires_at:
                expires = datetime.fromisoformat(state.lease_expires_at)
                if expires > now and state.lease_owner != owner:
                    return False
            state.lease_owner = owner
            state.lease_expires_at = (now + timedelta(seconds=ttl_seconds)).isoformat()
            state.updated_at = _utc_now()
            self._write(state)
            return True

    def release_lease(self, run_id: str, owner: str) -> None:
        with self._lock(run_id):
            state = self.load(run_id)
            if state is None or state.lease_owner != owner:
                return
            state.lease_owner = None
            state.lease_expires_at = None
            state.updated_at = _utc_now()
            self._write(state)
