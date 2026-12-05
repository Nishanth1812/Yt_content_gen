"""Lane attempts must refuse a run already owned by another attempt."""
from types import SimpleNamespace
import sys

import pytest
from core.run_lock import RunLocked, run_lock
from pipeline.artifacts import ContentLayout
from pipeline.run_state import RunState


def test_clipnova_held_lock(tmp_path, monkeypatch):
    from pipeline.clipnova.runner import ClipNovaRunner
    layout = ContentLayout(tmp_path)
    paths = layout.ensure_run('run')
    runner = ClipNovaRunner(content_root=tmp_path, run_id='run')
    with run_lock(paths['final']):
        with pytest.raises(RunLocked):
            runner.run()
    monkeypatch.setattr(RunState, 'load_or_create', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('reached state')))
    with pytest.raises(RuntimeError, match='reached state'):
        runner.run()


def test_brief_held_lock(tmp_path, monkeypatch):
    import pipeline.brief_runner as lane
    layout = ContentLayout(tmp_path)
    paths = layout.ensure_run('run')
    (paths['final'] / 'manifest.json').write_text('{}')
    monkeypatch.setattr(lane, '_load_dotenv', lambda: None)
    monkeypatch.setattr(lane, '_preflight', lambda *a: None)
    monkeypatch.setattr(lane, 'load_video_brief', lambda *a: SimpleNamespace(input_hash='hash'))
    monkeypatch.setattr(lane, '_content_layout', lambda: layout)
    monkeypatch.setattr(lane, '_refuse_changed_legacy_brief', lambda *a: None)
    monkeypatch.setattr(RunState, 'peek', lambda *a, **k: None)
    with run_lock(paths['final']):
        with pytest.raises(RunLocked):
            lane.run_brief_pipeline('brief', 'run')
    monkeypatch.setattr(RunState, 'load_or_create', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('reached state')))
    with pytest.raises(RuntimeError, match='reached state'):
        lane.run_brief_pipeline('brief', 'run')


def test_fruit_held_lock(tmp_path, monkeypatch, capsys):
    import run_pipeline as lane
    layout = ContentLayout(tmp_path)
    paths = layout.ensure_run('run')
    (paths['final'] / 'manifest.json').write_text('{}')
    monkeypatch.setattr(lane.PipelineConfig, 'content_root', tmp_path)
    monkeypatch.setattr(sys, 'argv', ['run_pipeline.py', '--resume', 'run'])
    monkeypatch.setattr(lane, '_persisted_fruit_inputs', lambda *a: {})
    with run_lock(paths['final']):
        with pytest.raises(SystemExit) as exc:
            lane.main()
    assert exc.value.code != 0
    assert 'locked' in capsys.readouterr().err.lower()
    calls = iter([{}, RuntimeError('reached guard')])
    def guard(*args):
        result = next(calls)
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(lane, '_persisted_fruit_inputs', guard)
    with pytest.raises(RuntimeError, match='reached guard'):
        lane.main()
