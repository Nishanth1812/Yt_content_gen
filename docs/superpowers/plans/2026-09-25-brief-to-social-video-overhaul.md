# Brief-to-Social-Video Overhaul Plan

**Status:** Proposed. Planning only; no production code changes are part of this document.

**Goal:** Given a topic, channel brand, and final spoken script, produce a QA-checked 9:16 video with Fish Audio narration, captions, and separate YouTube Shorts and Instagram Reels posting packages.

**Approach:** Add one user-directed input path to the existing PlotFlicks runner. Keep its audio processor, measured timeline, asset manager, editorial plan, renderer, artifact layout, and QA where they work. When Codex operates the run, it invokes video-use for editorial review and revisions. A headless CLI cannot invoke a skill file, so its automated editor enforces the same applicable production rules and saves its decisions. The video-use standalone renderer assumes that cut source footage supplies program audio, so it cannot be dropped into a Fish-narrated path. ClipNova remains a separate ingestion workflow.

**Stack:** Python 3.11, existing dependencies, OpenRouter speech API, FFmpeg/ffprobe, and the video-use skill's Scribe transcription and inspection workflow.

## Decisions and assumptions

- A supplied script is **required and authoritative**. The pipeline may segment it for delivery and captions, but may not rewrite, prepend, or replace spoken words. Topic guides visual search and metadata; it does not trigger trend selection.
- A single JSON brief is the reproducible input. Start with `python run_pipeline.py --brief brief.json`; `--resume RUN_ID` uses the snapshotted brief and rejects a changed brief unless the user starts a new run. No web UI is needed for this first release.
- Brand fields: display name, handle, palette, preferred font, optional logo, optional voice reference and transcript, and optional closing call to action. Validate paths, colors, text length, and media readability before any paid or network work. Treat voice cloning material as user supplied and authorized.
- Source approved Pexels stock automatically by default. Optional user footage/images override a matching stock choice when supplied. Record source URL, creator credit, license/usage note, and selected time range. Fail the asset stage with a specific missing-beat report if no relevant usable visual exists; do not fill with unrelated generic footage.
- Finish each run unattended with a saved, reviewable edit plan. This is the user's chosen automation mode. Video-use's strategy-confirmation gate applies when an agent later makes a conversational revision to a specific cut; it does not interrupt the headless run.
- In this brief-driven path, `fish-audio/s2.1-pro-free:free` is required. Retry transient failures with a bounded policy; report a failed run when it remains unavailable. Do not silently change the narrator to Edge-TTS. Existing legacy runs keep their current fallback behavior.
- Generate-only: create ready-to-copy platform packages, with no Instagram or YouTube publishing in this overhaul.
- Preflight needs `OPENROUTER_API_KEY`, `PEXELS_API_KEY`, `ELEVENLABS_API_KEY`, FFmpeg/ffprobe, and a writable content root. Report a missing prerequisite before a long-running stage begins. OpenRouter currently documents `mp3` and `pcm` for speech responses, so use `mp3` for the brief path.

## Current-state evidence

| Existing seam | Present behavior | Change needed |
| --- | --- | --- |
| `run_pipeline.py` | Always scans trends, selects an archetype, and generates/scored candidates | Accept a brief and bypass ideation for supplied scripts |
| `pipeline/quality_validator.py` | Requires a short six-stage PlotFlicks blueprint and comment bait | Validate supplied scripts for safety, length, and technical feasibility without forcing the old story formula |
| `pipeline/audio/openrouter_tts.py` and `pipeline/audio/processor.py` | Already default to Fish S2.1 Pro Free and synthesize measured segments | Require the requested provider in brief mode, preserve voice settings in cache keys, and check spoken text against the script |
| `pipeline/edit_timeline.py` and `pipeline/advanced_visual_assembler.py` | Already map measured beats to 1080x1920 visual cuts and captions | Consume user assets/brand, use word timing for cut-safe caption placement, and persist the edit decisions |
| `pipeline/metadata_generator.py` | Produces YouTube-oriented copy with `@PlotFlicks` hardcoded | Generate brand-aware, separate YouTube and Instagram copy based only on the supplied script/topic |
| `pipeline/artifacts.py` and QA | Persist staged artifacts, allow resume, verify basic output | Include input/asset fingerprints, edit artifacts, platform packages, and rendered audio/visual checks |

## Input and output contract

The input remains small enough to author by hand:

```json
{
  "topic": "Why this camera angle changes the scene",
  "script": "The exact words to narrate go here.",
  "brand": {
    "name": "Example Channel",
    "handle": "@example",
    "primary_color": "#EAB308",
    "font": "Arial",
    "logo": "assets/brand/logo.png",
    "voice_reference": "assets/brand/voice.wav",
    "voice_reference_text": "Words spoken in the reference clip."
  },
  "visuals": ["assets/video/scene.mp4", "assets/images/still.jpg"],
  "cta": "Follow for the next breakdown"
}
```

Relative media paths resolve against the brief's directory. Only `topic`, `script`, `brand.name`, and `brand.handle` are required; `visuals` and other optional fields may be omitted. Pexels stock retrieval is on by default. The input snapshot records hashes of the script, brand media, and supplied visuals. The spoken script is saved verbatim alongside a separate delivery plan.

