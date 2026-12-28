# PlotFlicks quality operating model

PlotFlicks is optimized for stronger retention hypotheses, not guaranteed
reach. Review multiple runs instead of chasing one viral score. The story
contract, emotional performance plan, measured narration timeline, visual
beats, captions, and QA report should agree before a video is accepted.

## Narration setup

```text
OPENROUTER_API_KEY=your_openrouter_key_here
PLOTFLICKS_TTS_PROVIDER=openrouter
OPENROUTER_TTS_MODEL=fish-audio/s2.1-pro-free:free
OPENROUTER_TTS_RESPONSE_FORMAT=mp3
OPENROUTER_TTS_REFERENCE_AUDIO=
OPENROUTER_TTS_REFERENCE_TEXT=
```

The normal fallback order is OpenRouter/Fish, Chatterbox, then Edge-TTS. The
performance plan sends each emotional beat separately so pauses, delivery, and
visual roles can be measured. Reference audio is optional.

## Artifacts and gates

- `Scripts/<run_id>/performance_plan.json` stores the production contract.
- The audio stage stores provider/model/fallback/cache metadata and its measured
  timeline in `manifest.json`.
- `Final Videos/<run_id>/qa_report.json` records technical, content, audio,
  timeline, and TTS results.
- New segmented audio is resumable only when its timing summary exists. Legacy
  one-track manifests remain compatible.

Audio must exist, be non-empty, and remain within 0.25 seconds of its expected
duration. Narration segments must not overlap, and captions must stay within
the measured audio duration.

## Troubleshooting

- Rate limits or provider errors: check the OpenRouter key, model availability,
  and the provider response before changing story settings.
- Compressed-audio probing errors: install/repair FFmpeg for pydub, or use WAV
  while diagnosing the provider.
- Missing reference audio: remove the optional reference settings and run the
  standard voice path.
- Weak results: inspect hook timing, delivery cues, visual query intent, and
  QA failures across several runs. Do not disable timing or safety gates to
  improve a score.

The read-only benchmark is `python scripts/benchmark_pipeline.py`; it reports existing
run metrics and does not generate content or modify media.
