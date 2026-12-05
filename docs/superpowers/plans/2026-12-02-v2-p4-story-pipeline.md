# V2 P4 Story Pipeline Implementation Plan

> For agentic workers: use superpowers:subagent-driven-development or superpowers:executing-plans; steps use - [ ] checkboxes.

**Goal:** Make story generation reproducible, attributable, semantically reviewed and safe to publish.

**Architecture:** Keep existing entry points and add shared contracts around provider requests, story inputs and evidence. Independent work lands on disjoint files before sequential runner integration; gates fail closed using P1 and artifacts use P2 run state.

**Tech Stack:** Python, pytest, P1 QA gates and atomic I/O, P2 RunState.

**Spec:** `docs/superpowers/specs/2026-12-02-v2-overhaul-design.md` (P4 and traceability).

## Global Constraints

- Preserve current CLIs, supplied author content, per-archetype `FRUIT_ARCHETYPE_BANKS`, run-unique surreal beds, wrong-fruit/colour/caption/frozen checks and finished exports containing only `master.mp4`, `cover.jpg`, `metadata.txt` under `<output_root>/<Channel>/`.
- Apply `docs/SIDEPLOT_STYLE.md` to Sideplot; do not touch finished runs without approval.
- One AI call per candidate; preserve provider retries, rotation and failover. Do not edit render/QA modules owned by P1b/P1c except gate registration.
- Agents never commit, reset, checkout, stash or delete tracked files. Checkpoint: `git diff --stat`, list changed files, stop; owner commits.
- Linux: `python -m pytest -q -m "not ffmpeg and not windows and not network"`. Owner Windows: `.venv-impl/Scripts/python.exe`; prepend `/c/Users/Devab/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe/ffmpeg-7.1.1-full_build/bin` to PATH for ffmpeg.
- Maximum three parallel agents, medium effort; serialize shared-file edits. Preserve provenance and invalidate incompatible caches on rollback.

## Review Focus

1. Provider authentication failure remains typed and records attempts (Task 1).
2. Changed novelty context cannot hit an old cache entry (Task 2).
3. Missing semantic judge fails closed rather than reverting to lexical overlap (Task 3).
4. Approval for an earlier claim ledger cannot approve changed claims (Task 4).
5. Missing alignment evidence cannot approve a first-two-seconds hook (Task 6).

---

### Task 1: Provider and shared writer contract

**Files:** Modify `core/gemini_client.py:439`, `pipeline/story_engine.py:1496`, `pipeline/sideplot_story_workflow.py:24`; Create `pipeline/story_contract.py`; Test `tests/test_story_provider_contract.py`.
**Parallel group:** A. **Effort:** medium.
**Interfaces:** Consumes existing provider router; Produces `StoryBrief` (topic, constraints, author_content, fiction), `StoryAttempt` (provider, model, error), `StoryProviderError` with attempts, and a shared validation contract for all writers and reviewers.

- [ ] Write mocked tests `test_selected_provider_first_and_failover_recorded`, `test_auth_failure_is_typed_not_parse_error`, `test_fallback_preserves_brief_and_review`, and `test_author_content_unchanged`: assert selected provider is first, actual attempts and causes survive, fallback uses identical brief and review, and author text is unchanged.
- [ ] Run `python -m pytest tests/test_story_provider_contract.py -q`; expect FAIL.
- [ ] Route the requested provider first while retaining existing failover; raise typed provider errors separately from JSON parse repair. Record actual provider/model, attempts and fallback reasons; normalize every writer and reviewer onto the typed brief, including fiction labels. Preserve one call per candidate.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint.

### Task 2: Complete cache identity

**Files:** Create `core/cache_keys.py`; Modify `pipeline/story_engine.py:1496`; Test `tests/test_story_cache_keys.py`.
**Parallel group:** Sequential after Task 1. **Effort:** medium.
**Interfaces:** Produces `cache_key(**inputs: Any) -> str`; consumes Task 1 story request and provider identity.

- [ ] Write `test_canonical_key_order` asserting `cache_key(a=1,b=2) == cache_key(b=2,a=1)` and `test_each_prompt_input_invalidates` asserting distinct keys when prompt text, model, provider, style document hash, constraints or originality context changes. Test old cache format misses and novelty-rejected hits are not returned.
- [ ] Run `python -m pytest tests/test_story_cache_keys.py -q`; expect FAIL.
- [ ] Implement SHA-256 over canonical sorted JSON; include all prompt inputs and `used_concepts` in the key before lookup, validate hits against current novelty and constraints, and continue bypassing cache for multi-candidate runs.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint.

### Task 3: Semantic topic and honest scores

**Files:** Create `pipeline/topic_check.py`; Modify `pipeline/trend_alignment.py:41`, `pipeline/title_ctr.py:103`, `pipeline/story_engine.py:1324`; Create `tests/fixtures/story_score_golden.json`; Test `tests/test_story_semantics.py`.
**Parallel group:** Sequential after Task 2. **Effort:** medium.
**Interfaces:** Produces `topic_matches(brief: str, candidate: str, *, judge: Callable[[str, str], float] | None = None, threshold: float = 0.6) -> bool`.

- [ ] Write tests using injected judges: `0.59` rejects, `0.6` accepts, unrelated text with matching words rejects, paraphrase accepts, and absent/unavailable judge fails closed. Golden fixtures compare a faithful title/opening against a sensational unrelated one: punctuation, numbers and buzzwords alone cannot outrank fit.
- [ ] Run `python -m pytest tests/test_story_semantics.py -q`; expect FAIL.
- [ ] Implement semantic topic validation with an injectable embedding or LLM judge; planner's call: missing judge raises a clear configuration error. Keep lexical checks only as warnings. Require story alignment and truth/fit review before explicitly uncalibrated craft scores; assess the opening and thumbnail together.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint.

