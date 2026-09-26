# Sideplot production package implementation plan

**Goal:** One command turns a research-backed Sideplot JSON package into a deterministic, reviewable 9:16 documentary short with authentic source audio, explicit editing instructions and separate platform deliverables.

**Architecture choice:** Add a focused package path beside the current `--brief` and generated/ClipNova modes. Reuse file manifests, Fish/Scribe adapters, media dependencies, Pexels downloads, encoder detection and thumbnail helpers. A small Sideplot compositor reads a resolved timeline directly because the existing PlotFlicks renderer hardcodes random effects, a hook card and crossfades. Render each scene once, stream-copy concatenate compatible segments, then mux the finished audio. Do not add services, a database, a queue, another stock provider, or generated media to the first release.

**Alternatives considered:** Adding many Sideplot flags to `advanced_visual_assembler.py` would mix two editorial styles in a 2,000-line renderer and risk regressions. Replacing MoviePy with a new all-FFmpeg renderer immediately would discard working crop/text/media code and make first-release debugging harder. The focused path uses the same installed MoviePy/FFmpeg stack and moves only genuinely reusable helpers when an existing caller needs them.

**Audit:** `docs/SIDEPLOT_PIPELINE_AUDIT.md`
**Gap table:** `docs/SIDEPLOT_PIPELINE_GAPS.md`
**Status:** First implementation delivered. The runnable workflow is documented in [sideplot-workflow.md](sideplot-workflow.md); the eight-scene local fixture reaches `TEST_ONLY_RENDER`. Live Fish/Scribe/Pexels requests and publishable authentic recordings were not used for the fixture. This plan remains the target contract; remaining differences are listed in the workflow and final implementation report.

## Scope and fixed decisions

- Input format is **JSON v1**, extending the current JSON brief convention. YAML needs another parser and is deferred. CLI: `python -m pipeline.sideplot --package path/to/sideplot_001.json [--resume RUN_ID | --force-refresh]`. A dedicated entry point keeps the already-edited `run_pipeline.py` and its existing modes isolated. Force refresh starts a new run and cannot be combined with resume.
- Sideplot uses the supplied script, hook, scene instructions, authenticity/rights information and metadata. It never calls trend/story generation or viral scoring, and never queues an upload.
- Format is exactly 1080×1920, 30 FPS, H.264/AAC MP4, 15–60 seconds. `target_duration` and scene `duration_hint` are soft goals. Explicit `start`/`end` are hard constraints: reject them if measured narration cannot fit without clipping. The resolved timeline contains the actual times.
- Scene narration is generated separately with `fish-audio/s2.1-pro-free:free` by default, preserving the previously selected model. A source recording is a separate audio asset, never used as the narration voice. Voice style defaults to neutral/natural; brand voice reference or configured voice is optional.
- The default visual transition is `cut`. Default ambience/music/CTA/outro/loop are off. Captions are clean and separate from emphasis overlays. Supplied media is used before searches; Pexels is the only automatic stock search in v1. Package-provided direct URLs cover already researched public-domain/CC/archival assets after rights metadata validation.
- “Authentic” is a declaration backed by supplied source/rights notes. Code can preserve that declaration and reject absent metadata; it cannot establish historical truth or legal status. Test-only synthetic UVB signals are explicitly marked `test_only` and cannot receive the publishable `READY_FOR_REVIEW` status.

## Production contract (JSON v1)

Top-level required fields: `schema_version=1`, `content_id`, `series`, `topic`, `platforms` (subset of `instagram_reels`, `youtube_shorts`), `target_duration`, `format`, nonempty `scenes`, `assets`, `captions`, `sound_design`, `branding`, `metadata`. Optional: `hook`, `cover`, `loop`, `test_only`, `sources` (research citations preserved verbatim). Unknown top-level keys fail validation in v1 so misspellings do not silently remove an instruction.

