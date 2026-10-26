# Trend-First Viral Content Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the top trend found at stage 2 the mandatory subject for generated Shorts, fallbacks, validation, and visual asset discovery.

**Architecture:** Preserve the existing `TrendingTopic` list, but introduce an explicit `primary_trend`/`trend_topic` value at the generation and rendering boundaries. Prompt enforcement, deterministic fallback generation, and validation will share that value; no new dependency or network service is required.

**Tech Stack:** Python 3.11, unittest, dataclasses, existing OpenRouter/Gemini/Groq generation, existing Pexels/asset manager.

## Global Constraints

- Do not expose or log API keys.
- Keep trend alignment separate from unsupported factual claims; existing claim-risk gates remain mandatory.
- Preserve backward compatibility when callers provide no trend.
- Keep CPU-only rendering behavior unchanged.

---

### Task 1: Make story generation trend-locked

**Files:**
- Modify: `pipeline/ai_story_generator.py`
- Modify: `pipeline/story_generator.py`
- Modify: `pipeline/dynamic_story_generator.py`
- Test: `tests/test_trend_first_content.py`

**Interfaces:**
- Add `primary_trend: Optional[str] = None` to `batch_generate_stories()` and `generate_ai_story()`.
- Add `trend_topic: str = ""` to `StoryOutput`.
- Add `trend_topic: str | None = None` to `generate_dynamic_story()`.

- [ ] Write tests asserting the generation prompt labels the primary trend as mandatory, includes secondary trends separately, and deterministic fallback scripts contain the trend.
- [ ] Run the focused test; it must fail before implementation because the new parameter/field is absent.
- [ ] Update prompt construction, raw-story conversion, cache-key context, and fallback calls to carry the primary trend.
- [ ] Set `StoryOutput.trend_topic` and the blueprint topic to the primary trend when present.
- [ ] Run the focused test and confirm it passes.

### Task 2: Enforce trend alignment before scoring

**Files:**
- Modify: `pipeline/quality_validator.py`
- Modify: `pipeline/viral_strategy.py`
- Test: `tests/test_trend_first_content.py`

**Interfaces:**
- Add `required_trend: str | None = None` to `validate_story_content()`.
- Add `required_trend: str | None = None` to `score_story()` and `select_best_story()`.

- [ ] Write tests asserting an off-topic story is rejected and an aligned story passes the trend gate.
- [ ] Run the focused test to confirm the missing keyword arguments fail.
- [ ] Implement normalized token overlap across the story concept, hook, script, and blueprint; require at least two meaningful trend tokens or one exact multiword phrase.
- [ ] Add trend alignment to audit metrics and use it as a selection tie-breaker without changing the existing 100-point quality scale.
- [ ] Run focused tests and confirm both rejection and selection behavior.

### Task 3: Wire the selected trend through orchestration and visuals

**Files:**
- Modify: `run_pipeline.py`
- Modify: `pipeline/run_state.py`
- Test: `tests/test_trend_first_content.py`

**Interfaces:**
- Add serialized `trend_topic` support with an empty-string default for old artifacts.
- Add optional `trend_topic` to `_generate_visual_queries()` and `get_visual_clips()`.

- [ ] Write tests asserting the primary trend is first in visual queries and survives story serialization/deserialization.
- [ ] Run the focused test to confirm the new wiring is absent.
- [ ] Pass `selected_trend.topic` into AI generation, both deterministic fallback paths, validation, candidate selection, and background/direct visual fetching.
- [ ] Print a clear `Trend lock` line at stage 4 and persist the selected trend in the script artifact.
- [ ] Run focused tests and confirm old serialized stories still deserialize.

### Task 4: Full verification and handoff

**Files:**
- Modify: `tests/test_trend_first_content.py` as needed for coverage.

- [ ] Run `.venv-impl/Scripts/python.exe -m unittest discover -s tests -v`.
- [ ] Run `.venv-impl/Scripts/python.exe run_pipeline.py --candidates 1` with configured keys and verify logs show a selected trend, trend lock, trend-first visual query, and a trend-aligned script.
- [ ] Run `git diff --check`.
- [ ] Review generated artifacts to confirm `trend_topic` is persisted without secrets.
