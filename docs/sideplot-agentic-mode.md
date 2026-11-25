# Sideplot 2.0 foundation — operator note

`SIDEPLOT_MODE` controls only the additive Phase 1 foundation in
`intelligence/workflows/foundation.py`. It does **not** change the existing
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
re-running billed steps. Declared per-agent `deadline_seconds` values are
**not** enforced as hard timeouts (see `sideplot-2.0-implementation-plan.md`
§0): Agno 3.2.1 has no cancellable `Agent.run` timeout, so the enforced
wall-clock ceiling is the shared budget, checked before each call.