| Model | Fields and rules |
|---|---|
| `SceneSpec` | Unique `id`, nonempty `narration`, one `visual_asset_id`, positive `duration_hint`, optional hard `start`/`end`, optional `hold_after`, `visual_motion` (`static`, `slow_zoom`, `slow_pan`), `crop_focus` normalized x/y, `transition` (`cut` or `fade`), and timed `overlays`. A second visual requires a second scene. First scene's narration must equal `hook.narration` if hook is supplied; `hook.overlay_text` becomes a timed emphasis overlay on that scene, never a full-screen card. |
| `AssetSpec` | Unique `id`, `type` (`video`, `image`, `audio`), `acquisition` (`supplied`, `direct_url`, `search`), `role` (`authentic_source`, `illustrative`, `graphic`, `music`, `ambience`), `path` or HTTPS `source_url` or `search_queries`, `license`, `author`/credit when known, `provenance_note`, optional `preferred_source`. Search is limited to approved licensed Pexels in v1; a public-domain-only search with no direct URL fails explicitly. |
| `SoundDesign` | Optional declared music/ambience asset IDs, source-audio events (`asset_id`, scene ID or absolute start, trim, gain, fade, `solo`), silence events (`start`, `end`, `mute_layers`), optional music duck level. Silence defaults to muting source/music/ambience; narration remains unless explicitly named. |
| `Captions` | `enabled`, style `sideplot_default`, `max_words` 3–7, optional supplied word timing file; otherwise Scribe. Emphasis overlays are scene text events, not subtitles. |
| `Brand` | Name/handle, optional logo file, white/off-white text, restrained accent, fonts, logo position; defaults live in one Sideplot profile. The default logo is top-left; a requested bottom-right placement must pass platform safe-area checks. CTA is rendered only when an explicit scene overlay asks for it. |
| `Metadata` and `Cover` | Supplied YouTube title/description/tags and Instagram caption/hashtags/alt text; cover source frame time or image asset plus short text. Relevant missing optional copy can remain empty; it is never invented by an LLM. |
| `Loop` | Optional `enabled`; v1 method `audio_match` requires the same declared source-audio asset at the opening and ending, plus source trim offsets. Keep the visual end cut clean, shape a short boundary fade and report measured boundary discontinuity for human review. Disabled by default. |

Validation runs before API-key preflight or file creation. It reports all structural errors with JSON locations, e.g. `scenes[4].visual_asset_id: unknown asset 'radio_voice_01'`. Relative paths resolve under the package directory after `Path.resolve()` and cannot escape it. Direct downloads require HTTPS, public resolved addresses on each redirect, bounded size and duration, and safe output filenames. Media files are probed after structural validation but before TTS. Secrets and signed URL query parameters are redacted in logs, manifests and build reports; cache keys may use a hash of the full URL.

## Resolved timeline: the single editing contract

Use `AudioTimeline` as the measured narration source; resolve it into an immutable Sideplot `SceneTimeline` in `pipeline/sideplot_timeline.py`. Each `ResolvedScene` carries `id`, absolute `start/end`, narration interval, selected asset ID/path, source trim/crop/motion, transition and timed text events. The timeline also carries global caption intervals, source/music/ambience events, silence events and logo/loop decisions. Save one `edit/edl.json`; render, mixer and QA consume that file's schema or its in-memory equivalent. None of those stages recomputes scene starts.

Resolution order: validate input → acquire/probe required assets → synthesize/cache narration segments → measure actual durations → lay out scenes sequentially with explicit holds and hard anchors → reject impossible or >60 s schedules → transcribe or load supplied word timings → snap cuts to word boundaries with 30–200 ms of available speech-safe edge room → validate all overlay/audio/caption intervals against the final duration → freeze `edl.json`. A `duration_hint` can stretch a scene with a held visual or declared bed but never time-stretch speech; if target duration cannot be reached without unsupported filler, report the discrepancy and use the measured valid duration. The final `master.srt` uses output-timeline timestamps after all segment offsets. The UVB-76 `10–12 s silence` means the signal/music/ambience bed goes quiet while the line “But sometimes... it stops” remains audible; an explicit narration mute would be a different instruction.

## Asset, cache and render flow

