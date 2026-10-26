# Video Quality and Thumbnail System Design

## Status

Proposed and approved for specification review.

## Goal

Improve the perceived production quality, clarity, and retention potential of
all generated vertical Shorts. PlotFlicks narrative videos and ClipNova gaming
highlights will share measurable render-quality and thumbnail standards, while
keeping their editorial styles distinct. This work makes no promise of reach or
click-through rate.

## Context

PlotFlicks already has a structured performance plan, measured audio timeline,
and beat-aware renderer. Its current visual assembler still applies several
global pacing/effect defaults; this can make edits look mechanical rather than
motivated by the story. Its primary thumbnail is the first rendered frame with
a text card. The A/B thumbnails differ only in red versus orange accents.

ClipNova applies a single crop/blur composition, persistent hook banner, and
simple engagement bar. Its thumbnail is a selected video frame plus minor
colour treatment and red/orange lower-third variants. Neither path evaluates
whether a thumbnail is sharp, readable, compositionally distinct, or visually
representative of the finished video.

YouTube recommends 9:16 (2160x3840) assets for Shorts and, as of July 2026,
is rolling out custom Shorts thumbnails to Partner Program creators. Other
creators can still select a frame from the Short. The system must therefore
produce both a standalone thumbnail and a matching opening frame.

## Scope

### In scope

- A shared, versioned edit and visual-quality contract used by both renderers.
- Beat-driven editing for PlotFlicks and highlight-driven editing for ClipNova.
- Separate, meaningfully different thumbnail compositions per output.
- Automated visual, audio, caption, and thumbnail QA artifacts.
- Deterministic candidate selection, explicit fallbacks, regression tests, and
  resume-safe artifact persistence.

### Out of scope

- Changes to video discovery, story ideation, source licensing, upload queueing,
  or YouTube publishing credentials.
- A promise that any thumbnail, score, or edit pattern will make a video viral.
- Requiring a vision model, paid design API, or AI image generation service for
  the baseline path.
- Altering source video facts or using misleading thumbnails.

## Decisions

### 1. Use an explicit editorial timeline as the source of editing decisions

Introduce a shared `EditorialPlan` that maps video time ranges to an editorial
role, visual focus, caption treatment, motion limit, transition, and optional
audio/SFX emphasis. It is a production plan, not a source-content generator.

- PlotFlicks derives the plan from its existing `PerformancePlan` and measured
  audio timeline. Its roles are `hook`, `setup`, `escalation`, `reveal`, and
  `reframe`.
- ClipNova derives it from the selected `HighlightWindow`, commentary timing,
  and detected high-energy moments. Its roles are `context`, `anticipation`,
  `action`, `reaction`, and `payoff`.
- The shared plan uses conservative defaults when metadata is missing so legacy
  and resumed runs remain renderable.

The renderer must use this plan to choose and limit edits. It must not schedule
visual changes solely by a global interval. A transition, punch-in, flash, or
caption style requires a beat-level reason. The default is a clean cut,
subtle motion, and stable caption treatment.

### 2. Preserve distinctive—but restrained—editorial styles

PlotFlicks will use a cinematic narrative grammar: a striking opening image,
clear visual evidence for a claimed detail, shorter cuts during escalation,
one reveal accent, and a held final reframe. It must not use a persistent hook
card, repeated flash, or unrelated visual change to manufacture energy.

ClipNova will use an action grammar: the gameplay focal region remains visible,
the context is established before the action, crop/punch-in follows the action
or commentary emphasis, and reaction/payoff is held long enough to read. Its
large hook banner is opening-only and its generic subscribe strip is replaced
by an optional small end-card/CTA outside the action and caption safe areas.

### 3. Generate thumbnail concepts, not colour variants

Create a shared thumbnail package that yields three semantic composition modes:

1. `evidence_closeup`: one high-clarity subject or clue plus a short intrigue
   phrase (two to four words).
2. `story_tension`: a primary subject plus a specific supporting detail that
   creates an honest unresolved question.