Per run, produce:

```text
Scripts/<run_id>/brief.json              validated, secret-free snapshot
Scripts/<run_id>/performance_plan.json   narration segments and measured timing
Assets/runs/<run_id>/edit/edl.json       selected visuals, cuts, reasons, sources
Assets/runs/<run_id>/edit/master.srt     word-timed subtitles on output timeline
Final Videos/<run_id>/final.mp4          1080x1920 H.264/AAC, 30 fps
Final Videos/<run_id>/thumbnail.jpg
Final Videos/<run_id>/youtube.json      title, description, tags, pinned-comment suggestion
Final Videos/<run_id>/instagram.json    caption, hashtags, cover note, alt text
Final Videos/<run_id>/metadata.txt      ready-to-copy platform text and stock credits
Final Videos/<run_id>/qa_report.json    technical, audio, caption, visual, and source checks
Final Videos/<run_id>/manifest.json     stage state, input hashes, model, asset provenance
```

The `edit/` directory follows video-use's session-output rule: working renders, transcripts, inspections, and edit decisions live under the run's media directory, never in the skill installation. Only QA-approved deliverables are copied to `Final Videos/<run_id>/`. JSON is the authority for posting copy; `metadata.txt` is its copy/paste view.

## Production flow

```text
brief validation and snapshot
    -> supplied script segmentation + delivery plan
    -> Fish Audio narration + measured segment timeline
    -> Scribe word-level verbatim transcript of narration
    -> automatic approved-stock inventory and optional supplied-visual selection
    -> video-use-informed edit decision list and preview
    -> brand, audio mix, captions-last render
    -> technical and editorial QA
    -> YouTube + Instagram packages and final manifest
```

The narration transcript drives word boundaries and output subtitle times. Cut points land between words; pad speech-bearing source cuts by 30–200 ms. Give joined narration segments 30 ms boundary fades. When overlays are used, render segment extracts and concatenate them before the final overlay/subtitle pass; shift overlay PTS to the start of its output window. Captions are the final visual layer. The existing renderer may need a narrow adaptation to satisfy these rules; copying the video-use helper into this repo would create a second renderer to maintain.

## Ordered implementation slices

### 1. Brief entry and durable input snapshot

**Files:** `run_pipeline.py`, new `pipeline/video_brief.py`, `pipeline/artifacts.py`, one focused brief test.

**Work:** Add `--brief`, parse/validate the JSON with standard-library types, resolve paths safely, check all required service keys and local media tools, snapshot the input, and store fingerprints in the manifest. Preserve `--mode clipnova` and existing no-brief commands while the new path is verified.

**Acceptance:** A valid brief reaches a distinct `brief` stage; missing required fields, service keys, tools, unreadable media, malformed colors, or an edited brief on resume fail before TTS. Existing CLI smoke tests pass.

**Verify:** Focused parser/resume test with a temporary brief and changed script/asset; `python -m unittest tests.test_smoke tests.test_run_state -v`.

### 2. Adapt supplied script to the shared timing contract

**Files:** `run_pipeline.py`, `pipeline/performance_plan.py`, `pipeline/quality_validator.py`, one focused script test.

**Work:** Convert the supplied script into sentence/beat segments without changing its words. Store a separate narration plan; run safety and duration checks appropriate to a supplied script. Do not route it through trend, candidate, six-stage, or viral-score gates.

**Acceptance:** Reconstructing plan segment text yields the original spoken text; non-mystery scripts and scripts without comment bait pass if otherwise valid. Overlong scripts fail with an actionable length/duration message rather than being silently truncated.

**Verify:** Focused exact-script and rejection tests; legacy content-gate tests stay green.

### 3. Make Fish narration reliable and auditable

**Files:** `pipeline/audio/processor.py`, `pipeline/audio/openrouter_tts.py`, `pipeline/audio/timeline.py` (only if needed), one focused integration test.

**Work:** Force the requested model and MP3 response in brief mode, apply optional brand voice reference, fingerprint all voice-affecting inputs for cache/resume, and retain segment timing. Retry only temporary provider errors. Validate actual audio bytes/duration and record model, generation IDs when present, retry count, and failure reason without logging credentials. Add 30 ms fades at joins.

**Acceptance:** A successful run uses Fish S2.1 Pro Free; a missing key or exhausted provider failure stops the brief run without an unannounced narrator substitution. Changing reference audio invalidates narration cache.

**Verify:** Mock OpenRouter responses for success, transient failure, permanent failure, and cache invalidation; probe a small local audio fixture for joined timing.

### 4. Build a source-aware visual inventory

**Files:** `run_pipeline.py`, `pipeline/asset_manager.py`, `pipeline/edit_timeline.py`, one focused asset-selection test.

**Work:** Generate stock queries from the supplied topic and script beats, use the existing Pexels integration by default, and inventory optional supplied video/images with ffprobe/Pillow. Update the current Pexels video endpoint to the documented `/v1/videos/` path. Record which brief/topic beat each asset supports, its Pexels page/creator or supplied origin, and its usage note. Add a Pexels credit/link in the export package as required by the API guidance. Make the edit timeline select from this inventory rather than generic archetype rotation.