1. Resolve each scene/audio asset by ID. Supplied files stay authoritative; direct URLs use verified metadata; Pexels only fills an asset declared `search` with licensed stock allowed. If an exact scene requirement cannot be met, fail with its ID. Never swap in unrelated stock or generated evidence.
2. Keep originals plus `asset_manifest.json` with provider/source URL, author, declared license, authenticity role, path, byte hash, duration, width/height and resolution decision. For downloaded assets, cache by provider ID or normalized public URL and checksum; use a `.partial` file and atomic rename. `--force-refresh` bypasses remote/voice/transcript caches without discarding the prior run's final video.
3. Probe every selected source. Use original media when decodable; transcode only incompatible streams. Correct aspect with crop/pad based on explicit `crop_focus`, never stretch. Render stills as `ImageClip` with optional subtle motion, without a full-length intermediary MP4. Retain source audio only when declared as a sound event.
4. Synthesize narration via the existing Fish adapter and segment timeline; cache by text, model, voice, delivery, reference-audio **content hash**, pauses and processing version. Keep narration as a clean stem. Use Scribe's hash cache for untimed captions; accept supplied word timings only if they pass bounds and script-match checks.
5. Render each scene once as video-only H.264 with the same FPS/profile/pixel format, using the existing MoviePy/FFmpeg stack and encoder selection. Apply crop/motion/grade, then timed overlays, then captions **last** within the scene; offset caption source times through the resolved timeline. Join scene files with FFmpeg's concat demuxer and `-c copy`; a declared fade uses a short, separately encoded bridge at that join. No automatic first-frame title card, random effects or CTA. Same timeline/assets/style/config must produce the same edit decisions; record FFmpeg version/commands and input hashes in `build_report.json`.
6. Mix narration, authentic source audio, declared ambience/music and silence events with FFmpeg filters. Duck music under speech, allow a source-audio solo moment, apply short fades at joins and a final limiter/normalization. Analyze the final encoded audio; no silent fallback to unprocessed narration when a required sound event fails.
7. Mux the mixed audio with the stream-copied visual timeline into `master.mp4` without another video encode. When both platform profiles match, hard-link or copy those bytes to platform filenames rather than encode again. Build `cover.jpg` from the selected frame/image and supplied cover text; when no cover is specified, use a representative clean frame with no invented text. Serialize supplied metadata and credits; generate a short review contact sheet and `build_report.json`.

## Outputs and release state

Use `ContentLayout` with `CONTENT_ROOT` override. A run writes intermediates under `Assets/runs/<run_id>/` and review files under `Final Videos/<run_id>/`:

```text
Final Videos/<run_id>/
  master.mp4
  instagram_reel.mp4
  youtube_short.mp4
  cover.jpg
  metadata.json
  asset_manifest.json
  build_report.json
  qa_report.json
  manifest.json
Assets/runs/<run_id>/edit/
  edl.json
  master.srt
  cut_review.jpg
```

`build_report.json` includes `content_id`, run ID, input/asset hashes, stage wall times, provider calls/retries, TTS characters, Scribe seconds, downloaded bytes, approximate cost **only for configured rates**, warnings and final status. Status is `READY_FOR_REVIEW` only after all automated hard checks pass. `TEST_ONLY_RENDER` identifies fixture media; `FAILED_QA`/`FAILED_STAGE` retain resumable artifacts. The Sideplot command has no import or call path to uploader/scheduler code.

## Failure and QA policy

- Structural package errors: collect all errors and exit before paid work. Invalid references, conflicting anchors, unknown media types/platforms and malformed URLs are hard failures.
- Acquisition/transcode/TTS/Scribe/mix/render errors: fail the named stage with scene/asset ID, provider status where safe, retry count and elapsed time. Retry only transient network failures with bounded backoff; do not retry validation, rights or decode errors. Resume reuses valid upstream artifacts and recomputes a failed stage plus downstream stages.
- Automated QA checks every referenced file exists and decodes; required license/provenance fields survive into `asset_manifest.json`; timeline intervals are ordered/in bounds; captions are in-frame with platform safe-area preview; output has 1080×1920 H.264 video at 30 FPS, AAC audio, expected 15–60 s duration, no long unplanned silence/clipping, measured loudness/true peak within the Sideplot profile. Initial audio acceptance is -16 LUFS ±2 and true peak ≤-1.5 dBTP; gaps over 0.75 s need a declared silence event or an explicit review warning. Keep these values in one profile for calibration. Probe first/last/cut-adjacent frames for black/frozen gaps. Report creative concerns as review flags with frame/time evidence, not an invented quality score.
- Visual/audio human review remains essential: listen on phone speakers and headphones; inspect opening, each cut, source-audio identity, claimed evidence, caption-heavy frames, cover and ending. Automated QA establishes technical readiness, not factual truth or editorial excellence.

