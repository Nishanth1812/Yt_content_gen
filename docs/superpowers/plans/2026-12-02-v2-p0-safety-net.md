# P0 Safety Net Implementation Plan

> For agentic workers: use superpowers:subagent-driven-development or superpowers:executing-plans; steps use - [ ] checkboxes.

**Goal:** Establish a reproducible offline Linux safety net and document the owner’s Windows baseline.

**Architecture:** Keep existing entry points and workspace overrides while centralizing portable export paths. Separate deterministic tests from opt-in media and network work, and verify actual local media when available.

**Tech Stack:** Python >=3.11, pytest, uv, GitHub Actions, ffmpeg.

**Spec:** `docs/superpowers/specs/2026-12-02-v2-overhaul-design.md`.

## Global Constraints

- Agents never commit, reset, checkout, stash or delete tracked files; do not touch existing finished runs without approval.
- Owner Windows Python: `.venv-impl/Scripts/python.exe`; prepend `/c/Users/Devab/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-7.1.1-full_build/bin` to PATH.
- Preserve `FRUIT_ARCHETYPE_BANKS`, run-unique surreal beds, and wrong-fruit/colour/caption/frozen QA checks.
- Finished exports live under `<output_root>/<Channel>/...` and contain only `master.mp4`, `cover.jpg`, `metadata.txt`; follow `docs/SIDEPLOT_STYLE.md` for Sideplot work.
- Keep current entry points and channel policies; at most three parallel agents, medium effort; assign shared files to one worker at a time.
- Linux commands use `python -m pytest`; CI selection is `-m "not ffmpeg and not windows and not network"`.

## Review Focus

- An explicit root containing spaces remains intact (Task 1).
- Missing ffmpeg skips marked tests rather than breaking collection (Task 2).
- Network-marked tests do not execute in offline CI (Task 2).
- Smoke output is a real, probeable nonempty video (Task 4).
- Missing owner baseline is recorded as pending, never presented as success (Task 4).

---

### Task 1: Portable paths and existing workspace compatibility

**Files:** Create `core/paths.py`, `tests/test_paths.py`; modify `core/config.py:11-13`, `pipeline/brief_runner.py:32`, `pipeline/brief_visuals.py:38-40`, `tests/test_artifacts.py:90`, `README.md:17-18`; inspect and replace other hard-coded output roots discovered during implementation.
**Parallel group:** A. **Effort:** medium.
**Interfaces:** Produces `output_root() -> Path`, `channel_export_dir(channel: str) -> Path`.

- [ ] Write tests asserting `YT_OUTPUT_ROOT` set to `tmp_path / "root with spaces"` yields that expanded path, `channel_export_dir("Sideplot")` equals that root / `Sideplot`, and an unset variable yields `Path.home() / "Yt_Videos"` on Linux and `Path("C:/Yt_Videos")` on Windows. Assert `CONTENT_ROOT` explicitly set remains the workspace override.
- [ ] Run `python -m pytest tests/test_paths.py -q`; expect failure because `core.paths` does not exist.
- [ ] Implement the two pinned functions, reading the environment at call time. Replace Windows-only workspace fallbacks with `output_root() / "Content"` while preserving `CONTENT_ROOT` and `SIDEPLOT_ROOT`; keep workspace and exports distinct. Update documented defaults and display the resolved root before work. Replace remaining production hard-coded export defaults with the shared functions without moving existing files.
- [ ] Run `python -m pytest tests/test_paths.py tests/test_artifacts.py -q`; expect pass.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task 2: Linux collection and markers

**Files:** Create `conftest.py`, `tests/test_test_environment.py`; modify `pyproject.toml`, affected existing tests and only minimal source seams they exercise.
**Parallel group:** B. **Effort:** medium.
**Interfaces:** Produces pytest markers `ffmpeg`, `slow`, `windows`, `network`; missing ffmpeg auto-skips `ffmpeg` tests.

