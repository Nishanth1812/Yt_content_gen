import importlib
import os
from pathlib import Path

from core.paths import output_root, channel_export_dir


def test_override_and_channel(monkeypatch, tmp_path):
    root = tmp_path / 'root with spaces'
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(root))
    assert output_root() == root
    assert channel_export_dir('Sideplot') == root / 'Sideplot'


def test_default(monkeypatch):
    monkeypatch.delenv('YT_OUTPUT_ROOT', raising=False)
    assert output_root() == (Path('C:/Yt_Videos') if os.name == 'nt' else Path.home() / 'Yt_Videos')


def test_content_override(monkeypatch, tmp_path):
    import core.config as config
    monkeypatch.setenv('CONTENT_ROOT', str(tmp_path / 'workspace'))
    try:
        importlib.reload(config)
        assert Path(config.PipelineConfig.content_root) == tmp_path / 'workspace'
    finally:
        monkeypatch.delenv('CONTENT_ROOT')
        importlib.reload(config)


def test_expansion_and_call_time(monkeypatch, tmp_path):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('YT_OUTPUT_ROOT', '~/first')
    assert output_root() == tmp_path / 'first'
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'second'))
    assert output_root() == tmp_path / 'second'


def test_windows_default(monkeypatch):
    import core.paths as paths
    monkeypatch.delenv('YT_OUTPUT_ROOT', raising=False)
    monkeypatch.setattr(paths, '_is_windows', lambda: True)
    assert str(output_root()) == 'C:/Yt_Videos'


def test_sideplot_root_override(monkeypatch, tmp_path):
    import core.config as config
    with monkeypatch.context() as patch:
        patch.setenv('SIDEPLOT_ROOT', str(tmp_path / 'custom'))
        importlib.reload(config)
        assert Path(config.PipelineConfig.sideplot_root) == tmp_path / 'custom'
    importlib.reload(config)



def test_default_workspace_fallback(monkeypatch, tmp_path):
    import core.config as config
    with monkeypatch.context() as patch:
        patch.delenv('CONTENT_ROOT', raising=False)
        patch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
        importlib.reload(config)
        assert Path(config.PipelineConfig.content_root) == tmp_path / 'exports' / 'Content'
    importlib.reload(config)


def test_startup_describes_actual_workspace(monkeypatch, tmp_path, capsys):
    import core.config as config
    from run_pipeline import print_output_locations
    with monkeypatch.context() as patch:
        patch.setenv('CONTENT_ROOT', str(tmp_path / 'workspace'))
        patch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'exports'))
        importlib.reload(config)
        print_output_locations(config.PipelineConfig)
        output = capsys.readouterr().out
        assert f"Workspace root: {config.PipelineConfig.content_root}" in output
        assert f"Final videos directory: {config.PipelineConfig.final_videos_dir}" in output
        assert f"Export root: {tmp_path / 'exports'}" in output
    importlib.reload(config)
