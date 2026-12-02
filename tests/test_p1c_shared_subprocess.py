import pytest
from core.subprocess_runner import SubprocessTimeout
from pipeline import encoding


def test_encoder_probe_timeout_is_fail_soft(monkeypatch):
    encoding.detect_encoder_names.cache_clear()
    def timeout(cmd, *, timeout_s, label, **kwargs):
        assert cmd == ['ffmpeg', '-hide_banner', '-encoders']
        assert timeout_s == 5
        raise SubprocessTimeout(label, timeout_s)
    monkeypatch.setattr(encoding, 'run_checked', timeout)
    try:
        assert encoding.detect_encoder_names() == frozenset()
    finally:
        encoding.detect_encoder_names.cache_clear()


def test_runtime_probe_timeout_is_fail_soft(monkeypatch):
    encoding.probe_encoder_runtime.cache_clear()
    seen = {}
    def timeout(cmd, *, timeout_s, label, **kwargs):
        seen.update(cmd=cmd, timeout_s=timeout_s)
        raise SubprocessTimeout(label, timeout_s)
    monkeypatch.setattr(encoding, 'run_checked', timeout)
    try:
        assert encoding.probe_encoder_runtime('h264_nvenc') is False
    finally:
        encoding.probe_encoder_runtime.cache_clear()
    assert seen['timeout_s'] == 15
    assert seen['cmd'][0] == 'ffmpeg' and 'h264_nvenc' in seen['cmd']


def test_mixdown_runner_preserves_args_and_timeout(monkeypatch):
    from pipeline.audio import mixdown
    def fake(cmd, *, timeout_s, label):
        assert cmd == ['ffprobe', 'input']
        assert timeout_s == 300
        raise SubprocessTimeout(label, timeout_s)
    monkeypatch.setattr(mixdown, 'run_checked', fake)
    with pytest.raises(SubprocessTimeout):
        mixdown._run(['ffprobe', 'input'])


def test_mixdown_runner_labels_each_call(monkeypatch):
    from pipeline.audio import mixdown
    labels = []
    def fake(cmd, *, timeout_s, label):
        labels.append(label)
        raise SubprocessTimeout(label, timeout_s, 'slow tool')
    monkeypatch.setattr(mixdown, 'run_checked', fake)
    with pytest.raises(SubprocessTimeout, match='slow tool'):
        mixdown._run(['ffmpeg', '-i', 'x'], label='loudnorm pass 1')
    assert labels == ['loudnorm pass 1']


def test_brief_probe_passes_command_and_failure(monkeypatch, tmp_path):
    from core.subprocess_runner import SubprocessFailed
    from pipeline import brief_runner
    def fake(cmd, *, timeout_s, label):
        assert cmd[0] == 'ffprobe'
        assert cmd[-1] == str(tmp_path / 'v.mp4')
        assert timeout_s == 300
        raise SubprocessFailed(label, 2, 'probe error')
    monkeypatch.setattr(brief_runner, 'run_checked', fake)
    with pytest.raises(SubprocessFailed, match='probe error'):
        brief_runner._probe_video(tmp_path / 'v.mp4')
