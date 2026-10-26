# YT Content Generator

This repository generates, validates, renders, and packages vertical Shorts.
The default output workspace is `H:\Personal\Yt videos\Content`; override it
with the `CONTENT_ROOT` environment variable.

## The production engine (2026-10 overhaul)

The pipeline is built around **one measured clock**: the narration audio is
synthesised once, force-aligned to word level, and every downstream decision
(caption timing, shot cuts, SFX hits, music ducking) is derived from that
alignment. Nothing in the production path is estimated from word counts.

```text
story engine ─► one-voice narration ─► forced alignment ─┬─► caption cards (ASS/libass)
                                                        ├─► shot plan (measured cuts)
                                                        ├─► SFX + music ducking
                                                        └─► production QA (26 gates)
```

### What changed, and why

| Problem | Fix |
|---|---|
| The voice changed every few seconds. Each narration segment was a separate TTS call, so the synthetic voice re-rolled. | One call for the whole narration **plus** a persistent voice anchor passed as `input_references` on every call. Measured with a speaker-verification model: three calls of identical text went from **0.710** speaker similarity to **0.965** (the same-file ceiling is 0.963). |
| The audio and video were out of sync. Captions were estimated from word and character counts. | `pipeline/audio/aligner.py` runs faster-whisper with word timestamps. Captions come from measured words, and the shots cut on measured word boundaries. |
| The UI was a single 62px caption at a magic `0.67` frame ratio, with no awareness of the platform UI. | `pipeline/design_system.py` is a real token system: Montserrat ExtraBold captions in a karaoke sweep, safe areas for both YouTube Shorts and Instagram Reels, and a 2-line hook card in Anton. |
| The story was generic. | `pipeline/story_engine.py` builds a retention-engineered contract with a hook-type taxonomy, a send trigger, a low-stakes comment prompt, and hard gates. |
| The build passed even when the output was broken. | `pipeline/qa/production_qa.py` runs 26 gates against the delivered file — loudness, true peak, A/V delta, caption coverage, black frames, frozen frames, static shots, hook timing — and a failing gate exits non-zero. |

### Loudness and delivery

The delivered master is **-14 LUFS integrated, -1.0 dBTP, 48 kHz stereo**,
produced by a two-pass `loudnorm` (one pass silently falls back to dynamic
mode and upsamples to 192 kHz). The music bed is ducked under the voice with
`sidechaincompress`, and the mix uses `amix=...:normalize=0` — the default
`normalize=1` makes a three-input mix about 9.5 dB quiet.

### Useful commands

```powershell
python run_pipeline.py                    # full run, QA enforced
python run_pipeline.py --qa-warn          # same, but a failing gate only warns
python run_pipeline.py --legacy-render    # the old MoviePy renderer, for comparison

.\.venv-impl\Scripts\python.exe scripts\fetch_fonts.py       # Montserrat + Anton
.\.venv-impl\Scripts\python.exe scripts\make_voice_anchor.py # the pinned voice
.\.venv-impl\Scripts\python.exe scripts\verify_full_run.py <run_dir>
```

`scripts/verify_full_run.py` re-measures a finished video independently of the
pipeline's own QA report and writes a contact sheet, so the delivered file can
be checked rather than trusted.

### Layout of the new modules

```text
pipeline/audio/aligner.py      forced word-level alignment
pipeline/audio/voice_lock.py   speaker-embedding drift detection, voice anchor
pipeline/audio/mixdown.py      two-pass loudnorm, ducking, master mix
pipeline/design_system.py      typography tokens, safe areas, ASS caption engine
pipeline/render/shot_plan.py   measured shot plan
pipeline/render/ffmpeg_renderer.py  ffmpeg-native vertical renderer
pipeline/story_engine.py       retention-engineered story contract
pipeline/qa/production_qa.py   26 delivery gates
```

Research behind the numbers is in `docs/research/`, and the plan and the
measured results are in `docs/superpowers/plans/2026-10-19-pipeline-overhaul.md`.

## Surreal Mini-Story lane (default)

The default Shorts flow now creates an original animated micro-story rather than
copying the familiar animal or food short-video formats. Each candidate is built
around a small fictional world, one understandable impossible rule, a recurring
abstract protagonist, and a visual payoff designed for rewatching. The renderer
creates a beat-aware procedural visual bed, then uses the existing measured
narration, captions, music, loudness, thumbnail, and QA stages.

```powershell
python run_pipeline.py
```

The lane deliberately does not make live trends mandatory: cultural signals may
inform a prompt, but the story remains fictional and original. To use the older
trend-driven stock-footage categories instead:

```powershell
python run_pipeline.py --content-lane legacy --archetype "Unsettling Mystery"
```

