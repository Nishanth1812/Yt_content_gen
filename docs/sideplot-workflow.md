# Sideplot production workflow

Sideplot turns a finished script into a reviewable 9:16 Reel/Short. Give it the
script; it plans the shots, finds and ranks real material, narrates, times the
edit to the narration, captions, mixes, renders, and validates the result. It
never uploads, and it never rewrites your words.

```powershell
python -m pipeline.sideplot --script examples/scripts/uvb76.txt --topic "UVB-76 / The Buzzer"
```

The package renderer still exists for hand-authored packages:

```powershell
python -m pipeline.sideplot --package examples/sideplot_001.json
```

## The script

Plain narration is the expected input. Blank lines separate lines; the planner
decides where to cut.

```text
This sound has been broadcasting from Russia for decades.

Twenty-four hours a day, the same strange signal repeats on 4625 kilohertz.

But every once in a while...

...someone starts talking.
```

Your words are never edited. Every character you wrote is spoken, in order, and
the planner only decides *where the picture changes*. Punctuation is delivery:
`...` becomes a real pause, and a short trailing `...` also drops the sound bed
so the silence is heard.

Annotations are optional and refine the plan when you have something specific in
mind:

```text
[0:00-0:03]
VOICE: This sound has been broadcasting from Russia for decades.
VISUAL: shortwave radio receiver / radio equipment close up
SFX: radio_static
TEXT: 4625 kHz
MOVE: slow_zoom
TRANSITION: fade
```

`VOICE` is the spoken line. `VISUAL` becomes the search queries, `SFX` and
`TEXT` the sound and overlay, `MOVE` and `TRANSITION` the shot treatment. Any
block without a `VOICE` line attaches its annotations to the previous narration.

## What the planner decides

For every shot it records the narration, an estimated duration, the purpose
(hook, setup, escalation, turn, reveal, payoff), keywords, entities, the search
queries, the preferred medium (video, image or graphic), whether real footage
is preferable, motion, transition, a text overlay, emphasis words, sound
effects, music intensity, and whether a real recording would improve the story.
`plan.json` in the build folder holds the whole thing, and `research_report.json`
holds what was chosen, what it scored, and what it cost.

Two rules are deliberate:

- **A claim presented as belief is labelled.** If a line says "some listeners
  believe…", the shot carries an `UNCONFIRMED` overlay and never uses
  authentic-source framing.
- **A real subject outranks a good mood.** Search queries are the named subject
  first, then the concept it belongs to, then the topic. A mood query is only
  used when the subject produced nothing usable, so a generic clip never
  stands in for a real one.

## Where the visuals come from

| Source | Used for | Key |
|---|---|---|
| Wikimedia Commons | public-domain and CC stills, spectrograms, maps, documents | none |
| Internet Archive | archival footage and real public-domain recordings | none |
| Pexels | licensed vertical stock video and photography | `PEXELS_API_KEY` |

Candidates are scored on semantic relevance, medium, resolution, orientation,
duration suitability, authenticity, duplicates, file size, and the source's own
reliability. Anything that shares nothing with a specific query, is below the
resolution floor, repeats an earlier shot, or opens on a black frame is
rejected and the next candidate is tried. Downloads are content-addressed and
verified; every accepted asset keeps its source URL, author, licence, and
provenance in `asset_manifest.json` and `research_report.json`.

When nothing usable exists for a shot, the pipeline generates a **labelled
typographic card** rather than inventing evidence, and says so in the report.
`--no-generated-cards` turns that into a hard failure instead.

### Authentic audio

If the script refers to a real sound, the pipeline looks for a real recording on
the Internet Archive. A recording is only inserted automatically when the
archive documents a free licence. Anything else is reported as a recommendation
with its URL so a person can clear the rights, and then added through
`overrides.json`.

## Sound

A restrained bed sits under the narration and ducks while anyone is speaking.
If `assets/music/` holds a track that matches the mood it is used; otherwise a
procedural bed is generated and marked as such. The two effects Sideplot needs
— radio static and a transmission click — are synthesised when a script calls
for them, or taken from `SIDEPLOT_SFX_DIR` when you have recorded ones. Meme
sound effects and jump scares are not used.

Narration uses Fish Audio through OpenRouter with a calm documentary style.

## Captions

Captions are burned in, grouped into short phrases and held inside the Reel safe
area. Word timing comes from the measured narration itself, so captions land on
the speech without a second transcription pass. Set `ELEVENLABS_API_KEY` and
`--caption-timing scribe` to align against Scribe instead. Emphasis is
selective: only the words the planner marked are bolded.

## Output

Everything lives under one Sideplot root, `H:\Personal\Yt videos\Content\Sideplot`
by default (override with `SIDEPLOT_ROOT`). Every finished video gets its own
folder; the plan, the media and the caches are kept apart so a re-render is
cheap and the review folder stays clean.

```text
Sideplot/
  Videos/<content_id>/<run_id>/     the deliverable
    master.mp4          the finished video
    preview.mp4         half-size review copy
    instagram_reel.mp4  byte copy of the master
    youtube_short.mp4   byte copy of the master
    thumbnail.jpg       the cover to upload
    cover.jpg           identical copy of the cover
    cut_review.jpg      contact sheet, one frame per shot
    script.txt          the spoken script
    edl.json            the resolved timeline
    captions.srt
    metadata.json       platform copy and the cover's provenance
    asset_manifest.json provenance for every asset
    research_report.json
    qa_report.json      the quality report
    build_report.json   stage timings, cache hits, warnings
    manifest.json
    audio/narration.wav
    audio/final_mix.wav
  Work/<content_id>/<plan_fingerprint>/
    package.json        the resolved production package
    plan.json           the scene plan
    script.txt
    research_report.json
    overrides.json
    media/              every asset the render used
  Cache/                shared media and narration cache for every run
```

