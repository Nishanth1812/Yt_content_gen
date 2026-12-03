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
