# Brief Video Performance Audit and Implementation Plan

**Goal:** Reduce wall time, bandwidth, disk writes, memory use, and failed-run rework for the brief-to-9:16-video path while preserving the supplied script, Fish Audio narrator, approved stock sourcing, reviewable edit plan, and final video quality.

**Architecture:** Keep the existing staged runner and one renderer. Validate inputs before expensive stages, optimize the measured frame operations in place, reuse durable media artifacts, and make larger audio or encoder changes only after representative run measurements.

**Tech Stack:** Python, MoviePy 1.x, NumPy, OpenCV when installed, FFmpeg/ffprobe, Pexels, OpenRouter Fish Audio, ElevenLabs Scribe.

**Spec:** `docs/brief-video-workflow.md`; original scope and constraints are in `docs/superpowers/plans/2026-09-25-brief-to-social-video-overhaul.md`.

## Global constraints

- Deliver 1080×1920, 30 fps, H.264/AAC final MP4 plus the existing YouTube and Instagram packages.
- Preserve the exact supplied spoken script and `fish-audio/s2.1-pro-free:free`; never substitute a voice silently.
- Preserve source attribution, word-timed captions, caption-last compositing, 30 ms narration-join fades, and the unattended render with a reviewable edit plan.
- Reuse existing dependencies and the shared content cache. Do not add a second renderer or a speculative service.
- The worktree has unrelated modified and untracked files. Review overlap and stage only task-owned changes; do not reset or absorb them into these commits.

## Review focus

1. Fish narration exceeds 60 seconds after synthesis: stop before downloading or rendering, with an actionable duration error.
2. A stock clip is shorter than its assigned visual interval: validate an explicit loop/trim plan before encoding; output must cover the entire audio timeline.
3. A cached or downloaded asset is truncated or stale: reject and reacquire it rather than treating path existence as valid media.
4. A voice reference, music bed, SFX, or logo changes at the same path: reuse only artifacts whose relevant input contents still match.
5. A source or caption cut lands inside a spoken word: reject the edit plan before rendering; the final audio and caption timeline must remain aligned.

## Evidence and limits

- `python benchmark_pipeline.py` currently reports **0 completed manifests**. There is no real end-to-end or API-latency baseline yet. Stage timings exist in `RunManifest`, but `brief_runner.py` does not record render subphase timings or propagate audio cache hits to the manifest.
- On this Windows machine (Core Ultra 9 185H, 32 GB RAM, Intel Arc), isolated 1080×1920 synthetic-frame calls took roughly **130–141 ms** for cinematic grading, **211 ms** for final polish, **95–128 ms** for vignette, and **117–131 ms** for a mostly transparent full-frame brand overlay. These are local microbenchmarks, not video throughput.
- A read-only prototype reused the vignette mask: **36–40 ms** instead of **95–102 ms**. Blending only the nontransparent brand-mark rectangle took **1.5–2.4 ms** instead of **117–131 ms**, with identical pixels in that probe. In a combined grade → polish → grain → vignette → watermark probe, median time fell from about **529 ms to 354 ms per frame**, with maximum per-channel pixel difference of 1. This suggests high leverage; a full render must establish actual savings and visual acceptability.
- At 30 fps, a 60-second final contains **1,800 frames**. Each RGB frame is about **5.9 MiB**, before the temporary float arrays created by the effects. Avoiding repeated full-frame allocations is more promising than changing the encoder first.
- FFmpeg lists `h264_qsv`, and a one-frame QSV initialization probe succeeded. The current selector only opts into NVENC, and the preset passes `-crf` to non-NVENC codecs, so QSV is **not** ready for production without an adapter and quality comparison.
- The previous commit already shares Scribe transcripts and limits new stock downloads to missing timeline slots. This plan builds on those changes.

## Findings, ordered by likely return

