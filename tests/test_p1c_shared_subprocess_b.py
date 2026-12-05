from unittest.mock import patch

import pytest

from core.subprocess_runner import SubprocessTimeout, SubprocessFailed
from pipeline.render import ffmpeg_renderer


def test_renderer_runner_preserves_arguments_and_timeout(tmp_path):
    error = SubprocessTimeout('render', 17, 'timeout detail')
    with patch.object(ffmpeg_renderer, 'run_checked', side_effect=error) as runner:
        with pytest.raises(ffmpeg_renderer.RenderError, match="timeout detail") as caught:
            ffmpeg_renderer._run(['ffmpeg', '-version'], cwd=tmp_path, label='render', timeout=17)
    assert caught.value.stderr_tail == 'timeout detail'
    runner.assert_called_once_with(['ffmpeg', '-version'], cwd=str(tmp_path), label='render', timeout_s=17)


def test_renderer_failure_retains_stderr():
    error = SubprocessFailed('render', 1, 'diagnostic detail')
    with patch.object(ffmpeg_renderer, 'run_checked', side_effect=error):
        with pytest.raises(ffmpeg_renderer.RenderError, match='diagnostic detail') as caught:
            ffmpeg_renderer._run(['ffmpeg'], label='render')
    assert caught.value.stderr_tail == 'diagnostic detail'


def test_renderer_failure_message_keeps_last_six_stderr_lines():
    stderr = '\n'.join(f'line {i}' for i in range(1, 11))
    with patch.object(ffmpeg_renderer, 'run_checked', side_effect=SubprocessFailed('render', 1, stderr)):
        with pytest.raises(ffmpeg_renderer.RenderError) as caught:
            ffmpeg_renderer._run(['ffmpeg'], label='render')
    assert str(caught.value) == 'render failed (exit 1): line 5 | line 6 | line 7 | line 8 | line 9 | line 10'
    assert caught.value.stderr_tail == stderr


def test_sideplot_commands_use_runner_and_binary_file():
    from pathlib import Path
    from pipeline import sideplot_media
    from core.subprocess_runner import RunResult
    def fake(command, **kwargs):
        assert kwargs['timeout_s'] == 23
        assert command[:-1] == ['ffmpeg', '-f', 'image2pipe']
        Path(command[-1]).write_bytes(b'\x89PNG\x00')
        return RunResult(0, '', '')
    with patch.object(sideplot_media, 'run_checked', side_effect=fake):
        assert sideplot_media.run_command_bytes(['ffmpeg', '-f', 'image2pipe', '-'], timeout=23) == b'\x89PNG\x00'
    # HEAD contract: callers catch RuntimeError("Command failed (...)"), with the stderr tail in the message.
    with patch.object(sideplot_media, 'run_checked', side_effect=SubprocessFailed('media command', 2, 'bad media')):
        with pytest.raises(RuntimeError, match=r'Command failed \(2\).*bad media') as caught:
            sideplot_media.run_command(['ffprobe'])
    assert isinstance(caught.value.__cause__, SubprocessFailed)
    with patch.object(sideplot_media, 'run_checked', side_effect=SubprocessTimeout('media command', 23, 'slow media')):
        with pytest.raises(RuntimeError, match=r'Command failed \(timeout\).*slow media') as timed:
            sideplot_media.run_command(['ffprobe'], timeout=23)
    assert isinstance(timed.value.__cause__, SubprocessTimeout)


def test_sideplot_binary_command_failure_is_runtime_error(tmp_path):
    from pipeline import sideplot_media
    with patch.object(sideplot_media, 'run_checked', side_effect=SubprocessFailed('binary media command', 1, 'no frames')):
        with pytest.raises(RuntimeError, match=r'Command failed \(1\).*no frames') as caught:
            sideplot_media.run_command_bytes(['ffmpeg', '-i', 'x', '-'], timeout=5)
    assert isinstance(caught.value.__cause__, SubprocessFailed)
    with patch.object(sideplot_media, 'run_checked', side_effect=SubprocessTimeout('binary media command', 5, 'hung')):
        with pytest.raises(RuntimeError, match='hung'):
            sideplot_media.run_command_bytes(['ffmpeg', '-i', 'x', '-'], timeout=5)


