from pathlib import Path

import pytest

from core.subprocess_runner import SubprocessFailed, SubprocessTimeout
from pipeline.clipnova import thumbnail, highlights, voiceover


@pytest.mark.parametrize('module,call', [
    (thumbnail, lambda p: thumbnail.extract_clip_thumbnail(p, p.parent / 'out.jpg')),
    (highlights, lambda p: highlights.detect_highlights_from_audio(p, 'clip')),
    (voiceover, lambda p: voiceover.mix_audio_files(p, p, p.parent / 'out.mp3')),
])
@pytest.mark.parametrize('error', [SubprocessFailed('ffmpeg', 1, 'broken stream'), SubprocessTimeout('ffmpeg', 300, 'broken stream')])
def test_processing_failure_propagates(monkeypatch, tmp_path, module, call, error):
    source = tmp_path / 'input.mp4'
    source.touch()
    monkeypatch.setattr(module.shutil if hasattr(module, 'shutil') else __import__('shutil'), 'which', lambda _: '/ffmpeg')
    def fail(*args, **kwargs):
        raise error
    monkeypatch.setattr(module, 'run_checked', fail, raising=False)
    with pytest.raises(type(error), match='broken stream'):
        call(source)


def test_no_audio_skips_mix(monkeypatch, tmp_path):
    from core.subprocess_runner import RunResult
    source = tmp_path / 'input'; source.touch()
    calls = []
    monkeypatch.setattr(voiceover.shutil, 'which', lambda name: name)
    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return RunResult(0, '', '')
    monkeypatch.setattr(voiceover, 'run_checked', run)
    assert not voiceover.mix_audio_files(source, source, tmp_path / 'out.mp3')
    assert len(calls) == 1 and calls[0][0][0] == 'ffprobe'
    assert calls[0][1]['timeout_s'] == 300


@pytest.mark.parametrize('stage', ['audio decode', 'audio mix'])
def test_audio_processing_failure_propagates_and_removes_partial(monkeypatch, tmp_path, stage):
    from core.subprocess_runner import RunResult
    source = tmp_path / 'input'; source.touch()
    output = tmp_path / 'out.mp3'
    monkeypatch.setattr(voiceover.shutil, 'which', lambda name: name)
    def run(cmd, **kwargs):
        if kwargs['label'] == stage:
            if stage == 'audio mix': output.write_bytes(b'partial')
            raise SubprocessFailed(stage, 1, 'bad audio')
        return RunResult(0, '0\n', '')
    monkeypatch.setattr(voiceover, 'run_checked', run)
    with pytest.raises(SubprocessFailed, match='bad audio'):
        voiceover.mix_audio_files(source, source, output)
    assert not output.exists()


@pytest.mark.ffmpeg
def test_real_audio_decode_and_mix(tmp_path):
    from core.subprocess_runner import run_checked
    import shutil
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg or not shutil.which('ffprobe'):
        pytest.skip('ffmpeg and ffprobe required')
    source = tmp_path / 'tone.wav'
    run_checked([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=0.2', str(source)], timeout_s=30, label='fixture')
    output = tmp_path / 'mix.mp3'
    assert voiceover.mix_audio_files(source, source, output)
    assert output.stat().st_size > 0


def test_missing_ffmpeg_raises_with_inputs(monkeypatch, tmp_path):
    source = tmp_path / 'input'; source.touch()
    monkeypatch.setattr(voiceover.shutil, 'which', lambda _: None)
    with pytest.raises(RuntimeError, match='ffmpeg'):
        voiceover.mix_audio_files(source, source, tmp_path / 'out.mp3')


@pytest.mark.parametrize('write_empty', [False, True])
def test_mix_requires_new_nonempty_output(monkeypatch, tmp_path, write_empty):
    from core.subprocess_runner import RunResult
    source = tmp_path / 'input'; source.touch()
    output = tmp_path / 'out.mp3'; output.write_bytes(b'stale')
    monkeypatch.setattr(voiceover.shutil, 'which', lambda name: name)
    def run(cmd, **kwargs):
        if kwargs['label'] == 'audio mix' and write_empty:
            output.touch()
        return RunResult(0, '0\n', '')
    monkeypatch.setattr(voiceover, 'run_checked', run)
    with pytest.raises(RuntimeError):
        voiceover.mix_audio_files(source, source, output)
    assert not output.exists()


def test_thumbnail_ignores_old_shared_frame_path(monkeypatch, tmp_path):
    from core.subprocess_runner import RunResult
    output = tmp_path / 'out.jpg'
    frame = output.with_suffix('.frame.png'); frame.write_bytes(b'stale')
    monkeypatch.setattr(thumbnail.shutil, 'which', lambda _: 'ffmpeg')
    monkeypatch.setattr(thumbnail, 'run_checked', lambda *a, **k: RunResult(0, '', ''))
    with pytest.raises(RuntimeError):
        thumbnail.extract_clip_thumbnail(tmp_path / 'in.mp4', output)
    assert frame.read_bytes() == b'stale'


def test_thumbnail_cleans_temp_frame_on_failure(monkeypatch, tmp_path):
    output = tmp_path / 'out.jpg'
    monkeypatch.setattr(thumbnail.shutil, 'which', lambda _: 'ffmpeg')
    def fail(cmd, **kwargs):
        frame = Path(cmd[-1])
        frame.write_bytes(b'partial')
        raise SubprocessFailed('thumbnail', 1, 'bad')
    monkeypatch.setattr(thumbnail, 'run_checked', fail)
    with pytest.raises(SubprocessFailed):
        thumbnail.extract_clip_thumbnail(tmp_path / 'in.mp4', output)
    assert not list(tmp_path.rglob('frame.png'))
    assert not [path for path in tmp_path.iterdir() if path.is_dir() and path.name.startswith('.out.frame-')]


@pytest.mark.parametrize('stage', ['audio probe', 'audio decode', 'audio mix'])
def test_stage_timeout_propagates(monkeypatch, tmp_path, stage):
    from core.subprocess_runner import RunResult
    source = tmp_path / 'input'; source.touch()
    monkeypatch.setattr(voiceover.shutil, 'which', lambda name: name)
    def run(cmd, **kwargs):
        assert kwargs['timeout_s'] == 300
        if kwargs['label'] == stage:
            raise SubprocessTimeout(kwargs['label'], kwargs['timeout_s'], 'timeout detail')
        return RunResult(0, '0\n', '')
    monkeypatch.setattr(voiceover, 'run_checked', run)
    with pytest.raises(SubprocessTimeout) as exc:
        voiceover.mix_audio_files(source, source, tmp_path / 'out.mp3')
    assert exc.value.label == stage and exc.value.timeout_s == 300