| Priority | Finding | Evidence | Cost or failure mode |
| --- | --- | --- | --- |
| P0 | Full-frame static work runs per output frame | `effects.apply_vignette` rebuilds its meshgrid/mask; `blend_rgba_overlay` converts/blends the whole frame even for a tiny watermark | Measured CPU and memory traffic on every frame |
| P0 | Actual audio duration is checked too late | `brief_runner.py` checks an estimate before TTS; the `<=60` check on encoded video is in QA | Overlong Fish output can consume stock, Scribe, and a full render before failing |
| P0 | Edit plan and render can disagree | `build_edit_timeline` writes beat asset paths/times, while `assemble_advanced_video` reads clip order and only the first `len(clips)` beat durations; multi-clip sources are shortened but not extended | Missing footage, incorrect cuts, or a late encode failure; an EDL may not describe the actual video |
| P1 | Supplied stills are encoded for the full narration length | `_image_as_video` writes `duration × 30` frames for **each** still before selection | Avoidable CPU/disk work; same-stem images can collide in one run |
| P1 | Stock retrieval can duplicate or corrupt work | `download_topic_visuals` tracks IDs already on disk, but not IDs collected across search queries; workers write straight to the final filename; it chooses the first rendition at least 720 pixels high | Duplicate downloads, excess bytes, or reuse of a partial file after interruption |
| P1 | A Fish segment failure restarts earlier segments | `_generate_segmented_openrouter_tts` calls the provider sequentially for every segment; there is no per-segment reuse or bounded retry | Repeated API requests and time after a late transient failure |
| P1 | Shared caches and resume artifacts can become stale | Audio key records an environment voice-reference path without hashing its contents; final mix sources are not fingerprinted; `_SUBTITLE_CACHE` and `_OVERLAY_CACHE` are unbounded; resume often checks path existence alone; renderer cleanup is not in `finally` | Wrong reused output, retained memory, missing package files, or leaked readers after an exception |
| P1 | Visual QA records samples without affecting the pass result | `brief_runner.py` writes `frame_checks`, but `qa_report["passed"]` only combines dimensions, fps, duration, audio, and caption bounds | A bad cut can be delivered as passing and require manual rerender; choose a calibrated visual gate to avoid false failures on intentionally dark footage |
| P2 | Audio processing makes several full passes | Segment composition, mastering, SFX mix, and music mix create separate WAV files | Disk I/O and process startup; worth fusing only if measured audio time is material |
| P2 | Package and QA reopen the finished video | Thumbnail extraction and cut review each open/decode the MP4 | Smaller duplicate decode cost; measure before changing |
| P2 | Network work is serialized and keys are unconditional | Fish segments run serially; visuals follow audio; `_preflight` requires all service keys even if a stage is cached | Wall-time opportunity, with rate-limit and complexity tradeoffs |
| P2 | Hardware encoder path ignores this machine's working QSV | `choose_encoder` only considers NVENC and current FFmpeg params assume x264/NVENC | Possible encode gain after the Python frame path is faster; not yet proven |

## Execution plan

Each numbered task should be a separate, focused commit. Record the baseline and the same-input after measurement in the commit body or an attached benchmark result. Revert an optimization that adds complexity without a meaningful measured gain or that changes output quality.

### Task 1 — Establish a reproducible baseline

**Files:** `pipeline/brief_runner.py`, `pipeline/advanced_visual_assembler.py`, the existing manifest-summary code if incorporated after reviewing its untracked state, one focused metrics test.

- [ ] Record stage and renderer subphase wall time, produced frames/fps, actual API call count, downloaded bytes, output bytes, cache hits, and peak process memory where available. Do not log credentials or raw voice references.
- [ ] Add a small offline fixture for 15-second and 30-second runs. Capture cold and warm runs; repeat each three times on the same machine and inputs. Capture one real API-backed run when credentials and sample brief are available.
- [ ] Verify the manifest reports true audio/stock cache reuse and the benchmark can compare two runs without invoking APIs.
- [ ] Commit the instrumentation and baseline results before changing the render path.

**Acceptance:** A reader can identify the largest wall-time stage and compare CPU, bytes, and cache behavior between runs. No performance claim depends solely on the microbenchmarks above.

### Task 2 — Reject work that cannot produce a valid video

**Depends on:** Task 1. **Files:** `pipeline/brief_runner.py`, `pipeline/edit_timeline.py`, `pipeline/advanced_visual_assembler.py`, focused timeline/render tests.

