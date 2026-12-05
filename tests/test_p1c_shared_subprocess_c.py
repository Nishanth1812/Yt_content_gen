import importlib
import pytest

@pytest.mark.parametrize('name', ['pipeline.audio_generator', 'pipeline.chatterbox_audio_generator', 'pipeline.audio.voice_lock', 'pipeline.sideplot_series', 'pipeline.surreal_visuals'])
def test_modules_use_shared_runner(name):
    import inspect
    module = importlib.import_module(name)
    assert callable(module.run_checked)
    source = inspect.getsource(module)
    assert 'subprocess.run(' not in source
    assert 'subprocess.Popen(' not in source

@pytest.mark.parametrize('name,func,deadline', [('pipeline.audio_generator','apply_audio_processing',60), ('pipeline.chatterbox_audio_generator','apply_audio_post_processing',180)])
@pytest.mark.parametrize('kind', ['timeout','failure'])
def test_audio_runner_propagates_errors(monkeypatch, name, func, deadline, kind):
    from core.subprocess_runner import SubprocessFailed, SubprocessTimeout
    module = importlib.import_module(name)
    error = SubprocessTimeout('test', deadline, 'diagnostic') if kind == 'timeout' else SubprocessFailed('test', 3, 'diagnostic')
    def fake(cmd, **kwargs):
        assert cmd[0] == 'ffmpeg' and 'input.wav' in cmd and 'output.wav' in cmd
        assert kwargs['timeout_s'] == deadline
        raise error
    monkeypatch.setattr(module, 'run_checked', fake)
    with pytest.raises(type(error)) as exc:
        getattr(module, func)('input.wav', 'output.wav')
    assert exc.value.stderr_tail == 'diagnostic'


