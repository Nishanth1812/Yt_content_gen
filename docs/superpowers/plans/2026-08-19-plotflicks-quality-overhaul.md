# PlotFlicks Quality Overhaul Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make PlotFlicks narrative Shorts story-led, emotionally expressive, audio-synchronized, visually deliberate, and measurable without changing ClipNova.

**Architecture:** Add a validated production-performance contract beside the existing six-stage story blueprint. The contract becomes the source for segmented Fish Audio narration, measured audio timing, visual beats, captions, effects, and QA artifacts. Preserve existing single-track/fallback behavior for legacy stories and provider outages so each slice remains deployable.

**Tech Stack:** Python 3.11, `unittest`, `requests`, `pydub`, MoviePy 1.x, FFmpeg/ffprobe when available, OpenRouter `/api/v1/audio/speech`, Fish Audio S2.1 TTS cues, existing Groq/Gemini/story and MoviePy renderer modules.

**Spec:** `docs/superpowers/specs/2026-08-19-plotflicks-quality-overhaul-design.md`

## Global Constraints

- PlotFlicks narrative pipeline only; ClipNova behavior and public CLI remain unchanged.
- Default TTS model is `fish-audio/s2.1-pro-free:free`, with automatic Chatterbox then Edge-TTS fallback.
- No API key, `.env`, generated media, or cache artifact may be staged.
- Existing `StoryOutput`, `process_audio`, and `assemble_advanced_video` callers remain backward-compatible through optional parameters.
- Every slice is test-first, leaves the suite runnable, and gets an atomic commit on `dev`.
- The requested output remains 9:16 at `(1080, 1920)` and the existing 15–60 second content bounds.

---

### Task 1: Add the narrative performance contract

**Files:**
- Create: `pipeline/performance_plan.py`
- Modify: `pipeline/story_generator.py`
- Modify: `pipeline/story_contract.py`
- Modify: `pipeline/ai_story_generator.py`
- Modify: `pipeline/run_state.py`
- Test: `tests/test_performance_plan.py`
- Modify: `tests/test_story_contract.py`

**Interfaces:**
- Consumes: structured contract dictionaries already parsed by `parse_contract_variants`.
- Produces: `PerformancePlan`, `NarrationSegment`, `build_performance_plan(payload, narration)`, `validate_performance_plan(plan)`, and `StoryOutput.performance_plan`.

- [ ] **Step 1: Write the failing data-model test**

```python
import unittest

from pipeline.performance_plan import (
    NarrationSegment,
    build_performance_plan,
    validate_performance_plan,
)


class TestPerformancePlan(unittest.TestCase):
    def test_builds_segmented_plan_with_fish_emotion_cues(self):
        payload = {
            "narration_segments": [
                {"id": "hook", "text": "The door opened by itself.", "emotion": "whispering", "beat_role": "hook"},
                {"id": "reveal", "text": "The timestamp was tomorrow.", "emotion": "shocked", "beat_role": "reveal", "pause_before": 0.25},
            ],
            "audio_cues": [{"at_segment": "reveal", "kind": "reveal_hit", "intensity": 0.7}],
        }

        plan = build_performance_plan(payload, "The door opened by itself. The timestamp was tomorrow.")

        self.assertEqual([item.segment_id for item in plan.segments], ["hook", "reveal"])
        self.assertEqual(plan.segments[0].cue_text(), "[whispering] The door opened by itself.")
        self.assertTrue(validate_performance_plan(plan).passed)

    def test_legacy_contract_gets_deterministic_segments(self):
        plan = build_performance_plan({}, "The room was empty. Then the light moved.")

        self.assertEqual(len(plan.segments), 2)
        self.assertEqual(plan.segments[0].beat_role, "hook")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the focused test and confirm the missing-module failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_performance_plan -v`

Expected: FAIL because `pipeline.performance_plan` does not yet exist.

- [ ] **Step 3: Implement the smallest contract module**

Create frozen dataclasses with safe defaults:

