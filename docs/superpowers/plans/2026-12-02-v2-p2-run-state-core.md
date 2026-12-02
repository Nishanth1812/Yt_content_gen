# P2 Run-State Core Implementation Plan

> For agentic workers: use superpowers:subagent-driven-development or superpowers:executing-plans; steps use - [ ] checkboxes.

**Goal:** Make all four lanes safely resumable with durable, versioned state and additive structured events.

**Architecture:** Evolve the existing serialization module in place, preserving its public helpers. A shared executor wraps existing lane work; lane adapters retain CLI and output behavior while using validated checkpoints.

**Tech Stack:** Python, pytest, JSON, SHA-256.

**Spec:** `docs/superpowers/specs/2026-12-02-v2-overhaul-design.md`.

## Global Constraints

- Linux CI: `python -m pytest -q -m "not ffmpeg and not windows and not network"`; owner Windows Python: `.venv-impl/Scripts/python.exe`; ffmpeg PATH: `export PATH="/c/Users/Devab/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-7.1.1-full_build/bin:$PATH"`.
- Owner alone commits; agents never commit, reset, checkout, stash, or delete tracked files. Preserve finished runs.
- Preserve `FRUIT_ARCHETYPE_BANKS`, run-unique surreal beds and wrong-fruit/colour/caption/frozen QA; exports under `C:/Yt_Videos/<Channel>/` contain only `master.mp4`, `cover.jpg`, `metadata.txt`.
- Sideplot work follows `docs/SIDEPLOT_STYLE.md`; retain current CLIs, backups and incompatible-newer-state rejection. Maximum three parallel agents; medium effort.

## Review Focus

- An interrupted running stage must restart, never resume as complete (Task 1).
- A same-size modified artifact invalidates that stage and downstream (Task 1).
- Future-version or wrong-lane manifests are rejected without overwriting (Task 2).
- Event output failure never interrupts work and secrets do not enter events (Task 3).
- Legacy state with insufficient provenance is backed up and rerun, not trusted (Task 2).

---

### Task 1: Durable state and integrity

**Files:** Modify `pipeline/run_state.py` (existing serializer helpers retained); Test `tests/test_run_state_v2.py`.
**Parallel group:** Sequential first. **Effort:** medium.
**Interfaces:** Consumes `core.atomic_io.atomic_write_json(path: Path, data: Any) -> None` (P1). Produces `MANIFEST_SCHEMA_VERSION = 2`, `inputs_fingerprint(inputs: Mapping[str, Any]) -> str`, `RunState.load_or_create(run_dir: Path, *, lane: str, inputs: Mapping[str, Any]) -> RunState`, `begin_stage(name: str) -> None`, `complete_stage(name: str, artifacts: Sequence[Path]) -> None`, `fail_stage(name: str, error: str) -> None`, `can_resume_stage(name: str) -> bool`, `status -> Literal["running", "complete", "failed"]`, `mark_complete() -> None`.

- [ ] Write tests `test_crash_after_begin_restarts`, `test_same_size_corruption_invalidates_downstream`, `test_changed_inputs_invalidate`, `test_complete_rejects_incomplete`, `test_missing_artifact_invalidates`: assert respectively persisted running attempt cannot resume; replacing `b"abc"` with `b"xyz"` invalidates it and later stages; changed inputs cannot resume; incomplete completion raises; missing artifact cannot resume.
- [ ] Run `python -m pytest tests/test_run_state_v2.py -q`; expect FAIL because `RunState` is absent.
- [ ] Implement typed lane-discriminated v2 manifest, canonical JSON fingerprint, durable incrementing attempt and operation ID before work, atomic writes, artifact size and SHA-256 on completion, ordered downstream invalidation and terminal state checks. Planner's call: changed run inputs invalidate all stages; store ordered stages and invalidate from first failing stage. No output is reused solely on existence.
- [ ] Run `python -m pytest tests/test_run_state_v2.py -q`; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; owner commits.

### Task 2: Legacy readers and migration

**Files:** Modify `pipeline/run_state.py`, `pipeline/artifacts.py` (manifest loading boundary); Test `tests/test_run_state_migration.py`.
**Parallel group:** Sequential after Task 1. **Effort:** medium.
**Interfaces:** Consumes Task 1 `RunState.load_or_create`; produces explicit lane-aware legacy migration at that boundary.

