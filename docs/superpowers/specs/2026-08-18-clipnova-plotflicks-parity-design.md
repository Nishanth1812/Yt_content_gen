# ClipNova PlotFlicks-Parity Design

## Goal

Make ClipNova operate like PlotFlicks Shorts mode — resumable runs with a
stage manifest, rich per-run packaging (thumbnails, copy-paste metadata,
upload-ready post metadata), an end-of-run QA gate, and a polished console
UI — while continuing to produce the same product: vertical gaming clips
with AI commentary voiceovers. PlotFlicks Shorts mode itself is untouched.

## Boundaries

- The ClipNova output product does not change: one high-quality gaming clip
  per run (default `clipnova_max_clips = 1`), 1080×1920, < 60s, hook banner
  in the top safe area, "Subscribe for more" watermark above the bottom UI
  zone, AI commentary voiceover mixed over ducked game audio, copy-pasteable
  metadata.
- PlotFlicks Shorts behavior, its `STAGES` tuple, and its manifest schema
  remain unchanged.
- Resume never re-runs an expensive completed stage; completed artifacts are
  the source of truth. If an artifact is missing or invalid, that stage is
  re-run.
- The pipeline remains generate-only. Nothing is uploaded.
- A clip that has already been rendered in any prior run is never
  re-discovered by auto-fetch. Clip identity is its `download_url`
  (YouTube video ID / Twitch clip ID) or, for local sources, the source
  file path. Only successfully rendered clips are recorded as used.

## Architecture

`pipeline/artifacts.py`'s `RunManifest.create()` gains a `stages` parameter
(defaulting to the existing `STAGES`), so ClipNova registers its own stage
set without forking the manifest machinery. `ContentLayout.ensure_run()`
already provides per-run `scripts/`, `assets/runs/<run_id>/`, and
`final/<run_id>/` directories — ClipNova reuses it.

`pipeline/clipnova/runner.py` is reworked from a flat `[n/6]` loop into a
stage-managed run:

1. `fetch` — auto-discover trending clips or load the clip list; persist the
   resolved sources.
2. `ingest` — download URL-backed clips into `Incoming`, stage+dedupe into
   `Working`, write `ingestion_report.json` into the run's `scripts/` dir.
3. `highlights` — per clip, detect energy highlights; persist
   `*_highlights.json`.
4. `commentary` — per clip, generate the commentary script + voiceover;
   persist `*_commentary.json` and `*_voiceover.mp3`.
5. `render` — per clip, render the vertical clip into the run's `final/`
   dir.
6. `package` — extract a thumbnail, write `metadata.txt`, `post_metadata.json`,
   and the per-clip report.
7. `qa` — validate the rendered clip and write `qa_report.json`.

Each stage calls `manifest.start_stage / finish_stage / fail_stage` and
`manifest.write()`, so a `Ctrl-C` or crash leaves a resumable state.
`--resume <run_id>` loads the manifest, reuses the run's directories, and
skips stages whose `artifact` paths still exist (`is_resumable`).

New modules:
- `pipeline/clipnova/thumbnail.py` — extract a ~1s frame (hook banner is in
  the first 3s), enhance contrast/color/sharpness, write `<title>_thumbnail.jpg`,
  plus red/orange A/B accent variants.
- `pipeline/clipnova/qa.py` — `validate_clipnova_output()`: file exists,
  duration within bounds, 1080×1920, fps ≥ 29.5, audio stream present;
  returns a `ValidationResult`-style record and writes `qa_report.json`.
- `pipeline/clipnova/used_clips.py` — a persistent JSON registry at
  `Content/ClipNova/used_clips.json`. `used_clip_keys()` loads previously
  used identities; `record_used_clip(source)` appends a rendered clip's key
  atomically. `fetch_trending_sources()` gains an `exclude_keys` parameter
  and drops any source whose `download_url` (or local path) is in the
  registry before ranking, so previously rendered clips never return. The
  runner records a clip as used only after its render stage completes.

`run_pipeline.py` wires `--mode clipnova --resume <run_id>` (currently it
rejects resume), prints a ClipNova banner, and emits the PlotFlicks-style
final summary box.

## Run layout (per run_id)

```
Content/
  Final Videos/<run_id>/
    manifest.json
    <safe_title>.mp4
    <safe_title>_thumbnail.jpg
    <safe_title>_thumbnail_red.jpg / _orange.jpg
    metadata.txt
    post_metadata.json
    qa_report.json
  Scripts/<run_id>/
    selected_sources.json
    ingestion_report.json
    <clip_id>_highlights.json
    <clip_id>_NN_commentary.json
    <clip_id>_NN_voiceover.mp3
    <clip_id>_NN_report.json
  ClipNova/
    Incoming/   (transient downloads, unchanged)
    Working/    (staged/deduped media, unchanged)
    used_clips.json   (persistent registry of rendered clip identities)
```

## Packaging details

- `metadata.txt` follows PlotFlicks' emoji style (`📌 TITLE:`, `📝 DESCRIPTION:`,
  `🏷️ TAGS:`), then ClipNova production details (game, clip source, voice,
  volumes, highlight window, energy score).
- `post_metadata.json` mirrors PlotFlicks' upload-ready shape with the
  ClipNova fields already present (title, description, tags, category,
  video_file, thumbnail_file, game, hook_text).
- The per-clip `report.json` is retained inside `Scripts/<run_id>/`.

## Error handling

- Per-stage failures call `fail_stage` and continue to the next clip where
  possible; a run with zero rendered clips exits non-zero.
- Resume validation is strict: a stage is only skipped when its artifact is
  a dict/list whose recorded paths exist (`artifact_paths_exist`).
- `ffmpeg` missing or a failed mix/mux records a warning and the clip is
  rejected from `qa`, mirroring today's fallback-to-source behavior only for
  genuinely fatal renders.
- If auto-fetch returns only clips already in the used-clips registry, the
  run reports a useful error (all candidates were already rendered) instead
  of re-rendering a previous clip.

## Testing

- Unit tests for the parameterized `RunManifest.create(stages=...)`.
- Unit tests for `thumbnail.py` (frame extraction, enhancement, variants)
  and `qa.py` (duration/resolution/fps/audio checks) with mocked ffmpeg.
- Unit tests for `used_clips.py` (registry load/append/atomicity, fetch
  exclusion) and a runner test proving a rendered clip is recorded once.
- CLI tests: `--mode clipnova --resume <run_id>` reuses completed stages;
  a failed `render` stage re-runs only from render onward; zero-rendered run
  exits non-zero; an all-used auto-fetch exits non-zero with a clear message.
- Existing 130 ClipNova/PlotFlicks tests stay green.

## What stays the same

- PlotFlicks Shorts mode and its manifest behavior.
- ClipNova's retrieval/staging/highlight/commentary/voiceover/render logic.
- Generate-only posture.
- The current ClipNova test surface (updated only where the runner API
  changes).