```python
@dataclass(frozen=True)
class NarrationSegment:
    segment_id: str
    text: str
    emotion: str = "neutral"
    delivery: str = "natural"
    intensity: float = 0.5
    pause_before: float = 0.0
    pause_after: float = 0.0
    emphasis: tuple[str, ...] = ()
    beat_role: str = "setup"

    def cue_text(self) -> str:
        cue = self.emotion.strip()
        return f"[{cue}] {self.text.strip()}" if cue and cue != "neutral" else self.text.strip()
```

`build_performance_plan` must ignore malformed/empty segments, split legacy narration on sentence boundaries, clamp pauses to `0.0–2.0`, clamp intensity to `0.0–1.0`, and make the first segment `hook`. `validate_performance_plan` returns a `ValidationResult`-style object with explicit reasons for empty text, no segments, invalid pauses, or non-contiguous IDs.

- [ ] **Step 4: Run the focused test and then the existing contract tests**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_performance_plan tests.test_story_contract -v`

Expected: PASS, with legacy contract parsing unchanged.

- [ ] **Step 5: Connect the plan to `StoryOutput` and resume serialization**

Add `performance_plan: Optional[PerformancePlan] = None` to `StoryOutput`. Extend `serialize_story` and `deserialize_story` with a JSON-safe `performance_plan` field; missing fields deserialize as `None`. In `_raw_to_story`, build the plan from the structured contract or deterministic sentence fallback and keep `visual_beats`/`audio_direction` backward-compatible.

- [ ] **Step 6: Add a resume round-trip regression test**

```python
def test_performance_plan_survives_resume_serialization(self):
    story = StoryOutput(
        voice_script="The light moved.",
        subtitle_script=[("The light moved.", 0.0, 1.0)],
        hook_line="The light moved.",
        duration_seconds=15.0,
        performance_plan=build_performance_plan({}, "The light moved."),
    )

    restored = deserialize_story(serialize_story(story))

    self.assertEqual(restored.performance_plan.segments[0].text, "The light moved.")
```

- [ ] **Step 7: Run tests and commit the slice**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_performance_plan tests.test_story_contract tests.test_run_state tests.test_trend_first_content -v`

Commit:

```powershell
git add pipeline/performance_plan.py pipeline/story_generator.py pipeline/story_contract.py pipeline/ai_story_generator.py pipeline/run_state.py tests/test_performance_plan.py tests/test_story_contract.py
git commit -m "feat: add PlotFlicks narrative performance contract"
```

---

### Task 2: Add OpenRouter Fish Audio TTS with safe fallbacks

**Files:**
- Create: `pipeline/audio/openrouter_tts.py`
- Modify: `pipeline/audio/processor.py`
- Modify: `core/config.py`
- Modify: `.env.example`
- Test: `tests/test_openrouter_tts.py`
- Modify: `tests/test_audio_pipeline.py`

**Interfaces:**
- Consumes: `NarrationSegment.cue_text()`, `OPENROUTER_API_KEY` through `openrouter_keys()`, optional local reference audio.
- Produces: `OpenRouterTTSConfig.from_env()`, `OpenRouterTTSProvider.synthesize(text, output_path)`, `TTSResult`, and provider metadata returned by `process_audio`.

- [ ] **Step 1: Write request-shape and raw-byte tests**

```python
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from pipeline.audio.openrouter_tts import (
    OpenRouterTTSConfig,
    OpenRouterTTSProvider,
    build_speech_payload,
)


class TestOpenRouterTTS(unittest.TestCase):
  def test_build_speech_payload_uses_fish_model_and_emotion_text(self):
    config = OpenRouterTTSConfig(model="fish-audio/s2.1-pro-free:free", voice="")

    payload = build_speech_payload("[whispering] The door opened.", config)

    self.assertEqual(payload["model"], "fish-audio/s2.1-pro-free:free")
    self.assertTrue(payload["input"].startswith("[whispering]"))
    self.assertEqual(payload["response_format"], "mp3")
    self.assertNotIn("voice", payload)


  def test_provider_writes_nonempty_raw_audio_and_generation_id(self):
    response = Mock(status_code=200, content=b"ID3fake-mp3", headers={"X-Generation-Id": "gen-1"})
    response.raise_for_status = Mock()

    with TemporaryDirectory() as directory:
        output = Path(directory) / "voice.mp3"
        provider = OpenRouterTTSProvider(
            api_key="test-key",
            config=OpenRouterTTSConfig(),
            requester=Mock(return_value=response),
        )

        with patch("pipeline.audio.openrouter_tts.measure_audio_duration", return_value=1.0):
            result = provider.synthesize("[scared] Run.", output)

        self.assertEqual(output.read_bytes(), b"ID3fake-mp3")
        self.assertEqual(result.generation_id, "gen-1")
```

