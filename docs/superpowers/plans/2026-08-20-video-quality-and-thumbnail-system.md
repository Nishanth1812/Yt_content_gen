# Video Quality and Thumbnail System Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make PlotFlicks and ClipNova produce deliberate, quality-gated edits and materially distinct, engaging vertical thumbnail packages.

**Architecture:** Add small, dependency-light shared modules for editorial decisions, visual measurements, and thumbnail composition. Adapt each renderer to consume the shared editorial contract without replacing its existing pipeline, then persist the selected thumbnail and QA evidence through the existing runners and manifests.

**Tech Stack:** Python 3.11, `unittest`, Pillow, NumPy, MoviePy 1.x, FFmpeg/ffprobe when available, existing artifact/manifest helpers.

**Spec:** `docs/superpowers/specs/2026-08-20-video-quality-and-thumbnail-system-design.md`

## Global Constraints

- Keep `run_pipeline.py` and ClipNova public CLI call patterns compatible; all new renderer parameters are optional.
- Keep the standard render canvas at `(1080, 1920)`; export standalone Shorts thumbnails at `(2160, 3840)`.
- Use no mandatory paid, network, vision-model, or image-generation dependency. Pillow/NumPy are the baseline.
- Produce `evidence_closeup`, `story_tension`, and `clean_cinematic` concepts; variants must differ in composition, copy, or emphasis, never only in accent colour.
- Thumbnail text is factual and brief: no more than four words. Omit it when an accurate compact phrase is unavailable.
- Preserve existing run-resume behavior; a new thumbnail/QA report may invalidate package/QA only, never valid audio or rendered-video artifacts.
- Never stage `.env`, credentials, cache artifacts, generated media, or existing user changes.
- Run focused tests before each commit using the exact test module named in the task.

---

## File Structure

| File | Responsibility |
| --- | --- |
| `pipeline/editorial_plan.py` | Immutable, serializable cross-pipeline edit decisions and safe builders. |
| `pipeline/visual_quality.py` | Deterministic frame measurements and report construction; no media I/O. |
| `pipeline/thumbnail_system.py` | Thumbnail briefs, three composition renderers, candidate scoring, selection, and report serialization. |
| `pipeline/edit_timeline.py` | Converts a PlotFlicks `EditorialPlan` into existing `EditTimeline` renderer values. |
| `pipeline/advanced_visual_assembler.py` | Applies PlotFlicks decisions with per-beat effect limits and returns opening-card data. |
| `pipeline/clipnova/editorial.py` | Creates highlight/commentary-driven editorial plans for ClipNova. |
| `pipeline/clipnova/render.py` | Applies ClipNova opening-only hook and action/reaction framing from its plan. |
| `run_pipeline.py`, `pipeline/clipnova/runner.py` | Sample frames, package thumbnail reports/assets, and persist manifest links. |
| `pipeline/quality_validator.py`, `pipeline/clipnova/qa.py` | Attach visual and thumbnail QA to existing technical output checks. |

## Task List

### Task 1: Add the shared editorial contract

**Files:**
- Create: `pipeline/editorial_plan.py`
- Create: `tests/test_editorial_plan.py`

**Interfaces:**
- Consumes: a pipeline name, measured duration, and ordered role/time mappings.
- Produces: `EditorialBeat`, `EditorialPlan`, `build_editorial_plan`, `validate_editorial_plan`, and `EditorialPlan.to_dict()`.

- [ ] **Step 1: Write the failing contract tests**

```python
from pipeline.editorial_plan import build_editorial_plan, validate_editorial_plan

def test_builds_contiguous_role_based_beats():
    plan = build_editorial_plan(
        "plotflicks", 6.0,
        [("hook", 0.0, 1.0), ("escalation", 1.0, 4.0), ("reveal", 4.0, 6.0)],
    )
    assert [beat.role for beat in plan.beats] == ["hook", "escalation", "reveal"]
    assert plan.beats[-1].effect == "reveal"
    assert validate_editorial_plan(plan).passed

def test_discards_invalid_intervals_and_uses_safe_defaults():
    plan = build_editorial_plan("clipnova", 5.0, [("action", 3.0, 2.0)])
    assert len(plan.beats) == 1
    assert plan.beats[0].role == "context"
    assert plan.beats[0].transition == "cut"
```

