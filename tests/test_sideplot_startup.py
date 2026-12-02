"""Sideplot CLI displays its configured destinations before starting work."""
import importlib
import sys
from types import ModuleType, SimpleNamespace

import pytest


@pytest.mark.parametrize('explicit', [False, True])
def test_startup_displays_export_roots(monkeypatch, tmp_path, capsys, explicit):
    monkeypatch.setenv('YT_OUTPUT_ROOT', str(tmp_path / 'export root'))
    modules = {
        'backend.youtube_analytics': {'refresh_planning_report': lambda: None},
        'pipeline.sideplot_build': {'build_from_script': lambda *a, **kw: None},
        'pipeline.sideplot_feedback': {'planning_cues': lambda: SimpleNamespace(guidance='ready')},
        'pipeline.sideplot_runner': {'run_sideplot': lambda *a, **kw: tmp_path / 'run'},
        'pipeline.sideplot_upload': {'publish_upload': lambda *a, **kw: None},
    }
    for name, attrs in modules.items():
        module = ModuleType(name)
        module.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, 'pipeline.sideplot', raising=False)
    cli = importlib.import_module('pipeline.sideplot')
    args = ['--package', str(tmp_path / 'package.json')]
    if explicit:
        args += ['--videos-root', str(tmp_path / 'custom videos')]
    assert cli.main(args) == 0
    lines = capsys.readouterr().out.splitlines()
    assert f'Output root: {tmp_path / "export root"}' in lines
    if explicit:
        assert f'Sideplot export directory: {tmp_path / "custom videos"}' in lines
    else:
        assert not any(line.startswith('Sideplot export directory:') for line in lines)
    monkeypatch.delitem(sys.modules, 'pipeline.sideplot', raising=False)
