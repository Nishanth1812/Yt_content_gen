"""Serialization helpers used to resume completed pipeline stages safely."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Mapping

from pipeline.story_generator import StoryBlueprint, StoryOutput
from pipeline.performance_plan import PerformancePlan
from pipeline.viral_strategy import ViralAudit


def serialize_story(story: StoryOutput) -> dict[str, Any]:
    """Convert a StoryOutput into JSON-safe, version-tolerant data."""
    return {
        "voice_script": story.voice_script,
        "subtitle_script": [list(item) for item in story.subtitle_script],
        "hook_line": story.hook_line,
        "duration_seconds": story.duration_seconds,
        "content_category": story.content_category,
        "mood": story.mood,
        "music_mood": story.music_mood,
        "visual_style": story.visual_style,
        "visual_mode": story.visual_mode,
        "blueprint": story.blueprint.to_dict() if story.blueprint else None,
        "stage_scores": story.stage_scores,
        "emotional_hook_type": story.emotional_hook_type,
        "comment_bait": story.comment_bait,
        "loop_trigger": story.loop_trigger,
        "concrete_detail": story.concrete_detail,
        "concept": story.concept,
        "audience_promise": story.audience_promise,
        "trend_topic": story.trend_topic,
        "visual_beats": story.visual_beats,
        "audio_direction": story.audio_direction,
        "self_critique": story.self_critique,
        "performance_plan": (
            story.performance_plan.to_dict() if story.performance_plan else None
        ),
    }


def _deserialize_blueprint(payload: Mapping[str, Any] | None) -> StoryBlueprint | None:
    if not payload:
        return None
    stages = payload.get("stages", {})
    return StoryBlueprint(
        topic=str(payload.get("topic", "")),
        emotional_hook_type=str(payload.get("emotional_hook_type", "curiosity")),
        target_audience=str(payload.get("target_audience", "everyone")),
        declare=str(stages.get("declare", "")),
        assess=str(stages.get("assess", "")),
        isolate=str(stages.get("isolate", "")),
        process=str(stages.get("process", "")),
        build=str(stages.get("build", "")),
        reveal=str(stages.get("reveal", "")),
        concrete_detail=str(payload.get("concrete_detail", "")),
        comment_bait=str(payload.get("comment_bait", "")),
        loop_trigger=str(payload.get("loop_trigger", "")),
        archetype_name=str(payload.get("archetype_name", "")),
        content_category=str(payload.get("content_category", "mystery")),
        mood=str(payload.get("mood", "dark_cinematic")),
        music_mood=str(payload.get("music_mood", "tense")),
        visual_style=str(payload.get("visual_style", "atmospheric")),
    )


def deserialize_story(payload: Mapping[str, Any]) -> StoryOutput:
    """Restore a StoryOutput written by ``serialize_story``."""
    subtitles = [tuple(item) for item in payload.get("subtitle_script", [])]
    return StoryOutput(
        voice_script=str(payload.get("voice_script", "")),
        subtitle_script=subtitles,
        hook_line=str(payload.get("hook_line", "")),
        duration_seconds=float(payload.get("duration_seconds", 0.0)),
        content_category=str(payload.get("content_category", "mystery")),
        mood=str(payload.get("mood", "dark_cinematic")),
        music_mood=str(payload.get("music_mood", "tense")),
        visual_style=payload.get("visual_style"),
        visual_mode=str(payload.get("visual_mode", "stock")),
        blueprint=_deserialize_blueprint(payload.get("blueprint")),
        stage_scores=payload.get("stage_scores"),
        emotional_hook_type=str(payload.get("emotional_hook_type", "")),
        comment_bait=str(payload.get("comment_bait", "")),
        loop_trigger=str(payload.get("loop_trigger", "")),
        concrete_detail=str(payload.get("concrete_detail", "")),
        concept=str(payload.get("concept", "")),
        audience_promise=str(payload.get("audience_promise", "")),
        trend_topic=str(payload.get("trend_topic", "")),
        visual_beats=list(payload.get("visual_beats", [])),
        audio_direction=str(payload.get("audio_direction", "")),
        self_critique=dict(payload.get("self_critique", {})),
        performance_plan=PerformancePlan.from_dict(payload.get("performance_plan")),
    )


def serialize_audit(audit: ViralAudit) -> dict[str, Any]:
    return asdict(audit)


def deserialize_audit(payload: Mapping[str, Any]) -> ViralAudit:
    return ViralAudit(
        score=float(payload.get("score", 0.0)),
        grade=str(payload.get("grade", "F")),
        subscores=dict(payload.get("subscores", {})),
        metrics=dict(payload.get("metrics", {})),
        strengths=list(payload.get("strengths", [])),
        risks=list(payload.get("risks", [])),
        recommendations=list(payload.get("recommendations", [])),
    )


def serialize_visual_result(result: Any, multi_asset: bool) -> dict[str, Any]:
    if not multi_asset:
        return {"multi_asset": False, "path": str(result)}
    return {
        "multi_asset": True,
        "clips": [asdict(clip) for clip in result],
    }


def deserialize_visual_result(payload: Mapping[str, Any]) -> tuple[Any, bool]:
    if payload.get("multi_asset"):
        from pipeline.advanced_visual_assembler import ClipSegment

        return [ClipSegment(**clip) for clip in payload.get("clips", [])], True
    return payload.get("path"), False