- [ ] **Step 2: Run the focused test to establish the missing-module failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_editorial_plan -v`

Expected: FAIL because `pipeline.editorial_plan` does not exist.

- [ ] **Step 3: Implement immutable serializable plan types and role policies**

```python
@dataclass(frozen=True)
class EditorialBeat:
    start: float
    end: float
    role: str
    transition: str = "cut"
    effect: str = "none"
    caption_style: str = "kinetic"
    motion_limit: float = 0.03

@dataclass(frozen=True)
class EditorialPlan:
    pipeline: str
    duration_seconds: float
    beats: tuple

def build_editorial_plan(
    pipeline: str, duration_seconds: float, intervals: Iterable[tuple[str, float, float]]
) -> EditorialPlan:
    valid = [
        (role, max(0.0, float(start)), min(float(duration_seconds), float(end)))
        for role, start, end in intervals
        if float(end) > float(start) and float(duration_seconds) > 0.0
    ]
    if not valid:
        valid = [("context", 0.0, max(0.01, float(duration_seconds)))]
    return EditorialPlan(
        pipeline=pipeline,
        duration_seconds=float(duration_seconds),
        beats=tuple(_make_editorial_beat(pipeline, role, start, end) for role, start, end in valid),
    )
```

Allow only `plotflicks` and `clipnova`; clamp all times into the known duration; discard reversed/empty inputs. If no interval survives, add one `context` beat covering the duration. Define explicit per-pipeline role policies so only a PlotFlicks `reveal` can default to a reveal effect and only ClipNova `action` can default to an action punch-in.

- [ ] **Step 4: Run focused tests and commit the foundation**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_editorial_plan -v`

Commit:

```powershell
git add pipeline/editorial_plan.py tests/test_editorial_plan.py
git commit -m "feat: add shared editorial plan contract"
```

### Task 2: Make PlotFlicks edit timelines consume the editorial contract

**Files:**
- Modify: `pipeline/edit_timeline.py`
- Modify: `tests/test_edit_timeline.py`
- Modify: `tests/test_renderer_timeline.py`

**Interfaces:**
- Consumes: `PerformancePlan`, `AudioTimeline`, selected assets, and optional `EditorialPlan`.
- Produces: the existing `EditTimeline`, with every `EditBeat.effect`, `transition`, and `caption_style` derived from its matching editorial beat.

- [ ] **Step 1: Extend the existing timeline test with an overriding plan**

```python
from pipeline.editorial_plan import build_editorial_plan

def test_editorial_plan_overrides_global_default_effects():
    story = SimpleNamespace(performance_plan=make_plan())
    audio = AudioTimeline(
        duration_seconds=6.0,
        segments=(
            TimedNarrationSegment("hook", 0.0, 1.0, "neutral", "hook"),
            TimedNarrationSegment("middle", 1.0, 4.5, "neutral", "escalation"),
            TimedNarrationSegment("reveal", 4.5, 6.0, "neutral", "reveal"),
        ),
    )
    plan = build_editorial_plan(
        "plotflicks", 6.0,
        [("hook", 0.0, 1.0), ("setup", 1.0, 4.5), ("reveal", 4.5, 6.0)],
    )
    timeline = build_edit_timeline(story, audio, ["a.mp4"], editorial_plan=plan)
    assert [beat.effect for beat in timeline.beats] == ["hook_zoom", "none", "reveal"]
```

- [ ] **Step 2: Run the focused test and confirm the absent keyword error**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_edit_timeline -v`

Expected: FAIL because `build_edit_timeline` has no `editorial_plan` parameter.

- [ ] **Step 3: Add the optional parameter without breaking existing callers**

```python
def build_edit_timeline(
    story: Any,
    audio_timeline: AudioTimeline,
    assets: Iterable[str],
    editorial_plan: EditorialPlan | None = None,
) -> EditTimeline:
    plan = editorial_plan or build_plotflicks_editorial_plan(story, audio_timeline)
    # Choose the beat whose range contains the timed narration midpoint.
```

Build PlotFlicks intervals from measured narration segments and their
`beat_role`; derive a clean-cut/none fallback for roles without a policy. Keep
visual-beat metadata as an explicit override only when it fits the editorial
beat’s allowed effect budget.

- [ ] **Step 4: Prove renderer compatibility and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_edit_timeline tests.test_renderer_timeline tests.test_render_defaults -v`

Commit:

```powershell
git add pipeline/edit_timeline.py tests/test_edit_timeline.py tests/test_renderer_timeline.py
git commit -m "feat: drive PlotFlicks edits from editorial beats"
```

