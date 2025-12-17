from dataclasses import dataclass

@dataclass
class StoryOutput:
    """Output format for generated stories"""
    voice_script: str
    subtitle_script: list
    hook_line: str
    duration_seconds: float
