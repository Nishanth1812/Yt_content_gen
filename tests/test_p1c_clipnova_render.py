import pytest
from core.subprocess_runner import SubprocessFailed, SubprocessTimeout
from pipeline.clipnova import render


@pytest.mark.parametrize('operation', ['extract', 'mux'])
def test_ffmpeg_failure_is_render_error(monkeypatch, tmp_path, operation):
    monkeypatch.setattr(render.shutil, 'which', lambda _: 'ffmpeg')
    def fail(*args, **kwargs):
        raise SubprocessFailed(kwargs['label'], 1, 'broken media')
    monkeypatch.setattr(render, 'run_checked', fail, raising=False)
    with pytest.raises(render.RenderError, match='broken media'):
        if operation == 'extract':
            render._extract_audio_segment(tmp_path / 'source', 0, 1, tmp_path / 'out')
        else:
            render._mux_video_audio(tmp_path / 'source', None, tmp_path / 'out')


@pytest.mark.parametrize('operation', ['extract', 'mux'])
def test_empty_output_rejected(monkeypatch, tmp_path, operation):
    monkeypatch.setattr(render.shutil, 'which', lambda _: 'ffmpeg')
    monkeypatch.setattr(render, 'run_checked', lambda *a, **k: None, raising=False)
    output = tmp_path / 'out'
    output.touch()
    with pytest.raises(render.RenderError):
        if operation == 'extract':
            render._extract_audio_segment(tmp_path / 'source', 0, 1, output)
        else:
            render._mux_video_audio(tmp_path / 'source', None, output)

@pytest.mark.parametrize('failure', [SubprocessTimeout('audio extraction', 300), FileNotFoundError('ffmpeg disappeared'), OSError('cannot execute')])
def test_execution_errors_are_render_errors(monkeypatch, tmp_path, failure):
    monkeypatch.setattr(render.shutil, 'which', lambda _: 'ffmpeg')
    def fail(*args, **kwargs):
        raise failure
    monkeypatch.setattr(render, 'run_checked', fail)
    with pytest.raises(render.RenderError, match='audio extraction'):
        render._extract_audio_segment(tmp_path / 'source', 0, 1, tmp_path / 'out')


def test_missing_output_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(render.shutil, 'which', lambda _: 'ffmpeg')
    monkeypatch.setattr(render, 'run_checked', lambda *a, **k: None)
    with pytest.raises(render.RenderError, match='missing or empty'):
        render._mux_video_audio(tmp_path / 'video', None, tmp_path / 'missing')


def test_render_failure_never_returns_source(monkeypatch, tmp_path):
    from unittest.mock import MagicMock
    import moviepy.editor
    clip = MagicMock()
    clip.duration = 3
    clip.size = (100, 100)
    clip.subclip.return_value = clip
    clip.resize.return_value = clip
    clip.fl_image.return_value = clip
    clip.crop.return_value = clip
    clip.set_position.return_value = clip
    clip.set_duration.return_value = clip
    clip.__enter__.return_value = clip
    composite = MagicMock()
    composite.write_videofile.side_effect = RuntimeError('encode failed')
    monkeypatch.setattr(moviepy.editor, 'VideoFileClip', lambda *a: clip)
    monkeypatch.setattr(render, '_hook_overlay', lambda *a: None)
    monkeypatch.setattr(render, '_make_clip', lambda *a: None)
    monkeypatch.setattr(render, '_vertical_composite', lambda *a: composite)
    with pytest.raises(render.RenderError, match='encode failed'):
        render.create_viral_gaming_clip(tmp_path / 'source.mp4', tmp_path / 'out.mp4', 'test', add_engagement_overlays=False)


@pytest.mark.parametrize('operation,label', [('extract', 'audio extraction'), ('mux', 'video mux')])
def test_stale_output_is_not_accepted(monkeypatch, tmp_path, operation, label):
    monkeypatch.setattr(render.shutil, 'which', lambda _: 'ffmpeg')
    monkeypatch.setattr(render, 'run_checked', lambda *a, **k: None)
    out = tmp_path / 'out'
    out.write_bytes(b'old result')
    with pytest.raises(render.RenderError, match=label + '.*missing or empty'):
        if operation == 'extract':
            render._extract_audio_segment(tmp_path / 'source', 0, 1, out)
        else:
            render._mux_video_audio(tmp_path / 'source', None, out)


@pytest.mark.parametrize('operation,label', [('extract', 'audio extraction'), ('mux', 'video mux')])
@pytest.mark.parametrize('kind', ['timeout', 'oserror'])
def test_operation_error_diagnostics(monkeypatch, tmp_path, operation, label, kind):
    monkeypatch.setattr(render.shutil, 'which', lambda _: 'ffmpeg')
    def fail(*args, **kwargs):
        if kind == 'timeout':
            raise SubprocessTimeout(label, 300, 'partial stderr')
        raise OSError('executable unavailable')
    monkeypatch.setattr(render, 'run_checked', fail)
    with pytest.raises(render.RenderError) as exc:
        if operation == 'extract':
            render._extract_audio_segment(tmp_path / 'source', 0, 1, tmp_path / 'out')
        else:
            render._mux_video_audio(tmp_path / 'source', None, tmp_path / 'out')
    message = str(exc.value)
    assert label in message
    if kind == 'timeout':
        assert '300' in message and 'partial stderr' in message
    else:
        assert 'executable unavailable' in message
