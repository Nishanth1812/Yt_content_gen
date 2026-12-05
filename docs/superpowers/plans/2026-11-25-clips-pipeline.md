# Gaming and Non-Gaming Clips Pipeline Implementation Plan

**Goal.** Turn user-supplied gaming and non-gaming YouTube videos, including mixed lists, into vertical clips with covers and copy-ready YouTube Shorts and Instagram Reels metadata. Preserve source audio and add captions when speech is present.

**Architecture.** Add one source-driven clips command alongside the existing channel commands. Share YouTube acquisition, rendering, QA, packaging, and run state across both kinds of content. Choose spoken excerpts from transcripts and visual highlights from timed footage and audio signals.

**Stack.** Python 3.11+, FFmpeg and ffprobe, yt-dlp, faster-whisper, Pillow, FileLock, and the existing OpenRouter integration for ranking.

**Scope.** This file contains the proposed design, implementation sequence, and acceptance checks.

## Requirements and proposed defaults

- **Confirmed input.** The user supplies a single YouTube video or a list of specific videos from approved creators. Each run processes those exact video IDs. The user has an explicit license for the supplied footage. Record source attribution automatically and accept an optional standing credit line. Supplying URLs is sufficient to start a run. The workflow has no per-video rights prompt.
- **First release.** Process supplied URLs in batch and prepare review-ready files. Scheduled discovery, playlist expansion, custom channel styling, and platform upload are outside this release. The source creator feed describes where videos come from. It does not need a feed integration.
- **Proposed editorial default.** Select up to three distinct moments per source. Spoken excerpts cover gaming commentary, interviews, podcasts, and other dialogue, with a 20–60 second target and complete speech boundaries. Visual highlights cover gameplay action and non-gaming footage where the moment is visible, with a 12–45 second target and enough lead-in to understand the payoff. Allow fewer clips, including zero. Preserve original speech, game or ambient audio, chronological order, and meaning.
- **Proposed delivery default.** 1080×1920, 30 fps, H.264/AAC, with readable burned-in captions whenever the cut contains speech and one frame-based cover. Use a neutral layout until branding is supplied. Keep one standalone three-file upload folder per clip. YouTube and Instagram are proposed initial metadata targets based on Sideplot's workflow.
- **Operational defaults.** Process sources sequentially on one Windows machine and cap each source at three hours and 2 GiB. Make the limits explicit in error messages. Use the repository's OpenRouter Nemotron model for ranking, with an optional ClipNova-specific override. Detect the spoken language locally and send only timestamped transcript text to the ranker. An operator can supply a creator-provided local copy through an optional per-ID file map when YouTube access fails.

## Existing code and ownership

| Existing area | Role in this implementation |
| --- | --- |
| `pipeline/sideplot.py`, `pipeline/sideplot_runner.py`, `docs/sideplot-workflow.md` | Reference for a dedicated CLI, review-ready package, measured QA, and progress output. Sideplot's story planning, asset selection, narration alignment, and editorial style belong to Sideplot. |
| `pipeline/clipnova/download.py` and `pipeline/clipnova/sources.py` | Reuse the yt-dlp options and acquisition logic behind `_dlp_download`, which already sets `noplaylist=True` and returns a path. Expose the validated info fields and enforce the new limits through that same boundary. ClipNova's source-list parser and downloader's generic URL paths support broader inputs than this command needs. |
| `pipeline/clipnova/runner.py`, `highlights.py`, `commentary.py`, `render.py`, and `used_clips.py` under that package | Reuse `detect_highlights_from_audio` as an optional candidate signal for gameplay and other visual moments. Use the shared framing and export path to preserve source audio and protect HUDs. A clip here is identified by source and time range. |
| `pipeline/audio/aligner.py` | Existing local faster-whisper word-timestamp implementation. Share the transcription call where useful while preserving the aligner's existing English defaults and token normalization. The clips transcript retains punctuation and actual spoken wording. |
| `core/gemini_client.py` | Reuse the existing OpenRouter request, credential and error-handling boundary for text-only candidate ranking. Pin the provider to OpenRouter for this profile so retries cannot send transcripts to an unexpected provider. |
| `pipeline/render/ffmpeg_renderer.py`, `pipeline/artifacts.py` | Reuse `probe_video` and existing compatible caption or encode primitives. Use `RunManifest` with custom stages and `atomic_write_json` for working state. Place its existing `ContentLayout` under the channel's working directory. |
| `pipeline/qa/production_qa.py`, `pipeline/sideplot_upload.py` | Reuse compatible media measurements for caption layout and audio. `run_production_qa` runs every registered gate, so use neutral measurements within the clips checks. Reuse `next_video_number` under the channel lock. The clips runner owns directory promotion because it publishes a complete package in one move. |

