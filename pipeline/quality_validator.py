import os
import re
from dataclasses import dataclass

try:
    from moviepy import VideoFileClip
except ImportError:
    from moviepy.editor import VideoFileClip

from pipeline.story_generator import StoryOutput
from core.constraints import (
    ContentConstraints,
    banned_element_present,
    fruit_coherence_issue,
)
from pipeline.trend_alignment import trend_alignment_passes


@dataclass
class ValidationResult:
    passed: bool
    reason: str


# The hook must be legible in the first 3 seconds of the DELIVERED video.
# run_pipeline re-times story subtitles to the measured narration before this
# validator runs, so the first subtitle's end can legitimately exceed 3s when
# the narration was stretched (e.g. 15.4s story -> 22.1s audio). Judge the
# hook's on-screen window against the first 3 seconds instead: it has to stay
# visible for a meaningful slice of that window, which still rejects a hook
# that lands entirely after 3s or one that only flashes for a fraction of a
# second inside the window.
HOOK_WINDOW_SECONDS = 3.0
HOOK_MIN_VISIBLE_SECONDS = 0.5


def validate_story_content(
    story_output: StoryOutput,
    constraints: ContentConstraints,
    required_trend: str | None = None,
) -> ValidationResult:
    """Run cheap deterministic content gates before media rendering."""
    script = (getattr(story_output, "voice_script", "") or "").strip()
    words = len(re.findall(r"\b[\w'-]+\b", script))
    for banned in constraints.banned_elements:
        if banned_element_present(script, banned):
            return ValidationResult(False, f"Script contains banned element: '{banned}'")

    if words < constraints.min_word_count:
        return ValidationResult(False, f"Script is too short: {words} words")
    if words > constraints.max_word_count:
        return ValidationResult(False, f"Script is too long: {words} words")

    # The animated-fruit lane is a single-fruit sitcom. A script that names a
    # different fruit (or none at all) is a stitched-together story, so it is a
    # hard content-gate failure before any media work starts.
    if getattr(story_output, "content_category", "") == "fruit_animated":
        fruit_blueprint = getattr(story_output, "blueprint", None)
        archetype_name = (
            str(getattr(fruit_blueprint, "archetype_name", "") or "")
            if fruit_blueprint
            else ""
        )
        if archetype_name:
            issue = fruit_coherence_issue(archetype_name, script)
            if issue:
                return ValidationResult(False, issue)

    if required_trend and not trend_alignment_passes(story_output, required_trend):
        return ValidationResult(
            False,
            f"Story does not use the required trend: '{required_trend}'",
        )

    hook = (getattr(story_output, "hook_line", "") or "").strip()
    hook_words = len(re.findall(r"\b[\w'-]+\b", hook))
    if not hook:
        return ValidationResult(False, "No hook line present")
    if hook_words > constraints.opening_hook_max_words:
        return ValidationResult(False, "Hook is longer than the configured opening limit")

    subtitles = getattr(story_output, "subtitle_script", []) or []
    # The ideal hook target is opening_hook_seconds; the hard technical gate
    # allows up to three seconds so generated speech is not clipped mid-word.
    if subtitles and float(subtitles[0][2]) > 3.0:
        return ValidationResult(False, "Hook subtitle appears after the first three seconds")

    blueprint = getattr(story_output, "blueprint", None)
    if constraints.require_blueprint:
        if blueprint is None:
            return ValidationResult(False, "Six-stage blueprint is required")
        present = sum(1 for _, text in blueprint.to_stage_list() if str(text).strip())
        if present < constraints.min_stages_present:
            return ValidationResult(False, f"Only {present}/6 narrative stages are present")

    if constraints.require_concrete_detail and not (
        getattr(story_output, "concrete_detail", "")
        or (blueprint and getattr(blueprint, "concrete_detail", ""))
    ):
        return ValidationResult(False, "A concrete visual detail is required")

    if constraints.require_comment_bait and not (
        getattr(story_output, "comment_bait", "")
        or (blueprint and getattr(blueprint, "comment_bait", ""))
    ):
        return ValidationResult(False, "A story-grounded comment prompt is required")

    critique = getattr(story_output, "self_critique", {}) or {}
    claim_risk = str(critique.get("claim_risk", "none")).strip().lower()
    if claim_risk not in {"", "none", "low", "minimal"}:
        return ValidationResult(False, f"Claim risk requires review: {claim_risk}")

    visual_beats = getattr(story_output, "visual_beats", []) or []
    if not isinstance(visual_beats, list):
        return ValidationResult(False, "Visual beats must be an array")
    for beat in visual_beats:
        if not isinstance(beat, dict) or not str(beat.get("direction", "")).strip():
            return ValidationResult(False, "Each visual beat needs a direction")

    return ValidationResult(True, "Content quality gates passed")