## Module changes and why

| File | Change | Why |
|---|---|---|
| `run_pipeline.py` | Add `--package` and `--force-refresh`; reject incompatible modes/flags | One discoverable command without replacing existing commands |
| `pipeline/sideplot_package.py` (new) | JSON v1 dataclasses, parsing, structural validation, Sideplot brand defaults | One explicit trust boundary and one central style/profile source |
| `pipeline/sideplot_timeline.py` (new) | Resolve measured segments, hard anchors, overlays, sound events and captions into one EDL | Prevent independently guessed timestamps |
| `pipeline/sideplot_assets.py` (new) | Resolve supplied/direct/Pexels assets, cache/probe selected files, write provenance manifest | Scene identity and rights must survive acquisition |
| `pipeline/audio/processor.py`, `audio/openrouter_tts.py` | Expose narration-only segmented use, content-correct cache key and bounded retry wrapper | Reuse Fish without automatic PlotFlicks SFX/music |
| `pipeline/sideplot_audio.py` (new) | Build declared layered FFmpeg mix and silence/duck events | Existing generic SFX mixer cannot express authentic source audio |
| `pipeline/sideplot_render.py` (new) | Minimal timeline-driven per-scene MoviePy composition, Sideplot text/caption/brand, stream-copy concat and audio mux | Existing renderer hardcodes unsuitable effects; avoid growing it further or encoding the whole video twice |
| `pipeline/sideplot_runner.py` (new) | Stages, resume/invalidation, output packaging and concise reporting | Keeps orchestration out of the already large legacy runner |
| `pipeline/sideplot_qa.py` (new) | FFprobe/audio/timeline/source/caption checks and review artifacts | Existing brief pass check is too shallow |
| `pipeline/artifacts.py`, `pipeline/asset_manager.py` | Only targeted hash, atomic download and manifest helpers needed by both callers | Fix shared boundary once, retain existing cache/layout |
| `docs/sideplot-workflow.md`, `examples/sideplot_001.json` (new during implementation) | Exact command, schema and licensed fixture assumptions | Reproducible use and review handoff |

Do not delete or rewrite generated Shorts, ClipNova or the legacy `--brief` path in the first release. Backward compatibility genuinely requires those paths. After Sideplot is verified, remove only helpers proven unused by all callers; do not perform a broad repository cleanup in this project.

### Internal interfaces and resume keys

The module names above are implementation boundaries, not a service hierarchy. The public Python seams should be small and typed:

```python
load_sideplot_package(path: str | Path) -> ProductionPackage
resolve_sideplot_assets(package: ProductionPackage, cache_root: Path, force_refresh: bool) -> AssetManifest
synthesize_sideplot_narration(package: ProductionPackage, cache_root: Path, force_refresh: bool) -> tuple[Path, AudioTimeline]
resolve_sideplot_timeline(package: ProductionPackage, assets: AssetManifest, audio: AudioTimeline, words: list[TimedWord]) -> SceneTimeline
mix_sideplot_audio(timeline: SceneTimeline, assets: AssetManifest, narration: Path, output: Path) -> Path
render_sideplot_video(timeline: SceneTimeline, assets: AssetManifest, mixed_audio: Path, output: Path) -> Path
validate_sideplot_output(timeline: SceneTimeline, assets: AssetManifest, output: Path) -> QAReport
run_sideplot_package(path: str | Path, resume_run_id: str | None = None, force_refresh: bool = False) -> SideplotRunResult
```