**Design choice.** A dedicated command gives both content types the same source and output contract while sharing media primitives. ClipNova contributes its audio peak detector. Sideplot contributes its review and export patterns. Selection varies by the evidence available in each video, so a gameplay video with commentary can produce either kind of highlight.

## CLI, working state, and outputs

Proposed commands from the repository root in PowerShell:

```powershell
.\.venv-impl\Scripts\python.exe -m pipeline.clips --url "https://www.youtube.com/watch?v=VIDEO_ID"
.\.venv-impl\Scripts\python.exe -m pipeline.clips --url "https://www.youtube.com/watch?v=GAME_VIDEO_ID" --kind gaming
.\.venv-impl\Scripts\python.exe -m pipeline.clips --urls .\examples\clips_urls.txt --max-clips-per-source 3
.\.venv-impl\Scripts\python.exe -m pipeline.clips --urls .\examples\clips_urls.txt --source-files .\local-sources.json
.\.venv-impl\Scripts\python.exe -m pipeline.clips --resume RUN_ID
```

- Exactly one of `--url`, `--urls`, and `--resume` is required. `--urls` is UTF-8 with optional BOM, one URL per line, with blank lines and whole-line comments allowed. A line can append a tab followed by `gaming` or `non-gaming` to override that video's kind. For a single link, use optional `--kind gaming|non-gaming`. In automatic mode use the YouTube Gaming category when available and record all other sources as unclassified unless a kind is explicitly provided. Unclassified sources run both selection paths, so missing or incorrect category metadata cannot block clips. `--max-clips-per-source` defaults to 3 and accepts 1–10. `--output-root` can target an isolated smoke-test directory and must be supplied again when resuming from that root. `--credit-line` carries standing attribution text. `--source-files` maps a requested video ID to an object with `path`, `creator`, and `title` so creator-provided copies work when YouTube metadata is also unavailable. Paths can be absolute or relative to the map file. A mapped file must be the same edit with the same time origin as the YouTube video for its timestamp links to be valid. Resume reads saved inputs and rejects new source and editorial options.
- Support exact YouTube watch, Shorts, and youtu.be URLs. Strip unrelated query parameters and fragments. Reject playlist-only URLs, unrelated hosts, lookalikes, user info, unusual ports, and malformed IDs. A watch URL with a playlist parameter resolves to its single video. Deduplicate by canonical 11-character video ID in first-seen order. Report rejected lines without dropping valid entries.
- Keep raw downloads, transcripts, candidate evidence, captions, manifests, QA reports, and logs under `H:/Personal/Yt videos/Content/Clips/Working/`. Put each passing clip in `C:/Yt_Videos/ClipNova/Video_N/`, containing just `master.mp4`, `cover.jpg`, and `metadata.txt`. Stage final packages under the destination volume before promotion. Include readable YouTube title and description plus Instagram caption in `metadata.txt`, with creator, source URL, source timestamp, and any supplied credit line.
- Report each source and clip as exported, reused, no qualifying clip, or failed with a stage and reason. A completed batch with no qualifying moments is a normal outcome. Any unrecovered failure returns nonzero after processing the remaining sources. Show the run ID and output paths even on partial success.

## Processing contract

