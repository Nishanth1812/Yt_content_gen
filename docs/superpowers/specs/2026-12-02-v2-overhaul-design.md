# V2.0 overhaul design

## Intent and why

Harden the existing Shorts pipeline in shippable increments: static audits found two blockers and 63 other defects spanning output safety, recovery, delivery, story and editing. Sideplot and ClipNova both receive full updates; fruit/PlotFlicks and brief receive applicable shared fixes. Audit findings are targeted observations, not an exhaustive proof of other paths.

## Goals, non-goals and anti-goals

Deliver verifiable media and reports, resumable runs, controlled publishing, faithful stories and predictable editing. Keep current entry points and channel policies while migrating. Non-goals: a new product, wholesale rewrite, automatic claims of factual truth, or removing unproven dead code. V2 fails even with green tests if QA fails open, an upload duplicates, a zero-byte or raw-source video is called finished, a stale report approves changed bytes, or either principal lane cannot actually operate.

## Constraints and approach

Owner runs Windows with `.venv-impl`; this Linux sandbox lacks that environment and ffmpeg. Linux CI must use portable configuration and skip explicitly marked heavy media tests. The owner alone commits and tags; agents never commit, reset, stash or delete tracked files. Preserve per-archetype `FRUIT_ARCHETYPE_BANKS`, run-unique surreal beds, wrong-fruit/colour/caption/frozen checks and finished exports under `C:/Yt_Videos/<Channel>/`, containing only `master.mp4`, `cover.jpg`, `metadata.txt`. Apply `docs/SIDEPLOT_STYLE.md` to Sideplot work. Do not touch existing finished runs without approval.

**A, staged in-place hardening: chosen.** Existing CLIs remain adapters; migrate one boundary and lane at a time with compatibility tests. This controls risk and keeps each phase shippable. **B, parallel `v2/` package:** easier isolation but duplicates live behavior and creates divergence and migration burden. **C, full rewrite:** clean slate but delays usable safety fixes and risks losing established channel and regression behavior. Neither meets staged delivery as well.

## Phase plan

Each phase ends in a reviewed, shippable state; rollback means owner reverts that phase's changes while retaining existing runs and queue data, never an agent reset or deletion. Stage database/schema migrations with backups and compatibility readers; rollback must stop workers and preserve newer data rather than silently downgrade it. File lists are boundaries, with focused tests and documentation for each named area; implementation planning must assign each shared file to exactly one worker at a time. At most three parallel agents, medium effort except high for P3/P5.

### P0 — safety net

Scope: portable root configuration, offline Linux CI, dependency extras/lock support, baseline contracts and owner-run Windows baseline; record environment and observed failures. IDs: ARC-06, ARC-08, ARC-11, ARC-12. Files: `core/config.py`, `pyproject.toml`, `uv.lock`, `.github/workflows/`, `tests/`, setup docs. Parallel: CI/tests and dependency/config work on distinct files; integrate serially. Exit: clean Linux install and deterministic suite run without Windows paths or ffmpeg; heavy skips reported; owner records a real Windows baseline run and outputs. Rollback: restore prior configuration with explicit root still documented. Agents: 2–3 medium.

### P1 — stop wrong output

Scope: required QA fail-closed, exact deliverable/hash and final atomic report; gate queue and upload independently; validate every ClipNova clip, completion and probe; raise on render/audio failures, enforce subprocess deadlines and capture stderr; pause and remote privacy/schedule verification. IDs: QA-01–14, EDT-02, EDT-04–06, EDT-11, ARC-02, SCH-03–05. Files: `run_pipeline.py`, `pipeline/content_qa.py`, `pipeline/quality_validator.py`, `pipeline/visual_quality.py`, `pipeline/qa/`, `pipeline/audio/qa.py`, `pipeline/audio/aligner.py`, `pipeline/sideplot_runner.py`, `pipeline/clipnova/{runner,qa,render,voiceover,thumbnail}.py`, `pipeline/advanced_visual_assembler.py`, `pipeline/visual_assembler.py`, `backend/{scheduler,sideplot_youtube_schedule,youtube_uploader}.py`, focused tests. Parallel: split QA, ClipNova/render, publishing files; serialize integration in shared runner. Exit: injected checker/probe/render/timeout failures yield failure and no delivery; reports match exact bytes and final gates; all clips checked; pause and invalid remote status block success. Rollback: restore previous code only with delivery disabled until equivalent gates are restored. Agents: 3 medium.