def test_sideplot_run_command_success_returns_completed_process():
    from pipeline import sideplot_media
    from core.subprocess_runner import RunResult
    with patch.object(sideplot_media, 'run_checked', return_value=RunResult(0, '{"streams": []}', 'warn')):
        completed = sideplot_media.run_command(['ffprobe', 'x'])
    assert completed.returncode == 0 and completed.stdout == '{"streams": []}'


@pytest.fixture
def isolated_tmp(tmp_path, monkeypatch):
    """Mixer temp WAVs land in tempfile.gettempdir(); keep them inside tmp_path."""
    import tempfile
    monkeypatch.setattr(tempfile, 'gettempdir', lambda: str(tmp_path))
    return tmp_path


def _always_fail(kind):
    def fail(cmd, **kwargs):
        raise _runner_error(kind)
    return fail


def _runner_error(kind):
    return SubprocessFailed('sfx', 1, 'ffmpeg detail') if kind == 'failure' else SubprocessTimeout('sfx', 120, 'slow detail')


@pytest.mark.parametrize('kind', ['failure', 'timeout'])
def test_sfx_synthesis_falls_back_to_python_when_ffmpeg_fails(isolated_tmp, monkeypatch, kind):
    import wave
    from pipeline import audio_sfx_mixer
    mixer = audio_sfx_mixer.AudioSFXMixer(str(isolated_tmp / 'sfx'))
    monkeypatch.setattr(mixer, '_ffmpeg_available', lambda: True)
    seen = []
    def fail(cmd, **kwargs):
        seen.append(kwargs['timeout_s'])
        raise _runner_error(kind)
    monkeypatch.setattr(audio_sfx_mixer, 'run_checked', fail)
    out = mixer._generate_synthetic_sfx('start_impact')
    assert out == str(isolated_tmp / 'plotflicks_start_impact.wav')
    with wave.open(out, 'rb') as synthesised:
        assert synthesised.getnframes() > 0
    assert seen == [120]


@pytest.mark.parametrize('kind', ['failure', 'timeout'])
def test_sfx_mix_falls_back_to_python_mix_when_ffmpeg_fails(isolated_tmp, monkeypatch, kind):
    import numpy as np
    from pipeline import audio_sfx_mixer
    mixer = audio_sfx_mixer.AudioSFXMixer(str(isolated_tmp / 'sfx'))
    monkeypatch.setattr(mixer, '_ffmpeg_available', lambda: True)
    monkeypatch.setattr(audio_sfx_mixer, 'run_checked', _always_fail(kind))
    voice = str(isolated_tmp / 'voice.wav')
    mixer._write_wav(np.zeros((4800, 2), dtype=np.float32), voice)
    out = str(isolated_tmp / 'mixed.wav')
    assert mixer.mix_sfx_with_voiceover(voice, out, total_duration=0.1) == out
    assert (isolated_tmp / 'mixed.wav').is_file()


def test_sfx_both_paths_failing_keeps_voice_only(isolated_tmp, monkeypatch):
    import numpy as np
    from pipeline import audio_sfx_mixer
    mixer = audio_sfx_mixer.AudioSFXMixer(str(isolated_tmp / 'sfx'))
    monkeypatch.setattr(mixer, '_ffmpeg_available', lambda: True)
    monkeypatch.setattr(audio_sfx_mixer, 'run_checked', _always_fail('failure'))
    monkeypatch.setattr(mixer, '_generate_synthetic_sfx_python', lambda sfx_type, output_path: None)
    monkeypatch.setattr(mixer, '_mix_sfx_python', lambda *args: None)
    voice = str(isolated_tmp / 'voice.wav')
    mixer._write_wav(np.zeros((4800, 2), dtype=np.float32), voice)
    assert mixer._generate_synthetic_sfx('start_impact') is None
    assert mixer.mix_sfx_with_voiceover(voice, str(isolated_tmp / 'mixed.wav'), total_duration=0.1) == voice


@pytest.mark.parametrize('kind', ['failure', 'timeout'])
def test_sfx_placeholder_failure_is_reported_not_raised(tmp_path, monkeypatch, capsys, kind):
    from pipeline import audio_sfx_mixer
    seen = []
    def fail(cmd, **kwargs):
        seen.append(kwargs['timeout_s'])
        raise _runner_error(kind)
    monkeypatch.setattr(audio_sfx_mixer, 'run_checked', fail)
    audio_sfx_mixer.generate_placeholder_sfx(str(tmp_path))
    assert seen == [30, 30, 30, 30]
    assert 'Could not create placeholder impact_whoosh.mp3' in capsys.readouterr().out