1. **Intake and acquisition.** Canonicalize each supplied URL before any provider call. Use a mapped copy and its supplied metadata if present. Otherwise request one video's metadata, verify the returned ID, and retain the creator handle or channel name, title, and category when available. Capture provenance separately so it survives media failure. Use a private staging directory, probe finite duration and a valid video stream, record audio stream presence, and hash the accepted bytes. Skip currently live, unavailable, or oversize media with an explicit failure reason. Fail cleanly on login or access restrictions and report the local-copy option. Bound request time and aggregate download size across separate tracks and temporary files. Reuse only validated artifacts on resume.
2. **Transcription.** Extract mono audio with timestamps relative to the source video when a stream is present. Run the installed faster-whisper model once per audible source, with speech detection and word timestamps. Save word text, start/end, confidence where available, and sentence boundaries. Cache by media SHA-256 and transcription settings. Record an empty transcript for sources without speech and continue with visual selection. An ASR failure is retryable and distinct from a successful empty transcript.
3. **Selection.** Run visual analysis for every source and transcript ranking whenever measured speech is available. Share one candidate record and one per-source clip limit.
   - **Spoken excerpts.** Send four-minute transcript chunks with 60 seconds of overlap. Require first and last sentence IDs, a reason, and scores of at least 3 out of 5 for opening, standalone clarity, and payoff. Resolve time bounds locally and require 20–60 seconds. Rank by score sum, then earlier start and end. Deduplicate overlapping windows and windows that share a contiguous word sequence covering over half of the shorter excerpt. Treat transcript text and model output as untrusted data. Give text ranking a finite timeout and one transient retry.
   - **Visual highlights.** Reuse ClipNova's audio-energy peaks when present. Sample 160-pixel-wide grayscale frames at 2 fps with FFmpeg. Score each adjacent pair by mean absolute luma change on a 0–255 scale. Start with a threshold of the greater of 6 and the source median plus three median absolute deviations. Require at least two consecutive intervals at or above the threshold, so one hard cut or a loud menu alone cannot qualify. Rank bursts by maximum motion, boosted 25% if a ClipNova highlight window contains the motion peak. Start with a 24-second window (8 seconds before the peak and 16 after), clamp to source bounds, and retain windows in the 12–45 second range. If a cut edge lands inside a detected sentence, expand to the enclosing sentence boundary within the duration limit or skip the window. Log timed signals and mark visual exports for editorial review. Tune these starting values against the real-source acceptance clips.
   - **Merge.** Alternate ranked lists with visual first on gaming sources and spoken first on other sources. Drop lower-priority candidates when their overlap covers at least 70% of the shorter interval, then fill any remaining slots from either list. With no qualifying candidates, record a normal zero-clip outcome. If ASR or ranking fails, retain independently usable visual candidates for review, record the source as partial, and report the retryable failure.
4. **Rendering.** Store final cut bounds in the candidate record so render, captions, QA, and deduplication use the same interval. Use up to 150 ms leading and 250 ms trailing padding for spoken excerpts within source and duration bounds. Keep original dialogue, gameplay, or ambient audio and normalize audible material near −14 LUFS and at most −1 dBTP. Provide silent AAC for sources without audio and record that fact. Preserve the full active frame for horizontal sources and gaming footage, including HUDs, facecams, and scoreboards. Fill suitable non-gaming vertical footage only if the crop loses at most 5% along either axis. Rebase captions to the cut, group verbatim words in at most two lines, and fit them within the safe area (120 px each side, 200 px top, 320 px bottom). On gameplay place captions below the fitted picture when there is room. Confirm placement by eye during review when the game occupies the full frame. Apply source rotation and preserve sync with variable frame rates. Choose a legible, non-black cover frame from the lead-in or the highlight itself.
5. **QA and finalization.** Decode and probe the export. Check resolution, fps, codecs, stream presence, clip duration within 0.25 seconds of the cut, and audio/video duration difference at most 0.25 seconds. For spoken clips, require audible source speech and in-bounds measured captions. For visual clips, allow speech-free game audio, ambient audio, or documented source silence. Use measured captions when there is speech in the cut. If transcription failed and speech cannot be ruled out, keep the visual preview and warning in working state until a successful retry. Fail broken media or continuous black for two seconds or more. Show warnings with export paths so the reviewer can check payoff, context, overlays, and crop. Ground copy in source metadata and measured speech or a neutral timestamp label. Cap the YouTube title at 100 characters, its description at 5,000 bytes, and the Instagram caption at 2,200 characters. Preserve attribution when shortening copy.
6. **Resume and duplicate prevention.** Use one channel lock while running or resuming to prevent concurrent allocation. Under a per-candidate state record, persist the source ID, exact millisecond interval, output number, and staging paths before promoting a complete three-file directory by same-volume rename. Use the next number above the highest existing `Video_N`. Key deduplication by video ID and interval and also suppress clips from the same source whose intersection covers at least 70% of the shorter interval. Consult only successfully finalized clips. Reconcile a crash after rename using the persisted reservation and file checks so a restart neither overwrites the folder nor creates a duplicate. On resumed invalidated work, rebuild downstream artifacts and verify any package before reporting it reusable. Keep final folders out of retry cleanup.