### P2 — run-state core

Scope: one typed, versioned lane-discriminated manifest; explicit legacy adapters/migrations, durable stage-start attempts, atomic completions, input fingerprints and artifact hashes, downstream invalidation, common executor/events; migrate all four lanes incrementally. IDs: ARC-01, ARC-03–05, ARC-07, ARC-09–10. Files: `pipeline/artifacts.py`, `pipeline/run_state.py`, new shared stage/state helpers under `pipeline/`, `run_pipeline.py`, `pipeline/{sideplot_runner,brief_runner}.py`, `pipeline/clipnova/runner.py`, tests. Parallel: state contracts versus lane adapters on distinct files; sequence shared integration. Exit: crash/restart, version rejection/migration, changed config and corrupt artifact tests pass for each lane; legacy CLIs remain usable. Rollback: retain manifest backups and reject incompatible newer state; no silent reuse. Agents: 3 medium.

### P3 — publishing

Scope: transactional SQLite queue, channel-scoped stable content/approval identity, atomic claims and persisted intent, remote ID saved immediately, separately tracked thumbnail, uncertainty and operator reconciliation without blind retries; UTC instants, named-zone/DST policy, bounded safe retry classification, capacity and per-channel quota. Preserve explicit Sideplot review and production/upload separation. IDs: SCH-01–02, SCH-06–14. Files: `backend/{queue_manager,scheduler,youtube_uploader,sideplot_youtube_schedule}.py`, new backend queue/state helpers, tests and operator docs. Parallel: database contract and scheduling policy on separate files; uploader adapter after contract; serialize integration. Exit: multiprocess claims and crash injection never auto-duplicate; ambiguous results stay uncertain, known IDs survive logging/thumbnail failure; DST, pause, quota, capacity and retries tested; legacy queue migration backed up and reconciled. Rollback: stop workers, retain SQLite and migration backup, prohibit replay until reconciled. Agents: 2–3 high.

### P4 — story pipeline

Scope: honor provider, record actual attempts and errors; typed shared brief and visible fallbacks; cache all prompt inputs and novelty context; bind metadata to script; semantic claim/topic review, sourced factual claims and explicit fiction, honest uncalibrated scores, measured first-two-seconds gate, seeded variant history. Preserve supplied author content and fruit banks. IDs: STY-01–11. Files: `pipeline/{story_engine,dynamic_story_generator,trend_alignment,title_ctr,metadata_generator,sideplot_story_workflow,sideplot_planner}.py`, `core/gemini_client.py`, `run_pipeline.py`, focused tests. Parallel: provider/cache, validation/metadata, seeds on separate files; integrate runner serially. Exit: mocked provider/novelty/fallback contracts pass, changed script invalidates metadata, unsupported claims require review, timing uses measured evidence, identical seeds reproduce beats and avoid batch duplicates. Rollback: preserve provenance and invalidate incompatible caches. Agents: 3 medium.

### P5 — editing

Scope: immutable timeline in one timebase feeding one FFmpeg renderer across lanes, with source in/out, explicit holds and audio/caption intervals; migrate existing paths behind adapters after parity. Align ClipNova highlight audio, reject or explicitly plan narration overrun, implement ducking and final audio validation, safe fonts and overflow, unique thumbnail temporary files, remove invisible work and unrelated ffmpeg dependency, bound static tails. IDs: EDT-01, EDT-03, EDT-07–10, EDT-12–13. Files: `pipeline/render/`, `pipeline/{clipnova,sideplot_render,sideplot_timeline,sideplot_audio}.py` or corresponding directories, `pipeline/clipnova/{render,voiceover,thumbnail}.py`, shared audio helpers and tests. Parallel: timeline contract, ClipNova audio, typography/thumbnail on separate files; renderer integration serial. Exit: command/timeline golden tests and real synthetic smoke prove correct nonzero source offset, intact narration, ducking, safe text, bounded holds and valid outputs for each lane. Rollback: retain proven legacy adapters until parity; never substitute source footage on failure. Agents: 3 high.