`ProductionPackage` owns only validated author instructions; `AssetManifest` owns resolved file paths, hashes and rights metadata; `TimedWord` is `(text, start, end)` in output-audio time; `SceneTimeline` owns all final times; `QAReport` owns measured findings/status. `PackageValidationError` contains an ordered tuple of JSON-path messages. `SideplotRunResult` supplies run ID, output directory and final status to the CLI. The manifest stages are `validate`, `assets`, `voice`, `captions`, `plan`, `mix`, `render`, `package`, `qa`.

`--resume` requires the same package/media fingerprint as the original run. Any changed package starts a new run; shared cache keys should still reflect the smallest true dependency: changed narration/voice reference regenerates voice but may reuse assets; changed asset bytes regenerates asset-dependent scene clips but may reuse voice; changed rights text alone updates asset manifest and packaging/QA without re-encoding video; changed audio events rebuilds mix/final mux; changed cover text or posting metadata rebuilds packaging/QA, not narration or visual scene encodes. A failed stage retains verified earlier artifacts. `--force-refresh` creates a separate new run and bypasses provider/cache reuse.

## Implementation sequence and acceptance gates

Each task is a reviewable commit. Add the smallest meaningful focused test, verify it, then commit only that task's files. Preserve unrelated dirty worktree files.

### Task 1 — Package validation and command

**Files:** `pipeline/sideplot_package.py`, `run_pipeline.py`, `tests/test_sideplot_package.py`.

- [ ] Define JSON v1 models and validator with scene/asset ID uniqueness, path containment, URL/platform/format checks and actionable aggregated errors.
- [ ] Add `--package` and conflict handling. Validation precedes Sideplot provider preflight and run allocation.
- [ ] Prove malformed references, missing narration, invalid anchors/URLs, path traversal and unsupported resolution fail before network calls; prove a valid package loads with exact supplied text.
- [ ] Run `python -m unittest tests.test_sideplot_package -v`; commit `feat: validate Sideplot production packages`.

### Task 2 — Measured narration and unified scene timing

**Files:** `pipeline/sideplot_timeline.py`, targeted `pipeline/audio/processor.py`, `tests/test_sideplot_timeline.py`, `tests/test_audio_resume_contract.py`.

- [ ] Produce clean Fish narration stems with measured per-scene intervals, no automatic SFX/music. Key voice cache on every voice-affecting input, including reference bytes; retain 30 ms join fades.
- [ ] Resolve scenes, hard anchors, holds, overlay/sound intervals and target duration into one EDL. Reject speech that cannot fit a fixed scene and any cut inside a word.
- [ ] Prove cache hit/invalidation, measured timing, impossible anchors, silence-event bounds and stable EDL serialization; run focused tests; commit `feat: resolve measured Sideplot scene timelines`.

### Task 3 — Explicit asset acquisition and media probing

**Files:** `pipeline/sideplot_assets.py`, targeted `pipeline/asset_manager.py`, `tests/test_sideplot_assets.py`.

- [ ] Resolve every required ID deterministically from supplied file, researched direct URL or allowed Pexels search. Record license/author/source/authenticity and byte hash; never substitute a failed required asset.
- [ ] Add bounded download retries, safe `.partial` writes, URL/path checks, checksum cache and FFprobe inspection. Normalize only incompatible media; keep still images as images.
- [ ] Prove supplied-first behavior, cache reuse/force refresh, failed HTTP/download, corrupt media, duplicate/missing IDs and retained rights metadata; run focused tests; commit `feat: acquire traced Sideplot assets`.

### Task 4 — Authentic audio and deliberate silence

**Files:** `pipeline/sideplot_audio.py`, `tests/test_sideplot_audio.py`.