- [ ] **Step 2: Run tests and confirm they fail for the missing provider**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_openrouter_tts -v`

Expected: FAIL because the provider module and request builder do not yet exist.

- [ ] **Step 3: Implement the provider with bounded HTTP behavior**

Use `requests.post` with `Authorization: Bearer <key>`, `Content-Type: application/json`, a 60-second timeout, and the configured base URL. Send `model`, `input`, and `response_format`; add `voice` only when non-empty. Reject non-2xx responses, empty bodies, bodies larger than 20 MiB, and files that cannot be measured after writing. Never include the API key in exception text or result metadata.

`OpenRouterTTSConfig.from_env()` reads:

```python
model = os.getenv("OPENROUTER_TTS_MODEL", "fish-audio/s2.1-pro-free:free")
voice = os.getenv("OPENROUTER_TTS_VOICE", "").strip()
response_format = os.getenv("OPENROUTER_TTS_RESPONSE_FORMAT", "mp3").strip().lower()
reference_audio = os.getenv("OPENROUTER_TTS_REFERENCE_AUDIO", "").strip()
reference_text = os.getenv("OPENROUTER_TTS_REFERENCE_TEXT", "").strip()
```

Reference audio is validated as a regular local file before any future voice-cloning payload is built. Keep the first slice’s request shape compatible with the documented standard TTS body; reference handling is included only when the configured file exists and the model supports it.

- [ ] **Step 4: Run focused tests and add the `.env.example` template**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_openrouter_tts -v`

Add placeholders, never real credentials:

```text
PLOTFLICKS_TTS_PROVIDER=openrouter
OPENROUTER_TTS_MODEL=fish-audio/s2.1-pro-free:free
OPENROUTER_TTS_VOICE=
OPENROUTER_TTS_REFERENCE_AUDIO=
OPENROUTER_TTS_REFERENCE_TEXT=
OPENROUTER_TTS_RESPONSE_FORMAT=mp3
```

- [ ] **Step 5: Integrate provider selection without breaking existing callers**

In `AudioProcessor._generate_tts`, choose OpenRouter when `tts_provider` is `openrouter` and `openrouter_keys().has_keys` is true. On provider error, print a provider-safe warning and continue to Chatterbox or Edge-TTS. Add provider/model/voice/reference hash to `audio_cache_key`. Return stage metadata such as `tts_provider`, `tts_model`, and `fallback_used` without returning credentials.

- [ ] **Step 6: Test fallback and cache invalidation**

```python
def test_openrouter_failure_falls_back_to_existing_tts(self):
    config = SimpleNamespace(
        tts_provider="openrouter",
        use_chatterbox=False,
        chatterbox_fallback=True,
        cache_enabled=False,
    )
    with patch("pipeline.audio.processor.openrouter_keys", return_value=_FakeRing("key")), \
         patch("pipeline.audio.processor.OpenRouterTTSProvider.synthesize", side_effect=RuntimeError("upstream")), \
         patch("pipeline.audio.processor.generate_enhanced_audio", return_value=2.0):
        path, duration, stages = process_audio("A script.", "Mystery", 15.0, config=config)

    self.assertTrue(stages["tts"])
    self.assertTrue(stages["fallback_used"])
```

Also assert that changing `OPENROUTER_TTS_MODEL` or `OPENROUTER_TTS_VOICE` changes the cache key.

