# YT Content Generator

A production toolkit for generating, validating, rendering and packaging vertical
short-form video. It contains three independently runnable content lines and a
shared, measured-audio production core:

| Line | Entry point | Output |
|---|---|---|
| **PlotFlicks** (default, surreal mini-stories) | `python run_pipeline.py` | 9:16 Shorts in `Content/Final Videos/<run_id>/` |
| **ClipNova** (gaming highlights) | `python run_pipeline.py --mode clipnova` | 9:16 gaming shorts with AI commentary |
| **Sideplot** (script → Reel) | `python -m pipeline.sideplot --script ...` | Reviewed 1080×1920 Reel/Short |

All lines are **generate-only by default**: nothing is uploaded unless an
explicit opt-in path is invoked (for example Sideplot's `--publish` copies files
to a local upload folder; the backend scheduler is a separate, opt-in module).

The export root defaults to `C:/Yt_Videos` on Windows and `~/Yt_Videos` elsewhere; set `YT_OUTPUT_ROOT` to override it. The workspace defaults to `<output root>/Content` and can be overridden with `CONTENT_ROOT`.

## V2 operator notes

See [V2 migration and current interface status](docs/V2_MIGRATION.md) before
migrating a workspace or operating the publish queue. Owner-only release checks
are listed in [V2_RELEASE_CHECKLIST.md](docs/V2_RELEASE_CHECKLIST.md).
Run state is managed by `pipeline.run_state` with `schema_version` 2. The
publish queue uses SQLite; legacy queues import once, and uncertain jobs are
marked `UNCERTAIN` for owner reconciliation. Owner controls are
`python -m backend.publish_cli status`, `reconcile`, `pause`, and `resume`.
ClipNova's opt-in `render_shot_plan` route has not replaced existing MoviePy/
ffmpeg paths; cut-over to `render_timeline` is not complete. Run the documented
test suite with pytest; `YT_OUTPUT_ROOT` selects the export root.

---

## Prerequisites and setup

- **Python 3.11+** (`.python-version` pins `3.11`; CI/tested environment is 3.11).
- **FFmpeg / ffprobe** on `PATH`. They are used throughout audio generation,
  probing, mixing, rendering and independent verification. They are not on the
  default `PATH` in this repo's development environment; the project conventions
  (`AGENTS.md`) document the WinGet FFmpeg `bin` directory used by the scripts.
- **API keys in `.env`** (see `.env.example`). No key values belong in the repo
  or in generated media. Which keys are required depends on the line and options:
  `OPENROUTER_API_KEY` (narration/models), `ELEVENLABS_API_KEY` (Sideplot default
  voice), `NVIDIA_API_KEY` (measured Sideplot caption word timing),
  `PEXELS_API_KEY` (stock visuals), `YOUTUBE_API_KEY` / Twitch credentials
  (ClipNova auto-fetch). Missing optional keys degrade to documented fallbacks.

