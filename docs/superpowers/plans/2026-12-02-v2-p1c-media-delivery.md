# P1c Media Delivery Implementation Plan

> For agentic workers: use superpowers:subagent-driven-development or superpowers:executing-plans; steps use - [ ] checkboxes.

**Goal:** Stop failed renders, unbounded media processes, and incorrect scheduled uploads.

**Architecture:** Consume the P1 checked subprocess contract at media call sites and propagate failures to callers. Enforce scheduling intent at the upload and scheduler boundaries.

**Tech Stack:** Python, pytest, FFmpeg, YouTube API.

**Spec:** `docs/superpowers/specs/2026-12-02-v2-overhaul-design.md`.

## Global Constraints

- P1b owns `pipeline/content_qa.py`, `pipeline/qa/*`, `pipeline/visual_quality.py`, `pipeline/audio/qa.py`, `pipeline/clipnova/qa.py`, including their subprocess conversions; P1c must not edit them.
- Never commit, reset, checkout, stash or delete tracked files; do not touch existing finished runs.
- Preserve per-archetype `FRUIT_ARCHETYPE_BANKS`, run-unique surreal beds, and wrong-fruit/colour/caption/frozen checks.
- Finished exports under `<output_root>/<Channel>/` contain only `master.mp4`, `cover.jpg`, `metadata.txt`; follow `docs/SIDEPLOT_STYLE.md` for Sideplot.
- Linux CI: `python -m pytest -q -m "not ffmpeg and not windows and not network"`. Windows: `.venv-impl/Scripts/python.exe`; prepend `/c/Users/Devab/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-7.1.1-full_build/bin` to PATH.
- At most three parallel workers with disjoint files; medium effort; owner alone commits. Scheduled times use per-channel IANA timezone; reject ambiguous or nonexistent local times. Owner reconciles uncertain uploads before retry.
- Narration exceeding the edit fails for an editorial decision unless extension is explicitly planned within Shorts limits.

## Review Focus

- Missing remote scheduling fields are uncertain, never successful (P1c-1).
- Pausing after a scheduler starts prevents the next upload (P1c-2).
- A failed render cannot return its source as successful output (P1c-3).
- A process holding output pipes open cannot bypass its deadline (P1c-6).
- A failed audio mix cannot silently omit narration (P1c-6).

---
### Task P1c-1: Verify scheduled uploads

**Files:** Modify `backend/youtube_uploader.py:130`, `:313`; `backend/sideplot_youtube_schedule.py:774`, `:1036`; Test `tests/test_p1c_upload_schedule.py`.
**Parallel group:** A. **Effort:** medium.
**Interfaces:** Consumes `upload_to_youtube(short: dict, creds: Optional[Credentials] = None) -> bool`, `upload_to_youtube_real(short: dict) -> bool`.

- [ ] Add mocked API tests asserting scheduled status is `{'privacyStatus': 'private', 'publishAt': '2026-12-03T12:00:00Z'}`, tags come from the short, and missing, malformed or mismatched response privacy/time never reports success in either upload path.
- [ ] Run `python -m pytest tests/test_p1c_upload_schedule.py -q`; expect FAIL.
- [ ] Derive tags and requested privacy from metadata; normalize scheduled instants to UTC RFC3339 and require both expected remote fields or authenticated readback. Mark ambiguous remote creation uncertain and require owner reconciliation; do not retry blindly.
- [ ] Repeat the test; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1c-2: Enforce scheduler pause

**Files:** Modify `backend/scheduler.py:80`; Test `tests/test_p1c_scheduler_pause.py`.
**Parallel group:** A. **Effort:** medium.
**Interfaces:** Consumes `process_pending_uploads(self)`, `is_paused(self) -> bool`.

- [ ] Test a paused processor makes zero upload calls, and pausing after the first item prevents the second upload.
- [ ] Run `python -m pytest tests/test_p1c_scheduler_pause.py -q`; expect FAIL.
- [ ] Check pause at entry and immediately before each claim/upload; coordinate the check and claim using the existing synchronization boundary. Do not claim while paused.
- [ ] Repeat the test; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1c-3: Fail closed on ClipNova renders

**Files:** Modify `pipeline/clipnova/render.py:148`, `:197`, `:284`; Test `tests/test_p1c_clipnova_render.py`.
**Parallel group:** A. **Effort:** medium.
**Interfaces:** Consumes P1 `run_checked(cmd: Sequence[str], *, timeout_s: float, label: str, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> RunResult`; produces `RenderError(Exception)`.

- [ ] Mock extraction and mux failures separately; assert `RenderError` includes stderr, no source path is returned, and zero-byte output is rejected.
- [ ] Run `python -m pytest tests/test_p1c_clipnova_render.py -q`; expect FAIL.
- [ ] Route both calls through `run_checked`; propagate failures with stderr tail and validate a nonempty output before returning. Planner's call: 300 seconds per media operation.
- [ ] Repeat the test; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1c-4: Bound shared media subprocesses