- [ ] **Step 7: Run the audio/provider tests and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_openrouter_tts tests.test_audio_pipeline tests.test_model_config -v`

Commit:

```powershell
git add pipeline/audio/openrouter_tts.py pipeline/audio/processor.py core/config.py .env.example tests/test_openrouter_tts.py tests/test_audio_pipeline.py
git commit -m "feat: add OpenRouter Fish Audio TTS fallback chain"
```

---

### Task 3: Make segmented audio timing authoritative

**Files:**
- Create: `pipeline/audio/timeline.py`
- Modify: `pipeline/audio/processor.py`
- Modify: `pipeline/audio/timing.py`
- Modify: `pipeline/run_pipeline.py`
- Test: `tests/test_audio_timeline.py`
- Modify: `tests/test_audio_pipeline.py`

**Interfaces:**
- Consumes: `PerformancePlan`, a segment synthesizer returning measured files, and existing music/SFX mixers.
- Produces: `TimedNarrationSegment`, `AudioTimeline`, `build_audio_timeline(plan, measured_durations)`, `compose_segment_audio(segment_paths, plan, output_path)`, and `align_subtitle_script(subtitle_script, source_duration, audio_duration, timeline=None)`.

- [ ] **Step 1: Write the failing timeline tests**

```python
import unittest

from pipeline.audio.timeline import build_audio_timeline
from pipeline.performance_plan import PerformancePlan, NarrationSegment


class TestAudioTimeline(unittest.TestCase):
    def test_segmented_narration_tracks_real_durations_and_pauses(self):
        plan = PerformancePlan(segments=(
            NarrationSegment("hook", "The door opened.", pause_after=0.25, beat_role="hook"),
            NarrationSegment("reveal", "The timestamp was tomorrow.", pause_before=0.5, beat_role="reveal"),
        ))
        result = build_audio_timeline(plan, {"hook": 1.2, "reveal": 1.8})

        self.assertEqual(result.segments[0].start, 0.0)
        self.assertEqual(result.segments[0].end, 1.2)
        self.assertEqual(result.segments[1].start, 1.95)
        self.assertEqual(result.duration_seconds, 3.75)

    def test_timeline_rejects_negative_segment_duration(self):
        plan = PerformancePlan(segments=(
            NarrationSegment("hook", "The door opened.", beat_role="hook"),
        ))

        with self.assertRaisesRegex(ValueError, "duration"):
            build_audio_timeline(plan, {"hook": 0.0})
```

- [ ] **Step 2: Run the timeline tests and observe the missing-module failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_audio_timeline -v`

Expected: FAIL because `pipeline.audio.timeline` is missing.

- [ ] **Step 3: Implement timeline math and deterministic segment composition**

Use `pydub.AudioSegment` for segment files and explicit `AudioSegment.silent` pauses. Record each segment’s actual start/end, emotion, beat role, and source path. Export the concatenated artifact with the requested suffix and measure its final duration. A zero/negative measured segment fails before mixing; a missing segment file fails with its segment ID. Keep the pure timing function independent from FFmpeg so its arithmetic can be tested without media files.

- [ ] **Step 4: Keep legacy one-track behavior as the fallback path**

If `performance_plan` is absent, `AudioProcessor` keeps its current TTS → processing → SFX → music path. If a segmented provider fails, fall back to the existing one-track provider path and mark `fallback_used=True`. This ensures older serialized runs and manually constructed `StoryOutput` instances remain usable.

- [ ] **Step 5: Align captions and visual beats from measured timing**

Add a timeline-aware path to `align_subtitle_script`: for each performance segment, create word-group captions within the measured segment interval; retain the existing scale-based function for legacy tuples. Clamp every caption to `[0, timeline.duration_seconds]`, maintain monotonic intervals, and ensure no caption crosses a segment boundary.

- [ ] **Step 6: Connect `run_pipeline.py` to persist audio metadata**

Pass `story.performance_plan` into `process_audio`, update `story.subtitle_script` from the returned timeline, and save the timeline summary in the audio stage artifact and `performance_plan.json`. Resume logic must reuse only an artifact whose audio file and timing metadata both exist.