`<content_id>` is the topic plus a hash of the script, so each script gets its
own folder and repeat runs accumulate beside each other. `<plan_fingerprint>`
changes whenever the plan or the overrides change, so an edit starts a new
build while reusing the shared cache.

`qa_report.json` is the acceptance record:

```json
{
  "summary": {
    "duration": 52.1, "resolution": "1080x1920", "fps": 30.0,
    "scenes": 21, "assets": 23, "caption_coverage_percent": 100.0,
    "caption_timing": "narration", "peak_audio_dbtp": -1.86,
    "integrated_lufs": -15.91, "black_intervals": [], "status": "PASS"
  }
}
```

A run only reaches `READY_FOR_REVIEW` when the stream decodes, the resolution,
frame rate, duration, codecs and loudness are right, no shot is empty or
duplicated, and every asset exists. `cut_review.jpg` and the honest
recommendation list are what a person reviews before publishing; the pipeline
cannot judge whether the footage is the truth of the claim.

## Overrides

Automation is the default; you can correct any of it. Put
`<script>.overrides.json` or `sideplot.overrides.json` next to the script, or
pass `--overrides path.json`. The file is hashed into the build folder, so an
edit starts a new build and reuses the cached media and narration.

```json
{
  "platforms": ["instagram_reels", "youtube_shorts"],
  "hook_text": "THE SIGNAL THAT NEVER STOPS",
  "voice": {"model": "fish-audio/s2.1-pro-free:free", "style": "calm documentary"},
  "voice_style": "calm documentary narration",
  "caption_max_words": 4,
  "music": "./music/dark_ambient.mp3",
  "scenes": {
    "4": {
      "use_asset": "./assets/uvb76_buzz.mp4",
      "visual": "radio receiver close up|shortwave radio",
      "text": "4625 kHz",
      "sfx": "radio_static",
      "hold_after": 0.3
    }
  }
}
```

A supplied `use_asset` or `music` file is copied into the build's `media/`
folder, so the package stays self-contained. `hook_text` is the only text card
Sideplot will show; without it the opening shot is the hook.

## Useful flags

| Flag | Effect |
|---|---|
| `--dry-run` | write the package and report without narrating or rendering |
| `--topic` | label the story; the first line is used when omitted |
| `--content-id` | stable id for the output folder and caches |
| `--thumbnail` | generate a 9:16 cover with the configured image model |
| `--thumbnail-model` | override the cover model (default `inclusionai/ming-image-0.1-design`) |
| `--thumbnail-title` | title set on the generated cover |
| `--force-refresh` | ignore cached narration and downloaded media |
| `--no-generated-cards` | fail instead of generating a card |
| `--caption-timing scribe` | align captions with ElevenLabs Scribe |
| `--output-root` | write the whole build somewhere else (for tests or a client folder) |

## Cover image

`--thumbnail` renders a cover with an image model and writes `thumbnail.jpg`,
copies it to `cover.jpg`, and records the model, prompt and a `synthetic: true`
flag in `metadata.json`. The cover is the only synthetic image in the package;
it never claims to be evidence.

The model, endpoint and key come from configuration: `SIDELPLOT_THUMBNAIL_MODEL`
(default `inclusionai/ming-image-0.1-design`) and `OPENROUTER_API_KEY`. Image
generation is a paid call, so it fails loudly with the provider's message rather
than silently skipping the cover. Without `--thumbnail`, the run still produces
a `cover.jpg` from a clean frame of the finished video.

## Configuration

`core/config.py` holds the `SideplotProfile` used for planning, captions,
encoding and sound levels, and reads a few operational overrides from the
environment: `SIDEPLOT_WORDS_PER_SECOND`, `SIDEPLOT_MAX_SHOT_SECONDS`,
`SIDEPLOT_MAX_SCENES`, `SIDEPLOT_CAPTION_MAX_WORDS`, `SIDEPLOT_VIDEO_CRF`,
`SIDEPLOT_SEARCH_PROVIDERS`, `SIDEPLOT_SFX_DIR`, `SIDEPLOT_THUMBNAIL_MODEL`,
`SIDEPLOT_ROOT`. Keys stay in `.env`: `OPENROUTER_API_KEY` for narration,
`PEXELS_API_KEY` for stock, `ELEVENLABS_API_KEY` only when using Scribe timing.

The delivered peak is held by a limiter after loudness normalisation
(`loudnorm=I=-16:TP=-2.0` then `alimiter`), because single-pass normalisation
lands near its peak target rather than exactly on it and AAC adds a little
overshoot. A run whose measured true peak is above −1.5 dBTP is reported as a
warning; above −1.0 dBTP fails QA.

## Limits worth knowing

- Commons and the Internet Archive need no key; Pexels needs one and rate-limits
  repeat searches, so results are cached per query for a day.
- A shot that cannot be sourced becomes a labelled card. Review the report and
  supply the material if a real one matters.
- Internet Archive footage is often re-uploaded video with no documented
  licence. Those are used as illustrative material and flagged; verify rights
  before publishing.
- `blackdetect` also fires on genuinely dark imagery, such as a spectrogram on
  a black background. It is a review flag, not a failure.
