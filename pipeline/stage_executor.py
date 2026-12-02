"""Shared executor that runs one lane stage through the durable run state.

A stage whose recorded artifacts still validate is not run again; its artifacts are returned.
Otherwise the attempt is persisted as ``running`` before the work starts, then completed with
its artifacts, or recorded as failed and re-raised.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Sequence

from pipeline.run_state import RunState

logger = logging.getLogger(__name__)


def execute_stage(
    state: RunState, name: str, work: Callable[[], Sequence[Path]]
) -> Sequence[Path]:
    """Run ``work`` for stage ``name`` unless a validated checkpoint already covers it.

    Failure policy: any ``BaseException`` from ``work`` (including ``KeyboardInterrupt`` and
    ``SystemExit``) is recorded as ``failed``, never ``complete``, and then re-raised. A restart
    reruns the stage. A failure to persist that record is logged and does not hide the original
    exception. An error from ``complete_stage`` leaves the attempt ``running``, so it also reruns.
    """
    if state.has_stage(name) and state.can_resume_stage(name):
        state.record_resumed(name)
        return state.artifact_paths(name)

    state.begin_stage(name)
    try:
        artifacts = work()
    except BaseException as exc:
        _record_failure(state, name, exc)
        raise
    state.complete_stage(name, artifacts)
    return artifacts


def _record_failure(state: RunState, name: str, exc: BaseException) -> None:
    """Persist the failure; a persistence error must not hide the original exception."""
    try:
        state.fail_stage(name, f"{type(exc).__name__}: {exc}", error_type=type(exc).__name__)
    except Exception:
        logger.warning("could not record failure for stage %r", name, exc_info=True)
