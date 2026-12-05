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

Narration is calm documentary delivery from ElevenLabs by default
(`ELEVENLABS_API_KEY`). A package can ask for the Fish Audio route through
OpenRouter with `voice.provider: "openrouter"` (`OPENROUTER_API_KEY`), and
`SIDEPLOT_TTS_PROVIDER` overrides the choice for a whole run.

## Captions

Captions are burned in, grouped into short phrases and held inside the Reel safe
area. New builds take their word timing from the finished narration: NVIDIA
Parakeet transcribes `narration.wav`, caches the transcript by audio hash, and
captions are grouped from its measured word spans, so they land on real words
instead of an estimate. That pass needs `NVIDIA_API_KEY`, and the run refuses to
start without it. A package that sets `captions.word_timing_file` supplies its own
transcript and needs no key. `--caption-timing narration` opts out to timing
shared out across the measured scene spans, and `captions.enabled: false` skips
captions entirely. Emphasis is selective: only the words the planner marked are
bolded.

## Output

The Sideplot work, cache, and review root defaults to
`H:\Personal\Yt videos\Content\Sideplot` (override with `SIDEPLOT_ROOT`).
A normal CLI render also saves an upload-ready package in the next free
`Video_N` under `C:\Yt_Videos\Sideplot`.

```text
Sideplot/
  Videos/
    <content_id>/<run_id>/        the review folder (full record)
      master.mp4          the finished video
      cover.jpg           the cover to upload
      cut_review.jpg      contact sheet, one frame per shot
      script.txt          the spoken script
      edl.json            the resolved timeline
      captions.srt
      metadata.json       platform copy and the cover's provenance
      asset_manifest.json provenance for every asset
      research_report.json
      qa_report.json      the quality report (incl. production QA)
      build_report.json   stage timings, cache hits, warnings
      manifest.json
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

`C:\Yt_Videos\Sideplot\Video_N` contains `master.mp4`, `cover.jpg`, and a
copy-ready `metadata.txt`. The number is reserved atomically, so two
concurrent runs never claim the same folder; an existing `Video_N` is never
overwritten or deleted. `metadata.txt` holds the YouTube title, description and
tags and the Instagram caption, hashtags and alt text, with no channel handle,
the fiction disclosure preserved, every research source kept as a
source/rights credit, and every third-party asset credit recorded in
`asset_manifest.json` (author, source URL, license, provenance) repeated inside
both platform descriptions. Unknown licenses are flagged for review, never
invented. Set `SIDEPLOT_VIDEOS_DIR` or pass `--videos-root` to export somewhere
else. With a custom `--output-root`, add `--publish` or `--videos-root` to
request a local export. Dry runs produce planning files only.

`qa_report.json` is the acceptance record:

```json
{
  "summary": {
    "duration": 52.1, "resolution": "1080x1920", "fps": 30.0,
    "scenes": 21, "assets": 23, "caption_coverage_percent": 100.0,
    "caption_timing": "scribe", "peak_audio_dbtp": -1.86,
    "integrated_lufs": -15.91, "black_intervals": [], "status": "PASS"
  }
}
```

A run only reaches `READY_FOR_REVIEW` when the stream decodes, the resolution,
frame rate, duration, codecs and loudness are right, no shot is empty or
duplicated, and every asset exists. `cut_review.jpg` and the honest
recommendation list are what a person reviews before publishing; the pipeline
cannot judge whether the footage is the truth of the claim.

The shared production-QA gate (`pipeline/qa/production_qa.py`) also runs over the
delivered master and is recorded under `production_qa` in `qa_report.json`. Its
objective failures (caption overlap/duration, frozen/black frames, pacing,
loudness peak, banned phrases) are surfaced as warnings by default; set
`SIDEPLOT_STRICT_QA=1` to make them fail the build. Editorial gates that need
inputs Sideplot does not produce (word alignment, speaker drift) are reported as
"not measured", never as a pass.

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
  "caption_timing": "scribe",
  "cover_text": "4625 kHz",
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
| `--caption-timing scribe\|narration` | word timing source (default `scribe`, measured) |
| `--output-root` | write the whole build somewhere else (for tests or a client folder) |
| `--publish` | request a local export when using a custom `--output-root` |
| `--videos-root` | override the local export directory (default `C:/Yt_Videos/Sideplot`) |

## Cover image

`--thumbnail` renders a cover with an image model and writes `thumbnail.jpg`,
copies it to `cover.jpg`, and records the model, prompt and a `synthetic: true`
flag in `metadata.json`. The cover is the only synthetic image in the package;
it never claims to be evidence.

The model, endpoint and key come from configuration: `SIDELPLOT_THUMBNAIL_MODEL`
(default `inclusionai/ming-image-0.1-design`) and `OPENROUTER_API_KEY`. Image
generation is a paid call, so it fails loudly with the provider's message rather
than silently skipping the cover.

Without `--thumbnail`, every run still writes a `cover.jpg`, and it never comes
from the captioned master: the frame is lifted from the pre-caption picture the
master was encoded from, at the same timestamp on the same 30 fps timeline, so no
caption or hook text is baked into the thumbnail. The story's own line is set on
it — `cover.text` when the package or the `cover_text` override supplies one,
otherwise the hook overlay, then the YouTube title, then the topic. The render
records the source, frame time and text in `build_report.json` under `cover`.

## Configuration

`core/config.py` holds the `SideplotProfile` used for planning, captions,
encoding and sound levels, and reads a few operational overrides from the
environment: `SIDEPLOT_WORDS_PER_SECOND`, `SIDEPLOT_MAX_SHOT_SECONDS`,
`SIDEPLOT_MAX_SCENES`, `SIDEPLOT_CAPTION_MAX_WORDS`, `SIDEPLOT_VIDEO_CRF`,
`SIDEPLOT_SEARCH_PROVIDERS`, `SIDEPLOT_SFX_DIR`, `SIDEPLOT_THUMBNAIL_MODEL`,
`SIDEPLOT_ROOT`. Keys stay in `.env`: `OPENROUTER_API_KEY` for narration and
stock, `ELEVENLABS_API_KEY` for the ElevenLabs voice, `NVIDIA_API_KEY` for
measured caption word timing.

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

### Scheduling a reviewed upload

`backend.sideplot_youtube_schedule` performs local checks by default; `--execute`
requests a YouTube upload. Pass the work directory's `qa_report.json` with
`--work-report`. `--publish-at` is optional: omit it to queue one video on the
next free 18:30 +05:30 (IST) slot — today's when it is still in the future and
unused, otherwise the first unused day after the latest completed or uncertain
record. An explicit offset-aware future `--publish-at` is refused when another
active record already occupies that IST calendar date; abandoned records do not
reserve a day. Re-running the same folder, file and time is still a no-op.
Scheduling requires
`master.mp4` beside that report, a matching recorded master hash, and a passing
production QA result. Older reports without a recorded hash cannot be scheduled
through this path; render and review again to create current evidence. The
`Video_N` upload master must be byte-identical to the reviewed master. If an
upload outcome is uncertain, inspect YouTube Studio before clearing its state.