Install from the committed lockfile with [uv](https://docs.astral.sh/uv/). The
`test` extra provides pytest and audio analysis dependencies; the `media` extra
adds local speech synthesis, transcription and voice embedding models.

On Linux, for the lightweight test environment:

```bash
uv sync --locked --extra test
uv run --locked python scripts/fetch_fonts.py
uv run --locked python -m pytest -m "not ffmpeg and not windows and not network"
```

Install FFmpeg and ffprobe on PATH for media tests, and fetch the project fonts
using the command above. On Windows, install the full media environment:

```powershell
uv sync --locked --extra test --extra media
uv run --locked python scripts/fetch_fonts.py
```

To roll back to the previous dependency configuration, restore `pyproject.toml`
and `uv.lock` from the revision immediately before this change, then recreate
the environment from those files. Existing output roots (`YT_OUTPUT_ROOT` and
`CONTENT_ROOT`) are independent of the installation and need not change.

---

## Project structure

This is a flat package layout (there is **no** `src/` directory):

```text
Yt_content_gen/
├── core/                     # Shared configuration, constraints, archetypes, keys
│   ├── config.py             # PipelineConfig, quality presets, env overrides
│   ├── api_keys.py
│   ├── archetypes.py
│   ├── constraints.py
│   ├── gemini_client.py
│   └── model_config.py
├── pipeline/                 # Generation, audio, render, QA and all content lines
│   ├── audio/                # Alignment, voice locking, mixdown
│   ├── render/               # FFmpeg renderer, shot plan
│   ├── qa/                   # Production QA gates
│   ├── clipnova/             # Gaming-clip line
│   ├── sideplot*.py          # Sideplot build, planner, media, package, upload, ...
│   ├── story_engine.py       # Retention-engineered story contract
│   ├── design_system.py      # Typography tokens, safe areas, ASS captions
│   ├── surreal_visuals.py    # Procedural beat-aware visual bed
│   └── ...                   # Assets, metadata, trends, encoding, content QA, etc.
├── backend/                  # Library modules for scheduling / analytics / upload
│   ├── scheduler.py
│   ├── sideplot_youtube_schedule.py
│   ├── youtube_analytics.py
│   ├── youtube_uploader.py
│   └── queue_manager.py
├── tests/                    # unittest suite (unit + integration + CLI tests)
├── docs/                     # Durable briefs, audits, plans and research
│   ├── SIDEPLOT_STYLE.md     # Sideplot creative brief (authoritative)
│   ├── sideplot-workflow.md  # Sideplot production/CLI/output reference
│   ├── brief-video-workflow.md
│   ├── plotflicks-quality-operating-model.md
│   ├── youtube-analytics.md
│   └── research/ , superpowers/
├── scripts/                  # Standalone maintenance/verification utilities
│   ├── cleanup_output_temp.py
│   ├── fetch_fonts.py
│   ├── make_voice_anchor.py
│   └── verify_full_run.py
├── examples/                 # Sample scripts, packages and URL lists
│   ├── clips.txt
│   ├── sideplot_001.json
│   ├── video_brief.json
│   └── scripts/              # e.g. uvb76.txt, fruit_*.txt + overrides
├── assets/                   # fonts, music, visuals, audio, voice
├── output/                   # Generated intermediates (e.g. output/temp)
├── run_pipeline.py           # PlotFlicks / ClipNova / brief CLI
├── benchmark_pipeline.py     # Read-only run-manifest summary
├── PIPELINE.md               # Execution model and tuning notes
├── pyproject.toml
├── uv.lock
└── AGENTS.md                 # Operator conventions for this workspace
```

`backend/` remains a library package used by pipeline, scheduling and analytics
flows. There is **no** Flask web entrypoint in this repo (no `backend/app.py`).

---

## Production architecture: one measured clock

The renderer is built around a single measured timeline. Narration is
synthesised, force-aligned to word level, and every downstream decision
(caption timing, shot cuts, SFX hits, music ducking, QA) is derived from that
alignment rather than estimated from word counts.

```text
story contract ─► narration ─► forced word alignment ─┬─► caption cards (ASS/libass)
                                                      ├─► measured shot plan / cuts
                                                      ├─► SFX + music ducking
                                                      └─► production QA gates
```

- `pipeline/audio/aligner.py` — faster-whisper word-level forced alignment.
- `pipeline/audio/voice_lock.py` — persistent voice anchor + speaker-drift
  detection. The overhaul record in the docs measured three identical-text
  calls improving from 0.710 to 0.965 speaker similarity (same-file ceiling
  0.963).
- `pipeline/audio/mixdown.py` — two-pass `loudnorm`, sidechain ducking, master mix.
- `pipeline/design_system.py` — Montserrat karaoke captions, Anton hook cards,
  YouTube Shorts / Instagram Reels safe areas.
- `pipeline/render/shot_plan.py`, `pipeline/render/ffmpeg_renderer.py` — measured
  shot plan and FFmpeg-native vertical renderer.
- `pipeline/qa/production_qa.py` — objective delivery gates over the finished
  master: loudness, true peak, A/V delta, caption coverage/overlap, black and
  frozen frames, static shots, hook timing, banned phrases. Missing inputs are
  reported as **not measured**, never as a pass.

### Loudness and delivery

The delivered PlotFlicks master targets **−14 LUFS integrated, −1.0 dBTP,
48 kHz stereo**, produced with a two-pass `loudnorm` (with a dynamic-mode
fallback). The music bed is ducked under the voice with `sidechaincompress`, and
the mix uses `amix=...:normalize=0` (the default would make a three-input mix
about 9.5 dB quiet). Sideplot uses its own documented target
(`loudnorm=I=-16:TP=-2.0` then `alimiter`) and treats true peaks above −1.0 dBTP
as a QA failure.

Research and measured results live in `docs/research/` and
`docs/superpowers/plans/`.

---

## Running the lines

### PlotFlicks — surreal mini-stories (default)

```powershell
python run_pipeline.py
python run_pipeline.py --candidates 3 --archetype "Unsettling Mystery"
python run_pipeline.py --resume 20260817_120000_123456
python run_pipeline.py --content-lane legacy --archetype "Unsettling Mystery"
```

The default `--content-lane surreal` builds an original animated micro-story
(one impossible rule, a recurring abstract protagonist, a visual payoff) and
reuses the measured narration, caption, music, loudness, thumbnail and QA
stages. `--content-lane legacy` keeps the older trend-driven stock-footage
categories. Other flags: `--qa-warn` (record QA failures as warnings),
`--legacy-render` (old MoviePy renderer, for comparison), and
`--brief <file>` (build one branded video from a JSON brief; see
`examples/video_brief.json`).

Each candidate makes one AI call (a batched multi-candidate reply was
truncated by the provider). Content contracts are validated before any TTS,
downloads or rendering. The selected story becomes a performance plan with
delivery, emotion and intensity per beat; segmented Fish narration is measured,
and the audio timeline is the authority for captions and edit beats. If
OpenRouter is unavailable the fallback is Edge-TTS; Chatterbox is available only
when explicitly selected. Viral score is a prioritisation hypothesis, not a
promise of reach — review the hook, pacing, caption safe area, audio QA and
first thumbnail frame before publishing.

### ClipNova — clips from supplied videos

Use this workflow for gaming and non-gaming footage, including mixed batches.
It selects spoken and visual moments, preserves source audio and the gameplay
HUD, and captions speech. Each ready clip gets its own folder under
`C:\Yt_Videos\ClipNova` with `master.mp4`, `cover.jpg`, and `metadata.txt`.

```powershell
$ffmpegBin = 'C:\Users\Devab\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-7.1.1-full_build\bin'
$env:Path = "$ffmpegBin;$env:Path"
.\.venv-impl\Scripts\python.exe -m pipeline.clips --url "https://www.youtube.com/watch?v=VIDEO_ID"
.\.venv-impl\Scripts\python.exe -m pipeline.clips --urls .\examples\clips_urls.txt
.\.venv-impl\Scripts\python.exe -m pipeline.clips --resume RUN_ID
```

- Edit `examples/clips_urls.txt` with one link per line. For a single video,
  add `--kind gaming` or `--kind non-gaming` to set editorial preference.
- Configure `OPENROUTER_API_KEY` in `.env` for spoken-clip ranking. Set
  `CLIPNOVA_RANK_MODEL` to override the default OpenRouter Nemotron model.
  Only transcript text goes to the ranking provider. Transcription detects the
  source language locally using `CLIPNOVA_WHISPER_MODEL` (default `small`).
  Provision that faster-whisper model before an offline run.
- Pass `--source-files .\local-sources.json` to use creator-provided copies.
  The JSON is keyed by video ID, each with `path`, `creator`, and `title`.
  Keep the YouTube URL in the command or list for attribution.
- Use `--output-root .\scratch-clips` for an isolated run. The CLI prints the
  run ID, finished paths, and report. Reuse the same root with `--resume` to
  retry failed work. Review visual highlights against the source before upload.

### ClipNova — legacy gaming discovery

```powershell
python run_pipeline.py --mode clipnova
python run_pipeline.py --mode clipnova --urls .\examples\clips.txt
python run_pipeline.py --mode clipnova --resume <run_id>
```

ClipNova auto-discovers trending gaming videos (needs `YOUTUBE_API_KEY`; add
`TWITCH_CLIENT_ID` / `TWITCH_CLIENT_SECRET` for Twitch clips), or accepts a
plain URL list (`examples/clips.txt`). It downloads and checksum-dedupes clips,
detects energetic highlights, writes a short AI commentary script (OpenRouter →
Gemini chain, with templates when no key is configured), synthesizes it with
edge-tts, ducks game audio to ~25%, renders 9:16 with a blurred background, and
packages metadata and thumbnails. New finished clips each get a folder under
`C:/Yt_Videos/ClipNova/`. Source files and run records stay in the existing
Content workspace. Tuning knobs (`clipnova_max_clips`,
`clipnova_max_source_minutes`, `clipnova_region`, commentary settings) live in
`core/config.py`.

### Sideplot — finished script to reviewable Reel

```powershell
python -m pipeline.sideplot --script examples/scripts/uvb76.txt --topic "UVB-76 / The Buzzer"
python -m pipeline.sideplot --script script.txt --dry-run
python -m pipeline.sideplot --package examples/sideplot_001.json
python -m pipeline.sideplot --script script.txt --publish
```

Sideplot parses the script into shots, ranks real material from Wikimedia
Commons, Internet Archive and Pexels, narrates, times cuts to measured narration,
burns in captions, mixes a restrained bed and effects, renders, and validates the
result. Plain narration is the expected input; optional `[0:00-0:03]` blocks with
`VOICE:`, `VISUAL:`, `SFX:`, `TEXT:`, `MOVE:` and `TRANSITION:` refine the plan.
Narration defaults to calm documentary delivery via ElevenLabs
(`ELEVENLABS_API_KEY`); Fish Audio through OpenRouter can be selected with
`voice.provider: "openrouter"` or `SIDEPLOT_TTS_PROVIDER`. By default caption word
timing comes from NVIDIA Parakeet transcribing `narration.wav` (requires
`NVIDIA_API_KEY`); a package can supply `captions.word_timing_file`, or
`--caption-timing narration` uses measured scene spans. An optional
`sideplot.overrides.json` beside the script can replace footage, music, voice or
caption settings. A normal run writes a full review folder and saves the
upload-ready `master.mp4`, `cover.jpg` and `metadata.txt` in the next
`C:/Yt_Videos/Sideplot/Video_N` folder. The export is local.

The complete flag list, output layout, override format and limits are in
[docs/sideplot-workflow.md](docs/sideplot-workflow.md). The durable creative
brief for every Sideplot script, edit, cover and metadata item is
[docs/SIDEPLOT_STYLE.md](docs/SIDEPLOT_STYLE.md).

### Sideplot planning modules

```powershell
python -m pipeline.sideplot_story_workflow --topic "the lighthouse keeper" --genre mystery
python -m pipeline.sideplot_niche_research --query "submarine sirens" --query "cold war signals"
```

- `sideplot_story_workflow` writes a reviewable `script.txt` plus a
  `story_brief.json` into the Sideplot work area. It is a planning step only —
  no rendering, synthesis, upload or scheduling. Without `--generate` it uses a
  deterministic, clearly labelled local template; `--generate` makes a bounded
  call through the existing free-provider interface. Research and private
  analytics contribute only aggregate, sanitised cues.
- `sideplot_niche_research` is a read-only, quota-bounded YouTube Data API v3
  report over explicitly supplied queries. It writes a public-data JSON report
  to a user-private local path (default `~/SideplotAnalytics/`), never inside
  the repository, and contains no keys, tokens or private channel analytics.

---

## Artifact layout

Each PlotFlicks / ClipNova run gets a unique ID and writes to three workspace
areas (the manifest is persisted after every stage for resumability):

```text
Content/
  Assets/
    library/{visuals,music,audio/sfx}/
    cache/audio/
    runs/<run_id>/
  Scripts/<run_id>/
    selected_script.json
    performance_plan.json
    candidates.json
    prompt_snapshot.txt
  Final Videos/<run_id>/
    manifest.json
    *.mp4
    qa_report.json
    post_metadata.json
    *_thumbnail.jpg
```

Sideplot uses `SIDEPLOT_ROOT` for its work, cache, and review folders. It defaults
to `H:\Personal\Yt videos\Content\Sideplot`. Finished uploads go under
`C:\Yt_Videos\Sideplot`. See `docs/sideplot-workflow.md` for the layout.

---

## Configuration

Configuration is centralised in `core/config.py` (`PipelineConfig`, quality
presets, content roots). Operational overrides are read from the environment and
belong in `.env`; see `.env.example` for the supported names. Frequently used
groups:

- **Providers:** `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `GROQ_MODEL`,
  `PLOTFLICKS_TTS_PROVIDER`, `OPENROUTER_TTS_MODEL`, `PLOTFLICKS_TTS_VOICE`,
  `ELEVENLABS_API_KEY`, `NVIDIA_API_KEY`, `PEXELS_API_KEY`.
- **Workspaces:** `CONTENT_ROOT`, `SIDEPLOT_ROOT`, `SIDEPLOT_VIDEOS_DIR`, `SIDEPLOT_SFX_DIR`.
- **Sideplot tuning:** `SIDEPLOT_WORDS_PER_SECOND`, `SIDEPLOT_MAX_SHOT_SECONDS`,
  `SIDEPLOT_MAX_SCENES`, `SIDEPLOT_CAPTION_MAX_WORDS`, `SIDEPLOT_VIDEO_CRF`,
  `SIDEPLOT_SEARCH_PROVIDERS`, `SIDEPLOT_STRICT_QA`.
- **ClipNova:** `YOUTUBE_API_KEY`, `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET`,
  plus the `clipnova_*` settings in `core/config.py`.

The startup check reports only whether each provider is configured and how many
keys were detected — never key values. Keep `render_workers=1` for CPU-bound
local rendering; GPU encoding (`h264_nvenc`) is never selected unless explicitly
enabled and its runtime probe succeeds.

---

## Testing and verification

```powershell
# Unit / integration suite
python -m unittest discover -s tests -v

# Syntax smoke check for the main CLI
python -m py_compile run_pipeline.py

# Read-only summary of existing runs (no API calls, no media changes)
python benchmark_pipeline.py
python benchmark_pipeline.py --content-root "H:\Personal\Yt videos\Content"

# Independently re-measure a finished short and build a contact sheet
.\.venv-impl\Scripts\python.exe scripts\verify_full_run.py <run_dir>

# Maintenance: report / remove stale intermediate audio in output/temp
.\.venv-impl\Scripts\python.exe scripts\cleanup_output_temp.py
.\.venv-impl\Scripts\python.exe scripts\cleanup_output_temp.py --delete
```

`verify_full_run.py` re-probes the delivered file and re-measures loudness
independently of the pipeline's own QA report, so the result can be checked
rather than trusted. `benchmark_pipeline.py` reports stage medians, cache hits,
valid/invalid manifests and total video bytes.

---

## Further reading

- [PIPELINE.md](PIPELINE.md) — execution model, quality gates and tuning loop.
- [docs/sideplot-workflow.md](docs/sideplot-workflow.md) — Sideplot CLI, outputs, overrides and limits.
- [docs/SIDEPLOT_STYLE.md](docs/SIDEPLOT_STYLE.md) — Sideplot channel/creative brief.
- [docs/plotflicks-quality-operating-model.md](docs/plotflicks-quality-operating-model.md),
  [docs/brief-video-workflow.md](docs/brief-video-workflow.md),
  [docs/youtube-analytics.md](docs/youtube-analytics.md) — focused operating notes.
- `docs/research/` and `docs/superpowers/plans/` — research and the measured
  2026-10 pipeline-overhaul record.

### Offline CI and media smoke

Install with `uv sync --locked --extra test`, then run `uv run python -m pytest -q -m "not ffmpeg and not windows and not network" -rs`. The `ffmpeg`, `windows`, and `network` markers identify environment-dependent tests. CI deselects the documented nodes in `ci/known_failures.txt` and runs them separately for visibility. Run `uv run python scripts/smoke_media.py` with ffmpeg and ffprobe on PATH for a disposable synthetic media check.
