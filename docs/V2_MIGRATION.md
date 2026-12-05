# V2 migration and operator status

This note records current interfaces and limits. It does not imply that the
unfinished lane integrations are complete.

## State and queue migration

Run state uses `pipeline.run_state` and schema version 2 (`schema_version: 2`).
Legacy manifests migrate automatically and retain a backup; legacy artifacts
are not trusted for resume. Preserve the workspace and backups before migration.

The publish queue is SQLite at the database path reported by the owner CLI
(`YT_PUBLISH_DB` can configure it). A legacy JSON queue is imported once and
backed up. The owner commands are:

```text
python -m backend.publish_cli status
python -m backend.publish_cli reconcile JOB_ID --outcome scheduled --note "Verified remotely"
python -m backend.publish_cli pause
python -m backend.publish_cli resume
```

Check `status` and reconcile every `UNCERTAIN` upload against the remote
platform before replay. Recovery details are in [publishing-recovery.md](publishing-recovery.md).

## Lane and QA status

ClipNova's `render_shot_plan` route in `pipeline/render/lane_routes.py` is
opt-in. Existing MoviePy/ffmpeg lane render paths are unchanged; cut-over to
`render_timeline` is not complete.

`p4_story_gates()` exists in `pipeline/qa/gates.py` but is not wired into the
Sideplot QA run. The trend gate runs lexically unless a semantic judge is
injected. ClipNova wires `narration_fits_edit` into its runner and records
narration length beside each voiceover in a `.duration.json` sidecar. Hook
typography uses bundled Montserrat (OFL) in `pipeline/clipnova/fonts/`.

See [V2_RELEASE_CHECKLIST.md](V2_RELEASE_CHECKLIST.md) for owner-only release
verification and sign-off items.
