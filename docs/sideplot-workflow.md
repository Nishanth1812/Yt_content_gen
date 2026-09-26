# Sideplot production workflow

Sideplot has a dedicated package renderer beside the existing generated Shorts, brief, and ClipNova paths. It consumes the supplied story package as-is and stops at review; it never uploads.

## Run

```powershell
python -m pipeline.sideplot --package examples/sideplot_001.json
```

Place the supplied visuals and documented source audio under the package's `media/` directory first. Configure `OPENROUTER_API_KEY` for Fish Audio. With captions enabled, also configure `ELEVENLABS_API_KEY` for Scribe, or supply a package-relative `captions.word_timing_file`. Search assets require `PEXELS_API_KEY`; direct/supplied media does not.

Add `--force-refresh` to bypass TTS/remote asset caches. A failed run prints its run directory and ID in `manifest.json`; resume it with `--resume RUN_ID`. A package hash change requires a new run. Set `--output-root` to choose a different output parent.

## Package and outputs

The complete UVB-76 package shape is in [sideplot_001.json](../examples/sideplot_001.json). Relative paths are confined to that package's directory. Scene duration hints are advisory; measured narration is never sped up or clipped to fit them. Only explicit `hold_after` adds a visual hold. Measured duration may differ from the target, with both differences reported. Explicit scene anchors that cannot contain the spoken line fail with a scene-specific error.

Successful runs write to `output/<content_id>/<run_id>/` by default:

```text
master.mp4
instagram_reel.mp4
youtube_short.mp4
cover.jpg
cut_review.jpg
metadata.json
asset_manifest.json
build_report.json
qa_report.json
manifest.json
edl.json
captions.srt
```

The two platform MP4s are byte copies of the master until platform-specific encoding is needed. `READY_FOR_REVIEW` means local media checks passed. Test fixtures remain `TEST_ONLY_RENDER`. An operator still reviews factual sourcing, rights, framing, captions, sound, and platform UI safe areas before publishing.

## Current scope

The renderer supports supplied files, researched HTTPS files, approved Pexels stock searches, measured Fish narration, Scribe or supplied word timing, restrained image motion, cuts/fades, text events, optional logo, source audio, music/ambience beds, ducking, silence, cover text, and file-based failed-run resumption. Pexels/direct downloads are size-bounded and HTTPS redirects are checked before following. It does not generate or fabricate evidence.

The Sideplot CLI is `python -m pipeline.sideplot` so the pre-existing `run_pipeline.py` edits and all existing modes remain intact. The video-use skill requires plain-English strategy confirmation before it edits a cut, so it cannot run inside the requested unattended job. The CLI applies the package's deterministic FFmpeg EDL and writes a cut review sheet; a person reviews the result afterward.

## Current limits

- Automatic stock search is Pexels video only. Other researched sources must be supplied as local files or direct HTTPS URLs.
- QA checks the encoded stream, dimensions, frame rate, duration, audio presence, and full decode, and applies FFmpeg loudness normalization. It does not measure caption bounding boxes, speech transcription accuracy when supplied timings are used, or evidence authenticity.
- Captions use Scribe or supplied timed words. There is no offline caption fallback.
- Covers use a selected master frame with optional supplied text. Platform exports currently share the same encode.
- `loop.enabled` requires the same source-audio asset at both ends, adds a 120 ms audio head/tail crossfade, and reports the endpoint sample delta. Review that transition and the visual cut manually; source identity alone cannot guarantee a seamless loop.
- The build report records TTS character count and stage time; API dollar cost is omitted because provider rates are not configured in this repository.
