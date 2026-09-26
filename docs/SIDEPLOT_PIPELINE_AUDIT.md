# Sideplot pipeline audit

**Scope and evidence.** This is a source-level audit of the current worktree on 2026-09-26. It traces callable paths and existing tests; it does not claim that a Sideplot video has been rendered. The worktree also contains many unrelated uncommitted changes, so implementation must isolate its own files and verify the baseline before edits.

## Architecture map

| Surface | Current role | Sideplot relevance |
|---|---|---|
| `run_pipeline.py` | CLI: default generated Shorts, `--brief`, and `--mode clipnova`; generated mode handles trends, story candidates, media, packaging, QA | Reuse the CLI with a new package option; do not route supplied Sideplot scripts through trend/story generation |
| `pipeline/brief_runner.py` | Orchestrates the supplied-brief path with `RunManifest` stages | Best existing orchestration seam; adapt for production packages and retain the old brief command as needed |
| `pipeline/video_brief.py`, `brief_story.py`, `brief_visuals.py` | Parse flat JSON brief, derive sentence beats, acquire user media and Pexels stock | Reuse validation, path resolution and stock helpers; replace guessed Sideplot instructions with supplied scene/asset references |
| `pipeline/artifacts.py` | `ContentLayout`, atomic JSON writes, file-based manifest, content hashes and cache | Keep; extend manifest inputs and artifact validation for package/media changes |
| `pipeline/performance_plan.py`, `audio/timeline.py`, `edit_timeline.py` | Narration segments, measured spoken intervals, edit beats | Keep the measured timing concept; Sideplot needs one richer timeline carrying its explicit visual/audio/text decisions |
| `pipeline/audio/openrouter_tts.py`, `audio/processor.py`, `audio/scribe.py`, `audio/qa.py` | Fish speech, cached processed audio, Scribe word timestamps, bounds checks | Keep Fish/Scribe adapters and 30 ms segment fades; separate narration-only audio from generic SFX/music mixing |
| `pipeline/asset_manager.py` | Indexed local visual pool and Pexels search/download with creator/source metadata | Reuse Pexels acquisition and bounded concurrent downloads; add scene-specific selection and stronger download/provenance checks |
| `pipeline/advanced_visual_assembler.py`, `encoding.py`, `visual_quality.py` | MoviePy composition, FFmpeg encode selection, visual frame metrics | Reuse encoder/media primitives; existing PlotFlicks effects and transitions are unsuitable as Sideplot defaults |
| `pipeline/social_metadata.py`, `thumbnail_system.py`, `thumbnail_packaging.py` | Derived post text, frame/cover packaging | Reuse output packaging and optional cover helpers; supplied copy/cover must be authoritative |
| `pipeline/clipnova/*` | Separate gaming clip ingest/highlights/commentary/render pipeline | Out of Sideplot scope except shared utilities; do not alter its behavior for this work |
| `backend/app.py`, `queue_manager.py`, `scheduler.py`, `youtube_uploader.py`, `start_system.py` | Flask review/scheduling/upload path | Separate concern. Sideplot command must stop at `READY_FOR_REVIEW` and never call upload/scheduler code |

Python 3.11+ is declared in `pyproject.toml`; current installation includes MoviePy 1.x, Pillow, NumPy, Requests, pydub, Flask and provider SDKs. FFmpeg/FFprobe are external executables and are available on this workstation. Configuration is mostly `core/config.py` plus environment variables loaded from `.env`. The current brief path requires `OPENROUTER_API_KEY`, `PEXELS_API_KEY`, and `ELEVENLABS_API_KEY` even if a package would only use supplied assets or timings. `CONTENT_ROOT` controls the external `Scripts/`, `Assets/`, and `Final Videos/` trees; the default is a machine-specific `H:` path. `backend/client_secrets.json` and `backend/queue_state.json` are ignored by Git. Their contents were not inspected.

## Exact current `--brief` flow

