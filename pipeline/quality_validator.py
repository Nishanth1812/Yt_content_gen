import os
from dataclasses import dataclass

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
        clip.close()
    except Exception as e:
        return ValidationResult(passed=False, reason=f"Failed to read video: {e}")
    
    if duration < 15:
        return ValidationResult(passed=False, reason=f"Video too short: {duration:.1f}s (min 15s)")
    if duration > 45:
        return ValidationResult(passed=False, reason=f"Video too long: {duration:.1f}s (max 45s)")
    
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
            if end - start > 5.0:
                return ValidationResult(
                    passed=False,
                    reason=f"Subtitle {i} too long: {end - start:.1f}s (max 5s)",
                )
    
    return ValidationResult(passed=True, reason="All validations passed")
