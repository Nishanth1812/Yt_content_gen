"""Sideplot entry-point and checkpoint contract."""
import json
from unittest.mock import patch

import pytest

from tests.test_p1b_lane_blocking import _production, _run, _work
import pipeline.sideplot_runner as runner


def test_existing_cli_stage_order_and_outputs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    order = []
    real_write = runner.atomic_write_json
    real_timeline = runner._timeline

    def write(path, payload):
        order.append(("write", path.name))
        return real_write(path, payload)

    def timeline(package, narration):
        order.append(("timeline", package["content_id"]))
        assert len(narration) == 2
        return real_timeline(package, narration)

    with patch.object(runner, "_timeline", side_effect=timeline), patch.object(
        runner, "atomic_write_json", side_effect=write
    ):
        work = _run(tmp_path, _production())
    assert order.index(("write", "manifest.json")) < order.index(("timeline", "p1b_lane"))
    assert order.index(("timeline", "p1b_lane")) < order.index(("write", "edl.json"))
    assert order.index(("write", "edl.json")) < order.index(("write", "metadata.json"))
    assert order.index(("write", "metadata.json")) < order.index(("write", "build_report.json"))
    assert (work / 'master.mp4').read_bytes() == b'rendered-master-bytes'
    assert (work / 'cover.jpg').is_file()
    assert json.loads((work / 'build_report.json').read_text())['status'] == 'READY_FOR_REVIEW'
    assert json.loads((work / 'manifest.json').read_text())['status'] == 'READY_FOR_REVIEW'



def test_existing_cli_propagates_acquisition_error(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='acquisition failed'):
        _run(tmp_path, _production(), acquire_error=RuntimeError('acquisition failed'))
    report = json.loads((_work(tmp_path) / 'build_report.json').read_text())
    assert report['status'] == 'FAILED_STAGE'
    assert report['failed_stage'] == 'asset_acquisition'


def test_future_state_is_rejected_before_resume_writes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='first failure'):
        _run(tmp_path, _production(), acquire_error=RuntimeError('first failure'))
    work = _work(tmp_path)
    state = work / 'run_state.json'
    state.write_text(json.dumps({'schema_version': 999, 'lane': 'sideplot'}))
    before = {p.name: p.read_bytes() for p in work.iterdir() if p.is_file()}
    with pytest.raises(ValueError, match='(?i)(version|schema)'):
        _run(tmp_path, _production(), resume_run_id=work.name)
    assert {p.name: p.read_bytes() for p in work.iterdir() if p.is_file()} == before


def test_wrong_lane_state_is_rejected_before_resume_writes(tmp_path, monkeypatch):
    from pipeline.run_state import RunState
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='first failure'):
        _run(tmp_path, _production(), acquire_error=RuntimeError('first failure'))
    work = _work(tmp_path)
    # Create valid v2 state independently, then put it alongside the legacy manifest.
    other = tmp_path / 'other'
    RunState.load_or_create(other, lane='brief', inputs={})
    (work / 'run_state.json').write_bytes((other / 'run_state.json').read_bytes())
    before = {p.name: p.read_bytes() for p in work.iterdir() if p.is_file()}
    with pytest.raises(ValueError, match='(?i)lane'):
        _run(tmp_path, _production(), resume_run_id=work.name)
    assert {p.name: p.read_bytes() for p in work.iterdir() if p.is_file()} == before