@pytest.mark.parametrize('kind', ['failure', 'timeout'])
def test_music_bed_falls_back_to_python_when_ffmpeg_fails(isolated_tmp, monkeypatch, kind):
    import wave
    from pipeline import background_music_mixer
    mixer = background_music_mixer.BackgroundMusicMixer(isolated_tmp / 'empty_music')
    monkeypatch.setattr(mixer, '_ffmpeg_available', lambda: True)
    seen = []
    def fail(cmd, **kwargs):
        seen.append((cmd[-1], kwargs['timeout_s']))
        raise _runner_error(kind)
    monkeypatch.setattr(background_music_mixer, 'run_checked', fail)
    out = str(isolated_tmp / 'bed.wav')
    assert mixer._create_procedural_bed(1, 'tense', out) == out
    with wave.open(out, 'rb') as bed:
        assert bed.getnframes() > 0
    assert seen == [(out, 180)]


def test_music_bed_both_paths_failing_returns_none(isolated_tmp, monkeypatch):
    from pipeline import background_music_mixer
    mixer = background_music_mixer.BackgroundMusicMixer(isolated_tmp / 'empty_music')
    monkeypatch.setattr(mixer, '_ffmpeg_available', lambda: True)
    monkeypatch.setattr(background_music_mixer, 'run_checked', _always_fail('failure'))
    monkeypatch.setattr(mixer, '_create_procedural_bed_python', lambda duration, mood, output_path: None)
    assert mixer._create_procedural_bed(1, 'tense', str(isolated_tmp / 'bed.wav')) is None
    assert mixer.provide_bed(1, 'tense', str(isolated_tmp / 'bed.wav')) is None


@pytest.fixture
def stub_voice_duration(monkeypatch):
    import sys
    import types
    class _Clip:
        def __init__(self, path):
            self.duration = 1.0
        def close(self):
            pass
    module = types.ModuleType('moviepy.audio.io.AudioFileClip')
    module.AudioFileClip = _Clip
    monkeypatch.setitem(sys.modules, 'moviepy.audio.io.AudioFileClip', module)


@pytest.mark.parametrize('kind', ['failure', 'timeout'])
def test_music_mix_falls_back_to_python_mix_when_ffmpeg_fails(isolated_tmp, monkeypatch, stub_voice_duration, kind):
    import numpy as np
    from pipeline import background_music_mixer
    mixer = background_music_mixer.BackgroundMusicMixer(isolated_tmp / 'empty_music')
    monkeypatch.setattr(mixer, '_ffmpeg_available', lambda: True)
    monkeypatch.setattr(background_music_mixer, 'run_checked', _always_fail(kind))
    voice = str(isolated_tmp / 'voice.wav')
    mixer._write_wav(np.zeros((48000, 2), dtype=np.float32), voice)
    out = str(isolated_tmp / 'mixed.wav')
    assert mixer.mix_audio_with_music(voice, out, 'Unknown', music_mood='tense') == out
    assert (isolated_tmp / 'mixed.wav').is_file()


def test_music_mix_both_paths_failing_copies_voice_only(isolated_tmp, monkeypatch, stub_voice_duration):
    import numpy as np
    from pipeline import background_music_mixer
    mixer = background_music_mixer.BackgroundMusicMixer(isolated_tmp / 'empty_music')
    monkeypatch.setattr(mixer, '_ffmpeg_available', lambda: True)
    monkeypatch.setattr(background_music_mixer, 'run_checked', _always_fail('timeout'))
    monkeypatch.setattr(mixer, '_mix_audio_with_music_python', lambda *args: None)
    voice = str(isolated_tmp / 'voice.wav')
    mixer._write_wav(np.zeros((48000, 2), dtype=np.float32), voice)
    out = str(isolated_tmp / 'mixed.wav')
    assert mixer.mix_audio_with_music(voice, out, 'Unknown', music_mood='tense') == out
    assert (isolated_tmp / 'mixed.wav').read_bytes() == (isolated_tmp / 'voice.wav').read_bytes()