def test_audio_processing_returns_output_on_success(tmp_path, monkeypatch):
    from core.subprocess_runner import RunResult
    module = importlib.import_module('pipeline.audio_generator')
    seen = {}
    def fake(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        return RunResult(0, '', '')
    monkeypatch.setattr(module, 'run_checked', fake)
    out = str(tmp_path / 'processed.wav')
    assert module.apply_audio_processing(str(tmp_path / 'raw.wav'), out) == out
    assert seen['cmd'][-1] == out and seen['timeout_s'] == 60


def test_chatterbox_salvages_premium_chain_failure(tmp_path, monkeypatch):
    from core.subprocess_runner import RunResult, SubprocessFailed
    module = importlib.import_module('pipeline.chatterbox_audio_generator')
    calls = []
    def fake(cmd, **kwargs):
        calls.append(cmd)
        assert kwargs['timeout_s'] == 180
        if len(calls) == 1:
            raise SubprocessFailed('audio mastering', 1, 'premium failed')
        return RunResult(0, '', '')
    monkeypatch.setattr(module, 'run_checked', fake)
    src, out = tmp_path / 'in.wav', tmp_path / 'out.wav'
    src.write_bytes(b'RIFF')
    assert module.apply_audio_post_processing(str(src), str(out)) == str(out)
    assert len(calls) == 2
    assert 'alimiter' in calls[0][calls[0].index('-af') + 1]
    assert 'alimiter' not in calls[1][calls[1].index('-af') + 1]


def test_chatterbox_fallback_failure_propagates_stderr(tmp_path, monkeypatch):
    from core.subprocess_runner import SubprocessFailed
    module = importlib.import_module('pipeline.chatterbox_audio_generator')
    def fake(cmd, **kwargs):
        raise SubprocessFailed('audio mastering', 1, 'still broken')
    monkeypatch.setattr(module, 'run_checked', fake)
    src = tmp_path / 'in.wav'
    src.write_bytes(b'RIFF')
    with pytest.raises(SubprocessFailed) as exc:
        module.apply_audio_post_processing(str(src), str(tmp_path / 'out.wav'))
    assert exc.value.stderr_tail == 'still broken'
    assert not (tmp_path / 'out.wav').exists()


@pytest.mark.parametrize('error', [
    pytest.param('timeout', id='timeout'),
    pytest.param('failure', id='failure'),
])
def test_voice_lock_decode_failure_stays_unmeasurable(tmp_path, monkeypatch, error):
    from core.subprocess_runner import SubprocessFailed, SubprocessTimeout
    from pathlib import Path
    module = importlib.import_module('pipeline.audio.voice_lock')
    exc = SubprocessTimeout('voice lock decode', 60, 'slow') if error == 'timeout' else SubprocessFailed('voice lock decode', 1, 'bad')
    seen = {}
    def fake(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        raise exc
    monkeypatch.setattr(module, '_ffmpeg_binary', lambda: 'ffmpeg')
    monkeypatch.setattr(module, 'run_checked', fake)
    assert module._ffmpeg_decode(Path(tmp_path / 'clip.mp3')) is None
    assert seen['timeout_s'] == 60 and seen['cmd'][0] == 'ffmpeg'


def test_sideplot_attempts_retry_failed_and_timed_out_runs(tmp_path, monkeypatch):
    from core.subprocess_runner import RunResult, SubprocessFailed, SubprocessTimeout
    from pathlib import Path
    module = importlib.import_module('pipeline.sideplot_series')
    seen = []
    def fake(cmd, **kwargs):
        seen.append(kwargs)
        if len(seen) == 1:
            raise SubprocessTimeout('sideplot series', 3600, 'stuck render')
        raise SubprocessFailed('sideplot series', 2, 'bad render')
    monkeypatch.setattr(module, 'run_checked', fake)
    with pytest.raises(RuntimeError, match='failed after 3 attempts'):
        module._attempts(['python', '-m', 'pipeline.sideplot'], 1, 3, '')
    assert [k['timeout_s'] for k in seen] == [3600, 3600, 3600]
    assert seen[0]['env']['PYTHONUTF8'] == '1'

    run_dir = tmp_path / 'run'
    run_dir.mkdir()
    (run_dir / 'master.mp4').write_bytes(b'mp4')
    def succeed(cmd, **kwargs):
        return RunResult(0, f'log line\n{run_dir}\n', '')
    monkeypatch.setattr(module, 'run_checked', succeed)
    assert module._attempts(['python'], 2, 3, '') == run_dir


def test_surreal_assembly_runner_errors_propagate(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from core.subprocess_runner import RunResult, SubprocessFailed, SubprocessTimeout
    module = importlib.import_module('pipeline.surreal_visuals')
    story = SimpleNamespace(duration_seconds=3.0)
    seen = {}
    failure = {'error': None}
    def fake(cmd, **kwargs):
        seen.update(cmd=cmd, **kwargs)
        if failure['error'] is not None:
            raise failure['error']
        return RunResult(0, '', '')
    monkeypatch.setattr(module, 'run_checked', fake)
    out = tmp_path / 'surreal.mp4'
    assert module.assemble_surreal_video(story, 'bed.mp4', 'voice.wav', out) == str(out.resolve())
    assert seen['timeout_s'] == 900 and 'libx264' in seen['cmd'] and seen['cmd'][-1] == str(out.resolve())

    failure['error'] = SubprocessFailed('surreal assembly', 1, 'encoder exploded')
    with pytest.raises(SubprocessFailed) as failed:
        module.assemble_surreal_video(story, 'bed.mp4', 'voice.wav', out)
    assert failed.value.stderr_tail == 'encoder exploded'

    failure['error'] = SubprocessTimeout('surreal assembly', 900, 'hung encode')
    with pytest.raises(SubprocessTimeout) as timed_out:
        module.assemble_surreal_video(story, 'bed.mp4', 'voice.wav', out)
    assert timed_out.value.stderr_tail == 'hung encode'


@pytest.mark.parametrize('name', [
    'pipeline.encoding', 'pipeline.audio.mixdown', 'pipeline.audio.processor', 'pipeline.audio.openrouter_tts',
    'pipeline.audio.scribe', 'pipeline.brief_runner', 'pipeline.render.ffmpeg_renderer', 'pipeline.sideplot_media',
    'pipeline.audio_sfx_mixer', 'pipeline.background_music_mixer', 'pipeline.audio_generator',
    'pipeline.chatterbox_audio_generator', 'pipeline.sideplot_series', 'pipeline.surreal_visuals',
])
def test_converted_modules_have_no_raw_subprocess_calls(name):
    import inspect
    source = inspect.getsource(importlib.import_module(name))
    assert 'subprocess.run(' not in source
    assert 'subprocess.Popen(' not in source
    assert 'subprocess.check_' not in source


def test_enhanced_audio_removes_temp_file_when_processing_fails(tmp_path, monkeypatch):
    from pathlib import Path
    from core.subprocess_runner import SubprocessFailed
    module = importlib.import_module('pipeline.audio_generator')
    written = []
    def fake_generate(text, archetype_name, path):
        Path(path).write_bytes(b'mp3')
        written.append(Path(path))
        return 2.5
    def failing_processing(input_path, output_path):
        raise SubprocessFailed('audio processing', 1, 'boom')
    monkeypatch.setattr(module, 'generate_audio', fake_generate)
    monkeypatch.setattr(module, 'apply_audio_processing', failing_processing)
    with pytest.raises(SubprocessFailed):
        module.generate_enhanced_audio('hello', 'Unsettling Mystery', str(tmp_path / 'voice.mp3'))
    assert len(written) == 1 and not written[0].exists()
