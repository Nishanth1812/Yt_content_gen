from dataclasses import dataclass, field
from typing import Optional, List, Tuple

from pipeline.performance_plan import PerformancePlan


@dataclass
class StoryBlueprint:
    """Six-stage narrative blueprint for high-engagement short-form content.

    Maps to the formula: DECLARE -> ASSESS -> ISOLATE -> PROCESS -> BUILD -> REVEAL
    """
    topic: str = ""
    emotional_hook_type: str = "curiosity"
    target_audience: str = "everyone"

    declare: str = ""
    assess: str = ""
    isolate: str = ""
    process: str = ""
    build: str = ""
    reveal: str = ""

    concrete_detail: str = ""
    comment_bait: str = ""
    loop_trigger: str = ""

    archetype_name: str = ""
    content_category: str = "mystery"
    mood: str = "dark_cinematic"
    music_mood: str = "tense"
    visual_style: str = "atmospheric"

    def to_stage_list(self) -> List[Tuple[str, str]]:
        return [
            ("declare", self.declare),
            ("assess", self.assess),
            ("isolate", self.isolate),
            ("process", self.process),
            ("build", self.build),
            ("reveal", self.reveal),
        ]

    def to_dict(self) -> dict:
        return {
            "topic": self.topic,
            "emotional_hook_type": self.emotional_hook_type,
            "target_audience": self.target_audience,
            "stages": {name: text for name, text in self.to_stage_list()},
            "concrete_detail": self.concrete_detail,
            "comment_bait": self.comment_bait,
            "loop_trigger": self.loop_trigger,
            "archetype_name": self.archetype_name,
            "content_category": self.content_category,
            "mood": self.mood,
            "music_mood": self.music_mood,
            "visual_style": self.visual_style,
        }

    def is_complete(self) -> bool:
        return all(text.strip() for _, text in self.to_stage_list())


@dataclass
class StageScores:
    declare_score: float = 0.0
    assess_score: float = 0.0
    isolate_score: float = 0.0
    process_score: float = 0.0
    build_score: float = 0.0
    reveal_score: float = 0.0
    progression_score: float = 0.0
    completeness_score: float = 0.0
    emotional_hook_score: float = 0.0
    relatability_score: float = 0.0
    comment_bait_score: float = 0.0
    loop_score: float = 0.0


@dataclass
class StoryOutput:
    """Output format for generated stories with six-stage narrative support."""
    voice_script: str
    subtitle_script: list
    hook_line: str
    duration_seconds: float
    content_category: str = "mystery"
    mood: str = "dark_cinematic"
    music_mood: str = "tense"
    visual_style: Optional[str] = None
    visual_mode: str = "stock"

    # New blueprint fields
    blueprint: Optional[StoryBlueprint] = None
    stage_scores: Optional[dict] = None
    emotional_hook_type: str = ""
    comment_bait: str = ""
    loop_trigger: str = ""
    concrete_detail: str = ""
    concept: str = ""
    audience_promise: str = ""
    trend_topic: str = ""
    visual_beats: list = field(default_factory=list)
    audio_direction: str = ""
    self_critique: dict = field(default_factory=dict)
    performance_plan: Optional[PerformancePlan] = None