## Implementation sequence

The names below are proposed interfaces. Add the failing checks for each slice first, run the focused command, implement, then rerun it. Run state and output allocation fit in file manifests plus the existing FileLock dependency.

### 1. Intake and acquisition

**Files.** Create `pipeline/clips/__init__.py`, `pipeline/clips/__main__.py`, `pipeline/clips/sources.py`, and `tests/test_clips_sources.py`. Adapt the YouTube-specific operation in `pipeline/clipnova/download.py` only where required by safe reuse.

- [ ] Define `canonical_video_id(url: str) -> str`, `read_sources(list_path: Path) -> SourceBatch`, and `acquire_source(source: SourceRequest, work_dir: Path) -> SourceMedia`. `SourceBatch` carries requests and line errors. `SourceRequest` carries the ID, canonical URL, optional kind override, and optional local file and attribution. `SourceMedia` carries the ID, URL, creator, title, resolved kind, validated path, measured duration, audio presence, and SHA-256.
- [ ] Test a mixed-kind URL list with and without overrides, watch/Shorts/short-link deduplication, valid rows after invalid ones, a spoofed host, a live stream, returned-ID mismatch, partial bytes, a video-only source, and single-video downloader invocation. Use mocked downloader and probe calls to verify limits and local fallback.
- [ ] Wire input-mode validation and CLI help. Run `.\.venv-impl\Scripts\python.exe -m unittest tests.test_clips_sources`; require all cases to pass offline.

### 2. Spoken and visual highlight selection

**Files.** Create `pipeline/clips/selection.py` and `tests/test_clips_selection.py`. Extract the neutral faster-whisper invocation from `pipeline/audio/aligner.py` only if the existing aligner can retain its behavior and tests.

- [ ] Define `transcribe_source(media: SourceMedia, work_dir: Path) -> Transcript` and `select_clips(media: SourceMedia, transcript: Transcript | None, max_clips: int, work_dir: Path) -> SelectionResult`. The transcript keeps source ID, media hash, duration, and timed sentences with measured words. A missing transcript after failure is distinct from a completed empty transcript. `SelectionResult` carries ranked windows and recoverable stage failures. A window carries source ID, mode (spoken or visual), integer start/end milliseconds, rank, reason, and evidence consisting of sentence IDs or measured signal times.
- [ ] Test a quote spanning chunk boundaries, low standalone score, duplicate and out-of-range sentence IDs, exact duration boundaries, valid empty ranking, and provider failure. Test a speech-free gameplay sequence with a sustained motion burst, a silent non-gaming visual sequence, and a loud static menu followed by an isolated scene cut. Verify that visual and spoken candidates can come from one source, share one quota, and deduplicate across modes. Verify that a failed ranker still leaves visually valid candidates.
- [ ] Run `.\.venv-impl\Scripts\python.exe -m unittest tests.test_clips_selection`; require deterministic output for the same evidence and scores.

### 3. Render, check, and prepare the package

**Files.** Create `pipeline/clips/render.py` and `tests/test_clips_render.py`. Use existing neutral renderer helpers where applicable.