- [ ] **Step 7: Run timing, audio, resume, and smoke tests; commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_audio_timeline tests.test_audio_pipeline tests.test_run_state tests.test_smoke -v`

Commit:

```powershell
git add pipeline/audio/timeline.py pipeline/audio/processor.py pipeline/audio/timing.py pipeline/run_pipeline.py tests/test_audio_timeline.py tests/test_audio_pipeline.py
git commit -m "feat: make measured narration timing authoritative"
```

---

### Task 4: Build beat-driven visual and caption timing

**Files:**
- Create: `pipeline/edit_timeline.py`
- Modify: `run_pipeline.py`
- Modify: `pipeline/advanced_visual_assembler.py`
- Modify: `pipeline/asset_manager.py`
- Test: `tests/test_edit_timeline.py`
- Modify: `tests/test_trend_first_content.py`
- Modify: `tests/test_media_sync_and_effects.py`

**Interfaces:**
- Consumes: `PerformancePlan`, `AudioTimeline`, selected visual assets, and existing `ClipSegment` support.
- Produces: `EditBeat`, `EditTimeline`, `build_edit_timeline(story, audio_timeline, assets)`, and optional `edit_timeline` input to `assemble_advanced_video`.

- [ ] **Step 1: Write the failing edit-timeline tests**

```python
from types import SimpleNamespace

from pipeline.audio.timeline import AudioTimeline, TimedNarrationSegment
from pipeline.edit_timeline import build_edit_timeline
from pipeline.performance_plan import NarrationSegment, PerformancePlan


def make_plan():
    return PerformancePlan(segments=(
        NarrationSegment("hook", "The door opened.", beat_role="hook"),
        NarrationSegment("middle", "Then the timestamp changed.", beat_role="escalation"),
        NarrationSegment("reveal", "It was dated tomorrow.", beat_role="reveal"),
    ))


def test_edit_timeline_maps_story_roles_to_measured_audio_intervals():
    story = SimpleNamespace(performance_plan=make_plan())
    audio = AudioTimeline(duration_seconds=6.0, segments=(
        TimedNarrationSegment("hook", 0.0, 1.0, "neutral", "hook"),
        TimedNarrationSegment("middle", 1.0, 4.5, "neutral", "escalation"),
        TimedNarrationSegment("reveal", 4.5, 6.0, "neutral", "reveal"),
    ))

    timeline = build_edit_timeline(story, audio, ["a.mp4", "b.mp4", "c.mp4"])

    self.assertEqual((timeline.beats[0].start, timeline.beats[0].end), (0.0, 1.0))
    self.assertEqual(timeline.beats[-1].effect, "reveal")


def test_edit_timeline_does_not_schedule_effects_outside_video():
    story = SimpleNamespace(performance_plan=make_plan())
    audio = AudioTimeline(duration_seconds=2.0, segments=(
        TimedNarrationSegment("hook", 0.0, 0.75, "neutral", "hook"),
        TimedNarrationSegment("middle", 0.75, 1.5, "neutral", "escalation"),
        TimedNarrationSegment("reveal", 1.5, 2.0, "neutral", "reveal"),
    ))

    timeline = build_edit_timeline(story, audio, ["a.mp4"])

    self.assertTrue(all(0.0 <= beat.start < beat.end <= timeline.duration_seconds for beat in timeline.beats))
```

- [ ] **Step 2: Run the tests and observe the missing-module failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_edit_timeline -v`

Expected: FAIL because `pipeline.edit_timeline` is missing.

- [ ] **Step 3: Implement deterministic beat mapping**

Create immutable `EditBeat` fields for `start`, `end`, `asset_path`, `direction`, `transition`, `effect`, and `caption_style`. Map `hook` to a restrained hook zoom, `escalation` to a cut/push-in, and `reveal` to a reveal accent. If the LLM omits a query or asset, use the existing category/mood asset selector. Never create zero-length or out-of-bounds intervals.

- [ ] **Step 4: Make visual queries consume performance intent**

Update `_generate_visual_queries` and `get_visual_clips` to prioritize plan beat queries/directions, then the selected trend, then category and mood fallbacks. Preserve the existing trend-first test when no performance plan is present.

- [ ] **Step 5: Feed the timeline to the renderer without removing the legacy path**

