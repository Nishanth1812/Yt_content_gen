# Sideplot 2.0 — Autonomous Agentic Content Studio

**Canonical implementation plan | Agno + Remotion | Brownfield, additive upgrade**
**Document status:** Canonical plan and repository audit from **2026-11-25**; additive implementation is underway. Verified phase progress is recorded in §0. The legacy generation and publishing defaults remain unchanged.
**Primary constraint:** No new user sign-ins, accounts, OAuth consent flows, credentials, paid services or manual research as a prerequisite to normal operation.
**Scope:** Improve the existing Sideplot pipeline while preserving its working production and publishing capabilities. The existing generation path remains the default; all new work is additive and opt-in until a phase acceptance gate is passed.

---

## 0. Audit provenance and document status

- This file is the **canonical** Sideplot 2.0 plan. The former many-role design (separate researcher, critic and analyst roles with their own catalog rows, diagrams and acceptance criteria) has been consolidated into exactly six agents in place. There is no competing 2.0 specification in `docs/`; `docs/SIDEPLOT_PIPELINE_PLAN.md`, `docs/SIDEPLOT_PIPELINE_GAPS.md`, `docs/SIDEPLOT_PIPELINE_AUDIT.md`, `docs/sideplot-workflow.md` and `docs/SIDEPLOT_STYLE.md` describe the current pipeline and channel brief, not the agentic target.
- **Tooling note:** Cairn Waymark is unavailable in this environment (`cairn waymark …` → `cairn: unknown command "waymark"`). Exploration used `cairn context` plus targeted file reads and searches. All inventory claims below were read from source; none were inferred from a running process.
- **Verification performed:** `AGENTS.md`, `docs/SIDEPLOT_STYLE.md`, `PIPELINE.md`, `pyproject.toml`, `.env.example`, and source/test files under `backend/`, `core/`, `pipeline/` and `tests/`. Official Agno and Remotion documentation was fetched on 2026-11-25 (see §22).
- **Not performed:** no tests were run, no code executed, no capability probe against live provider tokens, no license eligibility check, no git operation. Integration state that depends on live credentials is explicitly marked **unverified**, not assumed.
- This section is the plan's progress record. A separate progress document does not exist and was not created. Phase completion must be recorded here (with dates, commands, results and unresolved limitations) only when independently verified.

### User decision — 2026-11-25 (explicit; recorded in §0)

> **Superseded in part** by the latest explicit order below: only the **"keep Phase 1 gated"** decision is superseded, and only as to build sequencing. The unmeasured-baseline and unchanged-workflow decisions remain in force.

The user has explicitly decided to **leave the Sideplot dry-run baseline unmeasured** and to **keep Phase 1 gated**. Concretely:

- Do **not** run a Sideplot dry-run and do **not** incur model, TTS or other billable-provider charges to produce one. The dry-run baseline stays **unmeasured by decision**, not by omission; no later phase may treat it as measured or backfill it without a new explicit decision.
- Keep the **existing video generation workflow unchanged**: the legacy/default path (script → audio → assets → FFmpeg render → QA → package → publish) remains the sole executable path, with no active opt-in mode flag, dispatch or rendering-backend switch. This **legacy-workflow invariant is preserved**.
- **Phase 1 must not start** while the required measurements (dry-run quality/cost/time/failures/resources) remain unmeasured **and** the §18 "add opt-in flags and rollback" plan mismatch remains unresolved. Both were unresolved when this was written; **this gating decision is now superseded by the latest order below** as to sequencing only — the measurements remain unmeasured and the no-charge/no-probe boundary is unchanged.

This is a deliberate scope decision, not a deferral that has been satisfied: **Phase 0 is not acceptance-passed.**

### Superseding user decision — 2026-11-25 (latest explicit order; recorded in §0)

The user's latest explicit order — "use multiple subagents and properly build the entire thing" — supersedes the earlier **"keep Phase 1 gated"** decision above, as to build sequencing only. Concretely:

- **Implementation may now proceed in dependency order** (Phase 0 → 1 → 2 → …), with multiple subagents building the phases. This is an **explicit exception to the original Phase 0 acceptance gate** — it is **not** a claim that the baseline measurement passed or that Phase 0 is acceptance-passed.
- The dry-run baseline **remains unmeasured by the user's prior decision**. Nothing in this order measures it, treats it as measured, or backfills it; doing so still requires a new explicit decision.
- **No provider charges and no live probes are authorized.** The Phase 0 safety boundary is unchanged: no dry-run, no model/TTS or other billable-provider calls, no live token/scope/quota probe, no license purchase or account creation. Unmeasured metrics stay unmeasured and unverified items stay unverified.
- The **legacy/default generation workflow remains unchanged and remains the default**. Any opt-in mode implemented in Phase 1 is inactive by default and does not change the production path without an explicit, accepted opt-in. The exception concerns build sequencing only, not the production/default path.

This is a scope/sequencing exception, not a passing gate: **Phase 0 is still not acceptance-passed** and the unmeasured metrics stay unmeasured.

### Phase 0 implementation audit — 2026-11-25 (status: audit documented; NOT acceptance-passed)

**Unchanged-workflow invariant.** No application source file, dependency, test, pipeline default, CLI default, provider configuration, scheduler state, token, finished export or published record was modified. There is no Phase 0 code rollback to perform; rollback is a no-op. The legacy generation path remains the sole default and the only executable path. No login, OAuth consent, account creation, token read, publish/schedule action, video render, dependency install or billable provider call was performed.

**Commands and reads used (all local; read-only except this §0 edit).** `cairn context "<query>"` (`cairn waymark` is unavailable in this install — see tooling note above); `Get-Content pyproject.toml`, `.env.example`; `Select-String` over `uv.lock`, `pipeline/sideplot.py`, `pipeline/artifacts.py`, `backend/youtube_analytics.py`, `pipeline/sideplot_feedback.py`; `Test-Path` over every source path listed in §2.1; `.venv-impl/Scripts/python.exe -c "import importlib.util …"`; `node --version` / `npm --version`; `ffmpeg`/`ffprobe` resolution with the `AGENTS.md` PATH prefix; read-only Python JSON inspection of `~/.sideplot_youtube_schedule_state.json` and `~/SideplotAnalytics/sideplot_report.json` (no token or secret file opened); `Get-ChildItem`/regex counts on `output/logs/*.log`; inspection of `output/sideplot_camera19/package.json` (a Sideplot script package, **not** an npm manifest).

**§2 inventory confirmed against runtime.** Statuses are explicit: **available** = present locally; **unavailable** = absent from code/deps; **unverified** = presence cannot be established without a prohibited live/probe/purchase action.

| Item | Status | Concrete evidence |
|---|---|---|
| Python app, `run_pipeline.py`, Sideplot CLI (`--script`/`--package`, `--dry-run`, `--publish`, `--output-root`, `--fiction`/`--factual`), `STAGES`, runner, build/planner/package/contract modules | **available** | All `Test-Path` OK; `STAGES = ("trends","scripts","audio","assets","render","qa","package")` at `pipeline/artifacts.py:20`; CLI flags at `pipeline/sideplot.py:57-106` |
| FFmpeg/FFprobe render, encoding, effects, assembler, QA gates | **available** (code + binaries) | All paths resolve under `pipeline/render/`, `pipeline/qa/`, plus `pipeline/content_qa.py`, `visual_quality.py`, `quality_validator.py`; `ffmpeg.exe` and `ffprobe.exe` resolve with the documented PATH prefix |
| Scheduler/uploader/queue/auth modules (incl. Instagram parsing only) | **available** (code) | `backend/sideplot_youtube_schedule.py`, `youtube_uploader.py`, `queue_manager.py`, `scheduler.py`, `clipnova_youtube_schedule.py`, `core/api_keys.py`, `core/model_config.py`, `core/config.py` all resolve; live grants **unverified** |
| Analytics adapter + read-only feedback | **available** (code + local data) | `SCOPES`, `TOKEN_PATH`, `PLANNING_REPORT_PATH` at `backend/youtube_analytics.py:15-23`; local report has 52 videos and 8 refreshed retention curves; live scopes/quota **unverified** |
| Python 3.11 environment; `pydantic` | **available** | `pyproject.toml` requires `>=3.11`; `importlib.util.find_spec("pydantic")` true; `uv.lock` has pydantic transitively, but it is **not** an explicit `pyproject.toml` dependency (§2.2 confirmed) |
| `agno` | **unavailable** | `find_spec("agno")` false; absent from `pyproject.toml` and `uv.lock` |
| Remotion / React / TypeScript project | **unavailable** | `find_spec("remotion")` and `find_spec("react")` false; no Remotion/npm manifest in the checkout — the only `package.json` files found are vendored Gradio frontends and two Sideplot script packages (`output/sideplot_camera19/…/package.json` is story JSON, not npm) |
| Node / npm runtime | **available** | `v24.11.1` / `11.6.1` |
| Remotion license eligibility | **unverified** | Would require package install and possibly account/license/purchase — prohibited in Phase 0; investigation stopped here |
| Instagram publisher, Google Trends/Reddit/competitor adapters, SQL/Redis/Kafka/K8s | **unavailable** | Absent from source/deps, consistent with §2.2 |
| Live token grants, API quotas, provider key availability | **unverified** | No capability probe, token inspection or authorized API call was made |

**Publication records and local planning report (inspected, not modified).** `~/.sideplot_youtube_schedule_state.json` holds 13 `completed` records with `video_id`, `master_sha256`, `folder`, `channel`, `thumbnail`, `requested_at`, `uploaded_at`, `publish_at` and `events`. Only **3 of 13** IDs appear in `~/SideplotAnalytics/sideplot_report.json` (`asOfDate 2026-11-24`, channel `Sideplot` / `UCVNwqFSbPsk8uv2KEraspIQ`, 52 videos). The last ten by `publish_at` are Video_27, 25, 28, 39, 34, 40, 41, 42, 43, 44 (2026-11-22 → 2026-12-01); **8 of 10 have no report record**. The two that match (Video_27, Video_28) show `ageDaysAtAsOf` 2 and 0 with `views=0`, `averageViewDuration=0`, `averageViewPercentage=0`, `engagedViews=0`, and no retention curves. The same ordering by `uploaded_at` leaves 7 of 10 unmatched. Report `retentionRefresh` says `refreshedAt 2026-11-25`, 8 requested / 8 with curves, selected from videos published 28–365 days before snapshot with ≥500 lifetime views — private retention data exists for an *older* cohort, but this is historical evidence, not a live probe.

**Missing items recorded (not synthesized).** No QA score/evidence, cost, duration, failure count, creative attributes, hook type, format/experiment ID or creative metadata in any publication record; no per-video snapshot history (only lifetime totals to `asOfDate`); no age-matched comparator cohort for the last ten; no Sideplot dry-run manifest, report or timing log in the workspace; no Remotion license record. The report itself states lifetime totals to the snapshot date are **not** first-seven-day figures and does not rank videos or imply causes, so the "last ten underperformed" claim remains a hypothesis: at comparable ages the data is mostly missing, and the two zero-valued rows are age 0–2 days, not evidence of hook or editing failure.

**Baseline — measured (safe, historical/local only).** Outcome-quality proxy for the last ten: 8/10 metrics **missing** from the local report; 2/10 zero-valued lifetime snapshots at age 0–2 days with no curves. Retention coverage: 8/52 report videos have refreshed curves (older, ≥500-view cohort). Historical *general* pipeline logs in `output/logs/` (19 files, 2026-10-16 → 2026-10-28) contain 62 `done in Ns` stage timings and 404 warning/failure lines (rate limits, unparseable provider JSON, template fallback). These are PlotFlicks fruit-lane runs, **not** Sideplot dry-runs, so they are context only and must not be used as the authoritative Sideplot baseline.