def validate_output(
    story_output: StoryOutput,
    video_path: str,
    constraints: ContentConstraints,
    config=None,
) -> ValidationResult:
    if not os.path.exists(video_path):
        return ValidationResult(passed=False, reason=f"Video file not found: {video_path}")
    
    try:
        clip = VideoFileClip(video_path)
        duration = clip.duration
        width, height = clip.size
        fps = float(getattr(clip, "fps", 0) or 0)
        clip.close()
    except Exception as e:
        return ValidationResult(passed=False, reason=f"Failed to read video: {e}")
    
    min_duration = getattr(constraints, "min_duration", 15)
    max_duration = getattr(constraints, "max_duration", 30)
    expected_resolution = tuple(
        getattr(config, "target_resolution", (1080, 1920))
    )
    expected_fps = float(getattr(config, "target_fps", 30.0))

    if duration < min_duration:
        return ValidationResult(passed=False, reason=f"Video too short: {duration:.1f}s (min {min_duration}s)")
    if duration > max_duration:
        return ValidationResult(passed=False, reason=f"Video too long: {duration:.1f}s (max {max_duration}s)")

    if (width, height) != expected_resolution:
        return ValidationResult(
            passed=False,
            reason=(
                f"Expected resolution {expected_resolution[0]}x{expected_resolution[1]} "
                f"output, got {width}x{height}"
            ),
        )

    if fps < expected_fps - 0.5:
        return ValidationResult(
            passed=False,
            reason=f"Frame rate too low: {fps:.1f}fps (target {expected_fps:.1f})",
        )
    
    if not story_output.hook_line:
        return ValidationResult(passed=False, reason="No hook line present")
    
    if story_output.subtitle_script:
        # Subtitles were re-timed to the measured narration before validation,
        # so this is the final delivered timeline. The hook is legible while it
        # overlaps the first three seconds; a stretched narration may extend
        # the hook's END past 3s while it remains on screen from the start.
        hook_start = float(story_output.subtitle_script[0][1])
        hook_end = float(story_output.subtitle_script[0][2])
        visible_in_window = (
            min(hook_end, HOOK_WINDOW_SECONDS) - max(hook_start, 0.0)
        )
        if visible_in_window < HOOK_MIN_VISIBLE_SECONDS:
            return ValidationResult(
                passed=False,
                reason="Hook must be visible in the first 3 seconds",
            )
    
    closure_phrases = ["happily", "the end", "finally safe", "it was over", "resolved"]
    script_lower = story_output.voice_script.lower()
    for phrase in closure_phrases:
        # The shared matcher treats "the end" as banned only when it is a
        # standalone outro, so "at the end of the hall" stays valid here too.
        if banned_element_present(script_lower, phrase):
            return ValidationResult(passed=False, reason=f"Script contains closure: '{phrase}'")
    
    for banned in constraints.banned_elements:
        if banned_element_present(script_lower, banned):
            return ValidationResult(passed=False, reason=f"Script contains banned element: '{banned}'")
    
    if story_output.subtitle_script:
        for i, (text, start, end) in enumerate(story_output.subtitle_script):
            if end <= start:
                return ValidationResult(
                    passed=False,
                    reason=f"Subtitle {i} has invalid timing: {start} >= {end}",
                )
            if end - start > 6.5:
                return ValidationResult(
                    passed=False,
                    reason=f"Subtitle {i} too long: {end - start:.1f}s (max 6.5s)",
                )
    
    return ValidationResult(passed=True, reason="All validations passed")