Command: `python run_pipeline.py --brief <json> [--resume <run_id>]` → `run_brief_pipeline()`.

| Stage | Inputs → outputs and actual calls | Failure, cache, logging, assumptions |
|---|---|---|
| Preflight/input | `_preflight()` checks all three API keys and FFmpeg binaries **before** `load_video_brief()`. Parser validates topic/script/brand and local media paths, hashes JSON plus referenced media bytes. | Malformed input can be preceded by a missing-key error. Only JSON is supported. Flat visuals have no IDs, per-scene mapping, rights metadata or audio instructions. |
| `brief`/`scripts` | `RunManifest.create()` and atomic JSON snapshot; `build_brief_story()` preserves script words, splits sentences, estimates length at 2.5 words/s, and makes a `PerformancePlan`. | Topic becomes every visual query/direction; hook and captions are initially guessed. Estimated duration must be ≤60 s before TTS. |
| `audio` | `process_audio()` calls Fish through `OpenRouterTTSProvider.synthesize()` per segment, composes measured segments with 30 ms fades, then processes voice and automatically adds generic SFX/music. Outputs WAV plus `AudioTimeline`, model and duration in manifest. | Fish HTTP call has a timeout and response-size limit, but no retry/backoff. Post-processing and mix failures can warn and return the prior file. Processed-audio cache is content-addressed but reference-audio path, rather than its bytes, contributes to its key. Resume validates recorded path/timeline, not final decoded media. |
| `assets` | `get_brief_visuals()` searches topic and up to three sentence prefixes; `AssetManager.download_topic_visuals()` queries Pexels and downloads missing portrait clips concurrently. Supplied stills are encoded to temporary MP4s. It assigns equal-duration clip slots and retains Pexels creator/URL/license labels. | Cached Pexels ID avoids repeat download; broad searches and pool order do not prove shot relevance. Search/download exceptions are printed as warnings. There is no direct supplied authentic audio or scene-level asset contract. |
| `edit` | `transcribe_audio()` calls ElevenLabs Scribe with word timestamps and caches transcript by audio hash; `captions_from_transcript()` makes three-word groups and requires ≥0.90 script/audio similarity. `build_edit_timeline()` maps measured narration intervals to asset paths by index modulo asset count. Saves `edl.json`, SRT and `project.md`. | Useful measured timing and resume artifacts exist. The EDL omits source audio, overlays, crop, brand/sound events; saved visual directions do not drive semantic selection. Scribe has a long timeout but no retry. |
| `render` | `assemble_advanced_video()` decodes assets with MoviePy, center-crops to 9:16, applies fixed grade/grain/vignette/zoom/pattern effects, a first 2.5 s hook card, crossfades, optional brand/CTA, and caption clips; MoviePy/FFmpeg writes MP4. | It skips missing/bad clips with warnings; timeline asset paths are not the sole authority for clip selection. Random zoom direction and optional randomized interrupts make renders non-deterministic. Transition points are accumulated but not used for final transition selection. |
| `package` | Extracts a 0.5 s JPEG and derives YouTube/Instagram JSON/text from first script sentence, topic and brand. | Metadata and cover instructions from upstream cannot be passed through. Packaging precedes QA. One MP4 is referenced by both platforms. |
| `qa` | FFprobe reads width/height/FPS/duration/codecs/audio stream; frame samples/cut sheet are recorded; caption bounds are checked. Saves `qa_report.json`; manifest output paths are written. | Pass status ignores visual samples, audio loudness/clipping, caption layout, source rights and semantic cut quality. Presence of an audio stream is treated as audio success. There is no `READY_FOR_REVIEW` status contract. |

The runner catches exceptions, records the active stage and message, and returns a nonzero code. The manifest records stage duration/cache hit/error and uses atomic JSON writes. Resume uses the same brief hash and `artifact_paths_exist()`; many artifacts are checked for existence rather than decodability or content hash. Run assets live under `Assets/runs/<run_id>` and user-facing files under `Final Videos/<run_id>`. An existing performance audit at `docs/superpowers/plans/2026-09-26-brief-video-performance-audit.md` covers renderer and cache cost in more detail.