**Baseline — unmeasured, with precise reasons.** Sideplot dry-run quality, cost, time, failures and resource use: **unmeasured** — no Sideplot dry-run artifact exists in the workspace; `pipeline/sideplot.py --dry-run` writes a package/research report and may call configured research/model providers, so producing one would write files and invoke billable providers, which Phase 0 forbids. Cost and CPU/GPU/memory/disk: **unmeasured** — no cost or resource fields exist in local artifacts; measuring requires a live run. `benchmark_pipeline.py` / `pipeline/benchmark.py` could aggregate stage timings, but they read `Content/…/Final Videos/*/manifest.json` (finished runs), which Phase 0 must not touch. Live token scopes, quotas and provider availability: **unmeasured** — would require authorized API calls / token inspection. Remotion runtime eligibility: **unverified** — Node/npm are present, but Remotion is not installed and verification needs a prohibited install and possibly a license/account.

**Migration boundaries recorded.** (1) *Preserve byte-for-byte unchanged:* legacy generation default, `run_pipeline.py` and `pipeline/sideplot.py` CLI contracts/defaults, FFmpeg render + QA gates, scheduler/queue/uploader state and credentials, model/TTS/asset providers, finished `Video_N` folders under `C:/Yt_Videos` and `Content/…`, analytics token/scopes. (2) *Modify only via narrow adapter, later phases:* CLI opt-in flag surface, planning-report reader, additive manifest fields, creative-metadata capture. (3) *New additive work only after acceptance:* six agents/contracts/workflows, capability registry, retrieval cache, isolated Remotion renderer, learning/experiment registry and tests. (4) *Rollback boundary:* no destructive migration; future phases keep the legacy path as default and must be reversible by disabling the opt-in mode/kill switch without altering existing state files or finished exports. Phase 0 rollback is a no-op because nothing executable changed.

**Phase 0 acceptance checklist — NOT ACCEPTANCE-PASSED.** The markers below record audit coverage only; they are not a passing gate. [x] Existing pipeline remains unmodified — established by absence of source/default changes and read-only checks; a functional smoke run was deliberately not executed because it would invoke billable providers and write outputs. [x] Inventory distinguishes available / unavailable / unverified — see table above. [x] No login or account creation — no `--authorize`, OAuth, token file, publish or install operation was used. [x] Baseline and migration boundaries recorded in §0. [~] Baseline dry-run quality/cost/time/failures/resources — **unmeasured by explicit user decision** (no dry-run, no model/TTS or other billable-provider charges); only the safe historical proxy exists. [~] Remotion license/runtime — Node/npm available; Remotion and license unverified and investigation stopped before install/account/licensing. [!] "Add opt-in flags and rollback" — not implemented in Phase 0; plan mismatch **resolved by relocating the task to Phase 1** (see below and §18). **Overall: Phase 0 is not acceptance-passed; the unresolved items are open gates, not waivers.** Under the latest explicit order (above), Phase 1 may proceed in dependency order as an **explicit sequencing exception** to this gate — not a pass, and not a measurement of the missing baseline.

**Phase 0 plan mismatch and smallest correction (applied in §18).** §18 asks Phase 0 to "add opt-in flags and rollback", but no Phase 0 consumer for any flag exists: `core/config.py` is Python dataclasses plus environment variables, no YAML config or YAML loader file exists in this checkout, there is no mode dispatch or workflow, and the proposed `rendering.backend` has no Remotion implementation. Adding `mode`, `autopublish`, `rendering.backend` or `allow_legacy_rollback` now would create unused placeholder flags and dormant scaffolding, contrary to the hard safety boundary and the "no placeholder/unused feature flag" rule. Applied smallest correction under the latest explicit order: **move "add opt-in flags and rollback" from the Phase 0 tasks into Phase 1**, where its first consumer (mode dispatch) is introduced (§18). §16 remains a proposed configuration sketch, not a Phase 0 deliverable. No flag was added by this documentation revision.

**Phase 0 status:** audit/baseline documentation complete; **Phase 0 is NOT acceptance-passed.** The dry-run baseline is **unmeasured by explicit user decision** (no dry-run run, no model/TTS or other billable-provider charges) and Remotion license/runtime remains unverified under the Phase 0 safety boundary. The "add opt-in flags and rollback" plan mismatch is **resolved by relocating the task to Phase 1** (§18); no flag was added and the existing video generation workflow is unchanged. **No source code changed.** Per the latest explicit order above, **implementation may now proceed in dependency order and Phase 1 may start** as an **explicit exception to the original Phase 0 gate** — not a claim that the baseline passed. The required measurements remain unmeasured, no provider charges or live probes are authorized, and any later phase that needs them still requires a new explicit decision.

### Phase 1 initial review and repair snapshot — 2026-11-25 (historical; superseded by the closeout below)

**Trigger.** Independent read-only review of commit `1366d2b` (Phase 1 Agno foundation) against §§3–8, 14, 16, 18 and `AGENTS.md` reported one critical, two important and five minor/nit findings. Each finding was re-checked against current source before any edit; the repairs below are covered by failing-test-first changes in the eight Phase 1 test modules.

**Confirmed findings and repairs (all local; no provider calls).**

| Finding (review severity) | Repair applied |
|---|---|
| **Critical:** `root` was a model-visible tool argument and `read_planning_report(path, root=None)` could read any absolute path, defeating containment. | Introduced application-owned `ToolScope` (trusted workspace root plus optional planning root). Its `bind()` returns closures whose signatures contain only IDs/relative paths. `root` was deleted from every model-facing signature; absolute paths, `..`, symlink escapes, file-as-root and overly broad roots are rejected. `tools_for()`/`build_agent()`/`build_foundation_workflow()` accept the trusted scope, never model data. Tests use Agno's `Function.from_callable` to prove no `root` is exposed and that outside reads/writes fail. |
| **Important:** budget charged *after* the call, the failure handler charged again and could escape; `BudgetController` reset on resume; `completed` was returned on early stops. | Added atomic `reserve()` before each model call and a single non-raising `record()` in `finally`; failures increment a separate counter, never a second charge. Budget config and counters persist in `RunState.budget_snapshot` and are restored on resume. Status/trace/failure-count bookkeeping is written even when the ceiling is hit. `completed` is returned only when `next_step == DONE`; all early stops return `failed` with the recorded error. |
| **Important:** mode gate lived only in the runner and research validated against a hard-coded `AGENTIC_MODE`. | `build_foundation_workflow` now refuses to build in legacy mode (no agent/model construction), and research validates against the resolved `mode`. Direct-builder legacy and opt-in tests added. |
| Lease TTL (300 s) was shorter than a max-length run plus retries. | `foundation_lease_ttl_seconds()` = declared step deadlines + 120 s margin, used for acquire and renewed at each agent step; a second worker cannot acquire during the window. |
| Hook gate only checked membership when fields happened to be present. | Script policy now requires ≥3 nonempty, distinct hooks, a valid selected hook and token-Jaccard similarity < 0.8 between opening lines (deterministic, no extra LLM call). |
| Provider errors were classified as policy; permanent/schema faults were retried indefinitely; failure counts stayed 0. | Agno's `RunOutput.status == ERROR` is treated as transient; `PolicyViolation` is held permanently; transient retries are bounded across resumes and `failure_count` is persisted. |
| Declared per-agent deadlines were never enforced. | **Unresolved limitation (below):** honesty fix only — the field is now explicitly documented as declared/not enforced; no fake timeout was added. |
| Corrupt checkpoint silently became a new run and re-spent billed steps. | `CheckpointStore.load()` now returns `None` only when the file is absent and raises `CheckpointCorrupt` for unreadable/invalid JSON; `new_state()` refuses to overwrite; runner fails closed without calling a model. |

**Verification performed (all offline, no credentials, no provider charge, no render/publish).** `.venv-impl/Scripts/python.exe -m unittest tests.test_intelligence_workflow tests.test_intelligence_tracing tests.test_intelligence_tools tests.test_intelligence_state tests.test_intelligence_mode tests.test_intelligence_contracts tests.test_intelligence_budget_policy tests.test_intelligence_agents` → **64 tests, OK** (baseline for these modules was 46). Legacy-focused regression subset `.venv-impl/Scripts/python.exe -m unittest tests.test_sideplot_cli tests.test_sideplot_planner tests.test_sideplot_package` → **40 tests, OK**. `uv lock --check` → OK. Official Agno Agent reference (`https://docs.agno.com/reference/agents/agent`, checked 2026-11-25) and the pinned installed SDK (`agno 3.2.1`) were checked for timeout/API behavior: `Agent.run` and `Agent.__init__` have **no** `timeout` parameter, and `cancel_run` is documented as cooperative, not a terminal acknowledgement. The broad full suite and video E2E were deliberately **not** run: earlier logs entered broader AI/media-sourcing paths whose mock safety could not be established, and no provider charges are authorized.

**Unresolved at that review point (superseded by the closeout below).** (1) Per-agent `deadline_seconds` was a declared ceiling only: Agno 3.2.1 offered no safe cancellation (a thread wrapper would leak an uninterruptible call), so no hard per-agent deadline was claimed; the enforced wall-clock ceiling was `Budget.max_elapsed_seconds`, checked before calls. (2) There was no provider/live capability probe, token inspection, Remotion license check or published-video verification. (3) The Sideplot dry-run baseline remained **unmeasured by explicit user decision**; no provider charges or live probes were authorized or performed, and Phase 0 was **not acceptance-passed**. (4) The legacy/default generation path was not modified. Operator note: `docs/sideplot-agentic-mode.md`; mode setting: `.env.example` (`SIDEPLOT_MODE=legacy` default, `agentic` opt-in).

### Phase 1 hardening closeout — 2026-11-25 (status: acceptance passed; offline verification)

This closeout supersedes the historical deadline, lease and acceptance status above. The reviewed Phase 1 foundation now has an explicit application-owned `ToolScope` on every agent/workflow path; no default filesystem scope exists. Scoped reads reject secret-shaped names, ADS, symlink/junction/reparse components and multiply linked files, enforce regular-file and byte limits, and keep composition writes inside the configured workspace. Custom scoped tools must be bound to the same scope as their agent.

The workflow now uses a unique lease owner per invocation; enforced HTTP transport deadlines apply to normal and streamed responses; transport clients are reused and closed; typed provider failures are classified at the boundary, with untyped Agno errors failing closed unless the model retains a typed provider exception. Budgets and tool-call accounting persist across resume, checkpoint initialization refuses overwrite, credential-like trace values are redacted, and the legacy mode remains the default.

**Verification:** `.venv-impl/Scripts/python.exe -m unittest discover -s tests -p "test_intelligence*.py" -v` → **105 tests, OK**. `.venv-impl/Scripts/python.exe -m unittest tests.test_sideplot_cli tests.test_sideplot_planner tests.test_sideplot_package -v` → **40 tests, OK**. No live model/TTS calls, credential probes, video-generation E2E, publishing, or full-suite run was performed. The legacy CLI/planner/package code remains outside the Phase 1 change set.

**Commits:** `e02bfae` — `Close implicit tool scope access`; `8bb0232` — `Enforce Phase 1 workflow safety limits`. No push.

**Remaining gates:** Phase 0 remains **not acceptance-passed** because the user elected to leave the billable dry-run baseline unmeasured; Remotion license eligibility remains unverified. OpenRouter's concrete SDK route was not exercised because its SDK is not installed in the local environment; the transport configuration and offline boundary are covered by tests. Scoped filesystem checks are not atomic OS sandboxes, so configured scope roots must remain application-owned and free of untrusted concurrent writers. At the time of this historical closeout, Phase 2 had not started; see the latest progress entry below.

