# Sideplot production gap analysis

**Baseline:** Current `--brief` path, with shared code from the generated Shorts path where noted. **Priority:** P0 is necessary for one publishable Sideplot production package; P1 makes that path reliable and reviewable; P2 improves throughput or range; P3 is optional future scope. “Partial” does not mean a requirement is satisfied for Sideplot.

| Requirement | Existing support | Quality | Priority and required change |
|---|---|---|---|
| Structured production package | `VideoBrief` reads JSON with topic, script, brand, flat visual paths | Partial | **P0:** Versioned JSON package with scene IDs, asset IDs, sound/caption/cover/metadata instructions; retain `--brief` separately |
| Validate before paid work | Brief parser validates some fields, but `_preflight()` checks all keys first | Poor | **P0:** Parse and validate references, durations, paths, types, URLs, platforms, format and incompatible instructions before provider checks or downloads |
| Supplied story is authoritative | Brief script is preserved; default Shorts path generates stories | Good in brief mode | **P0:** Sideplot command enters supplied-package path only; hook/script/metadata are never rewritten by story or viral-score code |
| Single scene timeline | `AudioTimeline` and `EditTimeline` exist but carry different slices of the edit | Partial | **P0:** Resolve one immutable final timeline after measured narration; renderer, mixer, captions, QA and EDL read it |
| Scene duration reconciliation | Estimates words/s; measured narration changes story duration | Partial | **P0:** Validate duration hints/anchors; fit measured speech plus declared holds; reject impossible fixed timing instead of clipping speech |
| Fish narration and voice selection | `OpenRouterTTSProvider`, `AudioProcessor`, segment fades, voice config | Good foundation | **P0:** Use Fish with Sideplot neutral/delivery config; split narration-only output from automatic PlotFlicks SFX/music |
| Narration cache | Processed audio cache and run resume exist | Partial | **P1:** Key on segment text, model/voice/style, reference file **contents**, pauses and processing version; verify decoded cached media; force refresh |
| Word-timed captions | Scribe cache, three-word groups, SRT, script similarity | Good foundation | **P0:** Accept supplied verified timings or Scribe; configurable 3–7 word groups; clean Sideplot style; separate emphasis text from subtitles |
| Caption safe areas/layout | Current renderer places captions around 67% height; QA checks time only | Poor | **P1:** Validate rendered caption bounds/contrast and review both platform UI-safe previews; fail clipping |
| Scene-to-asset mapping | Visual paths assigned cyclically/evenly | Poor | **P0:** Explicit scene asset IDs and ordered candidate rules; fail missing required assets |
| Asset source preference | Supplied visuals and Pexels only | Partial | **P0:** Supplied files and package-provided verified direct URLs first; Pexels only for `licensed_stock` search; fail if allowed sources unavailable. Automatic Commons discovery can wait |
| Authentic versus illustrative media | Pexels metadata exists; no authenticity role | Missing | **P0:** Asset role `authentic_source` versus `illustrative`/`graphic`; forbid generated or stock media from masquerading as evidence; require authentic source URL/rights notes in manifest |
| Source audio as story material | Generic SFX/music mixers exist, no brief source-audio track | Missing | **P0:** Timed source-audio track with duck, solo, fade and precise trim; preserve provenance |
| Silence events | Generic mix has no explicit timeline silence | Missing | **P0:** Event mutes selected ambience/music/source layers, with narration behavior explicit; test audible silence bed |
| Background music/ambience | Existing mood mixer auto-selects background music and SFX | Partial | **P0:** Mix only declared tracks, with narration ducking and final limiter/normalization; default `music: none`, `room_tone: false` unless package asks |
| Media normalization | Renderer resizes/crops MP4s; supplied stills pre-encode full-duration MP4 | Partial | **P0:** Probe and normalize only selected assets to compatible codecs/FPS/aspect without stretching; reject corrupted files and retain source originals |
| Still-image motion | MoviePy and effects functions can move images indirectly | Partial | **P1:** Explicit `static`/subtle pan/zoom per scene, default subtle only when appropriate; no forced motion |
| Cut/transition control | Renderer hardcodes crossfades and effect presets; EDL transition not honored end-to-end | Poor | **P0:** Cut by default; implement only explicit fade where requested; render from timeline |
| Text graphics | Hook/card and CTA helpers exist, not timed arbitrary events | Partial | **P0:** Bounded overlay events with start/end/text/position and tiny animation set |
| Sideplot brand profile | Brief colors/font/logo; global PlotFlicks/viral defaults | Partial | **P0:** Central Sideplot style defaults in existing config pattern, overridable only by package brand fields |
| No standard outro | Brief CTA is optional, but renderer has generic hook/brand behaviors | Partial | **P0:** No automatic CTA/outro; render exactly declared ending |
| Intentional loop | `PerformancePlan.loop_trigger` exists but render does not join ends | Missing | **P1:** Optional loop end/start preview and short audio crossfade or matching source segment; no loop behavior when disabled |
| Cover | Current 0.5 s frame extraction and generic thumbnail helpers | Partial | **P0:** Use supplied `cover_text` and selected frame/time or image; no generated clickbait variants by default |
| Supplied platform metadata | Current builder derives title/caption/tags from script | Poor | **P0:** Validate and copy supplied YouTube/Instagram metadata; only fill explicitly optional fields with honest defaults |
| Master plus platform exports | One `final.mp4`, two metadata JSON files | Partial | **P0:** `master.mp4`, `instagram_reel.mp4`, `youtube_short.mp4`, `cover.jpg`, `metadata.json`, `asset_manifest.json`, `build_report.json`; reuse identical master bytes where profiles match |
| Render determinism | Random effects/asset ordering in existing renderer | Poor | **P1:** Sideplot render obeys ordered timeline and fixed settings; record input/asset hashes and FFmpeg command/version |
| Resume/failure reporting | `RunManifest` stages/durations and broad exception capture | Partial | **P1:** Per-stage artifact integrity, precise scene/asset errors, downstream invalidation, useful retry counts; no silent asset substitution |
| Automated QA | FFprobe dimensions/FPS/audio, caption timing, frame contact sheet | Partial | **P0:** Validate file decode, H.264/AAC, duration, audio clipping/silence/loudness, timeline, asset rights, caption bounds, sampled frames; gate `READY_FOR_REVIEW` |
| Human review/no publishing | Brief pipeline creates files only; separate backend can upload | Good boundary | **P0:** Sideplot run ends at `READY_FOR_REVIEW` and never queues or uploads |
| Logs and cost | Stage duration/cache hit recorded; print warnings; no per-video usage ledger | Partial | **P1:** Structured run log with stage/API timing/retries and usage units; report monetary estimate only when a configured rate is known |
| Concurrency | Pexels downloads are bounded concurrent; generated path overlaps visual fetch | Partial | **P2:** After correctness, allow independent TTS and asset acquisition via bounded local thread pool; retain deterministic result ordering |
| Security of local/remote assets | Brief resolves paths; provider calls use HTTPS/timeouts; no production-package URL contract | Partial | **P1:** Anchor relative paths, reject traversal; restrict remote schemes/hosts/private address redirects, size limits, safe filenames, no credentials in logs |
| Optional image/video generation | No general Sideplot generated-asset path established | Missing | **P3:** Add only when a real package requires it, label it illustrative, and preserve provider/provenance; no synthetic evidence |
| Extra stock providers/discovery | Pexels exists; no direct Wikimedia/Unsplash integration in brief path | Partial | **P2:** Add one provider only when approved-media coverage is measurably insufficient; explicit URL import handles known archival assets first |
| Database/queue/agent system | File manifest already fits local single-worker runs | Sufficient | **No change:** Do not add infrastructure |

## First implementation boundary

Ship P0 and the P1 items that prevent unreliable output: cache integrity, caption layout, deterministic timeline, resumable failures, useful logs, security and optional loop handling. P2 concurrency and new providers are separate measured improvements. P3 generation remains out of scope. The plan should retain `--brief` and default/ClipNova modes while adding a Sideplot-specific package command; it should not duplicate the entire repository into a new service.

## Verification evidence required at implementation time

1. A local UVB-76-shaped fixture with eight scenes, licensed or clearly **test-only simulated** source audio, radio/map/graphic assets and a full production package. Test-only media must never be labeled authentic in a release artifact.
2. A real end-to-end local render that decodes every selected media file and produces the seven required outputs; FFprobe confirms 1080×1920, 30 FPS, intended 30–35 s duration and audio.
3. Focused tests for package errors, missing references, impossible scene timing, cache reuse/invalidation, failed downloads, captions, FFmpeg/render inputs, mix events and QA rejection. Provider API smoke runs are separate when keys are available.
4. A human watch/listen review of the opening, each cut, caption-heavy moments, silence/source-audio cue, end loop, cover and metadata before treating the fixture as production-ready.
