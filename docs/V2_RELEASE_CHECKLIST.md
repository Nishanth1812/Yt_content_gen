# v2.0.0 Release Checklist

Record the command or review performed, result, date, and evidence location for each item before release sign-off.

## Agent-verified evidence

- [ ] **Agent-verified:** Run the full offline suite: `python -m pytest -q -m "not ffmpeg and not windows and not network"`; record the result and evidence location.
- [ ] **Agent-verified:** Review and record the known-failure list in `ci/known_failures.txt`.

## OWNER ONLY — release acceptance

Agents must not perform or mark these owner actions complete.

- [ ] **OWNER ONLY — Windows baseline run:** Run the Windows baseline using `.venv-impl/Scripts/python.exe`; record command, result, date, and evidence.
- [ ] **OWNER ONLY — first GitHub CI observation:** Observe the first GitHub CI run and record its result and evidence.
- [ ] **OWNER ONLY — reconciling uncertain publish-queue uploads:** Reconcile any uncertain publish-queue uploads with `python -m backend.publish_cli reconcile`; record the result.
- [ ] **OWNER ONLY — approving factual claims:** Review and approve factual claims in release materials.
- [ ] **OWNER ONLY — creating the v2.0.0 tag:** After release evidence and changes are reviewed, create the `v2.0.0` tag and record its commit.

## Decisions recorded

- **Lane cut-over to `render_timeline` (P5 Task 2): deferred.** Shipped MoviePy and ffmpeg render paths are unchanged. `render_shot_plan` in `pipeline/render/lane_routes.py` is opt-in. Revisit only with parity evidence on finished-video output.
- **Story claim and timing gates in Sideplot QA (P4): not wired.** `p4_story_gates()` exists and is tested. Wiring it would block every Sideplot run until claims are approved, which is an owner step. Wire it once the claim-approval path exists.
- **Semantic judge for trend alignment (P4): not added.** Trend alignment runs lexically. A judge adds an LLM call per story and a new failure mode; add it only when a measured need appears.
- **Delegation model: gpt-6-luna via codex.** The opencode roster in AGENTS.md is disabled in this environment, so the deepseek and glm split could not be applied. Re-enable opencode before the next delegated round.