- [ ] Add an actual post-TTS duration gate before stock search, transcription, and render.
- [ ] Probe selected media and validate every EDL interval, source start, source duration, and final timeline coverage before encoding. Define an explicit loop or replacement rule for short footage.
- [ ] Make the renderer consume the saved EDL asset path and cut interval for every beat, or simplify the EDL to exactly what the renderer uses; reject mismatch before `write_videofile`.
- [ ] Verify overlong audio, a short stock clip, and more narration beats than visual clips fail early or produce a fully covered timeline. Check cuts against Scribe word boundaries and their padding. Flag unusable rendered cut samples in QA without treating intentional low-key imagery as an automatic failure.

**Acceptance:** No render begins with an invalid duration, missing media, or uncovered timeline; the EDL reproduces the rendered cut order and timing.

### Task 3 — Remove repeated full-frame calculations

**Depends on:** Task 1. **Files:** `pipeline/effects.py`, `pipeline/advanced_visual_assembler.py`, one pixel-equivalence and timing check.

- [ ] Cache a 2D float32 vignette mask by dimensions and strength; apply it without constructing the meshgrid every frame.
- [ ] Crop static RGBA overlays to their nontransparent rectangle once and blend only that region, preserving offset/clipping behavior and caption-last ordering.
- [ ] Re-run the same-input 1080×1920 frame probe and full fixture render. Compare representative pixel frames, captions, and watermark placement.
- [ ] Commit each independently reviewable optimization separately if one can be reverted without the other.

**Acceptance:** Maximum per-channel difference of at most 1 for the unchanged visual effect on representative frames; no QA regression; a measurable render-wall improvement in the full fixture.

### Task 4 — Profile and simplify the remaining frame path

**Depends on:** Task 3. **Files:** `pipeline/advanced_visual_assembler.py`, `pipeline/effects.py`, focused visual regression check.

- [ ] Profile grading, polish, grain addition, resize, and caption composition during an actual fixture encode.
- [ ] Optimize only operations still above 10% of render wall time: remove redundant frame copies and allocations, then compare existing OpenCV operations or an FFmpeg filter with the same output. Keep one renderer.
- [ ] Remove transition calculations that are built but never consumed (`transition_points`) only after confirming no caller relies on them.

**Acceptance:** Each retained change improves full-render time by at least 10% or materially lowers peak memory without a visible regression. Skip a wholesale FFmpeg rewrite unless these narrow changes fail to meet the target.

### Task 5 — Use still images directly

**Depends on:** Task 2. **Files:** `pipeline/brief_visuals.py`, `pipeline/advanced_visual_assembler.py`, one mixed still/video test.

- [ ] Let the renderer open a still as an `ImageClip` for only its assigned EDL interval; remove `_image_as_video` and its intermediate MP4s.
- [ ] Preserve supplied visual order and support different images with the same filename stem from different directories.
- [ ] Verify a still-only and mixed-media short render, including source attribution and resume.

**Acceptance:** No intermediate still MP4 is written; output keeps the same 9:16 frame contract and covers the audio duration.

### Task 6 — Make stock downloads minimal and durable

**Depends on:** Task 2. **Files:** `pipeline/asset_manager.py`, `pipeline/brief_visuals.py`, one mocked Pexels fixture test.

- [ ] Deduplicate candidate video IDs across all queries before scheduling downloads; prefer the smallest qualifying portrait rendition and enforce a reasonable configured byte ceiling.
- [ ] Stream to a temporary filename, validate with ffprobe, then atomically rename and index it. Reject corrupt cached files and avoid rewriting an unchanged index.
- [ ] Keep only assets needed for actual EDL beats; track query/source, chosen rendition, bytes, and any reuse in the manifest.

**Acceptance:** Repeated IDs trigger one download; interrupted or unplayable files are never selected; warm same-topic runs make no unnecessary stock download.

### Task 7 — Resume Fish segments safely

**Depends on:** Task 1. **Files:** `pipeline/audio/processor.py`, `pipeline/audio/openrouter_tts.py`, focused provider/cache tests.