## Other execution paths

- Default `run_pipeline.py` generates its own trend/story candidates, scores them, then uses the shared audio, visual and render components. It can add an output to the backend review queue when `PipelineConfig.enable_queue` is enabled; the default is disabled. Its generated-story logic, prompts, viral scoring and optional queue branch are unnecessary for a supplied Sideplot package.
- `--mode clipnova` invokes `ClipNovaRunner` for gaming URL/local-clip ingest, highlight detection, commentary, edge-TTS voiceover, render and metadata. It is a distinct product path.
- `backend/app.py` exposes queue/review/schedule endpoints and a background YouTube upload worker when launched as a script. It is not called by `--brief`, but must remain outside the new Sideplot command.

## Working components to preserve

1. `ContentLayout`, atomic writes, file manifest, staged resume and hash helpers.
2. Fish Audio adapter, measured narration segments, 30 ms join fades, transcript-by-audio-hash Scribe cache and word timing.
3. Pexels API integration with creator/source metadata and bounded concurrent downloads; adapt its selection and error reporting.
4. Existing FFmpeg encoder detection, MoviePy/FFmpeg media stack, portrait crop logic, basic frame measurements and SRT writing.
5. Separate YouTube/Instagram metadata files and cover extraction/thumbnail helpers.
6. The `unittest` suite for briefs, timelines, audio, assets, renderer, thumbnails and existing modes.

## Debt that directly affects Sideplot

| Issue | Evidence | Sideplot effect |
|---|---|---|
| Implicit decisions | `brief_story.py` fabricates beats; `brief_visuals.py` divides time equally; renderer chooses effects and transitions | Package instructions cannot control the edit |
| Global style coupling | `PipelineConfig` and `VIRAL_CONFIG` contain PlotFlicks defaults; renderer has fixed card/effects/CTA behavior | Sideplot documentary style and no-outro policy are not reliable |
| Missing asset contract | Brief accepts only visual file paths; Pexels pool uses query metadata but no asset ID/source-audio role | Cannot bind an authentic recording or provenance to a scene |
| Hidden fallback | Media and audio processing errors may print a warning and continue | An incomplete edit may be marked successful |
| Cache invalidation | Audio key includes reference-audio path, not necessarily file content; run resume mostly checks path existence | Edited voice reference or corrupted artifacts can be reused |
| Network hardening | Fish/Scribe have timeouts but no controlled retries; Pexels writes final download path directly and swallows failures | Transient failure and partial assets are poorly explained |
| Render variability | Random zoom direction/interrupt timing; asset-manager legacy selection mutates usage index | Same inputs can produce different frames |
| Incomplete QA | Technical brief gate omits loudness, clipping, safe areas and visual findings | `passed: true` overstates readiness |
| Machine-specific paths | Default `H:` content root and project-relative library assumptions | Portable run and local fixture need explicit `CONTENT_ROOT` |
| Overgrown renderer | `advanced_visual_assembler.py` mixes selection, effects, text, transitions and encoding | Adding many Sideplot switches here would make both modes harder to reason about |

The existing story-generation prompts, ClipNova retrieval, uploader and broad dependency set are not Sideplot blockers and should not be refactored for this change. No database, worker queue or new model/provider is justified. Security work for Sideplot should be limited to package paths, remote media URLs, download size/time/redirect handling, and credential-safe errors.

## Audit risk and verification boundary

No dedicated Sideplot fixture or prior Sideplot render exists in this repository. Source inspection cannot establish actual voice quality, crop quality, caption placement or licensed authenticity of the UVB-76 assets. The implementation plan therefore requires a real 1080×1920 render with local fixture media, an FFprobe report, contact-sheet/frame inspection and an explicit distinction between simulated test audio and publishable authentic source audio.