### Task 4: Claim ledger and approval gate

**Files:** Create `pipeline/claims.py`; Test `tests/test_claims_gate.py`.
**Parallel group:** B. **Effort:** medium.
**Interfaces:** Consumes P1 `Gate`, `GateContext`, `GateResult`, `Status`; Produces `Claim(text, source_url, quote)`, `ClaimLedger.require_approved(run_dir: Path) -> None`, `ClaimsNotApproved`, `claims_gate(ctx: GateContext) -> GateResult`.

- [ ] Write `test_missing_source_or_approval_blocks`, `test_approved_ledger_passes`, `test_changed_claim_invalidates_approval`, and `test_explicit_fiction_is_not_factual_verification`. Assert missing/unreadable evidence raises `ClaimsNotApproved`, gate returns blocking FAIL, and approval is tied to the canonical ledger fingerprint.
- [ ] Run `python -m pytest tests/test_claims_gate.py -q`; expect FAIL.
- [ ] Persist each factual claim with URL and supporting quote; require explicit owner approval of the exact ledger for ClipNova commentary and all factual copy. Planner's call: approved ledger stores the SHA-256 of canonical claims; empty factual ledger fails, explicit fiction is labelled and does not assert factual verification. Gate returns PASS only when applicable evidence is approved.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint.

### Task 5: Deterministic variant history

**Files:** Modify `pipeline/dynamic_story_generator.py:790`; Create `pipeline/variant_history.py`; Test `tests/test_story_variants.py`.
**Parallel group:** C. **Effort:** medium.
**Interfaces:** Produces `choose_variant(archetype: str, candidates: Sequence[str], recent: Sequence[str], batch: Sequence[str], rng: random.Random) -> str`.

- [ ] Write tests proving identical seeds reproduce non-fruit and fruit beats; batch variants do not repeat when alternatives exist; persisted recent IDs are avoided; exhausted choices raise a visible error rather than silently duplicate; distinct archetypes retain their own banks.
- [ ] Run `python -m pytest tests/test_story_variants.py -q`; expect FAIL.
- [ ] Use a local seeded RNG for every template beat, record seed and variant ID, persist recent usage, and select outside recent and batch history. Planner's call: generate and record a cryptographic seed when absent; fail visibly on exhaustion for owner review.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint.

### Task 6: Timed opening evidence

**Files:** Create `pipeline/story_timing_gate.py`; Test `tests/test_story_timing_gate.py`.
**Parallel group:** B, after Task 4. **Effort:** medium.
**Interfaces:** Consumes P1 `GateContext` and `GateResult`; Produces `first_two_seconds_gate(ctx: GateContext) -> GateResult`.

- [ ] Write tests that measured aligned narration plus a documented visualizable anomaly by `2.0` seconds passes; `2.01`, missing anomaly, missing alignment and malformed timing yield blocking FAIL or ERROR for human review.
- [ ] Run `python -m pytest tests/test_story_timing_gate.py -q`; expect FAIL.
- [ ] Read measured alignment and visual anomaly evidence from `ctx.extra`; emit evidence and fail closed when missing or late. Planner's call: evidence uses `hook_start_s` and `anomaly_start_s`, each measured in seconds, and `anomaly_description`.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint.

### Task 7: Metadata binding and integration

**Files:** Modify `pipeline/metadata_generator.py`, `pipeline/sideplot_planner.py`, `run_pipeline.py:1164`, `pipeline/qa/gates.py` (registration only); Test `tests/test_story_pipeline_integration.py`.
**Parallel group:** Sequential after Tasks 1–6. **Effort:** medium.
**Interfaces:** Consumes P2 `RunState.inputs_fingerprint(inputs: Mapping[str, Any]) -> str`, `can_resume_stage(name: str) -> bool`; P1 `run_gates` and `finalize_qa_report`; Tasks 1–6 interfaces.

- [ ] Write integration tests asserting changed script or packaging inputs invalidate metadata even when JSON parses; unchanged inputs and intact artifact resume; fallback carries identical brief and review; distinct candidate seeds/variants are recorded; unapproved factual claims and missing timed evidence block publication in the final report.
- [ ] Run `python -m pytest tests/test_story_pipeline_integration.py -q`; expect FAIL.
- [ ] Bind metadata artifact to `inputs_fingerprint` of actual script and all packaging inputs; require matching fingerprint and P2 artifact integrity before resume. Wire writer attempts, shared brief, cache, seed/history and the two gates into relevant lanes; finalize report after all gates. Preserve Sideplot fiction and factual distinctions and do not modify render modules.
- [ ] Run the same command; expect PASS.
- [ ] Checkpoint.

## Phase exit checklist

- [ ] Mocked provider, novelty and fallback contracts pass; provider attempts and fallback provenance are visible.
- [ ] Changed script or packaging inputs invalidate metadata; unsupported factual claims require owner approval.
- [ ] Timed gate uses measured evidence; missing evidence blocks publication.
- [ ] Identical seeds reproduce beats; candidate batches avoid duplicate variants and record history.
- [ ] Run `python -m pytest -q -m "not ffmpeg and not windows and not network"`; report failures and skips.
- [ ] Confirm fruit banks, author content, existing CLIs and output rules remain intact; owner reviews phase.

## Finding coverage

| Task | Audit IDs |
|---|---|
| 1 | STY-01, STY-06, STY-11 |
| 2 | STY-02 |
| 3 | STY-04, STY-05 |
| 4 | STY-07 |
| 5 | STY-08, STY-09 |
| 6 | STY-10 |
| 7 | STY-03, integration of STY-01–11 |
