"""Small opt-in rendering routes for measured shot plans."""

from pathlib import Path

from pipeline.render.ffmpeg_renderer import render_timeline
from pipeline.render.shot_plan import ShotPlan, timeline_from_shot_plan


def render_shot_plan(plan: ShotPlan, output: str | Path, holds=()) -> Path:
    """Compile a shot plan and render it through the FFmpeg timeline renderer."""
    target = Path(output)
    timeline = timeline_from_shot_plan(plan, holds=holds)
    return render_timeline(timeline, target)
