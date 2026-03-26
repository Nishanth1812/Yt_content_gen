from dataclasses import dataclass
from typing import Optional

@dataclass
class StoryOutput:
    """Output format for generated stories"""
    voice_script: str
    subtitle_script: list
    hook_line: str
    duration_seconds: float
    content_category: str = "mystery"
    mood: str = "dark_cinematic"
    music_mood: str = "tense"
    visual_style: Optional[str] = None