Add `edit_timeline=None` to `assemble_advanced_video`. When provided, use its beat intervals and effect names; otherwise retain current pacing calculation. Keep the existing partial hook-config merge so old archetype overrides cannot raise missing-key errors.

- [ ] **Step 6: Align kinetic captions to the timeline**

Update `build_kinetic_subtitle_clips` to prefer measured `story.subtitle_script` intervals and use 2–5 word groups, with emphasis words highlighted only when declared by the performance plan. Keep the existing safe-margin and fallback text rendering.

- [ ] **Step 7: Run edit, renderer, and trend tests; commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_edit_timeline tests.test_media_sync_and_effects tests.test_quality_gates tests.test_trend_first_content -v`

Commit:

```powershell
git add pipeline/edit_timeline.py run_pipeline.py pipeline/advanced_visual_assembler.py pipeline/asset_manager.py tests/test_edit_timeline.py tests/test_media_sync_and_effects.py tests/test_trend_first_content.py
git commit -m "feat: align PlotFlicks edits to narrative beats"
```

---

### Task 5: Add audio/render quality gates and run artifacts

**Files:**
- Create: `pipeline/audio/qa.py`
- Modify: `pipeline/quality_validator.py`
- Modify: `run_pipeline.py`
- Modify: `pipeline/artifacts.py`
- Test: `tests/test_audio_qa.py`
- Modify: `tests/test_quality_gates.py`
- Modify: `tests/test_run_state.py`

**Interfaces:**
- Consumes: final audio path, `AudioTimeline`, `StoryOutput`, rendered video path, and `PipelineConfig`.
- Produces: `validate_audio_artifact(path, expected_duration)`, `validate_timeline_bounds(timeline)`, and richer `qa_report.json`/manifest stage artifacts.

- [ ] **Step 1: Write failing QA tests**

```python
def test_audio_qa_rejects_missing_audio_file(self):
    result = validate_audio_artifact(Path("missing.mp3"), expected_duration=20.0)
    self.assertFalse(result.passed)
    self.assertIn("not found", result.reason.lower())


def test_timeline_qa_rejects_caption_outside_audio_duration(self):
    result = validate_timeline_bounds(
        AudioTimeline(duration_seconds=4.0, segments=()),
        [("late", 3.0, 5.0)],
    )
    self.assertFalse(result.passed)
    self.assertIn("bounds", result.reason.lower())
```

- [ ] **Step 2: Run focused QA tests and confirm failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_audio_qa -v`

Expected: FAIL because `pipeline.audio.qa` is missing.

- [ ] **Step 3: Implement dependency-light audio QA**

Check file existence and non-zero size first. Use `wave` for WAV and `pydub`/FFmpeg probing for compressed audio when available. Compare duration with an absolute tolerance of `0.25` seconds. If loudness measurement is unavailable, return a passing duration result with `loudness_measured=False`; never fabricate a loudness number.

- [ ] **Step 4: Integrate QA into the pipeline**

Add audio and timeline results to `qa_report.json`, add `performance_plan.json` beside the selected script, and include provider, model, measured duration, cache hit, fallback status, and QA booleans in `manifest.json`. A failed audio/timeline gate prevents final success and records the exact reason.

- [ ] **Step 5: Preserve and test resume behavior**

Update resumability checks so an audio stage is reusable only when its output file and timing summary are present. Existing legacy manifests without timing summaries remain resumable through the old one-track path.

- [ ] **Step 6: Run QA/resume/full focused tests and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_audio_qa tests.test_quality_gates tests.test_run_state tests.test_artifacts tests.test_smoke -v`

Commit:

```powershell
git add pipeline/audio/qa.py pipeline/quality_validator.py run_pipeline.py pipeline/artifacts.py tests/test_audio_qa.py tests/test_quality_gates.py tests/test_run_state.py
git commit -m "feat: add audio timeline and render quality gates"
```

---

### Task 6: Refine cinematic defaults and document the operating model

**Files:**
- Modify: `pipeline/advanced_visual_assembler.py`
- Modify: `pipeline/hooks_config.py`
- Modify: `pipeline/pacing_config.py`
- Modify: `core/config.py`
- Modify: `README.md`
- Modify: `PIPELINE.md`
- Test: `tests/test_render_defaults.py`

**Interfaces:**
- Consumes: beat-driven effects from `EditTimeline` and existing archetype/pacing config.
- Produces: restrained default effects, explicit configuration documentation, and a regression suite for quality settings.

- [ ] **Step 1: Write failing defaults tests**

```python
def test_plotflicks_default_effects_are_restrained(self):
    self.assertLessEqual(VIRAL_CONFIG["pattern_interrupt_duration"], 0.18)
    self.assertFalse(VIRAL_CONFIG["hook_rgb_glitch_enabled"])
    self.assertLessEqual(get_pacing_preset("mystery")["pattern_interrupt_base_times"].count(1.0), 1)