def test_failed_run_reuses_assets(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    assert json.loads((work / 'run_state.json').read_text())['stages']['assets']['state'] == 'complete'
    # An acquisition exception proves the resume did not call acquisition again.
    _run(tmp_path, _production(), resume_run_id=work.name,
         acquire_error=RuntimeError('must reuse assets'))


def test_asset_source_identity_changes_for_same_size_local_edit(tmp_path):
    source = tmp_path / 'source.jpg'
    source.write_bytes(b'first')
    package = {'assets': [{'id': 'image', 'acquisition': 'supplied', 'resolved_path': str(source)}]}
    original = runner._asset_source_inputs(package)
    assert runner._asset_source_inputs(package) == original
    source.write_bytes(b'other')
    assert runner._asset_source_inputs(package) != original


def test_narration_reused_and_same_size_corruption_restarts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['narration']['attempt'] == 1
    with pytest.raises(RuntimeError, match='stop again'):
        _run(tmp_path, _production(), resume_run_id=work.name, quality_error=RuntimeError('stop again'))
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['narration']['attempt'] == 1
    segment = work / '.checkpoints' / 'narration' / '0.wav'
    segment.write_bytes(b'x' * segment.stat().st_size)
    _run(tmp_path, _production(), resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['assets']['attempt'] == 1
    assert state['stages']['narration']['attempt'] == 2


def test_visual_failure_reuses_completed_audio(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='visual failure'):
        _run(tmp_path, _production(), visual_error=RuntimeError('visual failure'))
    work = _work(tmp_path)
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['audio']['state'] == 'complete'
    assert state['stages']['visuals']['state'] == 'failed'
    _run(tmp_path, _production(), resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['audio']['attempt'] == 1
    assert state['stages']['visuals']['attempt'] == 2


def test_render_artifacts_survive_cleanup_and_reuse_after_qa_failure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['render']['state'] == 'complete'
    _run(tmp_path, _production(), resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['render']['attempt'] == 1
    assert (work / 'master.mp4').is_file() and (work / 'cover.jpg').is_file()
    assert (work / '.checkpoints' / 'media' / 'visuals.mp4').is_file()


def test_narration_model_fingerprinted_without_key_or_timeout(monkeypatch):
    package = {'assets': [], 'voice': {}, 'scenes': [], 'sound_design': {}}
    monkeypatch.setenv('OPENROUTER_TTS_MODEL', 'first')
    monkeypatch.setenv('OPENROUTER_API_KEY', 'secret-one')
    before = runner._sideplot_stage_inputs(package, 'openrouter')
    monkeypatch.setenv('OPENROUTER_API_KEY', 'secret-two')
    monkeypatch.setenv('OPENROUTER_TTS_TIMEOUT', '99')
    assert runner._sideplot_stage_inputs(package, 'openrouter') == before
    monkeypatch.setenv('OPENROUTER_TTS_MODEL', 'second')
    changed = runner._sideplot_stage_inputs(package, 'openrouter')
    assert changed['assets'] == before['assets']
    assert changed['narration'] != before['narration']
    assert 'secret' not in repr(changed)


def test_narration_setting_change_restarts_narration_and_downstream(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('ELEVENLABS_TTS_VOICE_ID', 'voice-one')
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    monkeypatch.setenv('ELEVENLABS_TTS_VOICE_ID', 'voice-two')
    _run(tmp_path, _production(), resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert [state['stages'][name]['attempt'] for name in ('assets', 'narration', 'audio', 'visuals', 'render')] == [1, 2, 2, 2, 2]


def test_success_marks_all_stages_complete(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    work = _run(tmp_path, _production())
    state = json.loads((work / 'run_state.json').read_text())
    assert state['status'] == 'complete'
    assert all(state['stages'][name]['state'] == 'complete' for name in ('assets', 'narration', 'audio', 'visuals', 'render', 'qa', 'build'))


def test_legacy_missing_source_evidence_refuses_without_writes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    source = tmp_path / 'source.jpg'
    source.write_bytes(b'old image')
    overrides = {'assets': [{'id': 'v', 'type': 'image', 'acquisition': 'supplied', 'resolved_path': str(source)}]}
    with pytest.raises(RuntimeError, match='first failure'):
        _run(tmp_path, _production(), package_overrides=overrides, acquire_error=RuntimeError('first failure'))
    work = _work(tmp_path)
    (work / 'run_state.json').unlink()
    prior = (work / 'manifest.json').read_bytes()
    with pytest.raises(ValueError, match='(?i)(evidence|verif)'):
        _run(tmp_path, _production(), package_overrides=overrides, resume_run_id=work.name)
    assert (work / 'manifest.json').read_bytes() == prior
    assert not (work / 'manifest.json.v1.bak').exists()
    assert not (work / 'run_state.json').exists()


def test_legacy_manifest_backup_is_identical_and_work_restarts(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='first failure'):
        _run(tmp_path, _production(), acquire_error=RuntimeError('first failure'))
    work = _work(tmp_path)
    (work / 'run_state.json').unlink()
    original = (work / 'manifest.json').read_bytes()
    with pytest.raises(RuntimeError, match='second failure'):
        _run(tmp_path, _production(), resume_run_id=work.name, acquire_error=RuntimeError('second failure'))
    assert (work / 'manifest.json.v1.bak').read_bytes() == original
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['assets']['state'] == 'failed'
    assert state['stages']['assets']['attempt'] == 1


def test_fake_secrets_do_not_enter_state_or_events(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('OPENROUTER_API_KEY', 'fake-secret-rotation-991')
    assert 'fake-package-key-762' not in repr(runner._sideplot_stage_inputs({'assets': [], 'voice': {'api_key': 'fake-package-key-762'}, 'scenes': []}, 'openrouter'))
    work = _run(tmp_path, _production(), package_overrides={'voice': {'api_key': 'fake-package-key-762'}})
    for name in ('run_state.json', 'events.jsonl'):
        path = work / name
        if path.exists():
            data = path.read_text()
            assert 'fake-secret-rotation-991' not in data
            assert 'fake-package-key-762' not in data


def test_stale_checkpoint_does_not_write_failure_reports(tmp_path, monkeypatch):
    from pipeline.run_state import StaleOperationError
    monkeypatch.chdir(tmp_path)
    def stale(*args, **kwargs):
        raise StaleOperationError('stale stage attempt')
    with patch.object(runner, 'execute_stage', side_effect=stale):
        with pytest.raises(StaleOperationError, match='stale stage attempt'):
            _run(tmp_path, _production())
    work = _work(tmp_path)
    assert not (work / 'build_report.json').exists()
    assert not (work / 'qa_report.json').exists()


@pytest.mark.parametrize('kind', ['logo', 'timing'])
def test_external_render_input_content_changes_fingerprint(tmp_path, kind):
    source = tmp_path / 'input.dat'
    source.write_bytes(b'first')
    package = {'_package_path': str(tmp_path / 'package.json'), 'assets': [], 'voice': {}, 'scenes': []}
    if kind == 'logo':
        package['branding'] = {'resolved_logo': str(source)}
    else:
        package['captions'] = {'word_timing_file': source.name}
    before = runner._sideplot_stage_inputs(package, 'openrouter')
    source.write_bytes(b'other')
    after = runner._sideplot_stage_inputs(package, 'openrouter')
    assert before['assets'] == after['assets']
    assert before['render'] != after['render']


def test_unused_endpoint_does_not_change_narration(monkeypatch):
    package = {'assets': [], 'voice': {}, 'scenes': []}
    monkeypatch.setenv('OPENROUTER_TTS_ENDPOINT', 'https://one.example/tts?key=secret')
    first = runner._sideplot_stage_inputs(package, 'openrouter')
    monkeypatch.setenv('OPENROUTER_TTS_ENDPOINT', 'https://two.example/tts?key=secret')
    second = runner._sideplot_stage_inputs(package, 'openrouter')
    assert first['narration'] == second['narration']
    assert 'secret' not in repr(second)


def test_cli_reports_superseded_attempt_without_overwriting_new_state(tmp_path, monkeypatch, capsys):
    from pipeline.run_state import RunState
    from pipeline.sideplot import main
    from pipeline.sideplot_feedback import unavailable
    monkeypatch.chdir(tmp_path)
    def supersede(state, name, work):
        state.begin_stage(name)
        newer = RunState.load_or_create(state._run_dir, lane='sideplot', inputs={'other': True})
        newer.begin_stage(name)
        state.complete_stage(name, [])
    with patch.object(runner, 'execute_stage', side_effect=supersede), patch(
        'pipeline.sideplot.refresh_planning_report', return_value={"withCurves": 6, "requested": 8}
    ), patch(
        'pipeline.sideplot.run_sideplot', side_effect=lambda *a, **kw: _run(tmp_path, _production())
    ), patch('pipeline.sideplot.planning_cues', return_value=unavailable('offline', status='disabled')):
        assert main(['--package', 'unused.json']) == 1
    captured = capsys.readouterr()
    assert 'does not own' in captured.err + captured.out
    work = _work(tmp_path)
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['assets']['state'] == 'running'
    assert state['stages']['assets']['attempt'] == 2
    assert not (work / 'build_report.json').exists()


def test_timeout_and_unused_key_rotation_reuse_all_stages(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('ELEVENLABS_TTS_TIMEOUT', '30')
    monkeypatch.setenv('OPENROUTER_API_KEY', 'first-fake-key')
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    monkeypatch.setenv('ELEVENLABS_TTS_TIMEOUT', '60')
    monkeypatch.setenv('OPENROUTER_API_KEY', 'second-fake-key')
    _run(tmp_path, _production(), resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert [state['stages'][name]['attempt'] for name in ('assets', 'narration', 'audio', 'visuals', 'render')] == [1, 1, 1, 1, 1]


def test_profile_change_restarts_visuals_and_render(tmp_path, monkeypatch):
    from dataclasses import replace
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    monkeypatch.setattr(runner, 'SIDELPLOT_PROFILE', replace(runner.SIDELPLOT_PROFILE, video_crf=runner.SIDELPLOT_PROFILE.video_crf + 1))
    _run(tmp_path, _production(), resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert [state['stages'][name]['attempt'] for name in ('assets', 'narration', 'audio', 'visuals', 'render')] == [1, 1, 1, 2, 2]


def test_resume_after_interrupt_before_first_manifest_write(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    original = runner.atomic_write_json
    def interrupt(path, value):
        if path.name == 'manifest.json':
            raise KeyboardInterrupt()
        return original(path, value)
    with patch.object(runner, 'atomic_write_json', side_effect=interrupt):
        with pytest.raises(KeyboardInterrupt):
            _run(tmp_path, _production())
    work = _work(tmp_path)
    assert (work / 'run_state.json').exists()
    assert not (work / 'manifest.json').exists()
    assert _run(tmp_path, _production(), resume_run_id=work.name) == work


def test_duration_ceiling_change_restarts_audio_and_downstream(tmp_path, monkeypatch):
    from dataclasses import replace
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(runner, 'SIDELPLOT_PROFILE', replace(runner.SIDELPLOT_PROFILE, max_duration_seconds=19))
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    monkeypatch.setattr(runner, 'SIDELPLOT_PROFILE', replace(runner.SIDELPLOT_PROFILE, max_duration_seconds=17))
    _run(tmp_path, _production(), resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert [state['stages'][name]['attempt'] for name in ('assets', 'narration', 'audio', 'visuals', 'render')] == [1, 1, 2, 2, 2]


def test_large_source_same_size_and_restored_mtime_is_detected(tmp_path):
    import os
    source = tmp_path / 'large.bin'
    with source.open('wb') as handle:
        handle.truncate(256 * 1024 * 1024 + 1)
    package = {'assets': [{'id': 'large', 'acquisition': 'supplied', 'resolved_path': str(source)}]}
    before = runner._asset_source_inputs(package)
    stat = source.stat()
    with source.open('r+b') as handle:
        handle.write(b'x')
    os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert runner._asset_source_inputs(package) != before


def test_audio_failure_reuses_completed_visuals(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='audio failure'):
        _run(tmp_path, _production(), audio_error=RuntimeError('audio failure'))
    work = _work(tmp_path)
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['audio']['state'] == 'failed'
    assert state['stages']['visuals']['state'] == 'complete'
    _run(tmp_path, _production(), resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert state['stages']['audio']['attempt'] == 2
    assert state['stages']['visuals']['attempt'] == 1


def test_resume_rejects_held_run_lock_before_writes(tmp_path, monkeypatch):
    from core.run_lock import RunLocked, run_lock
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='first failure'):
        _run(tmp_path, _production(), acquire_error=RuntimeError('first failure'))
    work = _work(tmp_path)
    with run_lock(work):
        before = (work / 'run_state.json').read_bytes()
        with pytest.raises(RunLocked, match='locked'):
            _run(tmp_path, _production(), resume_run_id=work.name)
        assert (work / 'run_state.json').read_bytes() == before


def test_cli_reports_run_lock_as_nonzero(tmp_path, monkeypatch, capsys):
    from core.run_lock import run_lock
    from pipeline.sideplot import main
    from pipeline.sideplot_feedback import unavailable
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='first failure'):
        _run(tmp_path, _production(), acquire_error=RuntimeError('first failure'))
    work = _work(tmp_path)
    with run_lock(work), patch('pipeline.sideplot.refresh_planning_report', return_value={"withCurves": 6, "requested": 8}), patch('pipeline.sideplot.run_sideplot', side_effect=lambda *a, **kw: _run(tmp_path, _production(), resume_run_id=work.name)), patch('pipeline.sideplot.planning_cues', return_value=unavailable('offline', status='disabled')):
        assert main(['--package', 'unused.json']) == 1
    captured = capsys.readouterr()
    assert 'locked' in (captured.out + captured.err).lower()


@pytest.mark.parametrize(('name', 'first', 'second'), [
    ('ELEVENLABS_TTS_MODEL', 'eleven_v3', 'eleven_multilingual_v2'),
    ('ELEVENLABS_TTS_OUTPUT_FORMAT', 'mp3_44100_128', 'mp3_44100_192'),
    ('ELEVENLABS_TTS_STABILITY', '0.2', '0.7'),
    ('ELEVENLABS_TTS_SIMILARITY_BOOST', '0.2', '0.8'),
    ('ELEVENLABS_TTS_SPEAKER_BOOST', 'true', 'false'),
    ('ELEVENLABS_TTS_LANGUAGE_CODE', 'en', 'fr'),
    ('ELEVENLABS_TTS_TEXT_NORMALIZATION', 'on', 'off'),
    ('ELEVENLABS_TTS_SEED', '42', '43'),
])
def test_narration_env_setting_reruns_from_narration(tmp_path, monkeypatch, name, first, second):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(name, first)
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    monkeypatch.setenv(name, second)
    _run(tmp_path, _production(), resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert [state['stages'][stage]['attempt'] for stage in ('assets', 'narration', 'audio', 'visuals', 'render')] == [1, 2, 2, 2, 2]


def test_missing_manifest_never_reopens_completed_state(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    work = _run(tmp_path, _production())
    (work / 'manifest.json').unlink()
    before = (work / 'run_state.json').read_bytes()
    with pytest.raises(ValueError, match='already complete'):
        _run(tmp_path, _production(), resume_run_id=work.name)
    assert (work / 'run_state.json').read_bytes() == before


def test_qa_strictness_change_reuses_media_but_reruns_qa(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    _run(tmp_path, _production(), strict=True, resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert [state['stages'][stage]['attempt'] for stage in ('assets', 'narration', 'audio', 'visuals', 'render', 'qa')] == [1, 1, 1, 1, 1, 2]


def test_logo_content_change_reruns_render_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    logo = tmp_path / 'logo.png'
    logo.write_bytes(b'first')
    overrides = {'branding': {'resolved_logo': str(logo)}}
    with pytest.raises(RuntimeError, match='stop at QA'):
        _run(tmp_path, _production(), package_overrides=overrides, quality_error=RuntimeError('stop at QA'))
    work = _work(tmp_path)
    logo.write_bytes(b'other')
    _run(tmp_path, _production(), package_overrides=overrides, resume_run_id=work.name)
    state = json.loads((work / 'run_state.json').read_text())
    assert [state['stages'][stage]['attempt'] for stage in ('assets', 'narration', 'audio', 'visuals', 'render')] == [1, 1, 1, 1, 2]


@pytest.mark.parametrize('changed', [False, True])
def test_resume_interrupted_before_package_metadata(tmp_path, monkeypatch, changed):
    from pipeline.run_state import RunState
    monkeypatch.chdir(tmp_path)
    with patch.object(RunState, 'set_metadata', side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            _run(tmp_path, _production())
    work = _work(tmp_path)
    before = (work / 'run_state.json').read_bytes()
    if changed:
        with pytest.raises(ValueError, match='(?i)changed|verif'):
            _run(tmp_path, _production(), resume_run_id=work.name, package_overrides={'topic': 'Changed story'})
        assert (work / 'run_state.json').read_bytes() == before
        assert not (work / 'manifest.json.v1.bak').exists()
    else:
        assert _run(tmp_path, _production(), resume_run_id=work.name) == work