`--content-lane surreal` and `--content-lane legacy` are explicit choices. Viral
reach is not guaranteed by a score; review the generated hook, pacing, caption
safe area, audio QA, and the first thumbnail frame before publishing.

## Sideplot: script to Reel

Give it a finished script and it produces a reviewed 1080x1920 video:

```powershell
python -m pipeline.sideplot --script examples/scripts/uvb76.txt --topic "UVB-76 / The Buzzer"
```

It parses the script into shots, finds and ranks real material (Wikimedia
Commons, Internet Archive, Pexels), narrates it with Fish Audio, times every
cut to the measured narration, burns in captions, mixes a restrained bed and
effects, renders, and validates the result. Add `--dry-run` to inspect the
plan, the chosen assets and their licences before spending anything on
narration or rendering.

```text
python -m pipeline.sideplot --script script.txt --dry-run   # plan + report only
python -m pipeline.sideplot --script script.txt              # full render
python -m pipeline.sideplot --package examples/sideplot_001.json   # hand-authored package
```

Plain narration is all that is required; `[0:00-0:03]` blocks with `VOICE:`,
`VISUAL:`, `SFX:`, `TEXT:`, `MOVE:` and `TRANSITION:` are optional refinements.
A `sideplot.overrides.json` beside the script can replace any shot's footage,
the music, the voice, or the caption settings without touching the code.

Each build writes the plan, the resolved package, the media, a research report
with every asset's source and licence, and then the finished video with
`qa_report.json`, `cut_review.jpg` and platform metadata. Nothing is uploaded.
The full workflow, output layout, override format and limits are documented in
[docs/sideplot-workflow.md](docs/sideplot-workflow.md).

## Run

After pulling the current pipeline fixes, refresh the renderer dependency once:

```powershell
uv pip install --python .venv-impl\Scripts\python.exe --upgrade `
  "moviepy>=1.0.3,<2.0"