### Task 3: Add dependency-light visual quality measurements

**Files:**
- Create: `pipeline/visual_quality.py`
- Create: `tests/test_visual_quality.py`

**Interfaces:**
- Consumes: RGB NumPy/Pillow frame arrays and labelled sample timestamps.
- Produces: `FrameQuality`, `VisualQualityReport`, `measure_frame_quality`, `evaluate_visual_samples`, and JSON-safe `to_dict()` data.

- [ ] **Step 1: Write failing image-only tests**

```python
def test_rejects_near_black_and_blurry_frames():
    black = np.zeros((64, 64, 3), dtype=np.uint8)
    blur = np.full((64, 64, 3), 120, dtype=np.uint8)
    assert measure_frame_quality(black).near_black
    assert measure_frame_quality(blur).low_detail

def test_marks_duplicate_samples_without_media_tools():
    frame = np.tile(np.arange(64, dtype=np.uint8), (64, 1))
    rgb = np.stack([frame, frame, frame], axis=2)
    report = evaluate_visual_samples([(0.0, rgb), (1.0, rgb.copy())])
    assert report.duplicate_pairs == ((0.0, 1.0),)
```

- [ ] **Step 2: Run the focused test to verify it fails**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_visual_quality -v`

Expected: FAIL because `pipeline.visual_quality` does not exist.

- [ ] **Step 3: Implement stable metrics and warning-only classification**

```python
def measure_frame_quality(frame: np.ndarray) -> FrameQuality:
    gray = frame.astype(np.float32).mean(axis=2)
    luminance = float(gray.mean())
    contrast = float(gray.std())
    sharpness = float(np.abs(np.diff(gray, axis=0)).mean() + np.abs(np.diff(gray, axis=1)).mean())
    return FrameQuality(
        luminance=luminance,
        contrast=contrast,
        sharpness=sharpness,
        near_black=luminance < MIN_LUMINANCE,
        low_detail=sharpness < MIN_SHARPNESS,
    )
```

Normalize inputs to RGB `uint8`, reject invalid dimensions with a structured
reason, and compare downscaled frame signatures to find duplicate pairs. Keep
thresholds as named module constants; this module reports warnings and never
opens videos or decides packaging.

- [ ] **Step 4: Run focused tests and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_visual_quality -v`

Commit:

```powershell
git add pipeline/visual_quality.py tests/test_visual_quality.py
git commit -m "feat: measure visual frame quality"
```

### Task 4: Build distinct thumbnail concepts and explainable selection

**Files:**
- Create: `pipeline/thumbnail_system.py`
- Create: `tests/test_thumbnail_system.py`

**Interfaces:**
- Consumes: a `ThumbnailBrief`, a mapping of named `PIL.Image.Image` source frames, target size, and visual-quality scores.
- Produces: `ThumbnailCandidate`, `ThumbnailPackage`, `build_thumbnail_brief`, `compose_thumbnail_candidates`, `select_thumbnail_candidate`, and `save_thumbnail_package`.

- [ ] **Step 1: Create failing three-composition tests**

```python
def test_creates_three_compositionally_distinct_candidates(tmp_path):
    frame = Image.new("RGB", (1080, 1920), (30, 70, 120))
    brief = build_thumbnail_brief("The timestamp was tomorrow", "mystery")
    package = compose_thumbnail_candidates(brief, {"reveal": frame})
    assert {item.mode for item in package.candidates} == {
        "evidence_closeup", "story_tension", "clean_cinematic"
    }
    assert len({item.image.tobytes() for item in package.candidates}) == 3
    paths = save_thumbnail_package(package, tmp_path, "story")
    assert paths.primary.name == "story_thumbnail_primary.jpg"
    assert paths.report.name == "thumbnail_report.json"

def test_truncates_copy_and_does_not_fabricate_a_phrase():
    brief = build_thumbnail_brief("One two three four five six", "mystery")
    assert len(brief.copy.split()) <= 4
```

- [ ] **Step 2: Run the focused test to establish the missing-module failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_thumbnail_system -v`

Expected: FAIL because `pipeline.thumbnail_system` does not exist.

- [ ] **Step 3: Implement brief validation, composition modes, quality scoring, and saving**

```python
@dataclass(frozen=True)
class ThumbnailBrief:
    copy: str
    category: str
    focal_role: str

