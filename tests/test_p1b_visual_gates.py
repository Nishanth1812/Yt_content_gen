import numpy as np
from pipeline.visual_quality import evaluate_visual_samples
from pipeline.qa import production_qa as p


def frame(seed):
    return np.random.default_rng(seed).integers(30, 240, (32, 32, 3), dtype=np.uint8)


def test_empty_and_single_samples_are_not_evidence():
    assert not evaluate_visual_samples([]).passed
    assert not evaluate_visual_samples([(0, frame(1))]).passed


def test_repeated_nonadjacent_composition_is_not_freeze():
    a, b = frame(1), frame(2)
    assert evaluate_visual_samples([(0, a), (1, b), (2, a)]).passed
    assert not evaluate_visual_samples([(0, a), (1, a), (2, a)]).passed


def test_unmeasured_critical_detectors_block():
    for name in ('video.black_frames', 'video.frozen_frames', 'captions.safe_area'):
        result = p._not_measured(name, 'expected', 'unavailable')
        assert result.severity == 'error'


def test_adapters_record_digest_and_fail_closed(tmp_path, monkeypatch):
    import hashlib
    from pipeline.qa.gates import GateContext, Status
    from pipeline import visual_quality as v
    video = tmp_path / 'master.mp4'
    video.write_bytes(b'video')
    ctx = GateContext('run', 'lane', tmp_path, video, {})
    monkeypatch.setattr(v, 'evaluate_video_file', lambda _: v.evaluate_visual_samples([]))
    result = v.visual_gate(ctx)
    assert result.status == Status.FAIL
    assert result.blocks_publish
    assert result.evidence['sha256'] == hashlib.sha256(b'video').hexdigest()
    monkeypatch.setattr(p, 'run_production_qa', lambda _: p.QaReport(False, (p._not_measured('video.black_frames', '', 'failed'),)))
    result = p.production_gate(ctx)
    assert result.status == Status.ERROR
    assert result.evidence['sha256'] == hashlib.sha256(b'video').hexdigest()


def test_safe_area_requires_boundaries_and_rejects_crossing():
    class Inputs:
        context = p.QaContext(caption_style={'block_centre_y': 100, 'block_height': 40, 'left_x': 0, 'right_x': 100})
    assert not p._gate_safe_area(Inputs()).passed
    Inputs.context = p.QaContext(caption_style={'rendered_bottom_y': 120, 'rendered_left_x': 0, 'rendered_right_x': 100, 'safe_max_y': 110, 'safe_right_x': 900})
    assert not p._gate_safe_area(Inputs()).passed


def test_temporal_freeze_and_sparse_evidence(tmp_path, monkeypatch):
    from pipeline import visual_quality as v
    from pipeline.qa.gates import GateContext, Status
    a, b = frame(1), frame(2)
    assert v.evaluate_visual_samples([(0,a),(1,b),(2,a)]).passed
    assert not v.evaluate_visual_samples([(i,a) for i in range(4)]).passed
    video = tmp_path / 'v'; video.write_bytes(b'v')
    monkeypatch.setattr(v, 'evaluate_video_file', lambda _: v.evaluate_visual_samples([(0,a),(3,b)]))
    assert v.visual_gate(GateContext('r','l',tmp_path,video,{})).status == Status.ERROR


def test_caption_artifact_geometry_and_policy():
    class Inputs: pass
    def check(style):
        Inputs.context = p.QaContext(caption_style=style)
        return p._gate_safe_area(Inputs())
    style = {'block_centre_y': 1000, 'block_height': 200, 'max_height': 1200, 'left_x': 40, 'right_x': 880}
    assert check(style).passed
    assert not check({**style, 'right_x': 950}).passed
    assert not check({**style, 'safe_right_x': 2000}).passed
    assert not check({**style, 'max_height': 2000}).passed


def test_detector_errors_through_actual_gates():
    class Inputs:
        video_ready = True
        def black_intervals(self): return [], 'unavailable'
        def freeze_starts(self): return [], 'unavailable'
    for gate in (p._gate_black_frames, p._gate_frozen_frames):
        result = gate(Inputs())
        assert not result.passed and result.severity == 'error' and result.status == 'not_measured'
