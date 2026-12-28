"""Adapt a user-authored brief to the existing narration and render contracts."""

from __future__ import annotations

import re

from core.archetypes import StoryArchetype
from pipeline.performance_plan import build_performance_plan
from pipeline.story_generator import StoryOutput
from pipeline.video_brief import VideoBrief


_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_WORD = re.compile(r"\S+")


def build_brief_story(brief: VideoBrief) -> tuple[StoryOutput, StoryArchetype]:
    """Build renderer inputs while keeping every spoken word from the brief."""
    sentences = [part.strip() for part in _SENTENCE.split(brief.script.strip()) if part.strip()]
    if not sentences:
        sentences = [brief.script.strip()]
    plan = build_performance_plan({}, brief.script)

    word_count = len(_WORD.findall(brief.script))
    estimated_duration = word_count / 2.5 + sum(
        segment.pause_before + segment.pause_after for segment in plan.segments
    )
    visual_beats = [
        {
            "segment_id": segment.segment_id,
            "direction": f"Show relevant vertical stock footage for: {brief.topic}",
            "query": brief.topic,
        }
        for segment in plan.segments
    ]

    cursor = 0.0
    subtitles = []
    for sentence in sentences:
        duration = max(0.8, len(_WORD.findall(sentence)) / 2.5)
        subtitles.append((sentence, cursor, cursor + duration))
        cursor += duration + 0.15

    story = StoryOutput(
        voice_script=brief.script,
        subtitle_script=subtitles,
        hook_line=" ".join(_WORD.findall(sentences[0])[:8]),
        duration_seconds=max(estimated_duration, cursor),
        content_category="social",
        mood="channel_branded",
        music_mood="uplifting",
        visual_style="vertical social",
        concept=brief.topic,
        audience_promise=brief.topic,
        visual_beats=visual_beats,
        performance_plan=plan,
    )
    archetype = StoryArchetype(
        name=brief.brand.name,
        description=brief.topic,
        preferred_visual="vertical stock footage",
        content_category="social",
        mood="channel_branded",
        music_mood="uplifting",
    )
    return story, archetype
