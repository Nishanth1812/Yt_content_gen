# Model and Render Compatibility Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Restore reliable video generation by migrating Gemini calls to a current model/SDK path, replacing retired Groq defaults, and aligning MoviePy with the pipeline's existing rendering API.

**Architecture:** Centralize provider model IDs in one small configuration module. Route all Gemini text calls through one adapter using the current Google GenAI SDK, while retaining a temporary legacy fallback for already-created environments. Pin MoviePy to the 1.x API used by the renderer so all existing composition/effect calls remain compatible.

**Tech Stack:** Python 3.11, Google GenAI Python SDK, Groq Python SDK, MoviePy, unittest.

## Global Constraints

- Gemini default model: `gemini-3.7-flash`.
- Groq defaults: `openai/gpt-oss-120b` and `openai/gpt-oss-20b`.
- Gemini 3.x requests must not send deprecated temperature/top-p/top-k overrides.
- MoviePy must remain below 2.0 until the renderer is fully migrated to MoviePy 2 APIs.
- API keys remain environment variables and must never be written to source or tests.

---

### Task 1: Add provider configuration and regression tests

**Files:**
- Create: `core/model_config.py`
- Create: `tests/test_model_config.py`

- [x] **Step 1: Write failing tests** for the new defaults and environment overrides.
- [x] **Step 2: Run the focused test and confirm it fails because the module does not exist.**
- [x] **Step 3: Implement centralized constants with safe defaults.**
- [ ] **Step 4: Run the focused test and confirm it passes.** Blocked by the workspace virtualenv pointing to a missing base Python executable.

### Task 2: Migrate Gemini calls through one adapter

**Files:**
- Create: `core/gemini_client.py`
- Modify: `pipeline/trending_searcher.py`
- Modify: `pipeline/ai_story_generator.py`
- Modify: `pipeline/metadata_generator.py`
- Modify: `core/api_router.py`
- Modify: `pyproject.toml`

- [x] **Step 1: Add a focused adapter test with a fake SDK client.**
- [x] **Step 2: Run it red.**
- [x] **Step 3: Implement `generate_gemini_text()` using `google.genai.Client.models.generate_content()` and only `max_output_tokens`; keep a legacy fallback for existing environments.**
- [x] **Step 4: Replace every hard-coded Gemini model and direct legacy call with the adapter.**
- [ ] **Step 5: Run focused provider tests and compile checks.** Blocked by the workspace virtualenv pointing to a missing base Python executable.

### Task 3: Replace retired Groq model defaults

**Files:**
- Modify: `core/model_config.py`
- Modify: `pipeline/ai_story_generator.py`
- Modify: `pipeline/trending_searcher.py`
- Modify: `core/api_router.py`
- Create or modify: `tests/test_model_config.py`

- [x] **Step 1: Assert the old `compound-beta` and retired Llama defaults are absent.**
- [x] **Step 2: Use current production model IDs with a quality-first primary and fast fallback.**
- [ ] **Step 3: Run the provider tests.** Blocked by the workspace virtualenv pointing to a missing base Python executable.

### Task 4: Align MoviePy dependency with renderer API

**Files:**
- Modify: `pyproject.toml`
- Modify: `run_pipeline.py`
- Test: `tests/test_model_config.py`

- [x] **Step 1: Add a dependency contract test requiring MoviePy `<2.0`.**
- [x] **Step 2: Pin the dependency and make thumbnail extraction use a v1-compatible import fallback.**
- [ ] **Step 3: Run dependency/static checks and the full unittest suite when Python is available.** Blocked by the workspace virtualenv pointing to a missing base Python executable.

### Task 5: Verify the complete repair

**Files:**
- No source changes unless verification finds a regression.

- [ ] **Step 1: Reinstall the environment dependencies, including `google-genai` and MoviePy 1.x.** Must be run in the user's working Python environment.
- [ ] **Step 2: Run all tests and compile checks.**
- [ ] **Step 3: Run a one-candidate pipeline smoke test and verify a final MP4 is created.**