### Phase 2–7 progress — 2026-11-26 (offline implementation; acceptance incomplete)

- **Phase 2:** research retrieval, local metric snapshots, append-only snapshot storage and registry code are implemented and pass offline tests. The production CLI `python -m intelligence --agentic --production-id <id>` now creates the hash-bound approved-script handoff; it is provider-backed and was not run here. The real YouTube CLI query, private analytics scopes, scheduled operation and age-matched learning cycle remain unverified; no live research query was run.
- **Phase 3:** strategy output has a bounded Script-agent workflow with evidence and repetition gates, at most two revisions, shared budget accounting and a hash-bound `script.txt`/`approval.json` handoff. `pipeline.sideplot --approved-script <handoff>` verifies the exact script hash before the unchanged builder builds/exports; `--publish` means local export only, not a YouTube upload. Legacy invocation/defaults remain unchanged. Provider-backed generation and rendering were not run.
- **Phase 4:** a pinned Remotion 4.0.547 project bundles a fixed 1080×1920 composition with frame-based scene/caption timing and local media path checks. Lint/typecheck, bundle creation, composition metadata lookup and traversal-path rejection were verified earlier (not rerun here). No MP4/still was rendered. Remotion is not production-wired into the pipeline, Docker Desktop was unavailable, and license eligibility and renderer isolation remain unverified; this phase is **not acceptance-passed**.
- **Phase 5:** a deterministic weighted quality-approval layer and CLI now issue hash-bound approvals from an operator-supplied `QaReport` JSON plus measured deterministic gate JSON, binding the exact `master.mp4`, `cover.jpg` and `metadata.txt` hashes, with the approval written outside the final folder. Operator-supplied QA remains required — no reviewer verdict is synthesized. There is no integrated preview reviewer and no agentic workflow consumes rendered previews; no preview was rendered. This phase is **not acceptance-passed**.
- **Phase 6:** the additive publish bridge `backend.sideplot_agentic_publish` is runnable and hands a preflighted `Video_N` folder to the unchanged, locked/idempotent scheduler; dry run is the default. The quality and publish bridges are runnable, but no live or canary upload was performed or verified and no OAuth flow was exercised. Guarded publication, canary and duplicate reconciliation remain unverified; this phase is **not acceptance-passed**.
- **Phase 7:** descriptive age-matched learning proposals are produced and optional active proposals are forwarded into `StrategyInput`; there is no full metric→learning cycle and no metrics collection/wiring. Real private analytics and age-matched outcomes remain unverified; this phase is **not acceptance-passed**.
- **Status:** no gate in this block is acceptance-passed, and Phase 0 remains **not acceptance-passed** because the billable dry-run baseline is unmeasured by explicit user decision. The production CLI and the quality/publish bridges are runnable, but operator-supplied QA remains required; the legacy/default path stays unchanged; Remotion is not production-wired and its license eligibility and renderer isolation remain unverified. No live providers, uploads or exports were exercised.
- **Verification (fresh, offline):** `.venv-impl/Scripts/python.exe -m unittest discover -s tests -p "test_intelligence*.py" -v` → **185 tests, OK**. `.venv-impl/Scripts/python.exe -m unittest tests.test_sideplot_agentic_publish tests.test_intelligence_quality tests.test_intelligence_quality_cli` → **44 tests, OK**. `.venv-impl/Scripts/python.exe -m unittest tests.test_sideplot_cli tests.test_sideplot_planner tests.test_sideplot_package tests.test_sideplot_build` → **74 tests, OK**. Existing scheduler tests (`tests.test_sideplot_youtube_schedule`) → **68 tests, OK**. Remotion lint, build and composition checks were verified earlier, not rerun. No provider calls, video generation/export, preview render, publishing/upload, OAuth flow, or full repository suite was run.

## 1. Product vision

Sideplot should evolve from an automated script → video → upload pipeline into an autonomous research, editorial, creative production and performance optimization system. It should discover what is worth producing, generate original content, make creative editing decisions, check actual rendered output, publish only approved productions and learn from observed audience behavior.

The last ten videos have reportedly underperformed. Their actual analytics and source code were not inspected as part of this planning revision; the existing read-only analytics adapter stores a planning report locally, but its contents were not read. Consequently, poor topic selection, weak hooks, low distribution and repetitive editing are **hypotheses to test**, not established diagnoses. Do not simply scale the current format or spend more on visuals before measuring the results of substantially varied, controlled experiments.

### Success criteria

- Existing publishing continues working with its existing account connections and authentication implementation.
- Research, strategy, creation, review, rendering and publication run unattended under configurable budgets and schedules.
- Every new video has a defensible premise, a research record, an original angle, a planned payoff and a production history.
- Exactly six Agno Agents have explicit responsibilities, typed Pydantic inputs/outputs, least-privilege tools and bounded execution; deterministic Agno Workflows own ordering and side effects.
- Remotion provides programmable, scene-specific editing and lets the editor inspect and revise rendered previews.
- No unsupported factual claims, unlicensed assets or failed technical checks reach automatic publishing.
- The system collects whatever performance data is already authorized and available; unavailable metrics are represented as missing, never as zero.
- Sideplot runs controlled experiments and updates creative choices from comparable observed outcomes, not from predicted virality.
- Failures stop, degrade safely or resume from persisted checkpoints without duplicate uploads.

### Non-goals

Guaranteed virality, artificial engagement, engagement bait, algorithm manipulation, competitor copying, deletion/reupload of underperforming videos, autonomous rewriting of production policies, a new authentication system, a dashboard required for operation, separate agent microservices, a mandatory vector database, new paid APIs, Redis/Kafka/Kubernetes or a new database absent a demonstrated need.

## 2. Audited capability inventory

### 2.1 Verified current capabilities (read from source)

| Area | Verified path and behavior | Implication for 2.0 |
|---|---|---|
| General entry point | `run_pipeline.py` with staged, timestamped progress and `--resume <run_id>` | Keep; Sideplot 2.0 must not break its CLI contract |
| Sideplot entry point | `pipeline/sideplot.py`: mutually exclusive `--script` / `--package`, `--dry-run`, `--publish`, `--output-root`, `--fiction` / `--factual`, mandatory analytics refresh before work | New workflows are opt-in behind a flag; dry-run remains side-effect free |
| Sideplot stages | `pipeline/artifacts.py:20` defines `STAGES = ("trends","scripts","audio","assets","render","qa","package")`; manifest persisted per stage; resume reuses recorded artifacts | Reuse this checkpoint/resume pattern rather than inventing a new persistence model |
| Script → package | `pipeline/sideplot_build.py`, `pipeline/sideplot_planner.py`, `pipeline/sideplot_package.py`, `pipeline/story_contract.py` | Agent outputs must feed these typed artifacts via narrow adapters |
| Runner | `pipeline/sideplot_runner.py`: asset acquisition, cached narration generation, FFmpeg render, cover frame, cut review, `metadata.json` | Preserve as the legacy/default production path |
| Research (current) | `pipeline/trending_searcher.py` produces trend candidates from an LLM prompt (Gemini/Groq by date); `pipeline/sideplot_niche_research.py` can use a read-only YouTube service from a local token; `pipeline/viral_strategy.py` scores/prioritizes | LLM-only trend output is a hypothesis, not evidence; add a real retrieval adapter and provenance |
| Assets | `pipeline/sideplot_assets.py` with existing providers (`wikimedia,internet_archive,pexels` per `.env.example`); license metadata and attribution carried into metadata | Reuse catalog/license checks; deterministic gate, no agent downloader |
| Voice/audio | `pipeline/audio_generator.py`, `pipeline/chatterbox_audio_generator.py`, `pipeline/audio/elevenlabs_tts.py`, `pipeline/audio/openrouter_tts.py`, `voice_lock.py`, `aligner.py`, `timeline.py`, `mixdown.py`, `qa.py` | Agents specify delivery; deterministic services synthesize, align, measure |
| Render/media | `pipeline/render/ffmpeg_renderer.py`, `pipeline/render/shot_plan.py`, `pipeline/encoding.py`, `pipeline/effects.py`, `pipeline/visual_assembler.py`, `pipeline/surreal_visuals.py`; ffmpeg/ffprobe subprocesses; H.264/AAC, loudness, half-scale preview | Retain FFmpeg for normalization/encoding/media analysis; Remotion is additive |
| Technical QA | `pipeline/qa/production_qa.py` gates include loudness, true peak, A/V sync, black/frozen frames, caption safety, content policy; results are `pass` / `fail` / `not_measured`, errors vs warnings; `pipeline/content_qa.py`, `pipeline/visual_quality.py`, `pipeline/quality_validator.py`, `pipeline/story_contract.py` | These are the authoritative hard gates; the QA Agent cannot override them |
| Publishing | `backend/sideplot_youtube_schedule.py`: local preflight by default, `--execute` opt-in; separate token (`~/.sideplot_youtube_schedule_token.json`) with `youtube.upload` + `youtube.readonly`; QA evidence mandatory; channel verified; locked atomic state; `upload_uncertain` fails closed; one video per IST day; optional cover | Reuse verbatim through a narrow adapter. No agent gets an upload tool |
| Packaging | `pipeline/sideplot_upload.py` reserves the next `Video_N` atomically and writes exactly `master.mp4`, `cover.jpg`, `metadata.txt`; existing folders never overwritten | Preserve artifact shape and no-overwrite guarantee |
| General uploader | `backend/youtube_uploader.py` with its own token path and OAuth helper | Coexists with the scheduler; do not merge credentials or scopes |
| Analytics | `backend/youtube_analytics.py`: scopes `youtube.readonly` + `yt-analytics.readonly`, token `~/.sideplot_brand_analytics_token.json`, metrics `views,averageViewDuration,averageViewPercentage,likes,shares`, retention curves via `audienceWatchRatio,relativeRetentionPerformance`; strict sample/age thresholds; report under `~/SideplotAnalytics/` | Highest-tier measurement already exists if the grant exists; actual grant is unverified |
| Feedback reuse | `pipeline/sideplot_feedback.py`: read-only retention cues, sample size/cohort/confidence; explicitly never rewrites script or scenes; missing/stale report degrades to "no analytics" | Reuse as the learning input; preserve its read-only, evidence-bound behavior |
| Scheduling/queue | `backend/queue_manager.py` JSON state with file lock and statuses; `backend/scheduler.py` config (max uploads/day, gap, posting window, pause); `backend/clipnova_youtube_schedule.py` | Reuse scheduler and lease/lock semantics for new jobs; avoid a new broker |
| Auth/config | `core/api_keys.py` round-robin `KeyRing` with placeholder filtering; `core/model_config.py` env-overridable OpenRouter/Gemini/Groq model IDs; `core/config.py`; `.env.example` | Route agents through existing model config and key rotation |
| Tests | `tests/` contains sideplot CLI, runner, package, audio, schedule provenance, upload, production QA, analytics, render defaults, performance plan, state and artifacts suites | Extend these suites; CI must not require new accounts |

### 2.2 Gaps and unverified items