- [ ] Write `test_future_version_rejected_without_write`, `test_wrong_lane_rejected`, `test_legacy_backup_and_no_trusted_artifacts`, and `test_legacy_serializer_roundtrip`: assert version 3 and mismatched lane raise without changing bytes; legacy manifest has a byte-identical backup and no resumable stages; pre-existing serialization helpers still round-trip.
- [ ] Run `python -m pytest tests/test_run_state_migration.py -q`; expect FAIL for missing migration and version rejection.
- [ ] Inspect existing shared and Sideplot manifest shapes and implement explicit adapters; preserve original bytes in a non-overwriting backup before atomic migration. Reject malformed, unknown and newer versions; do not infer trustworthy hashes for legacy outputs. Planner's call: use `<manifest>.v1.bak`, refuse to overwrite a different existing backup.
- [ ] Run `python -m pytest tests/test_run_state_migration.py tests/test_run_state_v2.py -q`; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; owner commits.

### Task 3: Events and shared executor

**Files:** Create `core/events.py`, `pipeline/stage_executor.py`; Modify `pipeline/run_state.py`; Test `tests/test_stage_executor.py`, `tests/test_events.py`.
**Parallel group:** Sequential after Task 2. **Effort:** medium.
**Interfaces:** Produces `emit_event(run_dir: Path, event: str, **fields: Any) -> None` and `execute_stage(state: RunState, name: str, work: Callable[[], Sequence[Path]]) -> Sequence[Path]`; consumes Task 1 RunState.

- [ ] Write `test_events_jsonl_and_failure_is_nonfatal`, `test_events_redact_secrets`, `test_executor_persists_before_work_and_fails`: assert three parsed events are `stage_started`, `stage_completed`, `stage_failed`, have UTC ISO-8601 `ts`, an unwritable destination logs warning without raising, secrets and signed URLs are absent, and work observes persisted running state; exceptions record failure and re-raise.
- [ ] Run `python -m pytest tests/test_events.py tests/test_stage_executor.py -q`; expect FAIL due to absent modules.
- [ ] Implement append-mode, flushed JSONL `<run_dir>/events.jsonl` with `{ts, event, **fields}` and `logging.warning` on all emission failures. Invoke from each RunState transition; include correlation/operation ID, attempt, duration and usage/cost when known, never secrets or signed URLs. Executor resumes only validated artifacts; otherwise begins, runs, completes or fails and reraises. Preserve existing prints.
- [ ] Run `python -m pytest tests/test_events.py tests/test_stage_executor.py tests/test_run_state_v2.py -q`; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; owner commits.

### Task 4: Adopt Fruit / PlotFlicks checkpoints

**Files:** Modify `run_pipeline.py` (manifest and stage-bookkeeping call sites only); Test `tests/test_fruit_run_state_contract.py`.
**Parallel group:** A after Task 3. **Effort:** medium.
**Interfaces:** Consumes Task 1 `RunState.load_or_create` and Task 3 `execute_stage`; produces existing Fruit / PlotFlicks CLI behavior with durable stage checkpoints.

- [ ] First write characterization `test_existing_cli_stage_order_and_outputs` asserting the existing entry point's mocked work order, arguments, outputs and error propagation remain unchanged. Add `test_restart_changed_config_and_corrupt_artifact` asserting a crash after stage start reruns it, unchanged intact completed work is reused, changed relevant configuration reruns affected work, and same-size corruption reruns that stage and downstream; verify migrated legacy state and future-version rejection through this lane.
- [ ] Run `python -m pytest tests/test_fruit_run_state_contract.py -q`; expect FAIL on the new restart/integrity assertions.
- [ ] Replace only manifest and stage bookkeeping with the shared state and executor; supply every output-affecting input/configuration, existing stage order and actual output paths. Preserve CLI, progress, existing error/QA behavior and stage side effects. Planner's call: stages without verifiable durable outputs are rerun on resume; no fabricated artifact paths.
- [ ] Run `python -m pytest tests/test_fruit_run_state_contract.py -q`; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; owner commits.

### Task 5: Adopt Sideplot checkpoints

**Files:** Modify `pipeline/sideplot_runner.py` (manifest and stage-bookkeeping call sites only); Test `tests/test_sideplot_run_state_contract.py`.
**Parallel group:** A after Task 3. **Effort:** medium.
**Interfaces:** Consumes Task 1 `RunState.load_or_create` and Task 3 `execute_stage`; produces existing Sideplot CLI behavior with durable stage checkpoints.

