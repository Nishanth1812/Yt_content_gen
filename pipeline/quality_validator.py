import os
from dataclasses import dataclass

try:
    from moviepy import VideoFileClip
except ImportError:
    from moviepy.editor import VideoFileClip

from pipeline.story_generator import StoryOutput
from core.constraints import ContentConstraints


@dataclass
class ValidationResult:
    passed: bool
    reason: str


def validate_output(
    story_output: StoryOutput,
    video_path: str,
    constraints: ContentConstraints,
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
    max_duration = getattr(constraints, "max_duration", 60)

    if duration < min_duration:
        return ValidationResult(passed=False, reason=f"Video too short: {duration:.1f}s (min {min_duration}s)")
    if duration > max_duration:
        return ValidationResult(passed=False, reason=f"Video too long: {duration:.1f}s (max {max_duration}s)")

    if (width, height) != (1080, 1920):
        return ValidationResult(passed=False, reason=f"Expected 1080x1920 output, got {width}x{height}")

    if fps < 29.5:
        return ValidationResult(passed=False, reason=f"Frame rate too low: {fps:.1f}fps")
    
    if not story_output.hook_line:
        return ValidationResult(passed=False, reason="No hook line present")
    
    if story_output.subtitle_script:
        first_subtitle_end = story_output.subtitle_script[0][2]
        if first_subtitle_end > 3.0:
            return ValidationResult(passed=False, reason="Hook must appear in first 3 seconds")
    
    closure_phrases = ["happily", "the end", "finally safe", "it was over", "resolved"]
    script_lower = story_output.voice_script.lower()
    for phrase in closure_phrases:
        if phrase in script_lower:
            return ValidationResult(passed=False, reason=f"Script contains closure: '{phrase}'")
    
    for banned in constraints.banned_elements:
        if banned.lower() in script_lower:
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