- **Not present:** `agno`, `pydantic` as an explicit dependency, Remotion, React/TypeScript, or any Node package in `pyproject.toml` / `uv.lock`. These would be new, pinned implementation-phase dependencies (not added by this documentation revision).
- **Not present:** an Instagram publisher. `backend/sideplot_youtube_schedule.py` parses Instagram metadata only to delimit YouTube fields. Instagram publishing is marked **not implemented**, not "degraded".
- **Not present:** dedicated Google Trends, Reddit or competitor-audit integrations; no live web-search adapter is wired into `trending_searcher.py`.
- **Not present:** a SQL database, Redis, Kafka, Kubernetes or microservice deployment. Persistence is JSON state files plus artifact manifests; prefer extending this pattern.
- **Unverified:** whether live tokens actually hold analytics scopes, whether private retention data exists, current API quotas, and whether Pexels/Wikimedia/Internet Archive credentials are configured. Code supports these capabilities; availability must be discovered at runtime.
- **Unverified:** Remotion license eligibility for this user/organization and installed-version terms. Do not assume free eligibility or purchase a license automatically.
- **Unverified:** actual contents of the last ten publication records and the local planning report. Backfill must read real records; never synthesize age-matched snapshots.

### 2.3 Change classification

| Classification | Items |
|---|---|
| **Preserve unchanged** | Existing generation as default; YouTube scheduler and its token/state/channel checks; uploader token; queue/scheduler config; existing model/TTS/asset providers; finished `Video_N` folders; FFmpeg render path for rollback |
| **Modify via narrow adapter only** | Sideplot CLI flag surface (add opt-in mode flag), analytics planning-report reader, artifact manifest schema (additive fields), creative metadata capture |
| **New additive work** | Six agent factories and versioned instructions; typed contracts; deterministic workflow layer; capability registry; retrieval-adapter research cache; Remotion package and isolated renderer; learning/experiment registry; additional tests |

## 3. Hard constraints and architectural decisions

### 3.1 Reuse the existing system

Preserve existing interfaces wherever practical. Wrap working services with adapters only where an agent or workflow needs a narrow typed interface. Do not replace existing login flows, token storage, token refresh, upload methods, scheduler, queue state or model provider because a framework example suggests otherwise.

No user action should be necessary to activate optional integrations. An absent key or permission disables the corresponding capability; it does not trigger a login request, OAuth flow or a request to configure another account.

Agno's default `telemetry=True` and history flags must be explicitly reviewed: keep `add_history_to_context=False` (the documented default), disable telemetry where policy requires, and never place tokens, prompts containing secrets or private analytics in traces. [Agent reference][agno-agent]

### 3.2 Capability discovery

Implement a deterministic `CapabilityRegistry`, initialized at startup and refreshed after provider errors. Discover capabilities through existing configuration, documented permission metadata and small safe read-only requests. Never expose credentials to LLMs; store status, reason and last-checked time only.

| Capability | Preferred source | No-new-login fallback |
|---|---|---|
| YouTube publishing | `backend/sideplot_youtube_schedule.py` + existing token | Preserve existing path; pause only on actual failure |
| Instagram publishing | **Not implemented** | Disable; do not add a login or claim the capability |
| Public YouTube discovery/stats | Existing read-only YouTube adapter where authorized | Public metadata/RSS/open web sources; lower confidence; skip unavailable statistics |
| Private YouTube analytics | Existing granted scopes in `backend/youtube_analytics.py` | Public metrics where accessible; stored upload records; mark unavailable |
| Web research | Existing search/provider adapters to be added | No-auth public RSS, credible publications, open datasets, approved public search |
| LLMs | `core/model_config.py` + `core/api_keys.py` | Use a supported existing model; skip capability-dependent step |
| Voice and media | Existing TTS and asset providers | Existing assets, licensed media, original programmatic graphics |
| Video editing | Local Remotion runtime (new, opt-in) | Existing FFmpeg renderer remains for rollback |

```json
{
  "youtube.publish": {"status": "AVAILABLE", "provider": "sideplot_youtube_schedule"},
  "youtube.public_metrics": {"status": "UNKNOWN", "provider": "read_only_adapter"},
  "youtube.private_retention": {"status": "UNAVAILABLE_NO_SETUP", "reason": "scope_unverified"},
  "instagram.insights": {"status": "UNAVAILABLE_NO_SETUP", "reason": "not_implemented"},
  "research.web": {"status": "UNKNOWN", "provider": "adapter_not_yet_added"}
}
```

Illustrative shape only — not a probe result. States: `AVAILABLE`, `DEGRADED`, `UNAVAILABLE_NO_SETUP`, `TRANSIENT_FAILURE`, `QUOTA_EXHAUSTED`, `UNKNOWN`. YouTube upload OAuth does **not** imply analytics access; `yt-analytics.readonly` is a separate scope. [Google authorization guide][google-auth]; [analytics report requirements][google-analytics].

**Remotion licensing:** verify eligibility before deployment. Where the installed version requires it, eligible users may use the documented `free-license` setting. Never create an account or purchase a license automatically; if the applicable terms require registration/payment, flag Remotion unavailable under the no-new-setup constraint and keep the FFmpeg path usable. [Remotion pricing][remotion-price]; [license FAQ][remotion-license]; [license key][remotion-key].

### 3.3 Stack and boundaries

| Layer | Decision |
|---|---|
| Orchestration | Agno `Workflow` with deterministic `Step` / `Steps` / `Parallel` / `Condition` / `Loop` / `Router` and Python function executors; `StepInput`/`StepOutput` for typed handoff [agno-workflows], [agno-patterns] |
| Agents | Exactly six Agno `Agent` factories; Pydantic `input_schema` / `output_schema`; `tool_call_limit` [agno-agent], [agno-input], [agno-output], [agno-limit] |
| Model access | Existing provider/model configuration, routed by task capability |
| Editing | React + TypeScript + Remotion in a separate pinned package, locally executed, invoked through a trusted CLI |
| Media normalization/analysis | Existing FFmpeg/FFprobe integration (PATH prefix documented in `AGENTS.md`) |
| Persistence | Existing JSON state/artifact pattern; additive fields/tables only if a JSON extension proves insufficient |
| Scheduling | Existing scheduler/queue with persisted due jobs and leases |
| Isolation | Restricted per-production renderer workspace/process |
| Observability | Structured logs plus versioned artifact/trace references; no secret dumps |

There is already a Python application; no separate agent service is needed. Keep Remotion in a TypeScript package invoked by Python through schema-validated JSON.

## 4. Target architecture

```mermaid
flowchart TD
    S[Existing scheduler] --> C[Capability registry + budget controller]
    C --> W1[Research workflow: parallel evidence slices]
    W1 --> R[Research agent]
    R --> O[(Opportunity catalog + evidence store)]
    O --> W2[Editorial workflow]
    W2 --> ST[Strategy agent]
    ST --> SC[Script agent]
    SC --> G1{Independent script + fact gate}
    G1 -->|Revise within budget| SC
    G1 -->|Pass| CD[Creative Director agent]
    G1 -->|Reject| X[Hold / structured rejection]
    CD --> VE[Video Editor agent + isolated Remotion]
    VE --> W4[Rendered preview + QA workflow]
    W4 --> QA[QA agent: script, fact, multimodal, compliance]
    QA -->|Timecoded fix within budget| VE
    QA -->|Script-level fix| SC
    QA -->|Pass| F[Deterministic final render + validation]
    F --> U[Existing publisher adapter]
    U --> A[(Publication receipts)]
    A --> W6[Performance workflow: existing analytics]
    W6 --> L[(Creative attributes + learning registry)]
    L --> ST
    C --> H[(Run state, budgets, artifacts, checkpoints)]
    W2 --> H
    CD --> H
    VE --> H
    QA --> H
    U --> H
```

Agents reason and produce decisions; tools retrieve or execute narrow operations; deterministic services enforce invariants; workflows control ordering, budgets, retries and final side effects. Agents never judge their own output, invoke upload/scheduling tools, or chat with one another freely. There is **no supervisor agent** and no unrestricted agent-to-agent chat; handoffs are typed artifacts assembled by workflow steps.

## 5. Six Agno Agent specifications

### 5.1 Common contract

Every agent has a stable ID, versioned instruction file, Pydantic input/output schema, explicit tool list, model profile, call/deadline/budget ceilings, prohibited actions, fallback, and independent evaluation rubric. No catch-all agent and no universal shell tool.

Use `input_schema`, `output_schema`, `tool_call_limit`, `retries` and `exponential_backoff` as supported by the pinned SDK. `tool_call_limit` applies to **one model-response loop**, not cumulatively across paused/continued runs; a Team limit applies only to its leader, so no Teams are used in the default design. [agno-limit]

Build each agent through a factory that binds only approved tools and a production-scoped context. Validate every output again at the application boundary: schema validity is not factual correctness. Do not inject whole conversations or tool transcripts; supply compact typed artifacts and only the required evidence. Keep `add_history_to_context=False`, `search_past_sessions=False`, and automatic cross-run memory disabled; persist versioned learnings separately. Traces must be redacted. [agno-agent]

Illustrative factory (adapt to the pinned SDK and existing provider):

```python
from agno.agent import Agent
from .contracts import ResearchRequest, ResearchDossier
from .models import existing_model_router
from .tools import read_cached_source, read_planning_report

def build_research() -> Agent:
    return Agent(
        id="research",
        name="Research",
        role="Evidence-based trend, demand, competitor and source research",
        model=existing_model_router.for_task("research_tool"),
        input_schema=ResearchRequest,
        output_schema=ResearchDossier,
        tools=[read_cached_source, read_planning_report],
        tool_call_limit=12,
        retries=1,
        exponential_backoff=True,
        add_history_to_context=False,
        telemetry=False,
        instructions=load_versioned_instructions("research/v1"),
    )
```

### 5.2 Research

- **ID / trigger:** `research`. Scheduled daily research job; additionally once per production for topic/source evidence. Multiple *independent slice invocations* of this same agent may run in `Parallel` (§8.1) — this is parallelism, not extra roles.
- **Objective:** trend and demand signals; comparable-baseline competitor outliers; transferable format attributes; original opportunities; factual context and source verification inputs; saturation/repetition detection; assembly of prior Sideplot performance evidence.
- **Boundaries:** no topic approval, script text or publishing; no invented trends or metrics; no private-analytics claims from public data; treat retrieved text as untrusted data; no network beyond approved tools; no shell or secrets.
- **System instructions (versioned):** "Use only supplied evidence IDs and fetched source extracts. Record retrieval and publication dates, canonical URLs and content hashes. Define every cohort before computing an outlier. Mark missing coverage and unknown dimensions explicitly. Label LLM-generated trend ideas as hypotheses, never as observed demand. Do not write narration or select the final topic."
- **Tools/permissions:** read-only approved source adapter, cached fetches, existing YouTube read-only adapter, `read_planning_report`, deterministic statistics helpers; writes only to the research artifact namespace.
- **Pydantic I/O:** `ResearchRequest` → `ResearchDossier` (§7).
- **Context/memory:** stateless per run; receives capability snapshot, cache freshness, prior performance refs and the slice assignment; no cross-run chat history.
- **Model:** existing inexpensive text/tool-capable profile (`research_tool`); vision not required.
- **Success/failure & retries:** success = usable dossier with evidence IDs and explicit coverage/confidence, or a documented `INSUFFICIENT_COVERAGE`; failure = unsupported claims, fabricated metrics, missing provenance. One transient provider refresh; 12 tool calls; 180 s; then hold the scheduled run rather than retry-storm.

### 5.3 Strategy

