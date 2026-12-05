"""Shared executor that runs one lane stage through the durable run state.

A stage whose recorded artifacts still validate is not run again; its artifacts are returned.
Otherwise the attempt is persisted as ``running`` before the work starts, then completed with
its artifacts, or recorded as failed and re-raised.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Callable, Sequence

from pipeline.run_state import RunState, StaleOperationError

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
    except StaleOperationError:
        raise  # The newer attempt owns reports as well as the checkpoint.
    except Exception:
        logger.warning("could not record failure for stage %r", name, exc_info=True)


def execute_stages_parallel(state, jobs, *, max_workers):
    """Run independent work concurrently; all state operations stay on the caller thread.

    Jobs are ordered upstream to downstream. Every required attempt is persisted
    before any worker starts; results and failures are recorded in that order.
    """
    from concurrent.futures import ThreadPoolExecutor

    results = {}
    pending = {}
    # Checking an upstream stage can invalidate later stages, so check in order
    # before beginning any of them.
    for name, work in jobs.items():
        if state.has_stage(name) and state.can_resume_stage(name):
            state.record_resumed(name)
            results[name] = state.artifact_paths(name)
        else:
            pending[name] = work
    for name in pending:
        state.begin_stage(name)
    errors = {}
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {name: executor.submit(work) for name, work in pending.items()}
        for name, future in futures.items():
            try:
                results[name] = future.result()
            except BaseException as exc:
                errors[name] = exc
    for name in pending:
        if name in errors:
            _record_failure(state, name, errors[name])
        else:
            state.complete_stage(name, results[name])
    if errors:
        raise next(iter(errors.values()))
    return {name: results[name] for name in jobs}