3. `clean_cinematic`: the strongest uncluttered image, with no text or a
   maximum two-word label when it materially improves comprehension.

Each candidate is constructed from the best available source/render frame and
an optional editorial overlay. Candidate selection must be content-aware:
PlotFlicks favors a subject, clue, or reveal-frame; ClipNova favors the action
peak or decisive outcome. The selected thumbnail never invents an event,
identity, result, or evidence absent from the video.

Candidates must differ in composition, framing, copy, or emphasis—not merely
accent colour. The output package includes:

- `*_thumbnail_primary.jpg`: the selected 9:16 primary image.
- `*_thumbnail_evidence.jpg`, `*_thumbnail_tension.jpg`, and
  `*_thumbnail_clean.jpg`: the reviewable candidates that passed QA.
- `thumbnail_report.json`: scores, rejection reasons, selected mode, copy,
  source timestamp, safe-area results, and a thumbnail-system version.
- a short in-video opening-frame overlay matching the selected primary concept
  when a channel must choose a video frame rather than upload a custom asset.

The baseline uses PIL and existing video/image assets. Image generation can be
added later as an explicitly configured enhancement; it must never block the
deterministic baseline.

### 4. Make selection explainable and quality-gated

Frame selection samples candidate timestamps from editorially meaningful beats
rather than always using time zero. It rejects frames that are near-black,
overexposed, blurred, duplicated, obstructed by captions, or too close to a
transition. The selector uses dependency-light scores for exposure, contrast,
sharpness, entropy/detail, text-safe-area availability, and distance from other
candidates. Scores and thresholds are recorded rather than hidden in logging.

Thumbnail copy is supplied by a small validated `ThumbnailBrief`: truthful,
specific, maximum four words for primary copy, and fully contained in the
safe region. It uses the story hook/highlight summary as input but may shorten
or omit copy when no truthful compact phrase is available.

### 5. Gate deliverables on render and thumbnail QA

Expand QA into a shared report with separate `technical`, `audio`, `timeline`,
`visual`, and `thumbnail` sections. Existing resolution/FPS/audio/duration
checks remain mandatory. New checks are:

- black or near-black opening frames, freeze/near-duplicate runs, and severe
  letterboxing;
- measured sharpness/exposure outliers at editorial sample points;
- captions/CTA outside the safe region or overlapping each other;
- effect-density violations: no more than one strong emphasis effect per beat
  and none without a role-based reason;
- audio peak/loudness when FFmpeg capabilities are available;
- thumbnail dimensions, JPEG/PNG readability, contrast, sharpness, safe-copy
  bounds, duplicate similarity, and minimum composition difference.

Mandatory technical failures block packaging. Subjective-quality and optional
FFmpeg-analysis failures are clearly marked as warnings with evidence; they do
not silently become passes. The pipeline may choose the next valid thumbnail
candidate on a thumbnail failure, but must not fabricate one.

## Architecture and Data Flow

```text
story / highlight + measured audio + source assets
                    |
                    v
             EditorialPlan
              /            \\
             v              v
  renderer edit decisions  ThumbnailBrief + candidate frame sampler
             |              |
             v              v
        rendered Short   3 distinct thumbnail compositions
             |              |
             +------> shared QA <------+
                           |
                           v
        manifest, qa_report, thumbnail_report, primary + review assets
```

Suggested module boundaries:

- `pipeline/editorial_plan.py`: stable data types, safe builders, validators,
  and serialization. It contains no MoviePy/PIL operations.
- `pipeline/thumbnail_system.py`: thumbnail briefs, frame sampling, candidate
  composition, scoring, selection, and report serialization. It contains no
  pipeline-run control flow.
- `pipeline/visual_quality.py`: dependency-light frame/sample measurements and
  report helpers shared by both QA paths.
- Existing PlotFlicks and ClipNova renderers: translate an `EditorialPlan` into
  their own crop, captions, transition, and overlay behaviour.
- Existing runners: coordinate artifacts and resume validation only.