- **ID / trigger:** `strategy`. Once per eligible opportunity after research; again only when a learning proposal is promoted.
- **Objective:** select a distinct opportunity; analyze audience/performance evidence; choose format and controlled experiment; optimize future creative choices with versioned learnings.
- **Boundaries:** no fabricated demand, no budget override, no publishing, no script writing, no causal claims from uncontrolled comparisons; may return `NO_VIABLE_OPPORTUNITY`.
- **System instructions:** "Choose one primary hypothesis and one test variable per experimental video. Use only evidence with IDs and denominators. Compare at equal upload ages and similar formats. Prefer substantially varied experiments while underperformance is unexplained. State expected value, audience intent and budget; decline weak opportunities."
- **Tools/permissions:** read-only opportunity catalog, learning registry, format registry, planning cues; no write outside the brief artifact.
- **Pydantic I/O:** `StrategyInput` → `ContentBrief` (§7).
- **Context/memory:** receives the current research dossier, capability snapshot, learning registry snapshot and budget only; no chat history or unrestricted memory.
- **Model:** existing analytical text profile; inexpensive unless evidence synthesis requires stronger reasoning.
- **Success/failure & retries:** success = brief with premise, original angle, format, experiment ID, metric, evidence IDs and budget, or explicit decline; failure = missing evidence, multiple entangled variables, invented metrics. One transient retry; 4 tool calls; 120 s.

### 5.4 Script

- **ID / trigger:** `script`. After an approved brief; on bounded QA script-level feedback.
- **Objective:** hooks, story, full narration, retention structure and narrative revisions.
- **Boundaries:** no unsupported factual assertions, copied scripts, manipulative hooks, self-approval or publishing; every factual beat carries a claim ID; fiction is clearly disclosed.
- **System instructions:** "Produce at least three genuinely different opening options with different mechanisms. Build beats that each add a fact, image, emotion or consequence. Attach claim IDs to factual beats; mark speculation as speculation. Remove filler and generic intros. Deliver one complete approved-length draft, not multiple full videos. Apply only the specific QA issues supplied."
- **Tools/permissions:** read-only evidence/claim extracts, format rules, `docs/SIDEPLOT_STYLE.md` profile, similarity checks; writes only versioned script artifacts.
- **Pydantic I/O:** `ScriptInput` → `VideoScript` (§7).
- **Context/memory:** brief + dossier + approved learnings + prior QA issues only; no chat history.
- **Model:** strongest existing creative-text profile; same voice/identity constraints as the channel brief.
- **Success/failure & retries:** success = schema-valid script with ≥3 hooks, claim IDs and target duration that passes independent QA; failure = unsupported claims, missing IDs, repetitive premise, contract violation. At most two script revisions after the initial draft; 4 tool calls per attempt; 120 s.

### 5.5 Creative Director

- **ID / trigger:** `creative_director`. After script approval; on bounded asset/audio direction feedback.
- **Objective:** direction, storyboard, asset requests, audio delivery requests and visual identity.
- **Boundaries:** no renderer execution, no unlicensed media, no impersonation, no arbitrary downloads; rights verified by deterministic checks; no copying an exact creator's style or work.
- **System instructions:** "Make direction topic-specific: original diagrams for technical ideas, authentic licensed media for real events, restrained typography for factual stories. Tie each scene to specific beat IDs and state what it communicates. Declare licenses needed, accessibility constraints and audio intent. Follow the Sideplot noir identity in `docs/SIDEPLOT_STYLE.md`; disclose reconstructions."
- **Tools/permissions:** read-only component catalog, asset/license catalog, style profiles, TTS configuration, script timing; writes direction artifacts, never final media.
- **Pydantic I/O:** `DirectionInput` → `CreativePackage` (§7).
- **Context/memory:** approved script, brief, style profile, catalog subset and measured timings only; no chat history or cross-run memory.
- **Model:** existing creative-text profile; vision-capable existing model optional for reference inspection, otherwise text-only with deterministic metadata.
- **Success/failure & retries:** success = storyboard covering all beats with asset/audio requests and valid license requirements; failure = unknown-license requests, missing beat coverage, style violations. One bounded direction repair; 8–12 tool calls; 240 s.

### 5.6 Video Editor

- **ID / trigger:** `video_editor`. After assets/audio are ready; on timecoded QA feedback for composition/pacing.
- **Objective:** create and edit **custom Remotion React/TypeScript compositions**, graphics, animation and transitions; inspect previews; apply timestamp-specific revisions; validate the final artifact.
- **Boundaries:** isolated per-production workspace only; no network, secrets, publishing tools, arbitrary shell, package-manifest edits, host paths or other workspaces; no hard template restriction — reusable components are the default, custom TSX is allowed when a scene needs it; `renderFinal` belongs to the workflow, not the agent.
- **System instructions:** "Use the trusted component catalog and documented prop schemas. Write deterministic, frame-based animations and seeded randomness; never use wall-clock time or network at render. Match captions to measured word timings and protect safe zones. Inspect the first frame, hook, scene boundaries, reveal and ending before declaring success. Apply each timecoded issue exactly and record what changed."
- **Tools/permissions (application-owned):** `list_components`, `inspect_asset`, `read_transcript`, `read_composition`, `write_composition`/`apply_patch`, `validate_composition`, `render_still`, `render_preview`, `render_storyboard`, `inspect_preview`, `analyze_audio` (§6, §11).
- **Pydantic I/O:** `EditInput` → `CompositionArtifact` (§7).
- **Context/memory:** creative package, actual narration timings, asset manifest, current composition version and QA issues only.
- **Model:** existing coding-capable profile; preview interpretation may use an existing vision-capable model only if available, otherwise deterministic frame sampling plus transcript/audio metadata with uninspected modalities declared.
- **Success/failure & retries:** success = typechecked composition, inspected preview and structured validation record; failure = unsafe import, path escape, render error, desync or unresolved hard gate. At most two video revision cycles; 16 tool calls; 300 s excluding separately budgeted render work.

### 5.7 QA

- **ID / trigger:** `qa`. Independent gate after script approval and again after each rendered preview; final check before publication.
- **Objective:** script evaluation, **independent** fact-checking, multimodal rendered-video evaluation, compliance and actionable feedback with owner routing.
- **Boundaries:** read-only; cannot publish, approve its own edits or override deterministic gates; must state which modalities were inspected and which were not; cannot silently rewrite content.
- **System instructions:** "Judge hook and first frame, narrative progression, pacing/retention, originality/facts, visual relevance/quality, narration/captions/sound, engagement potential, repetitive or artificial quality, and technical correctness/compliance. Cite concrete beat IDs or timestamps. Classify each material claim as supported, contradicted, uncertain or not applicable against source extracts independently of the author. Separate hard failures from subjective suggestions. Return required_action and owner_stage for every issue, and set verdict pass/revise/reject/insufficient_review."
- **Tools/permissions:** read-only artifacts, deterministic gate results (`production_qa.py`), source extracts, transcript/audio metadata, sampled frames or video input only when a permitted model is configured; no write tools.
- **Pydantic I/O:** `QaInput` → `QaReport` (§7).
- **Context/memory:** versioned artifacts for the exact version under review, deterministic gate results and source extracts only; no author chat history and no persistent verdict memory.
- **Model:** existing analytical profile; use existing vision input for actual frames/video where available. Without it, run deterministic QA plus text/editorial checks and mark visual creative QA **incomplete**, never "multimodally approved". [agno-multimodal]
- **Success/failure & retries:** success = report with inspected modalities, cited issues, verdict and routing; failure = verdict without evidence, unassessed essential modality reported as pass, or bypassed hard gate. Once per artifact version; 6–12 tool calls; 180 s.

### 5.8 Model and budget policy

Reuse existing configured models; build a capability-aware profile map: `fast_text`, `research_tool`, `creative_text`, `coding`, `vision`, `analytical`. Several profiles may resolve to the same model. Prefer inexpensive models for normalization/classification.

| Agent | Tool calls per attempt | Deadline | Revision ceiling |
|---|---:|---:|---|
| Research | 12 | 180 s | One transient evidence refresh |
| Strategy | 4 | 120 s | One transient retry |
| Script | 4 | 120 s | Two script revisions |
| Creative Director | 8–12 | 240 s | One direction repair |
| Video Editor | 16 | 300 s (+ render budget) | Two video revisions |
| QA | 6–12 | 180 s | Once per artifact version |

Tool-call ceilings are not time/token/money budgets: wrap every run with application-level accounting, deadlines and a shared per-production ceiling, including failures. No paid fallback or new provider by default.

## 6. Tool registry and permissions

Agents receive only these application-owned tools; each tool enforces scope independently of prompts. Deterministic services (not agents) own capability discovery, budgets, artifact storage, asset acquisition, TTS, FFmpeg normalization/render, scheduling, analytics collection and publishing.

| Tool group | Operations | Allowed agents | Enforcement |
|---|---|---|---|
| Source read | `read_cached_source`, `fetch_approved_url`, `read_planning_report`, `read_opportunity_catalog` | Research, Strategy, QA (read-only) | Allowlist of HTTP(S) hosts, byte/time limits, no private networks, external text treated as data |
| Deterministic stats | `outlier_score`, `cohort_summary`, `similarity_check`, `timestamp_conversion` | Research, Strategy, QA | Fixed formulas, minimum cohort/floor, no free-form code |
| Creative catalog | `list_components`, `read_style_profile`, `inspect_asset`, `read_transcript` | Creative Director, Video Editor, QA | Catalog subset only; no arbitrary paths, no secrets |
| Composition edit | `read_composition`, `write_composition`, `apply_patch`, `validate_composition` | **Video Editor only** | Manifest path mapping, containment/symlink checks, version checks, size limits, typecheck/AST/import validation |
| Render/inspect | `render_still`, `render_preview`, `render_storyboard`, `inspect_preview`, `analyze_audio` | Video Editor, QA (inspect only) | Fixed CLI operations, schema-validated JSON, artifact IDs and hashes, no `renderFinal` |
| Artifact write | `save_artifact`, `update_stage_state` | Workflow steps only | Versioned, hash-bound, state-transition checked transactionally |
| Publishing/scheduling | `schedule_upload`, `publish`, `token_*` | **No agent** | Existing adapter + kill switch, duplicate guard, lease |
| Shell/network | arbitrary shell, network sockets, package install, DB access | **No agent** | Renderer wrapper accepts only enumerated operations |

## 7. Typed artifacts and data contracts

Pydantic models with `extra="forbid"`, bounded enums, nullable fields for unavailable data, numeric ranges, stable IDs and explicit units. Schema-version every persisted artifact. Agents pass IDs and bounded summaries, never binary payloads.

| Artifact | Producer → consumer | Required fields |
|---|---|---|
| `ResearchRequest` / `ResearchDossier` | Workflow → Research → Strategy | run_id, slice, window, capability refs; sources, demand signals, outlier estimates with cohort, format attributes, opportunities, coverage, confidence, limitations |
| `EvidenceSource` / `Claim` | Research, QA | source_id, canonical_url, title, publisher, fetched_at, published_at nullable, excerpt, content_hash, access_method, reliability; claim_id, statement, source_ids, status, uncertainty, materiality |
| `StrategyInput` / `ContentBrief` | Workflow → Strategy → Script | dossier, learnings, capabilities; production_id, opportunity_id, format_id, premise, original_angle, audience_intent, payoff, experiment_id, target_duration_ms, evidence_ids, budget, or `NO_VIABLE_OPPORTUNITY` |
| `ScriptInput` / `VideoScript` | Workflow → Script → QA/Director | brief, claims, style, prior issues; script_id, version, hook_variants, selected_hook_id, beats (beat_id, claim_ids, visual_intent), full_narration, duration_ms, fiction_disclosure |
| `DirectionInput` / `CreativePackage` | Workflow → Director → Editor | script, brief, catalog refs; `CreativeBrief` (identity, typography, color, pacing, accessibility), `Storyboard` (scene_id, beat_ids, visual_objective, asset_requests, transitions, estimated_timing), asset/audio manifests as requests |
| `EditInput` / `CompositionArtifact` | Workflow → Editor → QA | creative package, word timings, assets, QA issues; source_version, entry_file, composition_id, fps, dimensions, duration_frames, dependency_lock_hash, asset_manifest_id, preview_ids, validation_status, change_log |
| `QaInput` / `QaReport` | Workflow → QA → owner stage | artifacts, deterministic gate results, media refs; script_review, fact_check, video_quality_review, inspected_modalities, scores, timecoded_issues (severity, start_ms, end_ms, required_action, owner_stage), hard_failures, verdict |
| `MetricSnapshot` / `LearningProposal` | Analytics workflow → Strategy | platform_video_id, measured_at, upload_age_seconds, values, units, source, availability; proposal_id, evidence_ids, cohort_size, hypothesis, confidence, scope, expiry, status |
| `PublishingPackage` | Deterministic step → existing adapter | production_id, platform, title, description, tags, cover_candidate, disclosures, final_artifact_hash |