- [ ] Add pytester subprocess tests asserting a marked ffmpeg test reports one skip with `shutil.which("ffmpeg")` patched to return None, and a network-marked test is deselected by the pinned CI expression. Add regression tests for each identified platform-specific path assumption.
- [ ] Run `python -m pytest tests/test_test_environment.py -q`; expect failure before marker configuration and skip hook exist.
- [ ] Register markers `ffmpeg`, `slow`, `windows`, `network`, `unit`, `contract`, `golden`, `media`; implement `pytest_collection_modifyitems` in root `conftest.py` using `shutil.which("ffmpeg")`. Inventory collection and execution failures, mark actual media, Windows and network tests, and replace platform-specific test paths with `tmp_path` or `pathlib`; change only essential source seams. Do not skip deterministic failures to make CI green.
- [ ] Run `python -m pytest -q -m "not ffmpeg and not windows and not network" -rs`; expect zero failures and reported skips.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task 3: Reproducible lightweight installation

**Files:** Modify `pyproject.toml:7-34`, `uv.lock`, `README.md` installation section; test `tests/test_dependency_contract.py` (create).
**Parallel group:** Sequential after Task 2. **Effort:** medium.
**Interfaces:** Consumes Task 2 markers; produces documented offline test extra and lock-based install.

- [ ] Add a dependency contract test using `tomllib` asserting a `test` extra includes pytest, and that `torch` and `chatterbox-tts` are not mandatory base dependencies but are available via a documented media extra.
- [ ] Run `python -m pytest tests/test_dependency_contract.py -q`; expect failure.
- [ ] Audit actual imports before moving dependencies into named extras; keep existing CLI imports working with their documented extras. Regenerate `uv.lock` with uv, document clean Linux installation and Windows full install, including rollback to the prior configuration with explicit roots.
- [ ] Run `uv lock --check` and `python -m pytest tests/test_dependency_contract.py -q`; expect both to pass. In a fresh Linux environment install the locked test/runtime extras and run the pinned CI suite; record exact commands and results.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

### Task 4: Offline CI, media smoke and baseline

**Files:** Create `.github/workflows/ci.yml`, `scripts/smoke_media.py`, `tests/test_smoke_media.py`, `docs/V2_BASELINE_CHECKLIST.md`, `docs/V2_BASELINE_RESULTS.md`; modify `README.md` CI instructions.
**Parallel group:** Sequential after Task 3. **Effort:** medium.
**Interfaces:** Consumes Task 2 markers and Task 3 locked extras; produces `python scripts/smoke_media.py` with nonzero exit on render or probe failure.

- [ ] Add an `ffmpeg`-marked test running the smoke script with temporary output and asserting ffprobe reports a video stream and file size > 0; add an unmarked test that the baseline results document says Windows owner run is pending until evidence exists.
- [ ] Run `python -m pytest tests/test_smoke_media.py -q`; expect failure before script and document exist.
- [ ] Implement a short synthetic local video render and ffprobe check in a temporary directory, without network or publishable exports. Add a real media integration test across an existing ClipNova artifact seam and an offline provider boundary contract, retaining fast mocks. Configure Linux Actions to install locked extras, run the pinned suite with skip reporting, and run the smoke where ffmpeg and ffprobe are available. Checklist requests owner environment, commands, Sideplot and ClipNova outcomes, output locations and failures; results record actual Linux environment, command, counts and failures, and explicitly mark Windows pending until the owner records evidence. Never execute the owner checklist as an agent.
- [ ] Run `python -m pytest tests/test_smoke_media.py -q -rs` and the pinned CI suite; expect pass or an explicitly reported ffmpeg skip. Where ffmpeg is installed, run `python scripts/smoke_media.py` and expect exit 0.
- [ ] Checkpoint: run `git diff --stat`, list changed files, stop; the owner commits.

## Phase exit checklist

- Fresh locked Linux install and pinned deterministic offline suite pass; heavy skips are reported, with no Windows path or ffmpeg requirement for that suite.
- Synthetic media smoke and provider seam contracts pass when their dependencies are available.
- Linux environment, observed test counts and failures are recorded; owner independently records a real Windows baseline and outputs. Pending owner evidence means the phase exit is not yet met.
- Existing entry points, overrides, channel policies and regression protections remain intact.

## Finding coverage

| Task | Audit IDs closed |
|---|---|
| 1 | ARC-06 |
| 2, 4 | ARC-08 |
| 4 | ARC-11 |
| 3 | ARC-12 |