```

The existing Gemini call sites use OpenRouter first with
`dots-studio/dots-3-note-preview:free`. If OpenRouter is missing or fails, the pipeline
automatically tries `z-ai/glm-5.2:free` through OpenRouter, then uses
`nvidia/nemotron-3.5-lightning:free` through OpenRouter, then uses
`GEMINI_API_KEY` with direct Google Gemini
(`GEMINI_FALLBACK_MODEL`, default `gemini-3.6-flash`). Groq defaults to
`openai/gpt-oss-120b` with `openai/gpt-oss-20b` as the fallback. Override them
with `OPENROUTER_MODEL`, `GEMINI_FALLBACK_MODEL`, `GROQ_MODEL`, or
`GROQ_FALLBACK_MODEL` only when needed. Add your key to `.env`:

```text
OPENROUTER_API_KEY=your_openrouter_key_here
OPENROUTER_MODEL=dots-studio/dots-3-note-preview:free
OPENROUTER_FALLBACK_MODEL=z-ai/glm-5.2:free
OPENROUTER_FALLBACK_MODEL_2=nvidia/nemotron-3.5-lightning:free
```

### PlotFlicks narration and emotional delivery

PlotFlicks defaults to the OpenRouter audio endpoint with Fish Audio S2.1 Pro
Free. Add the key above and configure the voice layer in `.env`:

```text
PLOTFLICKS_TTS_PROVIDER=openrouter
OPENROUTER_TTS_MODEL=fish-audio/s2.1-pro-free:free
OPENROUTER_TTS_RESPONSE_FORMAT=mp3
# Optional: a short reference clip and its transcript for supported providers
OPENROUTER_TTS_REFERENCE_AUDIO=
OPENROUTER_TTS_REFERENCE_TEXT=
```

The production order is segmented Fish narration, measured timing, beat-driven
visuals/captions, and render QA. When OpenRouter is unavailable, the fallback
is Edge-TTS; Chatterbox remains available only when explicitly selected. A run stores the selected story contract
and `performance_plan.json` under `Scripts/<run_id>/`; the audio timeline,
provider, model, cache status, and fallback status are recorded in the manifest
and QA report. Missing reference audio is optional and does not block the
standard voice path.

The Step 2 trend scan is used as a candidate idea bank: each story candidate
receives a different ranked trend when available, and the selected candidate's
trend drives validation, visual search, and run artifacts. The full assignment
set is recorded in `selected_script.json` and `candidates.json`.

The viral score is a prioritization hypothesis, not a promise of reach. Review
the hook, retention risks, comments prompt, and QA report across multiple runs;
do not relax safety or timing gates to chase one metric.

If Fish requests fail, first check `OPENROUTER_API_KEY`, model availability, and
rate limits. If compressed audio cannot be measured, install/repair FFmpeg so
pydub can probe it; WAV output remains the simplest diagnostic format. The
pipeline preserves a legacy one-track resume path, while new segmented audio
artifacts are reused only when their timing summary is present.

The startup check prints only whether each provider is configured and how
many keys were detected; it never prints key values. `OPENROUTER_API_KEY_2`
and `GEMINI_API_KEY_2` remain supported for future backups.

```powershell
python run_pipeline.py
python run_pipeline.py --candidates 3 --archetype "Unsettling Mystery"
python run_pipeline.py --resume 20260817_120000_123456
```

The default mode is generate-only. Upload queueing is opt-in through
`PipelineConfig.enable_queue`. Content validation is strict by default, so an
unsafe, incomplete, or weakly structured script stops before audio and video
rendering. `--resume RUN_ID` reuses valid trend, script, asset, audio-cache,
and rendered-video artifacts from that run; missing or invalid artifacts are
recomputed safely.

## Artifact layout

Each run gets a unique ID and writes to the three requested workspace areas:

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

The manifest records stage status, durations, cache hits, errors, and output
paths. Audio and prompt work are cached using content-addressed keys, and
visual downloads run while metadata and audio preparation are in progress.

## ClipNova viral gaming clips

ClipNova turns gaming clips into viral vertical shorts: it downloads clips,
auto-detects the most energetic moments, generates an AI commentary
voiceover, and renders a 9:16 vertical clip with a blurred background. It
**generates clips only** — it never uploads anything.

### AI commentary voiceover

For each highlight, ClipNova writes a short spoken commentary script with
the OpenRouter → Gemini chain (falling back to templates when no key is
configured) and synthesizes it with edge-tts. High-energy moments get hype
reaction commentary ("OH MY GOD, that clutch!"), calmer moments get an
informative breakdown. The voiceover is mixed over the game audio with the
game audio ducked to ~25% so commentary stays clear.

Tune it in `core/config.py`:

- `clipnova_enable_commentary` — turn the voiceover on/off (default `True`)
- `clipnova_commentary_voice` — edge-tts voice (default `en-US-ChristopherNeural`)
- `clipnova_commentary_volume` — voiceover loudness (default `1.0`)
- `clipnova_game_audio_volume` — game audio ducking level (default `0.25`)

### Auto-fetch (zero input)

Just run it — ClipNova auto-discovers trending gaming videos from the last
24 hours using your `YOUTUBE_API_KEY`, downloads the top ones, and processes
them:

```powershell
python run_pipeline.py --mode clipnova
```

To also pull Twitch clips, add `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET`
to `.env` (create an app at dev.twitch.tv). Videos longer than 30 minutes
and live streams are skipped automatically.

### Manual URL list

Create a plain text file with one clip URL per line (local file paths are
also accepted), then run:

```powershell
python run_pipeline.py --mode clipnova --urls .\examples\clips.txt
```

Each run is stage-managed and prints `[1/7]` through `[7/7]` — fetch, ingest,
highlights, commentary, render, package, qa. Rendered outputs land under
`Content/Final Videos/<run_id>/`; per-clip analysis files land under
`Content/Scripts/<run_id>/`:

```text
Content/
  ClipNova/
    Incoming/          # downloaded clips
    Working/           # staged, checksum-deduped clips
    used_clips.json    # clips already rendered — never re-discovered
  Final Videos/<run_id>/
    *.mp4
    *_metadata.txt
    *_thumbnail.jpg    # plus red/orange A/B variants
    qa_report.json
    post_metadata.json
    manifest.json
  Scripts/<run_id>/
    ingestion_report.json
    *_highlights.json
    *_commentary.json
    *_voiceover.mp3
    *_report.json
```

`metadata.txt` and `post_metadata.json` carry the generated title, description,
and tags for upload automation; `qa_report.json` records the ffprobe check of
the rendered clip. A frame is extracted as a thumbnail along with red/orange
accent variants. `used_clips.json` records every successfully rendered clip so
auto-fetch never re-discovers it on a later run.

Resume a prior run and reuse its completed stages:

```powershell
python run_pipeline.py --mode clipnova --resume <run_id>
```

Tuning knobs live in `core/config.py`: `clipnova_max_clips`, `clipnova_max_source_minutes`,
and `clipnova_region`. The ingestion report lists accepted, reused, and rejected clips.

For the Edge-TTS fallback, you can choose a voice without editing code. The
selected voice/rate/pitch are included in the audio cache key:

```text
PLOTFLICKS_TTS_VOICE=en-US-ChristopherNeural
PLOTFLICKS_TTS_RATE=0%
PLOTFLICKS_TTS_PITCH=0Hz
```

## Development verification

```powershell
python -m unittest discover -s tests -v
python -m py_compile run_pipeline.py
```

The tested development environment is Python 3.11. Keep API keys in `.env`;
never commit them or generated media. CPU-only rendering is enabled by
default; `h264_nvenc` is never selected unless hardware encoding is explicitly
enabled and its runtime probe succeeds.