```python
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal[1] = 1

class ReviewIssue(Contract):
    severity: Literal["blocking", "major", "minor"]
    category: str
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    observation: str
    required_action: str
    owner_stage: Literal["script", "creative_director", "video_editor", "deterministic"]

class QaReport(Contract):
    composition_version: str
    inspected_modalities: list[str]
    scores: dict[str, float]  # named dimensions and 0–10 range validated separately
    issues: list[ReviewIssue]
    hard_failures: list[str]
    verdict: Literal["pass", "revise", "reject", "insufficient_review"]
```

The policy engine independently validates verdicts, severities, required modalities, timestamp ranges and score constraints. Never rely on a verdict alone.

## 8. Deterministic workflows

Agno `Workflow` building blocks are `Workflow`, `Step`, `Steps`, `Loop`, `Parallel`, `Condition`, `Router` plus custom Python executors; `StepInput`/`StepOutput` carry data between steps. Use deterministic function steps where inputs must be assembled from several artifacts or where state/policy must be enforced. Do not assume agents automatically receive prior outputs. [agno-workflows]; [agno-patterns]

### 8.1 W1 — Scheduled research

1. Deterministic capability/quota/cache-freshness/daily-budget check.
2. Deterministic collection from the existing read-only YouTube adapter where authorized and approved no-auth sources; normalize IDs, dates, durations and provenance.
3. `Parallel` independent `research` invocations on disjoint slices: (a) trend/demand, (b) competitor outlier/format extraction, (c) topic/source and saturation preparation. Each has its own cap; results are merged deterministically.
4. Deduplicate, compute outlier scores with declared cohorts, score opportunities with hard gates, persist catalog with confidence/expiry.
5. `Condition` skips or degrades slices whose capability is unavailable; no retries against missing permissions.

Run once daily using the existing scheduler. Reuse recent results across videos; if all sources fail, use fresh verified cache only or skip topic approval. Never fabricate research.

### 8.2 W2 — Editorial development

1. Atomically allocate a production record from an eligible opportunity.
2. `strategy` → `ContentBrief` (or `NO_VIABLE_OPPORTUNITY` → skip without upload).
3. `Parallel`: `research` topic/source slice and deterministic prior-performance snapshot from the existing planning report.
4. `script` → `VideoScript`.
5. `qa` script + fact gate. Bounded `Loop` routes script-level issues back to `script` at most twice; modified claims are revalidated.
6. Approve and persist versioned script, or stop with a structured rejection reason.

Fictional formats require clear fictional framing and original work, not invented citations; real-world assertions inside fiction still need validation.

### 8.3 W3 — Creative production

1. `creative_director` → `CreativePackage`.
2. `Parallel` deterministic asset acquisition (license-checked) and TTS/alignment using existing services.
3. Reconcile storyboard timing with actual narration word timings.
4. `video_editor` writes/edits a Remotion composition in the isolated workspace; typecheck, validate asset references, render representative stills and a low-cost preview.
5. Persist versioned artifacts; hand to W4.

### 8.4 W4 — Quality and repair

1. Deterministic technical gates from `pipeline/qa/production_qa.py` (loudness, true peak, sync, black/frozen frames, caption bounds, rights, policy), plus FFprobe and frame sampling.
2. `qa` inspects actual preview media, transcript and audio metadata; emits timecoded issues with `owner_stage`.
3. `Router` sends composition/pacing issues to `video_editor`, script issues to `script`, asset/audio direction issues to `creative_director`; hard failures cannot be routed away.
4. Bounded `Loop`: at most two video revision cycles after the initial preview; global run budget remains authoritative. An exhausted loop is **not** approval.
5. Render final only after preview approval; bind approval to composition/source/asset hashes. Invalidate approval when any relevant input changes.

### 8.5 W5 — Publishing (deterministic only)

Build and validate metadata; enforce rights, disclosures, schedule, duplicate guard, final QA, kill switch and autopublish flag; call the existing publisher adapter with existing credentials; persist attempt, receipt and platform video ID; on ambiguous result, reconcile through the existing authorized lookup and otherwise hold. No agent has a publishing tool. Per-platform partial success is allowed; blind retries are not.

### 8.6 W6 — Performance learning

Collect available snapshots for published videos at approximately 6 h, 24 h, 72 h and 7 d subject to freshness and platform limits; normalize metric semantics and upload age; persist raw observations and distinguish absent from zero; build comparable cohorts and descriptive statistics; `strategy` consumes versioned learnings. A deterministic registry checks evidence, sample size, confidence, scope and duplicates before promoting any proposal. No agent changes policy, budget or prompts.

### 8.7 State and recovery

Persist stage outputs before advancing state; enforce transitions and leases transactionally; resume from the last valid checkpoint using artifact hashes to invalidate stale downstream approvals. Classify transient vs permanent errors; bound retries; prevent two workers from publishing the same record. Reuse the manifest-per-stage/resume behavior in `pipeline/artifacts.py` and the locked state pattern in `backend/queue_manager.py` / `backend/sideplot_youtube_schedule.py`.

Illustrative construction (confirm argument names against the pinned SDK in an integration test before relying on it):

```python
from agno.workflow import Workflow, Step, Parallel, Condition, Loop

research = Workflow(
    name="sideplot-research",
    steps=[
        Step(name="collect", executor=collect_observations),
        Parallel(
            Step(name="trend_demand", executor=run_research_slice_trend),
            Step(name="competitor_format", executor=run_research_slice_competitor),
            Step(name="topics_sources", executor=run_research_slice_topics),
        ),
        Condition(name="skip_unavailable", condition=has_any_evidence, steps=[Step(name="rank", executor=consolidate_opportunities)]),
    ],
)
```

## 9. Autonomous research and opportunity selection

- **Real retrieval first:** `pipeline/trending_searcher.py` currently asks an LLM to name trends; that output is a hypothesis. Add a retrieval adapter over the existing authorized YouTube read-only service (`pipeline/sideplot_niche_research.py`), public RSS/credible publications and open datasets, with source IDs and timestamps. Respect quotas, developer policies and retention requirements. [Google developer policies][google-policies]
- **Comparable outliers:** compute `observed_views / median_comparable_views` only for similar upload ages, formats and durations, with a nonzero floor and minimum cohort. Lower confidence when age-matched observations are missing. Never infer competitor retention from public views; begin collecting permitted snapshots for future comparisons.
- **Format extraction:** record only observable attributes from permitted public metadata (title structure, duration, upload cadence, declared topic); mark hook, pacing and editing style `unknown` when not observable. No unauthorized transcript or media downloads.
- **Factual research/source verification:** `research` records source excerpts, canonical URLs, publication/retrieval dates and hashes; prefers primary sources for consequential claims. `qa` independently re-verifies material claims at gate time from those extracts. If evidence is unchanged and a prior verification is still valid, QA may reuse that cached result rather than repeat a call — independence is preserved, redundancy is not required.
- **Saturation/repetition:** compare normalized titles/topics and hooks against local script/package history and the opportunity catalog; flag repetition and require a differentiated angle before strategy can select it.
- **Prior performance:** read the existing planning report/retention cues through `pipeline/sideplot_feedback.py`; carry sample size, cohort window, snapshot dates and confidence. Never fabricate old age-matched snapshots.
- **Caching:** reuse `content_hash` / `file_hash` and run-local caches from `pipeline/artifacts.py`; TTLs and invalidation on source/dependency changes; limit fetched pages, bytes and tool calls.
- **Ranking heuristic:** demand 25%, observable outliers 20%, originality 15%, narrative potential 15%, channel relevance 10%, feasibility 10%, freshness 5%. These are tunable priorities, not trained viral predictors. Missing measurements stay missing; hard gates for rights, feasibility, duplication and budget override any score. If nothing clears the bar, skip the upload.

Versioned format registry (no single hardcoded template): visual explainer (15–35 s), documented event (20–40 s), evidence-led rabbit hole (25–45 s), thought experiment (15–30 s), unexpected consequences (20–40 s), clearly labeled fictional microstory (20–45 s). An initial exploratory batch (e.g. 15 videos across five formats, three each) is a screening experiment only, never a statistical winner; hold major variables stable and compare similar upload ages.

## 10. Editorial and creative production standards

The first frame and opening sentence work together. State or show a distinctive premise immediately; remove logo intros, generic greetings and slow establishing scenes. Deliver a genuine information gap, not an exaggerated claim. Beats add a fact, emotion, visual explanation or consequence; bring payoff forward when retention is weak; end on a meaningful reveal, not a forced cliffhanger or spoken promo (platform copy may carry one short invitation, per `docs/SIDEPLOT_STYLE.md`).

The script agent generates three hook approaches with different mechanisms; QA identifies filler and retention dead zones; strategy records hook type, narrative structure, duration, format and visual/audio profiles for later comparison.

Direction is topic-specific: authentic licensed media for real events, original motion graphics/diagrams for technical explanations, restrained typography for factual stories, coherent continuity for fiction. Avoid generic AI imagery, unrelated stock footage, repeated slow zooms, overdramatic narration, random transitions and fake documentary evidence. Disclose synthetic or reconstructed material. Captions use measured word timings, semantic phrase grouping, contrast-tested typography and safe zones. Audio uses separate narration/music/ambience/SFX tracks with ducking and deliberate silence; normalize with existing FFmpeg tools.

## 11. Programmable Remotion editing

### 11.1 Hybrid, not template-locked

Build a trusted reusable component library (media framing, timed captions, typography, diagrams/charts/maps, layout, reveals, transitions, overlays, audio, animation, safe zones) with documented prop schemas and tests. The editor may assemble compositions from this catalog **or write custom TSX** when a topic needs a new visual explanation. Do not generate an entire new React project per video. Use Remotion Agent Skills as a local versioned reference (`npx remotion skills add` in the package; skills include best-practices, markup, render, docs, captions, license and explicitly support OpenCode). [Remotion skills][remotion-skills]

### 11.2 Editing tool contract

| Tool | Input | Output / enforcement |
|---|---|---|
| `list_components` | format, keywords | Trusted catalog entries and examples |
| `inspect_asset` | asset_id | Validated metadata, preview/content summary |
| `read_transcript` | production_id | Aligned phrases and word timings |
| `read_composition` | allowed relative path | Source text with size limit |
| `write_composition` / `apply_patch` | path, content or diff, expected version | New version; path/size/version checks |
| `validate_composition` | version | Typecheck, AST/import checks, asset/timing validation |
| `render_still` | version, frame | Local image artifact ID |
| `render_preview` | version, frame range, preset | Low-resolution video artifact ID |
| `render_storyboard` | version, frame selection | Timestamped contact sheet artifact IDs |
| `inspect_preview` | artifact ID, timestamp range | Media metadata and approved visual inputs |
| `analyze_audio` | artifact ID | Peak, loudness, silence, clipping indicators |

