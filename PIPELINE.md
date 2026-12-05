# Pipeline implementation notes

The v2 migration status, publish recovery commands, and lane integration limits
are documented in [docs/V2_MIGRATION.md](docs/V2_MIGRATION.md). The owner
release checklist is [docs/V2_RELEASE_CHECKLIST.md](docs/V2_RELEASE_CHECKLIST.md).

## Execution model

The runner has explicit stages: trends, scripts, audio, assets, render, QA,
and package. The manifest is persisted after every stage, so an interrupted
run leaves a durable audit trail instead of silently losing work. Every run
is isolated under `Content/Scripts/<run_id>`, `Content/Assets/runs/<run_id>`,
and `Content/Final Videos/<run_id>`.

Resume a run with `python run_pipeline.py --resume <run_id>`. The runner checks
recorded file artifacts before reusing them; missing audio, assets, scripts, or
video outputs invalidate only the affected stage and trigger recomputation.

The expensive path is kept short by:

- generating one AI call per candidate (a single batched multi-candidate reply was truncated by the provider and failed to parse);
- rejecting failed content contracts before TTS, downloads, or rendering;
- starting topic-asset fetching in parallel with metadata and audio work;
- using stable audio cache keys and run-local output directories;
- caching the film-grain frame and encoding directly to the final codec once;
- recording stage timings in `manifest.json` for future measurements.

## Quality model

The system prompt asks for six narrative beats, a concrete visual detail,
specific comment mechanics, a rewatch trigger, and a self-critique. The
deterministic gate checks word range, hook timing, blueprint completeness,
concrete detail, comment bait, claim risk, and visual-beat shape. Viral scoring
remains a prioritization signal rather than a guarantee of reach.

PlotFlicks then turns the selected story into a performance plan: each
narration beat carries delivery, emotion, intensity, pauses, emphasis, and a
visual role. Fish Audio receives the emotional cue per segment, and the
measured audio timeline becomes the authority for captions and edit beats.

The audio/render quality gates reject missing or empty audio, duration drift
greater than 0.25 seconds, overlapping narration, and captions outside the
measured audio bounds. `qa_report.json` records technical, content, audio,
timeline, and TTS results. New audio manifests require timing metadata for
resume; old one-track manifests remain compatible.

## Tuning loop

Use `manifest.json` to compare `duration_seconds` for trends, scripts, audio,
assets, render, QA, and package across runs. Change one setting at a time:

1. Compare `quality` against `fast` for render time and file size.
2. Compare cached and uncached audio runs.
3. Review rejected candidates and viral-audit risks before changing prompts.
4. Inspect QA failures before relaxing any gate.

For PlotFlicks style experiments, change one of the following at a time:

- the performance-plan prompt or emotional delivery cues;
- the Fish voice/reference configuration;
- the category pacing preset or beat effect;
- the visual query strategy.

Keep the default effects restrained: pattern interrupts are short and sparse,
motion is subtle, and a reveal flash is reserved for an explicit reveal beat.
Explicit renderer settings can still opt into stronger effects for experiments.

Keep `render_workers=1` for CPU-bound local rendering. Increase asset download
workers only when the network and storage can sustain it; parallel renders
usually increase contention rather than throughput.

For a read-only summary of existing runs, use:

```powershell
python benchmark_pipeline.py
python benchmark_pipeline.py --content-root "H:\Personal\Yt videos\Content"
```

The command reports stage medians, cache hits, valid/invalid manifests, and
total video bytes. It does not generate content, call APIs, or modify media.