def compose_thumbnail_candidates(
    brief: ThumbnailBrief, source_frames: Mapping[str, Image.Image],
    target_size: tuple[int, int] = (2160, 3840),
) -> ThumbnailPackage:
    source = _select_best_source(source_frames)
    candidates = tuple(
        _compose_mode(mode, source, brief, target_size)
        for mode in ("evidence_closeup", "story_tension", "clean_cinematic")
    )
    scored = tuple(_score_candidate(candidate) for candidate in candidates)
    return ThumbnailPackage(brief=brief, candidates=scored, primary=select_thumbnail_candidate(scored))
```

Use `Image.Resampling.LANCZOS`, subject-safe center crops, a consistent safe
copy region, a dark gradient only behind text, and a maximum of one factual
supporting detail. Render `evidence_closeup` as a tight focal crop plus short
copy, `story_tension` as a split focal/detail layout, and `clean_cinematic` as
an uncluttered hero image. Score each candidate with source-frame measurements,
copy bounds, contrast, and perceptual-distance checks. If a concept is invalid,
store its rejection reason; choose the highest-scoring valid candidate.

- [ ] **Step 4: Test output readability and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_thumbnail_system tests.test_visual_quality -v`

Commit:

```powershell
git add pipeline/thumbnail_system.py tests/test_thumbnail_system.py
git commit -m "feat: generate distinct thumbnail concepts"
```

### Task 5: Integrate editorial edits and thumbnail packaging into PlotFlicks

**Files:**
- Modify: `core/config.py`
- Modify: `pipeline/advanced_visual_assembler.py`
- Modify: `run_pipeline.py`
- Create: `tests/test_plotflicks_thumbnail_package.py`

**Interfaces:**
- Consumes: PlotFlicks `EditTimeline`, selected `EditorialPlan`, rendered video, and `ThumbnailPackage`.
- Produces: restrained role-specific edit behavior, `*_thumbnail_primary.jpg`, valid review assets, `thumbnail_report.json`, and manifest/post-metadata references.

- [ ] **Step 1: Write a packaging integration test with fake frames**

```python
def test_plotflicks_package_records_primary_and_report(tmp_path):
    story = SimpleNamespace(
        hook_line="The timestamp was tomorrow", content_category="mystery",
        performance_plan=None,
    )
    frame = Image.new("RGB", (1080, 1920), (42, 62, 88))
    with patch("run_pipeline.sample_thumbnail_frames", return_value={"reveal": frame}):
        outputs = package_plotflicks_thumbnails(story, tmp_path, "story", "mystery")
    assert outputs["primary"].exists()
    assert outputs["report"].exists()
    assert json.loads(outputs["report"].read_text())["selected_mode"] in {
        "evidence_closeup", "story_tension", "clean_cinematic"
    }
```

- [ ] **Step 2: Run the test and verify the missing package helper failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_plotflicks_thumbnail_package -v`

Expected: FAIL because `package_plotflicks_thumbnails` does not exist.

- [ ] **Step 3: Add conservative configuration and renderer application**

```python
thumbnail_target_resolution: tuple[int, int] = (2160, 3840)
thumbnail_candidate_modes: tuple = (
    "evidence_closeup", "story_tension", "clean_cinematic",
)
quality_mode: str = "balanced"
```

In `assemble_advanced_video`, only apply strong effects when the matching
timeline beat explicitly permits them. Replace the fixed first-2.5-second hook
card with a short (maximum 0.75-second) opening overlay created from the
selected thumbnail concept; return/accept it through optional arguments so
the renderer remains callable by old code. In `run_pipeline.py`, sample frames
at hook/reveal/reframe editorial beats, compose/save the package, and record
primary path, candidates, report path, and selected mode in package artifacts,
post metadata, and manifest outputs. Remove the old red/orange-only variant
writer from this path.

- [ ] **Step 4: Run focused integrations and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_plotflicks_thumbnail_package tests.test_edit_timeline tests.test_renderer_timeline tests.test_quality_gates -v`

Commit:

```powershell
git add core/config.py pipeline/advanced_visual_assembler.py run_pipeline.py tests/test_plotflicks_thumbnail_package.py
git commit -m "feat: package PlotFlicks quality thumbnails"
```

### Task 6: Add PlotFlicks visual and thumbnail QA

