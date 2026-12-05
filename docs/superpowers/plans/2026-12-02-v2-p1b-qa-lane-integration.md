# P1b QA Gate Migration and Lane Integration Implementation Plan

> For agentic workers: use superpowers:subagent-driven-development or superpowers:executing-plans; steps use - [ ] checkboxes.

**Goal:** Make all required media QA fail closed and prevent failed artifacts from reaching delivery.

**Architecture:** Adapt existing checkers to the P1 gate contract, preserving their detection behavior. Aggregate results for exact deliverable bytes, finalize once after all checks, and enforce the report at lane and delivery boundaries.

**Tech Stack:** Python, pytest, FFmpeg/ffprobe.

**Spec:** `docs/superpowers/specs/2026-12-02-v2-overhaul-design.md`; foundation contract: `docs/superpowers/plans/2026-12-02-v2-p1-stop-wrong-output.md`.

## Global Constraints

- Preserve existing entry points and channel policies; apply `docs/SIDEPLOT_STYLE.md` for Sideplot.
- Never commit, reset, checkout, stash or delete tracked files; do not touch existing finished runs.
- Preserve per-archetype `FRUIT_ARCHETYPE_BANKS`, run-unique surreal beds, wrong-fruit/colour/caption/frozen checks.
- Finished exports under `<output_root>/<Channel>/` contain only `master.mp4`, `cover.jpg`, `metadata.txt`.
- Linux: `python -m pytest`; CI: `python -m pytest -q -m "not ffmpeg and not windows and not network"`. Windows: `.venv-impl/Scripts/python.exe`; prefix PATH with `/c/Users/Devab/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-7.1.1-full_build/bin`.
- At most three parallel workers with disjoint files; default effort medium; owner alone commits.
- Consume the exact `Status`, `GateResult`, `GateContext`, `Gate`, `QaReport`, `run_gates`, `finalize_qa_report` and `require_publishable` interfaces from P1 foundation Task 3. ERROR always blocks, empty reports block, and blocking FAIL blocks.
- SHA-256 evidence must identify each exact final video; delivery must reject missing or changed evidence. Delivery boundary implementation is shared with the P1 publishing plan.

## Review Focus

- An alternate larger MP4 must never replace the requested master in QA (P1b-1).
- A failed detector and empty frames must never count as measured passes (P1b-2).
- Estimated transcript timing must not prove speech exists (P1b-3).
- A broken second clip or partial render must prevent completion (P1b-4).
- Warn-only output must remain reviewable but never enter a queue (P1b-5).

---
## Tasks

### Task P1b-1: Content gates

**Files:** Modify `pipeline/content_qa.py:181-192,446-463,786-831`; Test `tests/test_p1b_content_gates.py`.
**Parallel group:** A. **Effort:** medium.
**Interfaces:** Consumes P1 `GateContext` and `GateResult`. Produces `content_gate(ctx: GateContext) -> GateResult`.

- [ ] Characterize the existing wrong-fruit, wrong-colour, clipped-caption and frozen-scene failures before migrating them. Add cases asserting a larger alternate file is ignored in favour of `ctx.video_path`, and a mostly frozen video with one transition fails. Assert checker exceptions become ERROR via `run_gates`.
- [ ] Run `python -m pytest tests/test_p1b_content_gates.py -q`; expect new interface and freeze cases to fail.
- [ ] Implement `content_gate` using the existing checks and the exact `ctx.video_path`; record path, SHA-256, and measured freeze intervals. Planner's call: require freeze detection across the duration and make intentional still exemptions explicit in `ctx.extra`, never infer them from a single transition.
- [ ] Repeat the command; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1b-2: Production and visual gates

**Files:** Modify `pipeline/visual_quality.py:52-128`, `pipeline/qa/production_qa.py:784-791,1240-1330,1551-1604,1737-1740`; Test `tests/test_p1b_visual_gates.py`.
**Parallel group:** A. **Effort:** medium.
**Interfaces:** Consumes P1 `GateContext` and `GateResult`. Produces `visual_gate(ctx: GateContext) -> GateResult` and `production_gate(ctx: GateContext) -> GateResult` in their respective modules.

- [ ] Add tests asserting empty samples and unavailable black/freeze detectors block; captions whose measured extents cross the safe boundary fail; missing bounds or extents block; recurring nonadjacent identical shots pass while a contiguous frozen interval fails.
- [ ] Run `python -m pytest tests/test_p1b_visual_gates.py -q`; expect failures for unmeasured and repeated-composition cases.
- [ ] Implement adapters preserving existing production checks. Require measured rendered caption extents and explicit boundaries; planner's call: absent configured bounds are an error, never an unbounded pass. Evaluate contiguous freeze intervals rather than global duplicate pairs; detector errors produce ERROR.
- [ ] Repeat the command; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1b-3: Speech evidence and timeline

**Files:** Modify `pipeline/audio/qa.py:109-145`, `pipeline/audio/aligner.py:198-229`; Test `tests/test_p1b_audio_gates.py`.
**Parallel group:** A. **Effort:** medium.
**Interfaces:** Consumes P1 `GateContext` and `GateResult`. Produces `audio_timeline_gate(ctx: GateContext) -> GateResult`; alignment metadata records whether timing was measured or estimated.

