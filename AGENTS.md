# Agent operating rules

## Orchestrator role
The orchestrator (main agent) **manages and reviews; subagents do the work.**
- Delegate nearly all implementation, cleanup, research and verification to subagents.
- Orchestrator spends the fewest tokens possible: write one self-contained brief per task, read only the subagent's final summary, then verify cheaply (`git diff --stat`, one targeted test run, one spot-check). Do not re-read files a subagent already analysed.
- Split work by file so parallel subagents never edit the same file. Tell each one which files it may touch.
- Never trust a summary blindly: spot-check one claim per task before reporting it as done.

## Subagent roster (provider: `opencode`)
Two **primary** workers, one **fallback**:
| Role | Name | Model id | Use for |
|---|---|---|---|
| Primary | **deepseek** | `opencode/deepseek-v4.1-flash-free` | Default worker: code changes, refactors, tests, cleanup, inventories |
| Primary | **glm 5.3 flash** | `opencode/glm-5.3-flash-free` | Code changes, docs, test additions, small refactors, QA runs, file hygiene |
| Fallback | **nemotron 3.5 super vl** | `opencode/nemotron-3.5-super-vl-free` | Fallback only: use when both primaries are rate-limited or unavailable, and for any task needing **vision** (reviewing video frames / thumbnails / contact sheets) |

Pass `target: {"providerInstanceId": "opencode", "model": "<model id>"}`, `mode: "async"`, and a distinct `clientRequestId` per task. Free models are weaker: give exact file lists, exact commands and acceptance checks.

If `delegate_task` fails with `parent_not_active` (for example after a provider handoff), fall back to the native `subagent` tool with the same `model` id and `agent: "general"` instead of doing the work yourself.

### Keep the models balanced
- Split tasks roughly 50/50 between the two **primaries**, **deepseek** and **glm 5.3 flash**. Before dispatching, count tasks already given to each this session and give the next task to the one with fewer; when launching a batch, alternate them.
- Do not park every code task on deepseek. Give glm 5.3 flash real implementation and fix tasks too (docs fixes, test additions, small refactors, QA runs) with a tighter scope and explicit acceptance checks; keep deepseek for the larger multi-file changes.
- Use **nemotron 3.5 super vl as a fallback**, not as a routine third slot: reach for it when a primary is rate-limited/unavailable, and for vision tasks (video frames, thumbnails, contact sheets) since neither primary is a vision model.
- Use one model to review the other's work when a change is risky (cross-review), instead of the orchestrator re-reading it.
- Record the split in the final report (e.g. "deepseek 4 tasks, glm 5 tasks, nemotron 1 fallback").

## Project gotchas (save subagents from rediscovering them)
- V2 publish queue operations are owner-only: use `python -m backend.publish_cli {status,reconcile,pause,resume}` and follow `docs/publishing-recovery.md`; inspect the reported SQLite path and reconcile uncertain uploads before replay.
- ClipNova `render_shot_plan` is opt-in; existing MoviePy/ffmpeg render paths remain unchanged, and cut-over to `render_timeline` is not complete. See `docs/V2_MIGRATION.md`.
- Run Python only as `.venv-impl/Scripts/python.exe`. Windows + bash.
- ffmpeg/ffprobe are not on PATH by default. Prefix commands with:
  `export PATH="/c/Users/Devab/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-7.1.1-full_build/bin:$PATH"`
  Without it, audio generation crashes and many tests fail with FileNotFoundError.
- Redirected output needs `PYTHONUNBUFFERED=1`; `run_pipeline.py` prints timestamped `[time] [archetype] +elapsed ▶/✔/✘ stage` lines.
- Story generation makes one AI call per candidate and skips the cache for multi-candidate runs (batched JSON replies were truncated mid-JSON).
- Content QA (`pipeline/content_qa.py`) fails videos with the wrong fruit, wrong character colour, clipped captions or a frozen scene; a failure exits non-zero.
- Six videos cannot render in parallel on the shared procedural bed: `get_visual_clips` writes `surreal_visual_bed_<run_id>.mp4` per run now. If you ever see `Error splitting the input into NAL units` / `Cannot determine format of input 0:0 after EOF` and a **0-byte mp4**, a run is reading a bed another run is still writing — check the path is still run-unique.
- Each fruit archetype has its OWN beat bank (`FRUIT_ARCHETYPE_BANKS` in `pipeline/dynamic_story_generator.py`), keyed by archetype name. Do not reintroduce one shared `fruit_animated` bank: `_build_beats()` picks per stage at random, so a mixed bank makes an "Apple Gym" story narrate a pineapple and fail `text_fruit_match`.
- For every Sideplot script, package, video, caption, cover, or metadata task, read and follow [`docs/SIDEPLOT_STYLE.md`](docs/SIDEPLOT_STYLE.md). This is the durable channel brief for all sessions and agents.
- Never run `rm -rf`/delete tracked files or touch `Content/Final Videos` finished runs without explicit user approval. Do not run git reset/checkout/stash/commit; the working tree holds many uncommitted changes.

<!-- BEGIN WEFT MANAGED BLOCK -->
# Waymark Core Guidelines
- To explore code, run `cairn waymark context "<query>"` (or `cairn waymark search "<query>"`) in the shell before Grep, Glob, `rg`, `find` or reading whole files (Grep only for an exact string it misses, including in subagents); then Read just the lines you need with offset and limit.
- Checkpoints are saved automatically; only run `cairn waymark task start <title>` to name a long task.
- Before Grep, Glob, grep, rg or find in Bash, or a whole-file Read of a large file, search Waymark with `cairn waymark search "<term>"` or `cairn waymark context "<question>"`. If it misses or returns bad output, file it with `cairn waymark feedback --kind miss|bad_output|error "<what went wrong>"` (add `--session "<key>"` if you have one), then use Grep, Glob or Bash search for the exact string, or Read the part you need with offset and limit.
<!-- END WEFT MANAGED BLOCK -->
- Save every new finished video in its own folder directly under its channel in `C:/Yt_Videos/`. Use `C:/Yt_Videos/Sideplot/Video_N/` for Sideplot, with the next unused number, and `C:/Yt_Videos/ClipNova/<video_folder>/` for ClipNova. Each export contains only `master.mp4`, `cover.jpg`, and `metadata.txt`. Keep previews, captions, reports, and other working files in the work directories. Leave existing finished videos in place.
