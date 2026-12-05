import subprocess
import sys
from pathlib import Path

from pipeline.render.shot_plan import Shot, ShotPlan


def test_route_builds_timeline_and_renders(monkeypatch, tmp_path):
    from pipeline.render import lane_routes
    from pipeline.edit_timeline import Timeline

    calls = []
    output = tmp_path / "render.mp4"

    def record_render(timeline, target):
        calls.append((timeline, target))
        return target

    monkeypatch.setattr(lane_routes, "render_timeline", record_render)
    plan = ShotPlan(shots=(Shot(asset_path="clip.mp4", start=0, end=1),), duration=1)

    result = lane_routes.render_shot_plan(plan, output)

    assert result == output
    assert len(calls) == 1
    assert isinstance(calls[0][0], Timeline)
    assert calls[0][1] == output


def test_route_does_not_touch_moviepy():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import pipeline.render.lane_routes; "
            "assert 'moviepy' not in sys.modules",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