### P6 — release

Scope: operator docs, migration and recovery guide, support matrix, owner verification and owner-applied v2.0 tag. ID: ARC-13. Files: `README.md`, `docs/`, release tests/config as needed. Parallel: docs and independent acceptance checks, disjoint files. Exit: all prior gates green, Windows owner baseline repeated for Sideplot and ClipNova, regression protections and export layout verified; owner reviews migration and tags. Rollback: owner retains prior release and documented recovery procedure. Agents: 2 medium.

## Finding traceability

| Phase | Complete finding IDs |
|---|---|
| P0 | ARC-06, ARC-08, ARC-11, ARC-12 |
| P1 | QA-01, QA-02, QA-03, QA-04, QA-05, QA-06, QA-07, QA-08, QA-09, QA-10, QA-11, QA-12, QA-13, QA-14; EDT-02, EDT-04, EDT-05, EDT-06, EDT-11; ARC-02; SCH-03, SCH-04, SCH-05 |
| P2 | ARC-01, ARC-03, ARC-04, ARC-05, ARC-07, ARC-09, ARC-10 |
| P3 | SCH-01, SCH-02, SCH-06, SCH-07, SCH-08, SCH-09, SCH-10, SCH-11, SCH-12, SCH-13, SCH-14 |
| P4 | STY-01, STY-02, STY-03, STY-04, STY-05, STY-06, STY-07, STY-08, STY-09, STY-10, STY-11 |
| P5 | EDT-01, EDT-03, EDT-07, EDT-08, EDT-09, EDT-10, EDT-12, EDT-13 |
| P6 | ARC-13 |

All 65 IDs assigned; none deliberately deferred. Some fixes require later cross-phase integration; the earliest phase must still enforce its exit gate.

## Target module layout

Keep existing entry points and evolve current `pipeline/` and `backend/` boundaries in place: shared orchestration/state/config with lane-specific stage definitions for PlotFlicks, Sideplot, ClipNova and brief; provider interfaces and media primitives; shared timeline/renderer and QA policy; delivery adapters and transactional publishing. This realizes the architecture audit's `app/cli`, orchestration, state, config, lanes, providers, media and delivery responsibilities without requiring a new `app/` tree or parallel package. No module is presumed dead.

## Testing strategy

Fast unit tests cover policies, failures, timestamps and deterministic decisions. Offline contract tests exercise CLI, provider boundaries, queue transitions and each lane's stage interfaces. Golden files cover versioned manifests, migrations, timeline and FFmpeg command construction; avoid brittle pixel equivalence. Mark tests `unit`, `contract`, `golden`, `media`, `windows`, `network`; CI runs deterministic offline tests, reports skips and runs a small synthetic ffmpeg smoke when available; heavy media and network are opt-in. Real media tests probe decoded audio/video and injected crash boundaries; owner performs Windows baseline and release runs. No test-only render is publishable.

## Risks and mitigations

Remote upload acceptance can be ambiguous: persist intent/ID and require reconciliation. Legacy state may be incompatible: backup, validate and reject unsupported versions. Shared-file contention can lose work: file ownership and serial integration. A common renderer can alter channel style: lane parity fixtures and gradual adapter migration. Semantic or visual checks cannot prove truth or creative quality: measured evidence plus human review. Static audits are partial: investigate affected call paths during implementation without claiming unaudited coverage.

## Open questions for the owner

1. What IANA timezone and DST ambiguity policy should scheduling use? Default: explicit per-channel zone; reject ambiguous/nonexistent local times until resolved.
2. Who resolves uncertain uploads, and what evidence authorizes retry? Default: owner verifies YouTube state and explicitly records reconciliation before retry.
3. What evidence standard applies to factual claims? Default: claim-to-source records and owner editorial approval before publication.
4. For narration exceeding an edit, should duration extend? Default: fail for editorial decision; allow only explicitly planned extension within platform limits.