**Files:**
- Modify: `pipeline/quality_validator.py`
- Modify: `run_pipeline.py`
- Modify: `tests/test_quality_gates.py`
- Create: `tests/test_plotflicks_visual_qa.py`

**Interfaces:**
- Consumes: existing technical result, sampled frames, `ThumbnailPackage`, effective configuration.
- Produces: `qa_report.json` sections named `technical`, `content`, `audio`, `timeline`, `visual`, and `thumbnail`.

- [ ] **Step 1: Add failing QA regression tests**

```python
def test_visual_warnings_are_recorded_without_hiding_technical_success():
    report = build_plotflicks_quality_report(
        technical_passed=True,
        visual_report=warning_report("near_black"),
        thumbnail_report={"passed": True},
        quality_mode="balanced",
    )
    assert report["passed"] is True
    assert report["visual"]["passed"] is False
    assert report["visual"]["severity"] == "warning"

def test_strict_mode_blocks_thumbnail_failure():
    report = build_plotflicks_quality_report(
        technical_passed=True, visual_report=passing_report(),
        thumbnail_report={"passed": False}, quality_mode="strict",
    )
    assert report["passed"] is False
```

- [ ] **Step 2: Run focused tests and confirm absent report-builder failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_plotflicks_visual_qa -v`

Expected: FAIL because `build_plotflicks_quality_report` does not exist.

- [ ] **Step 3: Build the report with explicit pass/warning semantics**

```python
def build_plotflicks_quality_report(
    technical_passed: bool, visual_report: VisualQualityReport,
    thumbnail_report: Mapping[str, Any], quality_mode: str,
) -> dict[str, Any]:
    visual_failed = not visual_report.passed
    thumbnail_failed = not bool(thumbnail_report.get("passed", False))
    strict_failed = quality_mode == "strict" and (visual_failed or thumbnail_failed)
    return {
        "passed": bool(technical_passed and not strict_failed),
        "visual": {**visual_report.to_dict(), "severity": "warning" if visual_failed else "info"},
        "thumbnail": dict(thumbnail_report),
    }
```

Mandatory technical failures always fail a run. In balanced mode, quality
measurements can remain warnings; in strict mode thumbnail or visual failures
block packaging. Preserve all current audio/timeline result fields and add,
never replace, report sections.

- [ ] **Step 4: Run focused tests and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_plotflicks_visual_qa tests.test_quality_gates tests.test_audio_qa -v`

Commit:

```powershell
git add pipeline/quality_validator.py run_pipeline.py tests/test_quality_gates.py tests/test_plotflicks_visual_qa.py
git commit -m "feat: report PlotFlicks visual quality gates"
```

### Task 7: Add ClipNova editorial planning and focused action edits

**Files:**
- Create: `pipeline/clipnova/editorial.py`
- Modify: `pipeline/clipnova/render.py`
- Modify: `pipeline/clipnova/runner.py`
- Create: `tests/test_clipnova_editorial.py`
- Modify: `tests/test_clipnova_render.py`

**Interfaces:**
- Consumes: `HighlightWindow`, source duration, optional commentary timing.
- Produces: `build_clipnova_editorial_plan` and an optional `editorial_plan` argument to `create_viral_gaming_clip`.

- [ ] **Step 1: Write a failing highlight-role test**

```python
def test_highlight_plan_holds_action_and_payoff():
    plan = build_clipnova_editorial_plan(
        HighlightWindow("clip", 10.0, 20.0, 4.0), source_duration=30.0
    )
    assert [beat.role for beat in plan.beats] == ["context", "action", "reaction", "payoff"]
    assert plan.beats[-1].end == 10.0

def test_renderer_accepts_plan_without_changing_old_callers():
    assert inspect.signature(create_viral_gaming_clip).parameters["editorial_plan"].default is None
```

- [ ] **Step 2: Run the focused test to establish the missing-builder failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_clipnova_editorial -v`

Expected: FAIL because `pipeline.clipnova.editorial` does not exist.

- [ ] **Step 3: Implement ClipNova role mapping and renderer use**

```python
def build_clipnova_editorial_plan(
    highlight: HighlightWindow | None, source_duration: float,
    commentary_duration: float | None = None,
) -> EditorialPlan:
    end = max(0.01, min(float(source_duration), float(highlight.end if highlight else source_duration)))
    duration = max(0.01, end - float(highlight.start if highlight else 0.0))
    intervals = (
        ("context", 0.0, duration * 0.18),
        ("action", duration * 0.18, duration * 0.62),
        ("reaction", duration * 0.62, duration * 0.82),
        ("payoff", duration * 0.82, duration),
    )
    return build_editorial_plan("clipnova", duration, intervals)