**Files:** Modify `pipeline/background_music_mixer.py:204`, `:370`; `pipeline/chatterbox_audio_generator.py:329`; `pipeline/sideplot_media.py:29`, `:38`; `pipeline/audio/voice_lock.py:336`; `pipeline/audio/processor.py:155`; `pipeline/audio/openrouter_tts.py:208`; `pipeline/audio/scribe.py:67`; `pipeline/render/ffmpeg_renderer.py:276`; `pipeline/audio/mixdown.py:162`, `:182`; `pipeline/sideplot_series.py:66`; `pipeline/surreal_visuals.py:1297`; `pipeline/encoding.py:24`, `:47`; `pipeline/audio_sfx_mixer.py:220`, `:404`, `:456`; `pipeline/audio_generator.py:142`; `pipeline/brief_runner.py:88`; `pipeline/design_system.py:276`. Test `tests/test_p1c_shared_subprocess.py`.
**Parallel group:** B, after P1 foundation Task 2. **Effort:** medium.
**Interfaces:** Consumes P1 `run_checked(cmd: Sequence[str], *, timeout_s: float, label: str, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> RunResult`.

- [ ] Test representative probe and render calls with a fake runner: timeout propagates, nonzero failure retains `stderr_tail`, and existing environment and arguments reach the runner.
- [ ] Run `python -m pytest tests/test_p1c_shared_subprocess.py -q`; expect FAIL.
- [ ] Replace ffmpeg/ffprobe subprocesses in listed files with `run_checked`; preserve existing deadlines, environment and output semantics. Planner's call: 300 seconds where none exists. Do not route binary stdout through the text-only contract without converting the operation to a temporary output file.
- [ ] Repeat the test; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1c-5: Bound ClipNova helper processes

**Files:** Modify `pipeline/clipnova/thumbnail.py:23`, `pipeline/clipnova/highlights.py:115`, `pipeline/clipnova/voiceover.py:132`, `:164`; Test `tests/test_p1c_clipnova_processes.py`.
**Parallel group:** B, after P1 foundation Task 2. **Effort:** medium.
**Interfaces:** Consumes P1 `run_checked(cmd: Sequence[str], *, timeout_s: float, label: str, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> RunResult`.

- [ ] Test each helper with a failing runner and assert the failure and stderr reach the caller; test a timeout propagates rather than yielding a successful artifact.
- [ ] Run `python -m pytest tests/test_p1c_clipnova_processes.py -q`; expect FAIL.
- [ ] Convert each call to `run_checked`, with planner's call of 300 seconds per operation. Preserve stderr and distinguish absent optional audio from a failed processing command.
- [ ] Repeat the test; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task P1c-6: Make legacy audio and deadline failures explicit

**Files:** Modify `pipeline/visual_assembler.py:50`, `:144`; `pipeline/advanced_visual_assembler.py:78`; Test `tests/test_p1c_legacy_media.py`.
**Parallel group:** B, after P1 foundation Task 2. **Effort:** medium.
**Interfaces:** Consumes `run_ffmpeg_with_progress(ffmpeg_cmd: list[str], duration: float, label: str, timeout: int = 1800) -> int` and P1 `run_checked(cmd: Sequence[str], *, timeout_s: float, label: str, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> RunResult`.

- [ ] Test requested narration load and attachment errors both raise; test a child holding stdout open past a short timeout raises `SubprocessTimeout` and is reaped.
- [ ] Run `python -m pytest tests/test_p1c_legacy_media.py -q`; expect FAIL.
- [ ] Replace blocking stdout iteration with `run_checked` using the supplied timeout. Propagate requested-audio load and attachment exceptions; never produce silent success.
- [ ] Repeat the test; expect PASS.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

## Phase exit checklist

- [ ] Injected render, subprocess and audio failures yield failure and prevent delivery.
- [ ] Paused scheduling makes no uploads; missing or invalid remote privacy or schedule never reports success.
- [ ] Run focused tests above and `python -m pytest -q -m "not ffmpeg and not windows and not network"`.
- [ ] P1 integration separately verifies reports match exact delivered bytes, final gates and every ClipNova clip.
- [ ] Rollback leaves delivery disabled until equivalent gates are restored.

## Finding coverage

| Task | Audit IDs closed |
|---|---|
| P1c-1 | SCH-03, SCH-04 |
| P1c-2 | SCH-05 |
| P1c-3, P1c-4, P1c-5, P1c-6 | EDT-04, EDT-06 |
| P1c-3 | EDT-02 |
| P1c-6 | EDT-05, EDT-11 |