- [ ] Add tests asserting empty segments and captions fail when expected, estimated alignment with absent recognized speech fails, and a successful retry with recognized words supplies measured evidence. Test missing timing provenance blocks.
- [ ] Run `python -m pytest tests/test_p1b_audio_gates.py -q`; expect failures.
- [ ] Record alignment provenance, retry transcription when fallback is encountered, and require actual recognized speech for speech matching; require nonempty measured timeline coverage for expected narration and captions. Expose provenance to the production gate through `ctx.extra`.
- [ ] Repeat the command; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1b-4: ClipNova per-output QA and completion

**Files:** Modify `pipeline/clipnova/qa.py:68-122`, `pipeline/clipnova/runner.py:323-440`; Test `tests/test_p1b_clipnova.py`.
**Parallel group:** Sequential after P1b-1 through P1b-3. **Effort:** medium.
**Interfaces:** Consumes P1 `GateContext`, `GateResult`, `run_gates`, `finalize_qa_report`. Produces `clipnova_gate(ctx: GateContext) -> GateResult`; runner returns its existing result with explicit terminal status and fails CLI on required failure.

- [ ] Test malformed, missing, nonfinite or nonpositive duration/fps and invalid dimensions block; two outputs with a broken second output block; render exception, incomplete render and QA exception cannot report complete. Verify optional skips are distinguished from required failures.
- [ ] Run `python -m pytest tests/test_p1b_clipnova.py -q`; expect failures.
- [ ] Require finite positive probe measurements; run QA for every intended output and include path and SHA-256 for each in aggregated evidence. Complete only after all required renders and gates succeed; preserve failures as explicit terminal failure and nonzero CLI exit.
- [ ] Repeat the command; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1b-5: Sideplot and queue admission

**Files:** Modify `pipeline/sideplot_runner.py:1377-1394,1840-1857`, `run_pipeline.py:2263-2283,2310`; Test `tests/test_p1b_lane_blocking.py`.
**Parallel group:** Sequential after P1b-4. **Effort:** medium.
**Interfaces:** Consumes P1 `require_publishable(run_dir: Path) -> QaReport`, `PublishBlocked`, and P1b-1–3 gates. Produces no new public interface.

- [ ] Test Sideplot shared objective FAIL and checker exception both prevent READY_FOR_REVIEW; test warn-only failed render remains available for review but queue call is never made. Missing, unreadable, blocking and changed-artifact reports must prevent queue and upload admission.
- [ ] Run `python -m pytest tests/test_p1b_lane_blocking.py -q`; expect failures.
- [ ] Apply shared objective hard-failure policy to Sideplot and call `require_publishable` at every queue admission, independent of strict mode. Coordinate the upload boundary with the P1 publishing owner; require exact artifact digest recheck there before upload.
- [ ] Repeat the command; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1b-6: Final reports after all gates

**Files:** Modify `run_pipeline.py:2045-2119,2245-2263`, `pipeline/sideplot_runner.py:1377-1394,1840-1857`, `pipeline/clipnova/runner.py:394-440`; Test `tests/test_p1b_report_order.py`.
**Parallel group:** Sequential after P1b-5. **Effort:** medium.
**Interfaces:** Consumes P1 `run_gates(gates: Sequence[tuple[str, Gate]], ctx: GateContext) -> QaReport`, `finalize_qa_report(report: QaReport, run_dir: Path) -> Path`, and P1b-1–4 adapters. Produces one final `qa_report.json` per run.

- [ ] Test each runner with a passing early gate followed by failing or raising final gate: the persisted report includes the final failure or ERROR and blocks publishing. Assert report path and SHA-256 correspond to every final output, and a changed file is rejected at delivery.
- [ ] Run `python -m pytest tests/test_p1b_report_order.py -q`; expect failures.
- [ ] Remove early report writes; collect all final gate results, including content and every ClipNova output, then call `finalize_qa_report` once. Initialize failure conservatively and route checker exceptions through `run_gates`; never publish on an incomplete report.
- [ ] Repeat the command; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

## Phase exit checklist

- [ ] All six focused test files pass; CI command in Global Constraints passes.
- [ ] Injected checker, probe and render failures prevent completion and delivery; timeout failure is verified by the separate P1 subprocess task.
- [ ] Reports contain final gate outcomes and exact final artifact hashes; every ClipNova clip is checked.
- [ ] Queue and upload reject absent, unreadable, blocking, or stale reports.
- [ ] P1 publishing plan separately verifies pause and invalid remote schedule/privacy block success; delivery stays disabled during rollback until equivalent gates are restored.

## Finding coverage

| Task | Audit IDs closed |
|---|---|
| P1b-1 | QA-01, QA-08, QA-09 |
| P1b-2 | QA-03, QA-07, QA-10, QA-13 |
| P1b-3 | QA-12, QA-14 |
| P1b-4 | QA-05, QA-06, ARC-02 |
| P1b-5 | QA-04, QA-11 |
| P1b-6 | QA-01, QA-02 |