```

Map the rendered highlight duration into context/action/reaction/payoff ranges.
The action beat gets at most one subtle crop/punch-in; reaction/payoff uses no
forced crop change. Render the hook overlay only over the context beat and no
longer than 0.75 seconds. Replace the default persistent subscribe bar with an
optional end-card controlled by `clipnova_engagement_endcard_enabled=False`.
Store the serialized plan in the render artifact.

- [ ] **Step 4: Run focused tests and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_clipnova_editorial tests.test_clipnova_render tests.test_clipnova_runner -v`

Commit:

```powershell
git add pipeline/clipnova/editorial.py pipeline/clipnova/render.py pipeline/clipnova/runner.py tests/test_clipnova_editorial.py tests/test_clipnova_render.py
git commit -m "feat: drive ClipNova edits from highlight beats"
```

### Task 8: Replace ClipNova colour variants with the shared thumbnail package and QA

**Files:**
- Modify: `pipeline/clipnova/thumbnail.py`
- Modify: `pipeline/clipnova/runner.py`
- Modify: `pipeline/clipnova/qa.py`
- Modify: `tests/test_clipnova_thumbnail.py`
- Modify: `tests/test_clipnova_qa.py`

**Interfaces:**
- Consumes: the rendered video, ClipNova `EditorialPlan`, commentary/highlight metadata, and shared thumbnail composer.
- Produces: the same primary/review assets/report names as PlotFlicks and a ClipNova QA record with visual and thumbnail sections.

- [ ] **Step 1: Replace colour-variant expectations with shared package assertions**

```python
def test_writes_primary_and_distinct_review_concepts(tmp_path):
    frame = Image.new("RGB", (320, 568), (80, 30, 30))
    thumbnail_brief = ThumbnailBrief(
        copy="LAST SECOND", category="gaming", focal_role="action"
    )
    with patch("pipeline.clipnova.thumbnail.extract_video_frames", return_value={"action": frame}):
        paths = create_clip_thumbnail_package(Path("clip.mp4"), tmp_path, "clip", thumbnail_brief)
    assert paths.primary.exists()
    assert paths.report.exists()
    assert "thumbnail_red" not in {path.name for path in paths.candidates}
```

- [ ] **Step 2: Run focused tests to verify the old interface is no longer sufficient**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_clipnova_thumbnail tests.test_clipnova_qa -v`

Expected: FAIL after the old red/orange expectations are removed because the
new package function has not been implemented.

- [ ] **Step 3: Implement shared packaging and add QA evidence**

```python
def create_clip_thumbnail_package(
    video_path: Path, output_dir: Path, stem: str, brief: ThumbnailBrief,
    editorial_plan: EditorialPlan | None = None,
) -> ThumbnailPaths | None:
    frames = extract_video_frames(video_path, editorial_plan)
    if not frames:
        return None
    package = compose_thumbnail_candidates(brief, frames)
    return save_thumbnail_package(package, output_dir, stem)
```

Sample action and payoff frames with FFmpeg, skipping samples near boundaries.
Pass valid images to `compose_thumbnail_candidates`; do not fall back to colour
bars. Update runner metadata/manifest to record the primary, candidates, report,
and selected mode. Extend `validate_clipnova_output` with optional
`visual_report` and `thumbnail_report` fields; preserve all existing keys and
use the same balanced/strict failure semantics as PlotFlicks.

- [ ] **Step 4: Run focused tests and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_clipnova_thumbnail tests.test_clipnova_qa tests.test_clipnova_runner tests.test_thumbnail_system -v`

Commit:

```powershell
git add pipeline/clipnova/thumbnail.py pipeline/clipnova/runner.py pipeline/clipnova/qa.py tests/test_clipnova_thumbnail.py tests/test_clipnova_qa.py
git commit -m "feat: package ClipNova thumbnail concepts"
```

### Task 9: Verify artifacts, resume boundaries, and complete the documentation

**Files:**
- Modify: `tests/test_run_state.py`
- Modify: `tests/test_smoke.py`
- Modify: `README.md`
- Modify: `PIPELINE.md`

**Interfaces:**
- Consumes: both pipeline package artifacts and QA reports.
- Produces: documented output layout and regression tests confirming package/QA-only invalidation when thumbnail schema versions change.