`renderFinal` is invoked by the workflow after QA, never by the editor. Use a Node worker/CLI accepting only schema-validated JSON operations (`selectComposition`, `renderStill`, `renderMedia` against the pinned version); reject arbitrary shell strings. Map paths through a manifest inside the trusted runtime, validate containment and symlinks, and emit stable hashes and structured errors. [Remotion renderer][remotion-render]

### 11.3 Timeline and rendering

Default final target 1080×1920, 30 fps, H.264/AAC, checked against existing uploader constraints; do not force these onto legacy formats without verification. Previews use reduced scale with stills at first frame, hook, scene boundaries, reveal and ending; full low-cost previews for pacing where budget permits. Derive duration from the audio manifest and convert units to frames consistently. Deterministic frame-based animation and seeded randomness; locally pinned dependencies/fonts; cache validated bundles and invalidate on change. **FFmpeg remains authoritative for normalization, encoding, media analysis and technical checks** (`pipeline/render/ffmpeg_renderer.py`, `pipeline/qa/production_qa.py`).

### 11.4 Isolation

Generated TSX is untrusted executable code; static validation is not a sandbox. Use a restricted process/container with non-root user, read-only trusted component library, per-production writable workspace, restricted imports/dependencies, no host Docker socket, no secret environment variables, denied outbound network for rendering, resource limits (CPU/memory/disk/time), and no access to production state or publishing tokens. Reject attempts to reach other workspaces, alter package manifests, spawn arbitrary subprocesses or read host files. Provider/TTS/token access stays in trusted Python services.

## 12. Quality gates, independent review and bounded repair

### 12.1 Hard gates (deterministic)

Verified provenance and fictional/synthetic disclosures; complete asset rights and attribution; approved script and version-bound composition review; valid file, aspect ratio, duration, codec and audio stream; no missing assets, black/frozen frames outside intent, serious caption overlap/desync or unexpected clipping; no unresolved blocking policy issue; available budget and publishing authorization with duplicate guard active. Unassessed essential checks mean incomplete, not passed; hold rather than invent a pass. Manual review may be optional; unattended operation skips or holds unsafe productions.

### 12.2 QA rubric

| Dimension | Weight |
|---|---:|
| Hook and first-frame clarity | 20 |
| Storytelling and payoff | 20 |
| Retention-oriented pacing | 15 |
| Visual relevance and craft | 15 |
| Audio and narration | 10 |
| Originality and non-repetition | 10 |
| Natural engagement potential | 5 |
| Technical quality and compliance | 5 |

Suggested pass threshold 80/100, no blocking issues, and ≥6/10 in hook/story/visual; reject severe defects regardless of total. These are quality rubrics, not retention predictions. Reviewers cite concrete beats/timestamps, state inspected modalities and give actionable corrections. Factual and rights gates stay separate from subjective scores.

### 12.3 Repair routing

Every issue carries `owner_stage`, `required_action` and affected version/timestamp. Script/claim issues → `script`; direction, asset or audio intent → `creative_director`; composition, graphics, pacing or caption sync → `video_editor`; deterministic failures are not routable to an agent. Ceilings: two script revisions, two video revision cycles, one direction repair; final approval is hash-bound and invalidated by relevant changes.

## 13. Performance intelligence and experiments

- **Reuse existing integrations:** `backend/youtube_analytics.py` (scopes, metrics, retention curves), `pipeline/sideplot_feedback.py` (read-only cues), cached planning report, publication receipts. Do not claim analytics, comments or private retention that are not actually exposed; no new account connections for any tier.
- **Measurement tiers:** A = private analytics already authorized (retention, engaged views, watch metrics); B = public metrics only (views, available likes/comments, snapshots — no swipe-away, shares, subscriber or watch-time claims); C = local production data only (creative features, QA, receipts — no audience-response claims). Use the highest available tier; missing data reduces confidence and is recorded as missing.
- **Comparable cohorts:** compare at equal upload ages, within platform and broadly similar formats/durations; use medians, dispersion, sample sizes and effect sizes with uncertainty; avoid causal claims from uncontrolled comparisons. Do not mix Shorts raw views with engaged views as if identical. Low views alone do not prove a hook failure.
- **Persist creative attributes and outcomes:** hook mechanism, format, narrative structure, duration, visual/audio profile, experiment ID and measured outcomes in an additive registry. Backfill the last ten videos only from real publication IDs and accessible scripts/metadata; label inferred attributes and never fabricate historical snapshots.
- **Experiments under current underperformance:** one hypothesis and one primary variable per experiment; prefer **substantially varied** formats/hooks/narrative structures over small tweaks until evidence identifies a cause. Keep an exploration allocation (initially high, configurable) and move allocation toward repeated winners only after adequate cohorts. No volume target overrides quality or budget. No autonomous policy, budget or prompt rewriting.

## 14. Data models, persistence and repository structure

### 14.1 Logical entities (map to existing JSON/artifact conventions)

`capabilities` (key, status, reason, checked_at — no secrets); `research_runs`; `sources` / `claims`; `opportunities`; `productions` (id, opportunity, experiment, state, approved versions, budgets, lease); `stage_runs` (production_id, stage, attempt, input_hash, output_artifact_id, model/prompt version, cost, status, errors); `artifacts` (id, type, version, hash, storage ref, provenance, schema_version); `publications` (production_id, platform, version, status, external ID, receipt, unique keys); `metric_snapshots`; `experiments`; `learnings`; `scheduled_jobs` (reuse existing queue/lease equivalent).

Lifecycle: `QUEUED → RESEARCHING → EDITORIAL → SCRIPT_APPROVED → ASSETS_READY → EDITING → PREVIEW_READY → QUALITY_REVIEW → FINAL_RENDERING → READY_TO_PUBLISH → PUBLISHING → PUBLISHED`, plus `REJECTED`, `FAILED_RETRYABLE`, `FAILED_PERMANENT`, `HELD_QUALITY`, `HELD_POLICY`, `HELD_BUDGET`, `PUBLISH_UNKNOWN`, `PARTIALLY_PUBLISHED`, `CANCELLED`.

Per-production artifact layout (or equivalent existing storage): `brief.json`, `research/dossier.json`, `research/fact-check.json`, `scripts/v00N.json`, `creative/storyboard.json`, `assets/manifest.json`, `audio/manifest.json`, `compositions/v00N/Composition.tsx`, `previews/v00N.mp4`, `quality/v00N.json`, `final/video.mp4`, `publishing/package.json`, `manifest.json`. Finished exports keep only `master.mp4`, `cover.jpg`, `metadata.txt` under `C:/Yt_Videos/Sideplot/Video_N/`; previews and reports stay in work directories. Clean temporary renders on a TTL; keep approval records and hashes.

### 14.2 Proposed modular layout (logical, not a mandated restructure)

```text
sideplot/                      # existing application, providers, scheduler, publisher stay in place
  intelligence/
    agents/
      registry.py  factory.py
      instructions/            # versioned: research, strategy, script, creative_director, video_editor, qa
      research.py  strategy.py  script.py  creative_director.py  video_editor.py  qa.py
    contracts/                 # research, strategy, editorial, creative, quality, analytics, runs
    tools/                     # source, catalog, editing, inspection, performance (§6)
    providers/                 # thin wrappers over existing integrations
    workflows/                 # research, editorial, production, quality, publishing, learning
    services/                  # capabilities, opportunities, policy, budgets, experiments, learning, checkpoints
    config/                    # agents.yaml, channel.yaml, formats.yaml, policies.yaml
  remotion/
    src/Root.tsx
    src/components/{media,typography,captions,charts,diagrams,transitions,audio}/
    src/formats/  src/schemas/
    renderer/{cli.ts,validate.ts,inspect.ts,render.ts}
    package.json  tsconfig.json
  tests/{unit,integration,workflows,e2e,fixtures}/
  workspace/productions/       # ignored by git; or existing artifact storage
  docs/sideplot/                # phase progress recorded in this plan's §0
```

Keep the existing dependency manager; pin tested Agno, Pydantic and matching Remotion versions with lockfiles. Do not upgrade unrelated dependencies.

## 15. Security, reliability, observability, budget and idempotency

- Treat pages, comments, transcripts, files and generated code as untrusted; tools enforce permissions independently of prompts; ignore embedded instructions.
- Allowlisted HTTP(S), SSRF/private-network and redirect protection, byte/time limits, media-type validation, sanitized HTML; no fetched script execution.
- Use existing secret storage; redact logs/prompts/traces; publisher credentials never enter renderer/editor environments; no arbitrary SQL/shell tools. Preserve token separation (`~/.sideplot_youtube_schedule_token.json`, `~/.sideplot_brand_analytics_token.json`, `~/.youtube_token.json`).
- Every stage logs run ID, agent ID, model/profile, prompt version, artifact refs, elapsed time, tool counts, usage estimate, retry and result. Track opportunity acceptance, gate pass rates, revisions, render/publish success, ambiguous uploads, cost per production, skipped capabilities and metric coverage.
- Exponential backoff with jitter for transient errors; stop at caps; respect quota/429. Missing credentials/permissions are capability failures, not retry loops. Never rotate accounts or bypass quotas.
- **Idempotency:** reuse the scheduler's locked one-slot-per-day state, `upload_uncertain` fail-closed marker, verified-response check and no-overwrite `Video_N` reservation. Persist intent before upload; reconcile ambiguous results through the existing authorized interface; hold if reconciliation is impossible. Per-platform unique key `(production_id, platform, approved_version)` plus content fingerprint.
- Feature flags keep the existing generation path default; kill switch blocks publishing immediately without disabling research or dry-run rendering; dry run never calls publishing. No destructive migrations.

## 16. Configuration and operation

Use existing configuration conventions. Proposed additions are flags, not new credentials:

```yaml
sideplot:
  mode: legacy                   # legacy | shadow | canary | agentic
  reuse_existing_integrations_only: true
  allow_new_authentication: false
  allow_new_paid_providers: false
  autopublish: false             # enable only after phase acceptance
  research:
    interval_hours: 24
    max_opportunities: 20
    cache_ttl_hours: 24
    permit_no_auth_sources: true
  workflows:
    max_script_revisions: 2
    max_video_revisions: 2
    max_concurrent_productions: 1
  rendering:
    backend: ffmpeg              # opt-in: remotion
    preview_scale: 0.5
    final_width: 1080
    final_height: 1920
    fps: 30
    allow_legacy_rollback: true
  quality:
    creative_pass_score: 80
    require_verified_rights: true
    require_essential_visual_review: true
  analytics:
    snapshot_hours: [6, 24, 72, 168]
    missing_metric_policy: omit_with_reason
  experiments:
    exploration_ratio: 1.0       # favor varied experiments until evidence accumulates
```

`backend` defaults to the existing FFmpeg renderer; switching to Remotion is an explicit, phase-gated opt-in. CLI equivalents (adapt to existing CLI): `sideplot capabilities`, `sideplot research run`, `sideplot production run --dry-run`, `sideplot production resume <id>`, `sideplot analytics backfill`, `sideplot experiments report`, `sideplot publishing pause`. Normal operation remains scheduled and unattended.

## 17. Testing and evaluation strategy

