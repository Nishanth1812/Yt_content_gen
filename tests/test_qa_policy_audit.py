"""Regression coverage for the remaining QA audit policy fixes."""

from __future__ import annotations

import hashlib
import inspect
import json
import threading
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest
from PIL import Image

from pipeline.content_qa import _technical_check, check_lane_neutral, duration_limits
from pipeline.qa.frame_checks import DEFAULT_CAPTION_BAND, text_box
from pipeline.qa.gates import GateContext, GateResult, PublishBlocked, QaReport, Status
from pipeline.qa.production_qa import production_gate
from pipeline.roblox.qa import apply_waivers
from pipeline.sideplot_runner import acquire_assets
from pipeline.sideplot_upload import publish_upload, require_lane_gates


def test_duration_limits_are_lane_specific():
    assert duration_limits() == (12.0, 30.0)
    assert duration_limits(lane="fruit") == (12.0, 30.0)
    assert duration_limits(lane="sideplot") == (12.0, 32.0)
    assert duration_limits(lane="roblox") == (12.0, 32.0)
    assert duration_limits(lane_neutral=True) == (12.0, 32.0)


def test_31s_1080x1920_audio_passes_sideplot_technical_specs():
    probe = {
        "width": 1080,
        "height": 1920,
        "duration": 31.0,
        "has_audio": True,
        "audio_codec": "aac",
    }
    fruit = _technical_check(Path("video.mp4"), probe)
    assert not fruit["passed"]
    sideplot = _technical_check(Path("video.mp4"), probe, lane="sideplot")
    assert sideplot["passed"], sideplot["detail"]
    roblox = _technical_check(Path("video.mp4"), probe, lane="roblox")
    assert roblox["passed"], roblox["detail"]


def test_lane_neutral_content_qa_uses_the_32s_ceiling(tmp_path):
    video = tmp_path / "master.mp4"
    video.write_bytes(b"not-a-real-video")
    with patch("pipeline.content_qa._probe_video", return_value={
        "width": 1080, "height": 1920, "duration": 31.0, "has_audio": True, "audio_codec": "aac",
    }), patch("pipeline.content_qa._sample_frames", return_value=[]), \
            patch("pipeline.content_qa._find_tool", return_value="ffmpeg"):
        report = check_lane_neutral(tmp_path, video_path=video, lane="roblox")
    technical = next(check for check in report["checks"] if check["name"] == "technical_specs")
    assert technical["passed"], technical["detail"]


def test_apply_waivers_never_downgrades_checker_error():
    crashed = GateResult("production", Status.ERROR, "checker raised", {}, True)
    with pytest.raises(ValueError, match="production"):
        apply_waivers(QaReport("r", "sideplot", [crashed], "now"), set())
    named = GateResult(
        "content",
        Status.ERROR,
        "content checker raised",
        {"checks": [{"name": "caption_fit", "passed": False}]},
        True,
    )
    with pytest.raises(ValueError, match="content"):
        apply_waivers(QaReport("r", "sideplot", [named], "now"), {"content.caption_fit"})


def test_production_gate_hashes_with_a_streaming_digest(tmp_path):
    source = inspect.getsource(production_gate)
    assert "read_bytes()" not in source
    video = tmp_path / "master.mp4"
    payload = b"stream-me" * 1000
    video.write_bytes(payload)
    expected = hashlib.sha256(payload).hexdigest()

    def boom(self):
        raise AssertionError("production_gate must not load the whole file with read_bytes()")

    with patch.object(Path, "read_bytes", boom), \
            patch("pipeline.qa.production_qa.run_production_qa") as run:
        run.return_value = type("R", (), {
            "passed": True,
            "gates": (),
            "to_dict": lambda self: {"passed": True, "gates": []},
        })()
        result = production_gate(GateContext("r", "sideplot", tmp_path, video, {}))
    assert result.evidence["sha256"] == expected


def test_text_box_yellow_and_caption_band_defaults():
    img = np.full((480, 270, 3), 30, np.uint8)
    img[10:30, 40:180] = 0
    img[14:26, 46:174] = 255
    full = text_box(img)
    assert full is not None
    assert text_box(img, caption_band=DEFAULT_CAPTION_BAND) is None
    img[210:240, 40:180] = 0
    img[216:234, 46:174] = (255, 217, 61)
    band = text_box(img, caption_band=DEFAULT_CAPTION_BAND)
    assert band is not None
    assert text_box(img) is not None  # default still scans the whole frame


def test_slim_report_is_refused_at_admission(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "master.mp4").write_bytes(b"fake-mp4-bytes")
    (run / "cover.jpg").write_bytes(b"\xff\xd8fake")
    (run / "metadata.json").write_text("{}", encoding="utf-8")
    (run / "build_report.json").write_text(json.dumps({"status": "READY_FOR_REVIEW"}), encoding="utf-8")
    digest = hashlib.sha256((run / "master.mp4").read_bytes()).hexdigest()
    QaReport(
        "slim",
        "sideplot",
        [GateResult("production", Status.PASS, "ok", {"video_path": str(run / "master.mp4"), "sha256": digest}, False)],
        "now",
    ).write(run / "qa_report.json")
    with pytest.raises(PublishBlocked, match="missing lane gates"):
        require_lane_gates(run)
    with pytest.raises(PublishBlocked, match="missing lane gates"):
        publish_upload(run, tmp_path / "Videos")


def test_acquire_assets_dedupes_shared_cache_key_and_serializes_writes(tmp_path):
    downloads = []
    active = {"n": 0, "max": 0}
    lock = threading.Lock()

    def download(url, destination):
        with lock:
            active["n"] += 1
            active["max"] = max(active["max"], active["n"])
        time.sleep(0.05)
        destination.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (8, 8), "white").save(destination, format="PNG")
        downloads.append(str(destination))
        with lock:
            active["n"] -= 1

    package = {
        "assets": [
            {"id": "a", "type": "image", "acquisition": "direct_url", "source_url": "https://example.org/same.png"},
            {"id": "b", "type": "image", "acquisition": "direct_url", "source_url": "https://example.org/same.png"},
        ],
        "scenes": [{"visual_asset_id": "a"}, {"visual_asset_id": "b"}],
        "sound_design": {},
    }
    with patch("pipeline.sideplot_runner._download", side_effect=download):
        resolved, manifest = acquire_assets(package, tmp_path / "run", cache_dir=tmp_path / "cache")
    assert len(downloads) == 1
    assert resolved["a"] == resolved["b"]
    assert {record["id"] for record in manifest} == {"a", "b"}
    assert active["max"] == 1