This isolates shared policy from renderer implementation and protects existing
public call sites with optional parameters.

## Configuration

Configuration defaults are conservative and backward-compatible:

- `thumbnail_target_resolution=(2160, 3840)`; the in-video opening overlay
  still targets the rendered 1080x1920 canvas.
- `thumbnail_candidate_modes=("evidence_closeup", "story_tension",
  "clean_cinematic")`.
- `thumbnail_max_words=4`, `thumbnail_min_sharpness`,
  `thumbnail_min_contrast`, and `thumbnail_min_candidate_distance` are
  explicit, testable settings.
- `quality_mode="balanced"` preserves practical CPU rendering; `"strict"`
  treats visual warnings as packaging failures for review runs.
- `clipnova_engagement_endcard_enabled=False` by default until a channel-level
  CTA design is supplied.

The system records effective configuration in reports. It must never record
credentials or provider secrets.

## Failure and Resume Behaviour

- Missing or invalid editorial metadata falls back to deterministic role-based
  defaults; it does not break old resume artifacts.
- If fewer than three thumbnail modes are viable, package every valid distinct
  candidate and record why others were rejected. At least one compliant
  candidate is required when thumbnail packaging is enabled.
- A failed primary candidate promotes the highest-scoring valid alternative.
- A missing FFmpeg visual-analysis capability records an explicit unsupported
  check rather than a successful measurement.
- New thumbnail and QA report versions invalidate only package/QA stages on
  resume. Rendering is reused when its video artifact remains valid.

## Alternatives Considered

### Continue with universal effects and colour-only thumbnail A/B variants

Rejected. It is cheap, but the variants are visually too similar to teach us
anything and global effect scheduling cannot reflect the video’s actual
meaningful moments.

### Use a mandatory external AI image-generation service for every thumbnail

Rejected for the baseline. It adds cost, latency, dependencies, policy review,
and possible mismatch with source footage. It remains a future opt-in
enhancement after the deterministic composition system is proven.

### Build an entirely new renderer

Rejected. The existing renderers already have useful timing, asset, audio, and
resume seams. Introducing a shared plan/QA layer delivers the quality goal with
lower regression and migration risk.

## Verification Strategy

- Unit-test plan/brief parsing, fallback behavior, serialization, scoring,
  copy limits, safe areas, and candidate distinctness with generated images.
- Add PlotFlicks and ClipNova renderer tests proving role-specific edits are
  used and global effects do not override a plan.
- Add QA tests for deliberate black, blurred, duplicated, low-contrast, and
  caption-collision samples.
- Run focused tests per slice and the full unittest suite, compile changed
  Python modules, and secret-scan staged changes.
- Perform a mocked end-to-end run for each pipeline, then visually inspect a
  small representative output set at full resolution and at a mobile-sized
  downscale. Compare reports and artifacts rather than relying on perceived
  improvement alone.

## Risks and Mitigations

| Risk | Mitigation |
| --- | --- |
| Over-polishing worsens render time | Use sampled measurements, cache analysis, and balanced/strict modes. |
| Scores reward technically clean but bland frames | Combine technical scores with editorial role and enforce three different concepts. |
| Thumbnail frame does not reflect the video | Require the brief to derive from story/highlight metadata and add an in-video matching opening frame. |
| New QA rejects valid legacy videos | Preserve optional defaults and version artifacts to limit resume invalidation to package/QA. |
| Effects harm readability | Encode per-role effect budgets and safe-area checks instead of adding more global effects. |

## Acceptance Criteria

- Both pipelines create an editorial plan and use it for edit decisions.
- PlotFlicks and ClipNova retain distinct, documented editing grammars.
- Each successful package has one primary thumbnail and up to three distinct,
  reviewable composition candidates with an explainable report.
- No thumbnail candidate differs from another only by accent colour.
- Render and thumbnail QA results are persisted and failures are visible.
- Existing CLI calls and resumed runs remain compatible.
- The full automated test suite and mocked end-to-end checks pass.