- [ ] First write characterization `test_existing_cli_stage_order_and_outputs` asserting the existing entry point's mocked work order, arguments, outputs and error propagation remain unchanged. Add `test_restart_changed_config_and_corrupt_artifact` asserting a crash after stage start reruns it, unchanged intact completed work is reused, changed relevant configuration reruns affected work, and same-size corruption reruns that stage and downstream; verify migrated legacy state and future-version rejection through this lane.
- [ ] Run `python -m pytest tests/test_sideplot_run_state_contract.py -q`; expect FAIL on the new restart/integrity assertions.
- [ ] Replace only manifest and stage bookkeeping with the shared state and executor; supply every output-affecting input/configuration, existing stage order and actual output paths. Preserve CLI, progress, existing error/QA behavior and stage side effects. Planner's call: stages without verifiable durable outputs are rerun on resume; no fabricated artifact paths.
- [ ] Run `python -m pytest tests/test_sideplot_run_state_contract.py -q`; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; owner commits.

### Task 6: Adopt ClipNova checkpoints

**Files:** Modify `pipeline/clipnova/runner.py` (manifest and stage-bookkeeping call sites only); Test `tests/test_clipnova_run_state_contract.py`.
**Parallel group:** A after Task 3. **Effort:** medium.
**Interfaces:** Consumes Task 1 `RunState.load_or_create` and Task 3 `execute_stage`; produces existing ClipNova CLI behavior with durable stage checkpoints.

- [ ] First write characterization `test_existing_cli_stage_order_and_outputs` asserting the existing entry point's mocked work order, arguments, outputs and error propagation remain unchanged. Add `test_restart_changed_config_and_corrupt_artifact` asserting a crash after stage start reruns it, unchanged intact completed work is reused, changed relevant configuration reruns affected work, and same-size corruption reruns that stage and downstream; verify migrated legacy state and future-version rejection through this lane.
- [ ] Run `python -m pytest tests/test_clipnova_run_state_contract.py -q`; expect FAIL on the new restart/integrity assertions.
- [ ] Replace only manifest and stage bookkeeping with the shared state and executor; supply every output-affecting input/configuration, existing stage order and actual output paths. Preserve CLI, progress, existing error/QA behavior and stage side effects. Planner's call: stages without verifiable durable outputs are rerun on resume; no fabricated artifact paths.
- [ ] Run `python -m pytest tests/test_clipnova_run_state_contract.py -q`; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; owner commits.

### Task 7: Adopt Brief checkpoints

**Files:** Modify `pipeline/brief_runner.py` (manifest and stage-bookkeeping call sites only); Test `tests/test_brief_run_state_contract.py`.
**Parallel group:** B after group A. **Effort:** medium.
**Interfaces:** Consumes Task 1 `RunState.load_or_create` and Task 3 `execute_stage`; produces existing Brief CLI behavior with durable stage checkpoints.

- [ ] First write characterization `test_existing_cli_stage_order_and_outputs` asserting the existing entry point's mocked work order, arguments, outputs and error propagation remain unchanged. Add `test_restart_changed_config_and_corrupt_artifact` asserting a crash after stage start reruns it, unchanged intact completed work is reused, changed relevant configuration reruns affected work, and same-size corruption reruns that stage and downstream; verify migrated legacy state and future-version rejection through this lane.
- [ ] Run `python -m pytest tests/test_brief_run_state_contract.py -q`; expect FAIL on the new restart/integrity assertions.
- [ ] Replace only manifest and stage bookkeeping with the shared state and executor; supply every output-affecting input/configuration, existing stage order and actual output paths. Preserve CLI, progress, existing error/QA behavior and stage side effects. Planner's call: stages without verifiable durable outputs are rerun on resume; no fabricated artifact paths.
- [ ] Run `python -m pytest tests/test_brief_run_state_contract.py -q`; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; owner commits.

## Phase exit checklist

- [ ] Each of the four lane contract suites proves crash/restart, legacy migration, future-version rejection, changed configuration and corrupted artifact behavior; legacy CLIs remain usable.
- [ ] Run `python -m pytest tests/test_run_state_v2.py tests/test_run_state_migration.py tests/test_events.py tests/test_stage_executor.py tests/test_fruit_run_state_contract.py tests/test_sideplot_run_state_contract.py tests/test_clipnova_run_state_contract.py tests/test_brief_run_state_contract.py -q` and Linux CI command; all pass.
- [ ] Manifest backups survive; incompatible newer state is rejected. Rollback retains backups and never silently reuses newer state.

## Finding coverage

| Tasks | Audit IDs closed |
|---|---|
| 1, 4–7 | ARC-01, ARC-03, ARC-05 |
| 2, 4–7 | ARC-04 |
| 5 | ARC-07 |
| 3–7 | ARC-09 |
| 3 | ARC-10 |
