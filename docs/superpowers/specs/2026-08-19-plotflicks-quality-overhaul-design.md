# PlotFlicks Quality Overhaul Design

## Status

Approved for implementation

## Goal

Improve PlotFlicks narrative Shorts by making story structure, emotional voice delivery, audio timing, visual editing, captions, and QA operate from one production timeline. The overhaul targets higher first-second retention, stronger emotional movement, clearer narration, and more deliberate cinematic editing; it does not promise virality.

## Scope

This change applies to the core PlotFlicks narrative pipeline. ClipNova remains a separate, stable pipeline and is not migrated in this project. PlotFlicks will prioritize three recurring pillars: Unsettling Mystery, Creepy Personal Story, and Dark Psychology. Other archetypes remain available as controlled experiments.

## Current problems

- Story output contains a six-stage blueprint, but narration, audio cues, visual beats, and captions are not one authoritative timeline.
- The audio processor synthesizes one undifferentiated narration track and then estimates timing from the requested duration.
- Chatterbox and Edge-TTS are available, but there is no OpenRouter TTS provider or expressive Fish Audio cue path.
- Visual selection is category/mood driven and the renderer contains several attention effects that can be overused instead of being tied to story beats.
- QA validates technical output and story contracts, but does not validate measured audio quality or performance-plan completeness.

## Design

### 1. Narrative performance contract

Extend the existing structured story contract with a validated performance plan. The plan contains ordered narration segments, each with spoken text, a Fish Audio emotion cue, delivery intensity, pause-before/after values, emphasis words, and a beat role. It also contains visual beats, audio cues, and a rewatch/reframe instruction. The existing six-stage blueprint remains the semantic backbone; the performance plan is the production representation.

The generator must produce at least five usable narrative stages, a hook of no more than eight words, a concrete detail, an emotional turn, a reveal, and a final reframe or loop. Deterministic fallback stories must produce the same contract shape.

### 2. Provider-based expressive TTS

Add an OpenRouter TTS provider behind the existing audio processor. Its default model is `fish-audio/s2.1-pro-free:free`; model, voice, response format, timeout, and optional reference audio are environment-overridable. The provider sends raw speech requests to `/api/v1/audio/speech`, adds Fish Audio bracket cues at sentence starts or cue positions, checks HTTP status and non-empty audio bytes, and records no secret values. Optional voice cloning uses a local reference audio file supplied by configuration.

Provider order is OpenRouter Fish Audio when configured, then Chatterbox, then Edge-TTS. A provider failure is recorded in stage metadata and does not make the pipeline silently claim success. Cached audio keys include provider, model, voice, cue-bearing text, reference-file hash, and audio settings.

### 3. Authoritative audio timeline

Each narration segment is synthesized or rendered as a segment, concatenated with explicit pauses, measured after synthesis, and stored with actual start/end times. Caption intervals and visual beats are scaled or rebuilt from these measured times. Music is ducked under narration, SFX are attached to explicit cues, and the final mix is normalized to the configured Shorts loudness target without clipping.

The audio artifact includes the final path, measured duration, provider, cache status, segment timing, and mix settings. Existing resume behavior remains valid: a missing or invalid audio artifact invalidates only the audio-and-downstream stages.

### 4. Beat-driven cinematic editing

Visual queries and asset selection consume the performance plan’s beat intent before broad category/mood fallbacks. The renderer keeps 9:16 output, readable captions, and restrained cinematic motion, but makes flashes, glitches, punch-ins, and reveal effects conditional on explicit hook, escalation, or reveal beats. Default editing favors a strong opening image, purposeful shot changes, subtle motion, consistent grade, and a final reveal accent.

### 5. Quality gates and artifacts

Pre-render validation covers contract completeness, hook length, emotional arc, segment text, beat timing, unsupported claim risk, and visual intent. Post-render QA covers file existence, duration, 1080x1920 resolution, target FPS, audio presence, loudness/peak checks when FFmpeg measurement is available, caption/timeline bounds, and manifest consistency. Every PlotFlicks run records `performance_plan.json` and includes provider, duration, cache, and QA details in the manifest.

## Configuration

New configuration is opt-in by environment/default-safe behavior:

- `PLOTFLICKS_TTS_PROVIDER` defaults to `openrouter` but falls back automatically when no OpenRouter key is configured.
- `OPENROUTER_TTS_MODEL` defaults to `fish-audio/s2.1-pro-free:free`.
- `OPENROUTER_TTS_VOICE` is optional and omitted when empty.
- `OPENROUTER_TTS_REFERENCE_AUDIO` and `OPENROUTER_TTS_REFERENCE_TEXT` are optional.
- `OPENROUTER_TTS_RESPONSE_FORMAT` defaults to `mp3`.
- Existing Chatterbox/Edge-TTS settings remain supported.

No real `.env` file, generated media, or API credential is committed.

## Error handling and security

External responses are untrusted: status codes, content types, file size, and decodability are checked before artifacts are accepted. Timeouts, bounded retries, and provider fallback prevent unbounded cost or hangs. API keys are loaded through the existing key-ring helpers and are never included in logs, prompts, manifests, or cache keys. Reference audio paths are local configuration values and are validated as files before upload.

## Verification

Each implementation slice follows test-first red/green/refactor and produces an atomic commit on `dev`. Tests cover contract parsing/validation, cue rendering, OpenRouter request construction, raw-audio handling, fallback behavior, cache invalidation, measured segment timing, caption alignment, visual beat selection, render defaults, and QA failures. The final gate is the full unittest suite, Python compilation of changed modules, staged-diff secret scan, and a dry-run pipeline path with network/TTS providers mocked.

## Non-goals

- No automatic YouTube upload changes.
- No ClipNova migration.
- No claim that a score or effect guarantees virality.
- No new frontend or hosted service.