- [ ] Compose narration, source audio, optional ambience/music, ducking/solo/fades and selective silence from the frozen EDL, using argument-list FFmpeg calls.
- [ ] When `loop.enabled`, verify a shared opening/ending source asset and trim offsets, shape the audio boundary, and record a loop-boundary waveform check; never force a loop on other packages.
- [ ] Measure final loudness/true peak and detect unplanned silence; fail if a required source recording or mix filter fails.
- [ ] Verify with generated local WAV tones and waveform measurements that source audio is heard at declared times, bed is muted at silence events, narration remains, output does not clip, and a requested loop has a checked boundary; commit `feat: mix Sideplot source audio and silence`.

### Task 5 — Restrained scene renderer, captions and brand

**Files:** `pipeline/sideplot_render.py`, `tests/test_sideplot_render.py`.

- [ ] Render selected scene media at 1080×1920/30 with no distortion, hard cuts by default, subtle specified still motion, explicit fade bridge/text events, Sideplot logo and clean captions last in each scene. Stream-copy concat then mux audio without a second video encode. Suppress default PlotFlicks hook card, engagement effects and outro.
- [ ] Keep caption groups in 3–7 words, wrap within platform-safe bounds, and save contact-sheet frames around every cut plus first/last frame.
- [ ] Run a small real local render with image/video/WAV inputs and FFprobe; inspect representative frames for crop/text order and exact cut times; commit `feat: render Sideplot scene edits`.

### Task 6 — Packaging, cover and stage state

**Files:** `pipeline/sideplot_runner.py`, targeted `pipeline/artifacts.py`, `run_pipeline.py`, `tests/test_sideplot_runner.py`.

- [ ] Wire validation → assets/voice → EDL/captions → mix → render → package into manifest stages; reuse valid artifacts on resume and invalidate changed inputs downstream. Keep API keys out of snapshots.
- [ ] Write master plus platform filenames without duplicate encode, supplied metadata, attribution, selected cover and usage/duration report. Mark test-only fixture distinctly.
- [ ] Prove interrupted render reuses assets/voice, changed voice/asset forces dependent stages, no upload path is called, and all seven required output files are present; commit `feat: package reviewable Sideplot exports`.

### Task 7 — QA and failure visibility

**Files:** `pipeline/sideplot_qa.py`, `pipeline/sideplot_runner.py`, `tests/test_sideplot_qa.py`.

- [ ] Gate `READY_FOR_REVIEW` on decoded media, codec/FPS/resolution/duration, timeline/caption bounds, source manifest, final audio and sampled frame checks. Emit `qa_report.json` with evidence and warnings.
- [ ] Fail specifically on truncated MP4, missing authentic recording, clipped mix, unplanned silence, invalid caption box and missing credit metadata; preserve stage context/retries in errors.
- [ ] Run focused QA tests; commit `feat: gate Sideplot exports with media QA`.

### Task 8 — UVB-76 integration fixture, verification and cleanup

**Files:** `examples/sideplot_001.json`, `tests/test_sideplot_integration.py`, `docs/sideplot-workflow.md`; remove only clearly superseded Sideplot-specific helpers.

The fixture must exercise the supplied sequence, with measured TTS allowed to shift soft boundaries while preserving order: opening buzz plus “This sound has been broadcasting from Russia for decades” (about 0–3 s); radio close-up and “Radio listeners call it The Buzzer” (3–6 s); receiver/spectrum and “Twenty-four hours a day, 4625 kilohertz carries this strange signal” (6–10 s); muted signal bed under “But sometimes... it stops” (10–12 s); voice-message cue and “A voice suddenly reads letters, numbers and strange code words” (12–17 s); Russia/map and the military-network line with its uncertainty intact (17–23 s); `UVB-76 → UZB76` text with the probable-mistranscription line (23–27 s); modern receiver, buzz return and final “You can literally tune in and hear it” line (27–33 s). For the fixture the buzz/voice cue is marked simulated; a publishable run requires a verified recording.

The supplied narration is dense for a calm 33-second read. The implementation must measure actual Fish speech before locking the edit. If the voice cannot fit 30–35 seconds naturally, report the measured duration and let the upstream package author shorten the script or accept a longer valid short; never silently accelerate or truncate speech. The deterministic local fixture may use a recorded voice stem paced to the target for renderer verification, while the live-provider smoke reports its own duration.

