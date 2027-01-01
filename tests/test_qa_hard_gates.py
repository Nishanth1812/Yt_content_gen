import json
import shutil
import subprocess

import numpy as np
import pytest

from pipeline.qa import frame_checks as fc
from pipeline.qa import production_qa as pq
from pipeline.qa.gates import HARD_BLOCKERS, GateContext, GateResult, Status, gates_for_lane, hard_gates_enabled
from pipeline.qa.requalify import requalify


def test_gates_for_lane_includes_story_gates_and_opt_out(monkeypatch):
    monkeypatch.delenv("QA_ALLOW_SOFT_GATES", raising=False)
    assert [g for g, _ in gates_for_lane("sideplot")] == ["production", "content", "claims", "story_timing"]
    monkeypatch.setenv("QA_ALLOW_SOFT_GATES", "1")
    assert not hard_gates_enabled()
    assert [g for g, _ in gates_for_lane("sideplot")] == ["production", "content"]
    with pytest.raises(ValueError):
        gates_for_lane("nope")


def test_unmeasured_hard_blocker_is_error_unless_opted_out(monkeypatch):
    monkeypatch.delenv("QA_ALLOW_SOFT_GATES", raising=False)
    assert pq._not_measured("sync.hook_timing", "x", "d").severity == "error"
    assert pq._not_measured("audio.alignment", "x", "d").severity == "warning"
    assert "WARN missing input" in pq._not_measured("audio.alignment", "x", "WARN missing input: d").detail
    monkeypatch.setenv("QA_ALLOW_SOFT_GATES", "1")
    assert pq._not_measured("sync.hook_timing", "x", "d").severity == "warning"
    assert "policy.rights" in HARD_BLOCKERS


def _rights(**kw):
    return pq._gate_rights(pq._QaInputs(pq.QaContext(**kw), probe={"streams": []}))


def test_rights_gate():
    assert _rights(content_id_claim=True).status == "fail"
    assert _rights().status == "not_measured"
    assert _rights(asset_licenses=["Pexels License", {"license": "cc_by"}]).passed
    bad = _rights(asset_licenses=["Pexels License", "unknown"])
    assert bad.status == "fail" and "[1]" in bad.detail


def test_overlay_hits_and_pacing():
    assert fc.overlay_hits((100, 800, 900, 900), 1080, 1920) == []
    assert "right_rail" in fc.overlay_hits((900, 1000, 1050, 1100), 1080, 1920)
    assert "bottom_meta" in fc.overlay_hits((100, 1700, 900, 1800), 1080, 1920)
    assert fc.pacing_report([3, 3, 3.1, 2.9, 3])["monotone"]
    assert not fc.pacing_report([1, 4, 2, 6, 1.5])["monotone"]
    assert fc.pacing_report([12.0])["monotone"]


def test_text_box_finds_outlined_text_and_ignores_plain_frames():
    img = np.full((480, 270, 3), 128, np.uint8)
    assert fc.text_box(img) is None
    img[400:430, 20:200] = 0
    img[405:425, 25:195] = 255
    x0, y0, x1, y1 = fc.text_box(img)
    assert 20 <= x0 < 60 and 395 <= y0 and y1 <= 435


def test_text_box_detects_roblox_keyword_yellow_and_caption_band():
    img = np.full((480, 270, 3), 40, np.uint8)
    # Top town-rule line and lower Follow-for-more sit outside the spoken band.
    img[8:28, 20:200] = 0
    img[12:24, 25:195] = 255
    img[430:460, 20:200] = 0
    img[436:454, 25:195] = (255, 217, 61)
    assert fc.text_box(img) is not None
    assert fc.text_box(img, caption_band=fc.DEFAULT_CAPTION_BAND) is None
    img[200:230, 20:200] = 0
    img[206:224, 25:195] = (255, 217, 61)
    box = fc.text_box(img, caption_band=fc.DEFAULT_CAPTION_BAND)
    assert box is not None
    _x0, y0, _x1, y1 = box
    assert 190 <= y0 <= 230 and y1 <= 240


def test_visual_change_and_shot_durations():
    still = np.zeros((16, 8, 8), np.uint8)
    assert not fc.visual_change_in_window(still)["changed"]
    moving = still.copy()
    moving[6:] = 200
    assert fc.visual_change_in_window(moving)["changed"]
    assert fc.shot_durations(moving) == [1.5, 2.5]


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")
def test_read_gray_frames_from_real_video(tmp_path):
    video = tmp_path / "v.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=216x384:d=2:r=10", "-pix_fmt", "yuv420p", str(video)], check=True)
    frames = fc.read_gray_frames(video)
    assert frames.shape[1:] == (192, 108) and len(frames) >= 7
    assert fc.visual_change_in_window(frames)["changed"]


def test_requalify_is_read_only_on_master_and_refuses_uploaded(tmp_path, monkeypatch):
    master = tmp_path / "master.mp4"
    master.write_bytes(b"not a real video")
    before = master.read_bytes()
    monkeypatch.setattr("pipeline.qa.requalify.gates_for_lane", lambda lane: [("g", lambda ctx: GateResult("g", Status.PASS, "ok", {"v": str(ctx.video_path)}, False))])
    report = requalify(tmp_path, lane="sideplot")
    assert not report.blocks_publish and master.read_bytes() == before
    assert json.loads((tmp_path / "qa_report.requalified.json").read_text())["lane"] == "sideplot"
    assert not (tmp_path / "qa_report.json").exists()
    (tmp_path / "published.json").write_text("{}")
    with pytest.raises(ValueError):
        requalify(tmp_path)