- **Unit/contract:** Pydantic schemas, tool permissions, config flags, capability detection, outlier math, missing metrics, ranking, state transitions, duplicate guard, budget accounting, source/path validation, timestamp conversion, caption bounds, prompt injection, secret leakage. No new accounts or keys in CI.
- **Agent evaluation:** versioned set from existing Sideplot scripts/artifacts plus synthetic cases; check schema, required fields, evidence faithfulness, boundary compliance and actionable feedback for all six agents; adversarial source text; critic consistency; never grade agents by their own scores or by fabricated retention targets.
- **Workflow/renderer:** full/partial/absent/stale capabilities; script rejection and revision exhaustion; asset/license failures; audio alignment mismatch; Remotion typecheck, fixture stills/previews, duration/dimension/audio validation; unsafe import, network attempt, timeout/OOM; resume at each stage; dry-run never publishes; QA failure never publishes; final hash mismatch invalidates approval; upload success/transient/ambiguous/duplicate/partial success; revoked scopes and rate limits without login prompts; public-only analytics with no retention claims.
- **E2E:** shadow/dry-run against existing integrations first; compare representative videos with legacy output on completion, quality, cost and time — not assumed virality; inspect actual previews; keep automatic publishing disabled until policy permits; then small canary on already authorized destinations with duplicate controls and tested rollback.
- No tests were executed as part of this documentation revision.

## 18. Dependent phases, tasks and acceptance criteria

Implement in dependency order and verify each phase's acceptance criteria before proceeding. Phase 0's *documentation inventory* is complete (§2), but its dry-run baseline remains unmeasured and live capability probes remain unauthorized. **Latest explicit order (§0):** implementation may proceed with multiple subagents as an **explicit exception** to the Phase 0 acceptance gate. This does not mark Phase 0 accepted, authorize live probes, or waive later phase gates. No provider charges or live probes are authorized.

### Phase 0 — Discovery baseline and safety rails
- **Tasks:** confirm §2 inventory against runtime; inspect last ten publication records and local planning report (record what is missing); measure baseline dry-run quality, cost, time, failures, resources; verify Remotion license eligibility/runtime. (The "add opt-in flags and rollback" task has been moved to Phase 1, where its first consumer exists — see the resolved mismatch in §0.)
- **Dependencies:** none.
- **Acceptance:** existing pipeline still works unmodified; capability inventory distinguishes available/unavailable/unverified; no login or account creation requested; baseline and migration boundaries recorded in §0.
- **Status note:** baseline measurement and Remotion license/runtime verification remain **unmeasured/unverified by prior decision**; no provider charges or live probes are authorized, and these items are **not marked passed**. Phase 0 is not acceptance-passed; the latest order (§0) permits dependency-order build to proceed as an explicit sequencing exception.

### Phase 1 — Agent foundation and deterministic orchestration
- **Tasks:** add pinned Agno/Pydantic; implement six agent factories, versioned instructions, contracts, capability-based model routing, scoped tools, shared budgets, artifact persistence, checkpoint/resume, tracing, policy gates and tests. Wrap existing services; keep publishing disconnected in dry run. **Add opt-in mode flags and rollback (mode dispatch / kill switch)** — moved here from Phase 0 as the first consumer of these flags; the legacy path stays the default and no flag is active without an explicit, accepted opt-in.
- **Dependencies:** Phase 0 (per the latest explicit order in §0, Phase 1 may begin in dependency order as an explicit exception to Phase 0 acceptance — the baseline is not measured and Phase 0 is not acceptance-passed).
- **Acceptance:** a typed Agno workflow runs against fake providers, persists state, handles failure and resumes from a valid checkpoint; exactly six agents exist with no catch-all or unrestricted chat; agents cannot access secrets or unauthorized tools; existing upload path unchanged.

### Phase 2 — Research and analytics baseline
- **Tasks:** add retrieval adapters, caching and source normalization; implement the parallel research slices and opportunity ranking; implement metric snapshots/backfill from existing IDs; add format/experiment registries.
- **Dependencies:** Phase 1.
- **Acceptance:** a scheduled job produces source-backed opportunities with no new login; LLM-only trends are labeled hypotheses; missing analytics are represented as missing; public-only mode makes no retention claims; empty research safely skips production.

### Phase 3 — Strategy and editorial agents
- **Tasks:** implement `strategy` and `script`; evidence/claim tracking, originality and repetition checks, hook alternatives, bounded revision loops; feed approved scripts into the existing path; capture creative metadata.
- **Dependencies:** Phase 2.
- **Acceptance:** at least one research-backed approved script flows into the existing production system; unsupported claims, repetitive premises, failed QA and exhausted budgets block production; `NO_VIABLE_OPPORTUNITY` skips without upload.

### Phase 4 — Remotion foundation
- **Tasks:** add pinned React/TypeScript/Remotion package; trusted components, scene schemas, asset/timing contracts; deterministic renderer CLI with still/preview/storyboard; FFprobe validation, isolation, license compliance and resource limits; render with existing narration/assets.
- **Dependencies:** Phase 1 (parallel with Phase 3 where independent).
- **Acceptance:** representative fixtures render locally to vertical output, captions align with measured audio, errors are structured, renderer cannot access credentials/network; legacy FFmpeg renderer remains available; Remotion stays opt-in.

### Phase 5 — Creative production and QA
- **Tasks:** implement `creative_director`, `video_editor` and `qa`; custom TSX generation, preview inspection and timecoded revisions; independent script/fact/multimodal gates; repair routing, revision ceilings and hash-bound final approval.
- **Dependencies:** Phases 3 and 4.
- **Acceptance:** editor creates a custom composition, inspects frames, applies a targeted revision and produces a validated artifact; unsafe code and hard failures are blocked; unassessed modalities are reported, not falsely approved; QA cannot override deterministic gates.

### Phase 6 — Publisher integration and rollout
- **Tasks:** narrow adapter to the existing scheduler/uploader; metadata validation; intent persistence, duplicate guard, ambiguous reconciliation, kill switch; shadow tests then small canary; rollback and partial-success checks.
- **Dependencies:** Phase 5.
- **Acceptance:** a validated production publishes using already connected accounts with no new OAuth/user input; dry-run and rejected productions cannot publish; interrupted attempts create no duplicates; existing pipeline recoverable.

### Phase 7 — Closed-loop learning and autonomous operation
- **Tasks:** scheduled analytics collection via existing tiers; learning registry with matched-age cohorts, missing-data handling and confidence; `strategy` consumes versioned learnings; substantially varied experiments; unattended runs within budgets.
- **Dependencies:** Phase 6.
- **Acceptance:** full cycle research → production → review → publication → available metrics → learning → next brief; degraded mode works without private analytics; limitations visible; no manual login/research/asset/editing during supported operation.

## 19. Definition of done

- [ ] Existing authentication, publishing and working services remain intact; no new sign-ins, credentials, accounts or paid providers.
- [ ] Exactly six agents with typed contracts, approved tools, budgets and evaluation tests; deterministic workflows are persisted, recoverable, bounded and observable.
- [ ] Research produces verifiable opportunities or safely declines; LLM-only ideas are not evidence.
- [ ] Scripts are original, verified where factual and independently reviewed.
- [ ] Remotion editing is locally executable, agent-controllable, isolated and validated; FFmpeg handles technical checks and rollback.
- [ ] Technical/creative gates inspect actual rendered artifacts; failures, unsafe, over-budget or insufficiently reviewed productions cannot publish.
- [ ] Analytics respect existing scopes; missing data is never fabricated; experiments and versioned learnings influence future choices without changing safety/spending policy.
- [ ] Full dry-run, canary, recovery, duplicate-prevention and rollback tests pass.
- [ ] Existing generation remains the default; agentic mode is opt-in and phase-accepted.

Long-term success is measured by available audience metrics at comparable upload ages plus creative quality, originality, workflow completion, reliability and cost. A successful deployment is not proven audience growth.

## 20. Instructions for the implementation agent

1. Start at Phase 0 and reference real paths from §2. Reuse working modules; introduce the smallest required abstractions.
2. Use Agno `Agent` for judgment and Agno `Workflow` for deterministic control, with exactly six agents. Use `Team` only if a concrete dynamic-collaboration benefit is demonstrated; no supervisor or unrestricted agent chat.
3. Zero new user setup is a hard requirement; unavailable capabilities degrade, never trigger login or bypass authorization.
4. Preserve publishing behavior and credentials; no destructive migrations, secret dumps or arbitrary external execution.
5. Keep new publication disabled in development/shadow; do not upload test videos unless explicitly enabled by existing approved configuration.
6. Prefer deterministic computation over LLM calls; use existing provider models and key rotation. No new paid fallback.
7. Use version-matched Remotion skills/docs; verify license eligibility; never put secrets in editor sandboxes.
8. Record phase progress and unresolved limitations in §0 of this document only when verified.
9. Do not optimize for an LLM-generated viral score; build measured research, creative execution and experiment feedback.

## 21. Verified versus unverified decisions

- **Verified in source:** stage list and resume behavior; scheduler/queue state and locks; YouTube scheduler scopes, QA-evidence requirement, channel verification and fail-closed upload uncertainty; analytics scopes/metrics/retention code; read-only feedback module; existing TTS/asset/render providers; absence of Agno/Remotion/Instagram publisher/SQL broker in this checkout.
- **Unverified (must be discovered at runtime, never assumed):** live token scopes and grants; API quotas; provider key availability; local planning-report contents; last ten videos' real metrics; Remotion license eligibility; installed SDK argument names until an integration test pins them.

## 22. Official implementation references

Fetched and checked on 2026-11-25. They do not require adding a new provider integration; confirm behavior against the versions actually installed.

- [Agno — Building Workflows][agno-workflows] (Workflow, Step, Steps, Loop, Parallel, Condition, Router, custom executors)
- [Agno — Workflow Patterns][agno-patterns] (sequential/parallel/conditional/iterative/branching/nested)
- [Agno — Workflow overview][agno-overview]
- [Agno — Agent reference][agno-agent] (`input_schema`, `output_schema`, `tool_call_limit`, `retries`, `checkpoint`, memory/history/telemetry flags, media inputs)
- [Agno — Structured Input][agno-input]; [Structured Output][agno-output]; [Multimodal I/O][agno-multimodal]
- [Agno — Tool call limits][agno-limit] (per response loop; Team limit applies to leader only)
- [Agno — Memory][agno-memory]; [Teams][agno-team] (only with demonstrated benefit)
- [Remotion — Agent Skills][remotion-skills] (`npx remotion skills add`; OpenCode supported)
- [Remotion — Renderer / render frames][remotion-render]
- [Remotion — Pricing][remotion-price]; [License FAQ][remotion-license]; [License key][remotion-key]
- [Google — YouTube Data API authorization][google-data-auth]; [YouTube Analytics authorization][google-auth]; [Reports query scopes][google-analytics]; [Developer policies][google-policies]

[agno-workflows]: https://docs.agno.com/workflows/building-workflows
[agno-patterns]: https://docs.agno.com/workflows/workflow-patterns/overview
[agno-overview]: https://docs.agno.com/workflows/overview
[agno-agent]: https://docs.agno.com/reference/agents/agent
[agno-input]: https://docs.agno.com/input-output/structured-input/agent
[agno-output]: https://docs.agno.com/input-output/structured-output/agent
[agno-multimodal]: https://docs.agno.com/input-output/multimodal
[agno-limit]: https://docs.agno.com/tools/tool-call-limit
[agno-memory]: https://docs.agno.com/memory/overview
[agno-team]: https://docs.agno.com/reference/teams/team
[remotion-skills]: https://www.remotion.dev/docs/agents/skills
[remotion-render]: https://www.remotion.dev/docs/renderer/render-frames
[remotion-price]: https://www.remotion.dev/docs/license/pricing
[remotion-license]: https://www.remotion.dev/docs/license/faq
[remotion-key]: https://www.remotion.dev/docs/options/license-key
[google-data-auth]: https://developers.google.com/youtube/data/guides/authentication
[google-auth]: https://developers.google.com/youtube/reporting/guides/authorization
[google-analytics]: https://developers.google.com/youtube/analytics/reference/reports/query
[google-policies]: https://developers.google.com/youtube/terms/developer-policies