- [ ] Persist and validate each segment by its text, cue, model, voice settings, and reference-audio content; reuse completed segments after a later segment fails.
- [ ] Retry only transient timeouts, 429, and server failures with a small bounded delay; do not retry invalid input or wrong model responses.
- [ ] Encode a voice reference once per synthesis run locally, and record segment request/reuse counts. Keep requests serial until provider behavior proves bounded concurrency helps.

**Acceptance:** Failure on segment N followed by resume calls Fish only for missing segments; the final concatenated timing and narrator remain correct.

### Task 8 — Make caches and media lifetimes trustworthy

**Depends on:** Tasks 2 and 7. **Files:** `pipeline/audio/processor.py`, `pipeline/audio/scribe.py`, `pipeline/artifacts.py`, `pipeline/advanced_visual_assembler.py`, focused resume test.

- [ ] Fingerprint environment voice-reference content and audio mix inputs that affect the cached final WAV. Write shared cache entries atomically, and validate decodability before reuse. Check that the resumed SRT and both metadata files exist, not only the EDL/thumbnail.
- [ ] Include logo contents in the brand-overlay cache key or clear it per render. Bound or clear process-level subtitle/overlay/grain caches after each render, and close video/audio readers plus delete partial output in `finally` on failure.
- [ ] Keep stage-conditional preflight: require a provider key only when its stage actually needs a network call, while preserving clear errors on cache misses.

**Acceptance:** Changed source contents invalidate the right downstream artifact; a failed render can resume without leaked readers or a false cache hit; memory does not grow across repeated videos.

## Conditional experiments after the baseline

These are options, not automatic implementation tasks. Run them only if their trigger appears in Task 1's measurements.

| Trigger | Experiment | Keep only if |
| --- | --- | --- |
| Audio mastering/SFX/music exceeds 15% of wall time or writes substantial temporary data | Combine compatible FFmpeg audio filters into one pass while preserving 30 ms segment fades, loudness, peak, and SFX placement | Measured speed/disk gain and equivalent measured audio output |
| Encoding remains a material share of render time after Tasks 3–4 | Add a runtime-probed Intel QSV option and correct codec-specific quality/preset arguments; compare with x264 on the same finished frames | Faster wall time at acceptable quality, size, and platform compatibility; x264 remains the fallback |
| Package + QA exceeds 10% of wall time | Reuse one FFmpeg decode for thumbnail and cut-review samples, or combine their extraction | Meaningful wall-time reduction with identical samples |
| Provider/network waits dominate after local render fixes | Overlap independent stock search with Fish synthesis or try bounded segment concurrency | Fewer seconds per run without increased failures, 429 responses, or excess requests |
| Shared stock/audio cache or run intermediates create disk pressure | Report bytes by cache and run, then prune only verified, unreferenced intermediates using the existing retention setting; retain final video, EDL, captions, metadata, credits, and resumable sources | Storage falls without breaking a repeat run or later edit |
| The narrow frame changes still leave unacceptable runtime | Prototype a single FFmpeg composition path for source trims, static overlays, grade, and captions | It passes the same EDL, captions, visual QA, and platform checks and substantially beats the existing renderer |

## Checkpoints and stop rules

1. **Baseline:** Capture cold/warm timings and identify the dominant stage before claiming a total speedup.
2. **Early validation:** Run short-asset, overlong-audio, and EDL-mismatch fixtures. Abort before an expensive encode on failure.
3. **Frame path:** Compare the same 15/30-second inputs before and after Tasks 3–4, including cut frames and output file size. Keep only gains that survive full-render measurement.
4. **Network/cache:** Count actual provider requests and downloaded bytes in a repeated run and in a deliberately interrupted run.
5. **Final gate:** Verify ffprobe dimensions/fps/duration/audio, SRT bounds and script match, watermark/caption placement, credits, and the YouTube/Instagram packages. Keep 1080×1920 final output even if internal previews use less.

The immediate implementation order is **1 → 2 → 3 → 5/6/7 → 8**, with Task 4 after Task 3's profiling. The conditional experiments stay out of scope until their triggers are observed.