**Acceptance:** With only the four required input fields and configured Pexels access, every edit beat links to a readable relevant stock asset and provenance record. A missing key, empty search, or unsuitable visual fails the asset stage clearly. Optional supplied assets take priority where they fit. Source files remain untouched.

**Verify:** Fixture test with mocked stock results plus one optional supplied portrait clip; no network in tests.

### 5. Apply video-use editing rules and channel branding

**Files:** `run_pipeline.py`, `pipeline/advanced_visual_assembler.py`, `pipeline/edit_timeline.py`, new small `pipeline/video_edit.py` only if the decision-list serialization does not fit the existing timeline module, one render-focused test.

**Work:** Transcribe Fish narration with video-use's word-level verbatim Scribe workflow, cache it by audio hash, and write `edit/edl.json` and `master.srt`. Use the measured words to place speech-safe cuts and captions; use brand name, logo, color, and CTA without obscuring captions or the platform UI regions. Preview and inspect the opening, ending, and each cut as video-use prescribes. Keep a per-run `edit/project.md` for editorial decisions and revisions.

**Acceptance:** The output is 1080x1920 at 30 fps with brand-consistent treatment; captions match the actual narration and appear above all overlays; no visual cut lands inside a spoken word. A missing Scribe key or transcription failure is explicit and recoverable on resume, not converted into guessed word timings.

**Verify:** One short synthetic render with a supplied visual and logo; inspect ffprobe, subtitle timestamps, cut frames, and mobile-size samples. Measure audio loudness/true peak and record results.

### 6. Package platform-specific metadata and captions

**Files:** `pipeline/metadata_generator.py`, `run_pipeline.py`, one focused packaging test.

**Work:** Replace hardcoded PlotFlicks copy in the brief path with the supplied channel handle. Produce a YouTube title/description/tags and a distinct Instagram caption/hashtags/cover note/alt text. Derive copy from the topic and final spoken script; never invent unsupported factual claims. Package the SRT, an honest cover image, and ready-to-copy `metadata.txt` with Pexels source credits.

**Acceptance:** Each platform has a complete, separately editable package; neither contains `@PlotFlicks` unless that is the supplied handle. Both match the final script and point to the final video/cover.

**Verify:** Deterministic fixture with a non-PlotFlicks brand, long handle, punctuation, and Unicode script. Review copy manually once.

### 7. Close QA and resume gaps; retire superseded brief-path code

**Files:** `run_pipeline.py`, `pipeline/quality_validator.py`, `pipeline/artifacts.py`, `README.md`, `.env.example`, one end-to-end fixture test.

**Work:** Gate the final package on actual file integrity, 9:16 dimensions, video/audio duration, caption bounds/readability, first/last frames, logo/CTA safety, audio loudness, and asset provenance. Reuse valid stages on resume and invalidate only downstream work when script, voice, brand, or assets change. Remove brief-path branches superseded by the new flow after tests prove them unused; leave ClipNova alone.

**Acceptance:** A fixture run creates every promised artifact and passes QA. Deliberately corrupt audio, captions, source files, or metadata and confirm the correct stage fails or reruns. Existing no-brief and ClipNova tests remain green.

**Verify:** Focused fixture run, `python -m unittest discover -s tests -v`, `python -m py_compile run_pipeline.py`, ffprobe on the delivered MP4, and visual inspection of a real short on a phone-sized canvas.

## Checkpoints

1. **After slices 1–2:** A user brief reaches a validated, verbatim narration plan with no trend or archetype dependency.
2. **After slices 3–4:** Fish audio and approved stock visuals are cached with correct provenance and can resume independently.
3. **After slice 5:** One complete preview has verified cuts, captions, branding, and measured audio.
4. **After slices 6–7:** Final MP4 and both posting packages pass a fixture run and a reviewed real run.

## Risks and controls

| Risk | Control |
| --- | --- |
| Free Fish model is rate-limited or unavailable | Bounded retry, resumable failure, no silent fallback. OpenRouter calls this free variant suitable for prototyping/low volume without availability guarantees. |
| The video-use helper assumes footage audio, while this flow uses generated narration | Reuse the existing renderer and enforce video-use cut/caption/QA rules at its seams; keep one renderer. |
| Word ASR disagrees with the supplied script | Compare normalized word sequences, flag differences for review, and never silently alter the script or subtitle text. |
| Stock footage is weak or has unclear usage | Use Pexels with source/creator records and export credits; prefer matching supplied media if present; stop if a beat lacks defensible imagery. |
| Existing working tree contains unrelated active changes | Implement in small commits later, stage only files for each slice, and never reset or overwrite current work. |
| Platform UI overlays cover captions or the logo | Safe-area checks and phone-size preview samples for both platforms. |

## Excluded from this release

Automatic social publishing, a new dashboard, AI video generation, automatic script writing, and ClipNova refactoring. Add any of these only after the brief-to-video path is working and there is a concrete need.