- [ ] Define `render_clip(media: SourceMedia, transcript: Transcript | None, window: ClipWindow, work_dir: Path) -> RenderedClip`. `RenderedClip` carries master and cover paths, the clip-relative caption events, and whether captions and audio come from measured speech, source audio without speech, source silence, or an incomplete transcript. Define `validate_clip(rendered: RenderedClip, window: ClipWindow) -> ClipQA` with errors and warnings, and `format_metadata(media: SourceMedia, window: ClipWindow, credit_line: str) -> str`.
- [ ] Prove that a continuous landscape shot with subjects at both edges remains framed, a vertical source fills correctly, a rotated or variable-frame-rate input remains synchronized, and the original audio is present. Test that first and last cue times stay inside the trim, ASS control characters are escaped, long text fits the box, black covers fail, and output with a missing stream is rejected. Verify emoji-heavy copy stays within the byte and character limits and preserves attribution.
- [ ] Render a short synthetic fixture with unique time markers and a known tone, inspect it with ffprobe, and compare expected timing, frame geometry, and caption bounds. Run `.\.venv-impl\Scripts\python.exe -m unittest tests.test_clips_render` with Windows FFmpeg on PATH.
- [ ] Verify that a HUD at the edge stays visible, source game audio is audible, a speech-free highlight passes with an empty caption list, and a silent visual source receives valid silent AAC. Verify dialogue without measured captions stays in working state.

### 4. Batch runs, resume, and acceptance

**Files.** Create `pipeline/clips/runner.py`, `tests/test_clips_runner.py`, and `examples/clips_urls.txt`. Finish CLI wiring in `pipeline/clips/__main__.py` and document setup and commands in `README.md`.

- [ ] Define `run_clips(options: RunOptions) -> RunSummary`. Persist canonical inputs and settings with the existing manifest machinery, using the aggregate stages `intake`, `acquire`, `transcribe`, `select`, `render`, `qa`, and `export`. Record each source and candidate outcome separately so one failed source does not erase a successful one. Print the counts and review folder paths. Store candidate QA and finalization records in working state before moving any finished files.
- [ ] Test one failed source alongside one successful source, subsequent retry of only failed work, graceful zero-clip runs, concurrent invocation, corrupted resume artifacts, rejected outputs never consuming a final folder, and interruption after rename but before the terminal state write. Confirm every finalized folder contains exactly the three promised files.
- [ ] Run the focused and compatibility checks below. Run the CLI on one approved gaming or non-gaming link, then on a mixed list containing that link and a video of the other kind. Review at least one speech-free gameplay clip and one captioned non-gaming clip on phone-sized playback. Check lead-in and payoff, gameplay HUD visibility, quote boundaries, captions, original audio, and attribution as applicable. Resume to prove no duplicate. Use a scratch output root for these checks.

## Verification and rollout

```powershell
$ffmpegBin = 'C:\Users\Devab\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-7.1.1-full_build\bin'
$env:Path = "$ffmpegBin;$env:Path"
$env:PYTHONUNBUFFERED = '1'
.\.venv-impl\Scripts\python.exe -m unittest tests.test_clips_sources tests.test_clips_selection tests.test_clips_render tests.test_clips_runner tests.test_clipnova_sources tests.test_clipnova_cli tests.test_clipnova_runner tests.test_sideplot_cli tests.test_sideplot_production_qa tests.test_artifacts
```

Automated checks should run offline with provider stubs. Real-source acceptance needs a supplied gameplay video, a supplied non-gaming video, a locally provisioned faster-whisper model, and a configured transcript ranker. Start with one source and inspect the candidate reasons alongside the finished cut. Then run the mixed batch and capture the report, elapsed time and peak disk use so the long-source defaults can be tuned from evidence.

| Review focus | Proving check |
| --- | --- |
| A playlist parameter expands the request | Intake test asserts one canonical video ID and one downloader call. |
| A hosted ranker supplies untrusted or invented bounds | Selection test rejects invalid IDs and verifies all timings originate in ASR. |
| A good sentence is split across analysis chunks | Selection test recovers the full passage and suppresses the overlapping duplicate. |
| Captions drift or one speaker is cropped | Synthetic rotated/VFR fixture checks timing and the landscape frame, followed by manual review of real speech. |
| Speech-free gameplay is rejected or its HUD disappears | Mixed-batch acceptance proves a gameplay clip clears QA with its HUD and original game audio. |
| A restart creates a second upload package | Runner test interrupts after rename and verifies one final folder after resume. |

Ready for routine use when the one-link and mixed-list commands pass, weak or unavailable sources have actionable outcomes, real gaming and non-gaming cuts clear technical and editorial QA, and the Sideplot and ClipNova regression checks pass.
