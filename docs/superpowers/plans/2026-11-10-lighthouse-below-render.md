# Lighthouse Below Video Render Plan

> **For agentic workers:** Use superpowers:executing-plans to carry out this plan.

**Goal:** Produce and review a roughly 10-second vertical Sideplot short from the approved fictional lighthouse story.

**Architecture:** Use the existing brief runner for Fish Audio narration, two supplied portrait story frames, timed captions, edit, package, and QA. Replace its ElevenLabs caption-transcription requirement with NVIDIA NIM Parakeet word timestamps. Keep the user brief and frame assets under the configured content root and let the runner own its run artifacts.

**Tech Stack:** Existing Python brief pipeline, Fish Audio via OpenRouter, NVIDIA NIM Parakeet, Pexels asset manager, FFmpeg/ffprobe.

**Spec:** `docs/superpowers/specs/2026-11-10-lighthouse-below-video-design.md`

## Global Constraints

- Vertical 9:16 Sideplot noir look; runtime close to 10 seconds.
- Fiction must be labeled; do not publish.
- Use OpenRouter for narration and NVIDIA NIM Parakeet CTC 1.1b for free word-timed caption transcription.
- Run Python only as `.venv-impl/Scripts/python.exe` and expose the configured FFmpeg binaries on `PATH`.
- Keep finished runs intact; use a fresh run for this brief.

## Review Focus

- Narration pace/runtime: near 10 seconds, story still legible.
- Visual relevance: lighthouse/fog/underwater answer supports each beat.
- Audio/captions: voice clear, music restrained, captions match narration and stay legible.
- Export integrity: portrait dimensions, expected frame rate, audio present, QA report passes.

---

### Task 1: Generate and inspect the short

**Files:** Create one brief JSON under `CONTENT_ROOT/Briefs/`; runner-owned outputs under `CONTENT_ROOT/Assets/runs/<run_id>/` and `CONTENT_ROOT/Final Videos/<run_id>/`.

- [ ] Write the approved story and Sideplot brand into a standalone brief.
- [ ] Run `run_pipeline.py --brief <brief>` with the project Python and FFmpeg path; transcription uses `NVIDIA_API_KEY`.
- [ ] Inspect the manifest, QA report, cut review, captions, output duration, and audio levels.
- [ ] If QA fails, resume the same run only after fixing the reported cause; never overwrite a prior final video.