```

- [ ] **Step 2: Run the focused test and confirm the default mismatch**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_render_defaults -v`

Expected: FAIL if the current renderer defaults exceed the restrained style contract.

- [ ] **Step 3: Adjust only default behavior**

Keep effect functions and public names stable. Disable RGB glitch by default, reduce interrupt frequency/intensity, keep the first hook punch-in short, and reserve reveal flash for `EditBeat.effect == "reveal"`. Do not remove existing explicit settings so experiments can still opt in.

- [ ] **Step 4: Document setup and quality tuning**

Document `.env.example`, Fish Audio configuration, fallback order, segment/timeline artifacts, the distinction between viral scoring and guaranteed reach, and the read-only benchmark command. Include a short troubleshooting section for missing FFmpeg, rate limits, and absent reference audio.

- [ ] **Step 5: Run renderer, documentation-adjacent, and full unit tests; commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest discover -s tests -v`

Commit:

```powershell
git add pipeline/advanced_visual_assembler.py pipeline/hooks_config.py pipeline/pacing_config.py core/config.py README.md PIPELINE.md tests/test_render_defaults.py
git commit -m "feat: refine PlotFlicks cinematic defaults and docs"
```

---

### Task 7: Final verification and handoff

**Files:**
- None unless verification exposes a regression; fixes get their own focused commit.

- [ ] **Step 1: Confirm only intended files were added by this overhaul**

Run: `git status --short`

Expected: the pre-existing user working-tree changes remain visible, and no `.env`, media, cache, build output, or ClipNova-only file is staged.

- [ ] **Step 2: Run the complete test suite**

Run: `.\.venv-impl\Scripts\python.exe -m unittest discover -s tests -v`

Expected: exit code `0` with no failures or errors.

- [ ] **Step 3: Compile all changed Python modules**

Run: `.\.venv-impl\Scripts\python.exe -m py_compile pipeline/performance_plan.py pipeline/audio/openrouter_tts.py pipeline/audio/timeline.py pipeline/audio/qa.py pipeline/edit_timeline.py pipeline/story_generator.py pipeline/story_contract.py pipeline/ai_story_generator.py pipeline/audio/processor.py pipeline/audio/timing.py pipeline/quality_validator.py pipeline/advanced_visual_assembler.py pipeline/run_state.py run_pipeline.py`

Expected: no output and exit code `0`.

- [ ] **Step 4: Scan staged diffs for secrets and inspect commit scope**

Run: `git diff --cached | Select-String -Pattern 'OPENROUTER_API_KEY=|GEMINI_API_KEY=|GROQ_API_KEY=|PEXELS_API_KEY=|Bearer [A-Za-z0-9]' -CaseSensitive:$false`

Expected: no credential values or bearer tokens.

Run: `git log --oneline --decorate -8`

Expected: the spec commit and each verified PlotFlicks slice appear as separate, descriptive commits on `dev`.

- [ ] **Step 5: Run a mocked dry-run smoke path**

Run the existing pipeline entry point with API/TTS providers patched in a test harness, verify that `performance_plan.json`, `qa_report.json`, `manifest.json`, and the final video path are produced, and confirm the dry run never calls YouTube upload code.

- [ ] **Step 6: Report the handoff**

Summarize changed files, tests run, commit hashes, the OpenRouter configuration needed for production generation, and the intentional pre-existing worktree changes left untouched.
