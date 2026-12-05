from pipeline.content_qa import content_gate
from pipeline.qa.gates import GateContext, Status, run_gates


def test_gate_uses_requested_video_and_records_hash(tmp_path, monkeypatch):
    import hashlib
    import pipeline.content_qa as qa
    video = tmp_path / 'master.mp4'
    video.write_bytes(b'master')
    (tmp_path / 'alternate.mp4').write_bytes(b'other' * 100)
    monkeypatch.setattr(qa, 'check_final_video', lambda run, archetype, video_path=None, **kwargs: {'passed': True, 'checks': [], 'video': str(video_path)})
    monkeypatch.setattr(qa, '_freeze_intervals', lambda path: [])
    result = content_gate(GateContext('run', 'fruit', tmp_path, video, {'archetype_name': 'Apple Gym'}))
    assert result.status == Status.PASS
    assert result.evidence['video_path'] == str(video)
    assert result.evidence['sha256'] == hashlib.sha256(b'master').hexdigest()


def test_freeze_blocks_and_exception_is_error(tmp_path, monkeypatch):
    import pipeline.content_qa as qa
    video = tmp_path / 'master.mp4'
    video.write_bytes(b'master')
    ctx = GateContext('run', 'fruit', tmp_path, video, {})
    monkeypatch.setattr(qa, 'check_final_video', lambda *a, **k: {'passed': True, 'checks': []})
    monkeypatch.setattr(qa, '_freeze_intervals', lambda path: [{'start': 0.0, 'end': 10.0, 'duration': 10.0}])
    assert content_gate(ctx).status == Status.FAIL
    def broken(path):
        raise RuntimeError('detector failed')
    monkeypatch.setattr(qa, '_freeze_intervals', broken)
    assert run_gates([('content', content_gate)], ctx).results[0].status == Status.ERROR


def test_exemption_validation_and_overlapping_boundaries(tmp_path, monkeypatch):
    import pipeline.content_qa as qa
    video = tmp_path / 'master.mp4'
    video.write_bytes(b'x')
    monkeypatch.setattr(qa, 'check_final_video', lambda *a, **k: {'passed': True, 'checks': []})
    monkeypatch.setattr(qa, '_freeze_intervals', lambda p: [{'start': 0., 'end': 2., 'duration': 2.}])
    ctx = GateContext('r', 'fruit', tmp_path, video, {})
    for invalid in (None, [{}], [{'start': 0, 'end': 2, 'reason': ''}],
                    [{'start': -1, 'end': 2, 'reason': 'x'}],
                    [{'start': 2, 'end': 2, 'reason': 'x'}]):
        ctx.extra['intentional_still_intervals'] = invalid
        result = run_gates([('content', content_gate)], ctx).results[0]
        assert result.status == Status.ERROR
        assert 'intentional' in result.message
    ctx.extra['intentional_still_intervals'] = [
        {'start': 0, 'end': 1.5, 'reason': 'first'},
        {'start': 1, 'end': 2, 'reason': 'second'}]
    assert content_gate(ctx).status == Status.PASS
    ctx.extra['intentional_still_intervals'][1]['end'] = 1.999
    assert content_gate(ctx).status == Status.FAIL


import pytest

@pytest.mark.ffmpeg
def test_real_freeze_detection_and_exemption(tmp_path, monkeypatch):
    import subprocess
    import pipeline.content_qa as qa
    frozen = tmp_path / 'frozen.mp4'
    moving = tmp_path / 'moving.mp4'
    # Two seconds is the detector's minimum duration; the short moving segment
    # creates one transition after a freeze at the threshold.
    for path, source in ((frozen, 'color=black:s=160x284:r=10:d=2.1'),
                         (moving, 'testsrc2=s=160x284:r=10:d=1.5')):
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i', source,
                        '-c:v', 'mpeg4', str(path)], check=True)
    transition = tmp_path / 'transition.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(frozen), '-i', str(moving),
                    '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]',
                    '-map', '[v]', '-c:v', 'mpeg4', str(transition)], check=True)
    monkeypatch.setattr(qa, 'check_final_video', lambda *a, **k: {'passed': True, 'checks': []})
    intervals = qa._freeze_intervals(transition)
    assert len(intervals) == 1
    assert intervals[0]['start'] == pytest.approx(0, abs=.2)
    assert intervals[0]['end'] == pytest.approx(2.1, abs=.3)
    ctx = GateContext('r', 'fruit', tmp_path, transition, {})
    assert content_gate(ctx).status == Status.FAIL
    ctx.extra['intentional_still_intervals'] = [{'start': 0, 'end': 2.5, 'reason': 'intentional'}]
    result = content_gate(ctx)
    assert result.status == Status.PASS
    assert result.evidence['intentional_still_intervals'] == ctx.extra['intentional_still_intervals']
    ctx.video_path = moving
    ctx.extra = {}
    assert content_gate(ctx).status == Status.PASS
