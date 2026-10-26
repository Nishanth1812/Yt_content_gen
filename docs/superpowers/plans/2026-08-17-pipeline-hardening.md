# Pipeline Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make interrupted runs resumable, make media QA honor configuration, use hardware encoding when available without sacrificing portability, and expose measurable stage performance.

**Architecture:** Keep the existing staged runner and manifest as the source of truth. Add small serialization and encoding helpers rather than moving the large runner into a new framework. Resume only from validated artifacts; if an artifact is missing or malformed, recompute that stage and all dependent work.

**Tech Stack:** Python 3.11, dataclasses, MoviePy/FFmpeg, unittest, JSON manifests.

## Global Constraints

- Preserve the external workspace root `H:\Personal\Yt videos\Content` unless `CONTENT_ROOT` overrides it.
- Preserve generate-only behavior; upload queueing remains opt-in.
- Do not make hardware acceleration a hard dependency; CPU encoding must remain the fallback.
- Do not skip content or technical QA when resuming.
- Do not claim viral reach; retain viral scoring as a prioritization signal.

---

### Task 1: Configuration-driven media validation and thumbnails

**Files:**
- Modify: `pipeline/quality_validator.py`
- Modify: `run_pipeline.py`
- Test: `tests/test_quality_gates.py`

**Interfaces:**
- `validate_output(story_output, video_path, constraints, config=None)` reads `config.target_resolution` and `config.target_fps` when provided.
- `extract_thumbnail(video_path, output_path, timestamp=0.0)` clamps the requested timestamp to the video duration.

- [ ] Add failing tests proving a configured 720x1280/24fps target is accepted and a wrong resolution is rejected.
- [ ] Add a thumbnail timestamp unit test with a fake clip object or a pure timestamp-clamping helper.
- [ ] Run the focused quality tests and observe the new expectations fail before implementation.
- [ ] Implement config-driven resolution/FPS checks and timestamp clamping.
- [ ] Pass `PipelineConfig` and `config.thumbnail_timestamp` from the runner.
- [ ] Run the focused tests, then the full suite.

### Task 2: Portable hardware encoder selection

**Files:**
- Create: `pipeline/encoding.py`
- Modify: `core/config.py`
- Modify: `pipeline/advanced_visual_assembler.py`
- Test: `tests/test_encoding.py`

**Interfaces:**
- `choose_encoder(available, requested, hardware_enabled) -> str` is deterministic and prefers `h264_nvenc` only when available and enabled.
- `detect_encoder_names() -> frozenset[str]` queries FFmpeg once and safely returns an empty set on missing FFmpeg.
- `VideoPreset.get_ffmpeg_params(codec=None)` uses CRF for software H.264 and CQ for NVENC.

- [ ] Write tests for hardware enabled/disabled, missing NVENC, and requested software encoders.
- [ ] Run the focused encoding tests and verify they fail before implementation.
- [ ] Implement cached FFmpeg capability detection and deterministic selection.
- [ ] Use the selected codec/preset/quality parameter in the advanced assembler.
- [ ] Run encoding tests and compile the assembler.

### Task 3: True manifest-based resume

**Files:**
- Create: `pipeline/run_state.py`
- Modify: `pipeline/artifacts.py`
- Modify: `run_pipeline.py`
- Test: `tests/test_run_state.py`

**Interfaces:**
- `serialize_story(story) -> dict` and `deserialize_story(payload) -> StoryOutput` preserve subtitles, blueprint, contract fields, and audio direction.
- `serialize_audit(audit) -> dict` and `deserialize_audit(payload) -> ViralAudit` round-trip candidate scoring.
- `python run_pipeline.py --resume RUN_ID` reuses completed trends, scripts, audio, assets, and render artifacts when their files still exist.

- [ ] Write round-trip tests for `StoryOutput`, `StoryBlueprint`, and `ViralAudit`.
- [ ] Write a manifest test proving a completed stage with a missing artifact is not considered resumable.
- [ ] Run the focused state tests and verify they fail before implementation.
- [ ] Implement serialization helpers and manifest artifact-validity checks.
- [ ] Add `--resume` loading, stage skips, dependency invalidation, and safe fallback to recomputation in the runner.
- [ ] Persist enough selected-script, asset, and output paths for a later invocation to reconstruct the run.
- [ ] Run focused state tests and a no-network runner smoke test that exercises resume decisions without rendering.

### Task 4: Stage benchmark inspection

**Files:**
- Create: `pipeline/benchmark.py`
- Create: `benchmark_pipeline.py`
- Modify: `PIPELINE.md`
- Test: `tests/test_benchmark.py`

**Interfaces:**
- `summarize_manifests(root) -> dict` reports run count, stage medians, cache-hit counts, and output sizes from existing manifests only.
- `python benchmark_pipeline.py --content-root PATH` prints JSON and performs no generation, network, or media mutation.

- [ ] Write tests with two temporary manifests and assert stage medians and cache counts.
- [ ] Run the focused benchmark tests and verify they fail before implementation.
- [ ] Implement read-only manifest aggregation and a small CLI.
- [ ] Document how to compare cold-cache and warm-cache runs.
- [ ] Run the benchmark tests and CLI against an empty temporary directory.

### Task 5: Final verification

**Files:**
- Modify: `README.md`
- Modify: `PIPELINE.md`

- [ ] Run `python -m compileall -q core pipeline run_pipeline.py benchmark_pipeline.py`.
- [ ] Run `python -m unittest discover -s tests -v`.
- [ ] Run `git diff --check`.
- [ ] Confirm no generated media, secrets, or virtual environments are staged as source changes.