- [ ] Build a rights-safe **test-only** eight-scene UVB-shaped package using local radio/map/graphic media and explicitly simulated buzz/voice-message sounds. The test creates these small files in a temporary directory; the committed example documents the same package fields and names the media files an operator must supply. Keep actual authentic audio for a separate publishable smoke run; never label fixture audio as historical evidence.
- [ ] Run `python -m unittest discover -s tests -v`, `python -m compileall -q core pipeline run_pipeline.py`, and `git diff --check`. No type/lint tool is configured in `pyproject.toml`; do not claim one passed.
- [ ] Run the full local CLI with fixture. In the integration test, replace only the Fish HTTP call with deterministic recorded WAV segments and supply valid timed captions; run acquisition, timeline, audio mix, visual render, package and QA for real. Then FFprobe `master.mp4`, both platform files and audio. Confirm 1080×1920, 30 FPS, H.264/AAC, 30–35 s, visible captions, intended source/silence cues, cover, credits, QA and `TEST_ONLY_RENDER` status. Compare a resumed run's hashes and API-call counts.
- [ ] Watch/listen to the result at phone size; record inspection notes and any remaining issues in `build_report.json`. If a live Fish/Scribe credential smoke is run, report it separately from the local deterministic render. Commit `test: verify Sideplot package render end to end`.

**Final acceptance:** A publishable package with documented authentic media can reach `READY_FOR_REVIEW` and produce the requested seven output files with no upload side effect. The local UVB-shaped fixture must achieve a real decoded render and clearly remain marked test-only. Existing `--brief`, default Shorts and ClipNova focused tests remain green.

## Example package shape

The implementation should place a complete JSON example at `examples/sideplot_001.json`. The following abridged shape fixes the input semantics; the actual example will include all eight UVB scenes, rights notes and local fixture paths:

```json
{
  "schema_version": 1,
  "content_id": "sideplot_001",
  "series": "internet_sideplot",
  "topic": "UVB-76 / The Buzzer",
  "platforms": ["instagram_reels", "youtube_shorts"],
  "target_duration": 33,
  "format": {"resolution": "1080x1920", "fps": 30},
  "hook": {"narration": "This sound has been broadcasting from Russia for decades.", "overlay_text": "THE SIGNAL THAT NEVER STOPS"},
  "scenes": [
    {"id": "scene_01", "narration": "This sound has been broadcasting from Russia for decades.", "duration_hint": 3, "visual_asset_id": "radio_closeup", "transition": "cut"},
    {"id": "scene_02", "narration": "Radio listeners call it The Buzzer.", "duration_hint": 3, "visual_asset_id": "radio_closeup", "transition": "cut"}
  ],
  "assets": [
    {"id": "radio_closeup", "type": "video", "acquisition": "supplied", "role": "illustrative", "path": "media/radio_closeup.mp4", "license": "licensed_by_sideplot", "author": "Sideplot"},
    {"id": "uvb76_buzz", "type": "audio", "acquisition": "supplied", "role": "authentic_source", "path": "media/uvb76_buzz.wav", "license": "permission_documented", "author": "credited_recordist", "provenance_note": "rights and recording identity documented beside supplied media"}
  ],
  "captions": {"enabled": true, "style": "sideplot_default", "max_words": 5},
  "sound_design": {"source_events": [{"asset_id": "uvb76_buzz", "start": 0, "end": 2.8, "gain_db": -16}], "silence_events": []},
  "branding": {"name": "Sideplot", "handle": "@sideplot", "logo_position": "top_left"},
  "loop": {"enabled": false},
  "cover": {"frame_time": 1.0, "text": "THE SIGNAL THAT NEVER STOPS"},
  "metadata": {"youtube_title": "This Radio Signal Has Been Broadcasting for Decades", "youtube_description": "The story of UVB-76.", "instagram_caption": "4625 kHz. It's still broadcasting.", "instagram_alt_text": "A radio receiver and captions about UVB-76."}
}
```

The full example will use real relative files and either documented authentic source audio or `test_only: true` with clearly simulated sound. The abridged block is a schema illustration and is not the integration fixture.
