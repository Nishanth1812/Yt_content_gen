# Sideplot 2.0 foundation — operator note

`SIDEPLOT_MODE` controls only the additive Phase 1 foundation in
`src/intelligence/workflows/foundation.py`. It does **not** change the existing
Sideplot generation, rendering, scheduling or publishing path.

- `SIDEPLOT_MODE=legacy` (default, also the fallback for any missing or
  unexpected value): the foundation is skipped. No agent is constructed, no
  model is called, and no checkpoint is written. This is the production-safe
  setting.
- `SIDEPLOT_MODE=agentic` (explicit opt-in): enables the isolated four-step
  foundation workflow (prepare → research → strategy → finalize) against
  injected models. The public runner and the workflow builder both refuse to
  build any agent outside this mode.

**Rollback:** remove the variable or set it back to `legacy`. Nothing in the
legacy pipeline is switched over, so rollback needs no state migration; an
existing agentic run keeps its checkpoint under the run's checkpoint root and
is simply not resumed while in legacy mode.

**Limits to know:** tool file access is confined to the application-owned
`ToolScope` roots; the model cannot choose a root or pass an absolute path.
Each reserved model call is charged once against a shared, persisted budget,
and a corrupt checkpoint or exhausted budget fails closed rather than
re-running billed steps. Per-agent deadlines are enforced at the provider
transport, including streamed responses; the shared elapsed-time budget is an
additional run-level ceiling.

## Operator sequence (agentic, opt-in)

The wired flow is research → approved script → local export → operator QA
approval → publish preflight. Run each step as its own CLI from the repository
root. Provider calls, uploads and exports are **not** performed in this note.

1. **Create the hash-bound approved-script handoff** (provider-backed; not run
   here). `--agentic` opts in without exporting `SIDEPLOT_MODE`;
   `--production-id` is required in agentic mode.

   ```powershell
   .venv-impl/Scripts/python.exe -m intelligence --agentic --production-id <id>
   ```

   This drives the opt-in research → strategy → script workflow and writes a
   hash-bound `script.txt` plus `approval.json` handoff (or a skipped result).

2. **Build and export through the existing pipeline**, consuming that exact
   handoff. It verifies approval status, production ID and the exact narration
   hash before the unchanged builder runs. `--publish` means local export only
   into the next `Video_N` folder (`master.mp4`, `cover.jpg`, `metadata.txt`);
   it does **not** upload to YouTube.

   ```powershell
   .venv-impl/Scripts/python.exe -m pipeline.sideplot --approved-script <handoff>
   ```

3. **Issue the quality approval from operator-supplied review artifacts.**
   Supply a real `QaReport` JSON plus a measured deterministic gate JSON
   (gate name → pass/waived/fail); the CLI never upgrades a held or failed
   review. A `waived` gate is accepted only when the same `QaReport` explicitly
   records that gate's user-approved waiver (`gate_waivers` with a non-empty
   `reason` and `authorization`); an unmeasured gate without such a record still
   holds. The waiver is copied into the hash-bound approval's `waivers` field.
   The CLI binds the exact SHA-256 of `master.mp4`, `cover.jpg` and
   `metadata.txt`, and writes the approval outside the finished upload folder
   (a work path).

   ```powershell
   .venv-impl/Scripts/python.exe -m intelligence.quality_approval_cli <Video_N> --qa-report <qa_report.json> --gates <gates.json> --approval <work-path>/quality.json
   ```

4. **Dry-run publish preflight.** It verifies the approval is bound to the
   exact `master.mp4`, `cover.jpg` and `metadata.txt` hashes, then hands the
   folder to the unchanged, locked and idempotent
   `sideplot_youtube_schedule.schedule_video`. No token or network is touched.

   ```powershell
   .venv-impl/Scripts/python.exe -m backend.sideplot_agentic_publish <Video_N> --work-report <build_report.json> --quality-approval <work-path>/quality.json
   ```

   Actual upload is deliberately not demonstrated or run. It requires all
   three gates together — `--execute`, `SIDEPLOT_MODE=agentic` and
   `SIDEPLOT_AGENTIC_PUBLISH_ENABLED=1`; if any is absent the bridge refuses
   before calling the uploader. After verifying the approval and dry run,
   supply an explicit publish time before the one-run command:

   ```powershell
   $env:SIDEPLOT_MODE = "agentic"
   $env:SIDEPLOT_AGENTIC_PUBLISH_ENABLED = "1"
   .venv-impl/Scripts/python.exe -m backend.sideplot_agentic_publish <Video_N> --work-report <build_report.json> --quality-approval <work-path>/quality.json --publish-at <RFC3339-time-with-offset> --execute
   ```

   Roll back by leaving the kill switch unset (`0`) — no state migration.

## Phase 2 research job

Run a source-backed research pass with the existing read-only YouTube
authorization:

```powershell
.venv-impl/Scripts/python.exe -m intelligence.workflows.research --query "your topic"
```

Repeat `--query` for additional searches. The command never starts OAuth; if
the existing read-only authorization is unavailable, it writes a skipped
report. Reports and the SQLite research cache go under `~/SideplotResearch`
unless `--output` and `--cache` are supplied. Existing completed publication
IDs and the local analytics report are read for public metric snapshots; absent
metrics remain missing, and public snapshots contain no retention or watch-time
claims. The job does not render or publish videos. No Windows scheduled task is
installed; the command can be called by an operator-managed daily schedule.

## Phase 3 approved script handoff

`intelligence.services.editorial.run_editorial_workflow` accepts a validated
`ContentBrief`, its `ResearchDossier`, an injected script model and an explicit
`ToolScope`. It applies the script-agent deadline, evidence and repetition
gates, the two-revision limit and the shared budget, then writes a new
hash-bound `script.txt` plus `approval.json`. `NO_VIABLE_OPPORTUNITY` returns a
skipped result without constructing or calling the script agent.

Steps 1–2 of the operator sequence above show the
`-m intelligence --agentic --production-id <id>` CLI that writes the handoff and
the `--approved-script` build/export (with `--publish` meaning local export
only, never a YouTube upload). The builder verifies approval status, production
ID and the exact narration hash. The regular `--script` and `--package` options
retain their existing behavior.

## Remotion preview foundation

The separate `remotion/` package is pinned at Remotion 4.0.547 and contains a
fixed JSON-driven vertical composition. Scenes, frame-timed captions, audio
and images are data; generated TypeScript is not loaded. Run `npm ci`,
`npm run lint` and `npm run build` in that folder to check the package. It is
not connected to the production runner; FFmpeg remains the default and
rollback renderer. Do not use Remotion for production exports until license
eligibility and renderer isolation are verified.

## Phase 6 agentic publication bridge

Covered by step 4 of the operator sequence above.
`backend.sideplot_agentic_publish` is additive: it verifies the Phase 5
`quality_approval/v1` file against the exact SHA-256 of `master.mp4` (the
approval's `artifact_hashes` must contain that hash, under any name such as
`master`), then hands the folder to the unchanged
`sideplot_youtube_schedule.schedule_video`. Metadata checks, locked state,
duplicate protection, uncertainty recovery and the upload itself stay in that
scheduler; this bridge adds no uploader or state logic. Preflight is dry-run by
default — no token or network is touched and no environment variable is needed;
a missing, malformed, tampered or stale approval is refused before the
scheduler is called. The three execution gates, the deliberate decision not to
perform an upload here, and rollback are listed in the sequence. The legacy
scheduler CLI and `SIDEPLOT_MODE=legacy` are unchanged.
