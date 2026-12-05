from pathlib import Path

import pytest

from pipeline.edit_timeline import Timeline, TimelineInterval
from pipeline.render import ffmpeg_renderer


def timeline(path="input.mp4", duration=1000):
    return Timeline(duration, (TimelineInterval(250, 250 + duration, 0, duration, path),))


def test_command_is_deterministic(monkeypatch, tmp_path):
    monkeypatch.setattr(ffmpeg_renderer, "ffmpeg_bin", lambda: "ffmpeg")
    edit = timeline()
    assert ffmpeg_renderer.build_render_command(edit, tmp_path / "out.mp4") == ffmpeg_renderer.build_render_command(edit, tmp_path / "out.mp4")


def test_unusual_path_is_one_argument(monkeypatch, tmp_path):
    monkeypatch.setattr(ffmpeg_renderer, "ffmpeg_bin", lambda: "ffmpeg")
    path = "folder with spaces/clip;name.mp4"
    command = ffmpeg_renderer.build_render_command(timeline(path), tmp_path / "out.mp4")
    assert path in command


def test_no_implicit_tail_filter(monkeypatch, tmp_path):
    monkeypatch.setattr(ffmpeg_renderer, "ffmpeg_bin", lambda: "ffmpeg")
    assert all("tpad=stop_mode=clone" not in arg for arg in ffmpeg_renderer.build_render_command(timeline(), tmp_path / "out.mp4"))


def test_deficit_over_50ms_raises(monkeypatch, tmp_path):
    monkeypatch.setattr(ffmpeg_renderer, "ffmpeg_bin", lambda: "ffmpeg")
    with pytest.raises(ValueError):
        ffmpeg_renderer.build_render_command(Timeline(1100, (TimelineInterval(0, 1000, 0, 1000, "x.mp4"),)), tmp_path / "out.mp4")


def test_explicit_cfr_and_pixel_format(monkeypatch, tmp_path):
    monkeypatch.setattr(ffmpeg_renderer, "ffmpeg_bin", lambda: "ffmpeg")
    command = ffmpeg_renderer.build_render_command(timeline(), tmp_path / "out.mp4")
    assert "-pix_fmt" in command and "yuv420p" in command
    assert "-r" in command and "-fps_mode" in command and "cfr" in command