- [ ] **Step 1: Add a package-boundary regression test**

```python
def test_thumbnail_package_version_does_not_reuse_old_package():
    artifact = {"thumbnail_report_version": 1, "path": "video.mp4"}
    assert is_thumbnail_package_current(artifact, required_version=2) is False
    assert is_thumbnail_package_current(
        {"thumbnail_report_version": 2, "path": "video.mp4"}, required_version=2
    ) is True
```

- [ ] **Step 2: Run the focused resume test to verify the expected failure**

Run: `.\.venv-impl\Scripts\python.exe -m unittest tests.test_run_state -v`

Expected: FAIL because `is_thumbnail_package_current` does not exist.

- [ ] **Step 3: Add the minimal artifact-version validation and user-facing docs**

Add the following helper beside the existing package-resume checks, then gate
only package and QA reuse with it:

```python
def is_thumbnail_package_current(artifact: object, required_version: int) -> bool:
    return (
        isinstance(artifact, dict)
        and int(artifact.get("thumbnail_report_version", 0)) == required_version
    )
```

Document the primary thumbnail, three review concepts, `thumbnail_report.json`,
and visual/thumbnail QA fields in the existing artifact-layout sections. Explain
that primary output is 2160x3840 and an opening frame is still embedded for
channels that must select a Short frame. Preserve compatibility for manifests
that predate the report by regenerating their package stage while reusing valid
render/audio artifacts.

- [ ] **Step 4: Run the full verification suite and commit**

Run: `.\.venv-impl\Scripts\python.exe -m unittest discover -s tests -v`

Run: `.\.venv-impl\Scripts\python.exe -m py_compile pipeline/editorial_plan.py pipeline/visual_quality.py pipeline/thumbnail_system.py pipeline/edit_timeline.py pipeline/advanced_visual_assembler.py pipeline/clipnova/editorial.py pipeline/clipnova/render.py pipeline/clipnova/thumbnail.py run_pipeline.py`

Run: `git diff --cached --check`

Run: `git diff --cached | Select-String -Pattern 'api[_-]?key|password|secret|token' -CaseSensitive:$false`

Expected: all tests and compilation pass, whitespace check has no output, and
the secret scan has no added credential values.

Commit:

```powershell
git add tests/test_run_state.py tests/test_smoke.py README.md PIPELINE.md
git commit -m "docs: describe quality and thumbnail artifacts"
```

## Checkpoints

### Checkpoint: Shared foundations (after Tasks 1–4)

- [ ] Editorial and thumbnail contracts have focused test coverage.
- [ ] Thumbnail concepts are demonstrably non-identical in generated-image tests.
- [ ] No renderer, external service, or configuration behavior has changed yet.

### Checkpoint: PlotFlicks delivery (after Tasks 5–6)

- [ ] PlotFlicks reports editorial, visual, and thumbnail evidence.
- [ ] PlotFlicks opening treatment lasts no longer than 0.75 seconds.
- [ ] Balanced versus strict quality modes have deterministic tests.

### Checkpoint: ClipNova delivery (after Tasks 7–8)

- [ ] ClipNova uses an action/reaction plan and has no persistent banner.
- [ ] ClipNova packages the same thumbnail report schema as PlotFlicks.
- [ ] Both pipelines retain their existing technical QA keys.

### Checkpoint: Complete (after Task 9)

- [ ] Full test suite, compilation, whitespace check, and secret scan pass.
- [ ] Mocked end-to-end runs for PlotFlicks and ClipNova create compliant reports and assets.
- [ ] Representative outputs are visually reviewed at full resolution and mobile-sized downscale.

## Risks and Mitigations

| Risk | Impact | Mitigation |
| --- | --- | --- |
| Frame sampling is slow on CPU | Medium | Sample only editorial timestamps, cache extracted frames, and use low-resolution analysis copies. |
| Tests depend on FFmpeg/media tools | Medium | Unit-test image composition with Pillow and mock only the narrow extraction helpers. |
| A thumbnail looks clean but generic | Medium | Require an editorial brief and distinct composition modes before ranking technical quality. |
| Existing resume data fails | High | Version only package/QA artifacts; retain optional arguments and legacy fallback plans. |
| Effect changes regress the current renderer | High | Keep effect policies in the shared plan, test renderer signatures, and preserve defaults when no plan is supplied. |
