from pathlib import Path
from tempfile import TemporaryDirectory

from core.config import (
    DEFAULT_VIDEO_PRESET,
    SIDELPLOT_PROFILE,
    SIDEPLOT_PROFILE,
    PipelineConfig,
    VIDEO_PRESETS,
)
from pipeline.advanced_visual_assembler import VIRAL_CONFIG
from pipeline.audio.mixdown import resolve_ffmpeg_binary


def test_viral_tension_pulse_keys_are_defined_once() -> None:
    source = Path("src/pipeline/advanced_visual_assembler.py").read_text(encoding="utf-8")
    assert source.count("'tension_pulse_enabled'") == 1
    assert VIRAL_CONFIG["tension_pulse_enabled"] is True
    assert VIRAL_CONFIG["tension_pulse_amount"] == 1.04


def test_video_presets_and_defaults_resolve() -> None:
    assert VIDEO_PRESETS["balanced"] != VIDEO_PRESETS["quality"]
    assert PipelineConfig.video_preset == "quality"
    assert VIDEO_PRESETS[PipelineConfig.video_preset].preset == "slow"
    assert DEFAULT_VIDEO_PRESET == VIDEO_PRESETS["balanced"]


def test_ffmpeg_resolver_has_no_user_specific_path(monkeypatch) -> None:
    with TemporaryDirectory(dir=Path.cwd()) as temp_dir:
        executable = Path(temp_dir) / "ffmpeg.exe"
        executable.touch()
        monkeypatch.setenv("FFMPEG_BIN", str(executable))
        assert "C:\\Users\\" not in resolve_ffmpeg_binary()


def test_sideplot_profile_spelling_is_aliased() -> None:
    assert SIDEPLOT_PROFILE is SIDELPLOT_PROFILE
