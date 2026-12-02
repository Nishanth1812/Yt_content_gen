# P1 Stop Wrong Output Implementation Plan

> For agentic workers: use superpowers:subagent-driven-development or superpowers:executing-plans; steps use - [ ] checkboxes.

**Goal:** Prevent failed, unmeasured, stale, or incorrectly scheduled media from being delivered.

**Architecture:** Introduce atomic report persistence, bounded subprocess execution, and a fail-closed gate contract before integrating each lane and delivery boundaries. Bind final QA evidence to every exact deliverable and recheck hashes at delivery.

**Tech Stack:** Python, pytest, FFmpeg/ffprobe, YouTube API.

**Spec:** `docs/superpowers/specs/2026-12-02-v2-overhaul-design.md`.

## Global Constraints

- Preserve existing entry points and channel policies; apply `docs/SIDEPLOT_STYLE.md` for Sideplot.
- Never commit, reset, checkout, stash or delete tracked files; do not touch existing finished runs.
- Preserve per-archetype `FRUIT_ARCHETYPE_BANKS`, run-unique surreal beds, wrong-fruit/colour/caption/frozen checks.
- Finished exports under `<output_root>/<Channel>/` contain only `master.mp4`, `cover.jpg`, `metadata.txt`.
- Linux: `python -m pytest`; CI: `python -m pytest -q -m "not ffmpeg and not windows and not network"`. Windows: `.venv-impl/Scripts/python.exe`; prefix PATH with `/c/Users/Devab/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-7.1.1-full_build/bin`.
- At most three parallel workers with disjoint files; default effort medium; owner alone commits.
- P0 supplies `core.paths.output_root() -> Path` and `channel_export_dir(channel: str) -> Path` and pytest markers.

## Review Focus

- Interrupted report write preserves previous valid JSON (Task 1).
- A child that keeps output pipes open is killed and reaped at the deadline (Task 2).
- Empty results and malformed or changed artifact evidence block publishing (Tasks 3, 8).
- Malformed nonfinite probe values and an invalid second clip block completion (Task 6).
- A missing remote scheduling field is uncertain, never successful (Task 9).

---
### Task 1: Atomic persistence

**Files:** Create `core/atomic_io.py`; Test `tests/test_atomic_io.py`.
**Parallel group:** Sequential first. **Effort:** medium.
**Interfaces:** Produces `atomic_write_json(path: Path, data: Any) -> None`, `atomic_write_text(path: Path, text: str) -> None`.

- [ ] Write tests asserting that replacing an existing JSON file yields the new value, and an injected `os.replace` failure leaves the old JSON readable.
- [ ] Run `python -m pytest tests/test_atomic_io.py -q`; expect failure because the module is absent.
- [ ] Implement both functions using a same-directory temporary file, flush and fsync, then `os.replace`; clean up temporary files on failure.
- [ ] Repeat the command; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task 2: Deadline-enforced subprocesses

**Files:** Create `core/subprocess_runner.py`; Test `tests/test_subprocess_runner.py`.
**Parallel group:** Sequential after Task 1. **Effort:** medium.
**Interfaces:** Produces `run_checked(cmd: Sequence[str], *, timeout_s: float, label: str, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> RunResult`; `RunResult(returncode: int, stdout: str, stderr_tail: str)`; `SubprocessTimeout(label, timeout_s)`; `SubprocessFailed(label, returncode, stderr_tail)`.

- [ ] Test successful stdout, nonzero exit with last 4000 stderr characters, and a child holding stdout open past a short deadline; assert timeout kills and reaps it.
- [ ] Run `python -m pytest tests/test_subprocess_runner.py -q`; expect missing module failure.
- [ ] Implement `run_checked` with concurrent pipe consumption, a deadline and kill/reap on timeout; preserve stderr tail on failures.
- [ ] Repeat the command; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task 3: Fail-closed gate contract

**Files:** Create `pipeline/qa/gates.py`; Test `tests/test_qa_gates.py`.
**Parallel group:** Sequential after Task 2. **Effort:** medium.
**Interfaces:** Consumes Task 1 `atomic_write_json`. Produces `Status(str, Enum)` with PASS/WARN/FAIL/ERROR; frozen `GateResult(gate_id: str, status: Status, message: str, evidence: dict[str, Any], blocks_publish: bool)`; `QaReport(run_id: str, lane: str, results: list[GateResult], generated_at: str)` with `blocks_publish`, `to_dict()`, `write(path: Path) -> None`, `load(path: Path) -> QaReport`; `GateContext(run_id: str, lane: str, run_dir: Path, video_path: Path | None, extra: dict[str, Any])`; `Gate = Callable[[GateContext], GateResult]`; `run_gates(gates: Sequence[tuple[str, Gate]], ctx: GateContext) -> QaReport`; `finalize_qa_report(report: QaReport, run_dir: Path) -> Path`; `PublishBlocked`; `require_publishable(run_dir: Path) -> QaReport`.

- [ ] Test empty results block, any ERROR blocks even with `blocks_publish=False`, blocking FAIL blocks, WARN does not; raised gates become blocking ERROR; missing and malformed reports raise `PublishBlocked`; a finalized report round-trips.
- [ ] Run `python -m pytest tests/test_qa_gates.py -q`; expect missing module failure.
- [ ] Implement the pinned interfaces; write `qa_report.json` atomically only after all gates run.
- [ ] Repeat the command; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

## Work still needed before execution

This plan is incomplete: the lane integration, media, delivery, and scheduler tasks need exact source signatures, file boundaries, test cases, and dependency sequencing. Do not execute this draft as a complete P1 plan.

## Phase exit checklist

- [ ] Injected checker/probe/render/timeout failures fail and prevent delivery.
- [ ] Reports cover final gates and match exact delivered bytes; every clip is checked.
- [ ] Pause and invalid remote scheduling status block success.

## Finding coverage

| Task | Audit IDs closed |
|---|---|
| 1–3 | Foundational contracts only; no complete audit finding yet |
