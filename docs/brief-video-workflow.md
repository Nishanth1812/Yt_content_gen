# Brief-driven social video

This workflow turns a JSON brief into one branded 9:16 video, without a cut approval pause or social publishing. It uses Pexels stock, Fish Audio through OpenRouter, and ElevenLabs Scribe for word timing. The edit plan and rendered cut review are saved alongside the deliverables.

## Configure

Add these keys to `.env`:

```text
OPENROUTER_API_KEY=...
PEXELS_API_KEY=...
ELEVENLABS_API_KEY=...
```

Install `ffmpeg` and `ffprobe` on `PATH`. Set `CONTENT_ROOT` if you want to change the output directory.

## Create and run a brief

Start with [`examples/video_brief.json`](../examples/video_brief.json). The `topic`, supplied `script`, and `brand.name`/`brand.handle` are required. Colors, typeface, logo, voice reference, CTA, and supplied visual files are optional. Relative media paths resolve from the JSON file's directory. Supported supplied visuals are MP4/MOV/MKV/WEBM and JPG/JPEG/PNG/WEBP; portrait Pexels stock is sourced automatically and creator credits are included in posting metadata.

```powershell
python run_pipeline.py --brief .\examples\video_brief.json
```

To resume a failed run, pass both the same brief and the run ID printed by the command:

```powershell
python run_pipeline.py --brief .\examples\video_brief.json --resume 20260926_120000_123456
```

Changing the brief or any referenced media requires a new run. Audio is generated with the fixed model `fish-audio/s2.1-pro-free:free`; it does not silently fall back to another voice model.

## Deliverables

Each run is written under `CONTENT_ROOT` (default: `H:\Personal\Yt videos\Content`):

```text
Assets/runs/<run_id>/edit/edl.json
Assets/runs/<run_id>/edit/project.md
Assets/runs/<run_id>/edit/master.srt
Assets/runs/<run_id>/edit/cut_review.jpg
Final Videos/<run_id>/final.mp4
Final Videos/<run_id>/thumbnail.jpg
Final Videos/<run_id>/youtube.json
Final Videos/<run_id>/instagram.json
Final Videos/<run_id>/metadata.txt
Final Videos/<run_id>/qa_report.json
Final Videos/<run_id>/manifest.json
```

The edit decision list is reviewable before or after the unattended render. QA checks portrait resolution, frame rate, duration, audio presence, and caption timing. The workflow creates files only; it does not upload or publish them.
