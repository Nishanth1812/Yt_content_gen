# Roblox Story Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn one episode file into reviewed, schedulable Sideplot parts, and make this the only content type if the first results hold up.

**Architecture:** Move the working spike (`roblox/spike/`) into `pipeline/roblox/` (code) and `roblox/episodes/<slug>/` (content). Studio is driven through its MCP server and recorded in the background with `PrintWindow`. Publishing reuses the existing queue and scheduler, with a new `roblox` QA lane.

**Tech Stack:** Python 3.12 (`.venv-impl`), Luau, Roblox Studio MCP, edge-tts, ffmpeg, numpy, unittest/pytest.

**Spec:** the user's brief of 2026-12-24 (this conversation) and `docs/SIDEPLOT_STYLE.md`.

## Phase 0: results gate (decides whether to build Phases 2 and 3)

Videos under test: `Video_44` (part 1), `Video_45` (part 2). `Video_43` is the unsplit cut; do not upload it too.

- [x] Scheduled 2026-12-24: part 1 `KD3vfuxfY_I` for 25 Dec 18:30 IST, part 2 `Hhy4TLHpnb4` for 26 Dec 18:30 IST.
- [ ] Monday 28 Dec: first comparison (user's date). Views are live; average viewed lags by 2 to 3 days, so treat part 2 as early.
- [ ] User re-authorizes analytics: `.venv-impl/Scripts/python.exe -m backend.youtube_analytics --authorize`.
- [ ] On 28 Dec, and again seven days after part 2 goes live, compare views and `averageViewPercentage` with the channel baseline (median 79 views per upload, 13 Nov to 20 Dec 2026).

| Result for part 1 (proposed thresholds, user to confirm) | Decision |
|---|---|
| 1,000 views or more, or 70% average viewed | Go: build all phases, Roblox becomes the only lane |
| 200 to 999 views | One more episode with a different hook, then decide |
| Under 200 views and under 70% average viewed | Stop: format did not help; review before building |

Part 2 views divided by part 1 views says whether splitting works. Under 30%: publish single videos instead.

One video is a weak sample. Task 1 is cheap and makes episode 2 possible, so it may start before the results.

## Global Constraints

- Never take screen focus, send keystrokes or capture the desktop. Only the Studio window is read.
- Free tools only; ask before any paid API call or new dependency.
- Never publish or schedule without the user's approval of that video.
- 1080x1920, 30 fps. Each part 20 to 40 seconds. Loudness -14 LUFS within 0.5 LU, true peak at most -1 dBFS.
- Every description and caption says the story is fiction and made in Roblox Studio, not affiliated with Roblox.
- Narration never contains a call to action. Series label is "Part N of M" only.
- Exports are `C:/Yt_Videos/Sideplot/Video_N/` with exactly `master.mp4`, `cover.jpg`, `metadata.txt`. Never overwrite a folder.
- Tests live in `tests/pipeline/roblox/`, with no live Studio, network or TTS calls.

## Review Focus

- Studio closed or MCP off: one clear message within 60 s, nothing half-written.
- Capture misses frames because the PC is busy: the take fails above 2% missed or any gap over 6 frames.
- A shot waits for a word the narration never says: build fails before recording, not during it.
- A part break that leaves a part outside 20 to 40 s: build fails and prints both lengths.
- An upload whose outcome is unknown: stays `UNCERTAIN`; no retry (existing queue rule).

## File Structure

| Path | Responsibility | From |
|---|---|---|
| `pipeline/roblox/episode.py` | Load and validate `episode.json` | new |
| `pipeline/roblox/voice.py` | Narration and word timings | `roblox/spike/voice.py` |
| `pipeline/roblox/studio.py` | Studio MCP client: push scripts, play, stop | `spike/mcp.py`, `push.py`, `build.py` |
| `pipeline/roblox/record.py` | Window capture and frame-counter decode | `spike/rec.py`, `wincap.py` |
| `pipeline/roblox/sound.py` | Effects from cues | `spike/sfx.py` |
| `pipeline/roblox/export.py` | Split, label, loudness, cover, metadata | manual ffmpeg steps |
| `pipeline/roblox/__main__.py` | `python -m pipeline.roblox make <slug>` | new |
| `roblox/engine/{server,director}.luau` | Gym, cast, rig and camera helpers | `spike/server.luau`, `client.luau` |
| `roblox/episodes/<slug>/{episode.json,shots.luau}` | One story: lines, shots, cues, breaks, metadata | `voice.py` SHOTS, `client.luau` shots |

`build.py` (packing an `.rbxlx`) stays only as the way to create the place file once.

---

## Phase 1: repeatable episodes

### Task 1: Episode file and engine split

**Files:** Create `pipeline/roblox/{__init__,episode,voice,sound}.py`, `roblox/engine/{server,director}.luau`, `roblox/episodes/love-meter/{episode.json,shots.luau}`. Test `tests/pipeline/roblox/test_episode.py`, `test_sound.py`.

**Interfaces (produces):**
- `load_episode(folder: Path) -> Episode`; `Episode.shots: list[Shot(id: str, line: str, gap: float, cues: list[Cue])]`, `Episode.breaks: list[str]` (shot ids that start a part), `Episode.metadata: list[PartMeta(title, description, caption, question)]`.
- `Cue(effect: "heartbeat"|"ding"|"tick"|"buzz"|"whoosh", word: str | None, nth: int = 0, gap: float = 0.6)`.
- `narrate(episode, out_dir) -> list[Timing]` writing `narration.wav` and `timing.json` in today's format.
- `mix(episode, timing, narration: Path, out: Path) -> None`.
- `shots.luau` registers shots by the same `id`: `shot(id, view, act, shake)`.

Cues and breaks refer to shot ids, never shot numbers: inserting one shot must not move any effect.

- [ ] Write failing tests: `test_loads_love_meter` (25 shots, 2 parts), `test_cue_word_not_in_line_rejected`, `test_unknown_break_id_rejected`, `test_shots_luau_ids_match_episode`, `test_cues_follow_shot_when_one_is_inserted`, `test_part_length_outside_20_40_rejected` (run against timing).
- [ ] Run `.venv-impl/Scripts/python.exe -m pytest tests/pipeline/roblox -q`; expect import failures.
- [ ] Port the spike code into the files above; delete nothing in `roblox/spike/` until Task 3 passes.
- [ ] Run the tests; expect all to pass. Commit.

### Task 2: Voice engine decision

The venv's edge-tts 7.2.7 gets HTTP 403; 7.4.2 works.

- [ ] Ask the user to approve upgrading `edge-tts` (also used by `pipeline/audio_generator.py`).
- [ ] Upgrade, pin it in the requirements file, run `tests/test_audio_provider_integration.py`; expect pass. Commit.
- [ ] Keep `en-US-AndrewNeural` at `+18%` for every episode, per the one-narrator rule.

### Task 3: One command from episode to exports

**Files:** Create `pipeline/roblox/{studio,record,export,__main__}.py`. Test `test_record.py`, `test_export.py`, `test_studio.py`.

**Interfaces:**
- Consumes: Task 1.
- `studio.Studio().push(server: str, client: str)`, `.play()`, `.stop()`; raises `StudioUnavailable`.
- `record.take(timing, out: Path, grab: Callable[[], ndarray]) -> TakeStats(captured: int, total: int, longest_gap: int)`; raises `BadTake`.
- `export.export_parts(episode, timing, take: Path, mix: Path, root: Path) -> list[Path]`.

- [ ] Tests with fake frames and a fake MCP process: `test_counter_decodes_0_to_4095`, `test_take_fails_over_2_percent_missed`, `test_take_fails_on_gap_over_6`, `test_studio_unavailable_when_no_studios`, `test_existing_video_folder_never_overwritten`, `test_part_has_label_and_three_files`.
- [ ] Implement; export uses two-pass `loudnorm` so no manual gain step is needed.
- [ ] Manual check with Studio open and MCP on: `python -m pipeline.roblox make love-meter` produces two folders without taking focus. Commit, then remove `roblox/spike/`.

---

## Phase 2: publishing (after a "go")

### Task 4: `roblox` QA lane

**Why:** the current checks fit the noir format. On `Video_44` and `45` they block on hook over 8 words, hook ending at 3.03 s (limit 3.0), length over 30 s, and a caption-edge heuristic that its own message says bright scenes can trigger.

**Files:** Modify `pipeline/qa/gates.py` (`gates_for_lane`), `pipeline/qa/production_qa.py`, `pipeline/content_qa.py`. Create `pipeline/roblox/qa.py`. Test `tests/pipeline/roblox/test_qa.py`.

**Done on 24 Dec:** `pipeline/roblox/qa.py` (`python -m pipeline.roblox.qa <run_dir> --waive <check>`) runs the Sideplot checks with named format waivers, tested in `tests/pipeline/roblox/test_qa.py`. The first two parts used it. This task replaces the waivers with real limits.

**Also fix the captions:** measured on the first parts they reach y=1459 and x=999; the channel's safe area is above 1250 and left of 900. Move them up and narrow them in `director.luau`.

**Interfaces (produces):** `qa.check_part(run_dir: Path) -> QaReport`, writing `qa_report.json` that satisfies both `require_publishable` and `verify_reviewed_master` (`status`, `master_sha256`, `production_qa`).

Lane limits: length 20 to 40 s; spoken hook at most 16 words ending by 3.5 s; caption safe area from the known layout (centre 66% of height) instead of pixel guessing. Black frames, freezes, loudness, rights and fiction ledger stay as they are.

- [ ] Tests: `test_roblox_lane_accepts_love_meter_limits`, `test_sideplot_limits_unchanged`, `test_report_accepted_by_verify_reviewed_master`, `test_black_frame_still_blocks`, `test_missing_licence_still_blocks`.
- [ ] Implement, run the tests and `tests/test_content_qa.py`; expect pass. Commit.

### Task 5: Scheduling

**Files:** Modify `pipeline/roblox/__main__.py`. Test `test_schedule.py`.

**Interfaces:** `python -m pipeline.roblox schedule <slug> [--execute]`, calling `backend.sideplot_youtube_schedule` once per part in order, so parts take consecutive free 18:30 IST slots. Dry run by default.

- [ ] Tests: `test_parts_scheduled_in_order_on_consecutive_days`, `test_dry_run_uploads_nothing`, `test_stops_after_first_uncertain_upload`.
- [ ] Implement, run, commit. Before the first `--execute`, check `python -m backend.publish_cli status`: it lists old `shorts` jobs still `QUEUED` with dates from 18 to 23 Dec, which a worker could pick up.

---

## Phase 3: Roblox becomes the only lane (after a "go")

### Task 6: Story bank and channel rules

- [ ] Rewrite `docs/SIDEPLOT_STYLE.md` for the new format: line 1 is something happening to the narrator now; the town rule by line 4; narrator named and worst placed; family, crush or bully stakes; a choice or weakness flips it; last line is a joke or twist.
- [ ] Keep ten outlines in `roblox/episodes/IDEAS.md`; the user picks. No unattended story generation.
- [ ] Add `test_episode.py::test_first_line_is_at_most_16_words`.
- [ ] Update `AGENTS.md`; turn off scheduled noir generation. Leave the noir code in place until four Roblox episodes have published.

### Task 7: Results report

**Files:** Create `pipeline/roblox/results.py`. Test `test_results.py`.

**Interfaces:** `results.summarise(report: dict, video_ids: dict[str, str]) -> list[Row(episode, part, views, avg_percent, part2_ratio)]` over the existing analytics JSON.

- [ ] Tests: `test_ratio_of_part2_to_part1`, `test_missing_video_is_reported_not_zero`.
- [ ] Implement, run, commit. Review after every fourth episode.

## Cost of one episode

Story and shots are the work. Recording takes about 4 minutes per take (quarter speed), and the first episode needed four takes. Studio must be open with MCP on.
