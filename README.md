# YT Content Generator

This repository generates, validates, renders, and packages vertical Shorts.
The default output workspace is `H:\Personal\Yt videos\Content`; override it
with the `CONTENT_ROOT` environment variable.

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
order is Chatterbox and then Edge-TTS. A run stores the selected story contract
and `performance_plan.json` under `Scripts/<run_id>/`; the audio timeline,
provider, model, cache status, and fallback status are recorded in the manifest
and QA report. Missing reference audio is optional and does not block the
standard voice path.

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
