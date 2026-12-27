"""Closed-loop wiring: QaContext inputs, topic ledger and the opening punch-in."""

from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from core.config import SIDEPLOT_PROFILE
from pipeline import sideplot_runner as runner
from pipeline.qa.gates import GateContext, Status, gates_for_lane
from pipeline.qa.production_qa import production_gate

from tests.test_sideplot_production_qa import _ffmpeg, _make_video, _scenes

_MISSING = "not_measured"


def _package(content_id="buzzer", topic="UVB-76 shortwave buzzer", hook="THE SIGNAL THAT NEVER STOPS", title="The Buzzer"):
    flat = {"youtube_title": title, "youtube_description": "d", "youtube_tags": ["a"],
            "instagram_caption": "c", "instagram_hashtags": ["#a"], "instagram_alt_text": "t"}
    return {"content_id": content_id, "topic": topic, "hook": {"overlay_text": hook},
            "platforms": ["youtube_shorts"], "metadata": flat, "assets": []}


@pytest.mark.ffmpeg
def test_sideplot_context_has_every_hard_blocker_input(tmp_path):
    video = _make_video(tmp_path / "master.mp4", 20.0)
    (tmp_path / "cover.jpg").write_bytes(b"\xff\xd8\xff\xd9")
    scenes = [{**s, "narration_end": s["end"] - 0.2} for s in _scenes(10)]  # the runner records narration_end per scene
    package = {"hook": {"overlay_text": "THE SIGNAL"}, "scenes": [{"narration": s["narration"]} for s in scenes]}
    captions = [(f"caption {i}", i * 2.0, (i + 1) * 2.0) for i in range(10)]
    report = runner._production_qa(
        package, scenes, captions, video, 20.0,
        {"integrated_lufs": -14.0, "true_peak_db": -2.0, "loudness_range": 5.0}, SIDEPLOT_PROFILE,
        asset_records=[{"id": "v1", "license": "Pexels License"}],
    )
    assert "error" not in report
    status = {g["name"]: g["status"] for g in report["gates"]}
    for name in ("sync.hook_timing", "policy.rights"):
        assert status[name] != _MISSING, name
    context = json.loads((tmp_path / "qa_context.json").read_text(encoding="utf-8"))
    assert context["hook_audio_end"] > 0 and context["asset_licenses"] == ["Pexels License"]
    assert context["cover_path"].endswith("cover.jpg")
    # requalify path: the saved context runs through the shared lane gates with no missing-input ERROR on these gates
    result = production_gate(GateContext("r", "sideplot", tmp_path, video, {"production_context": context}))
    measurements = {g["name"]: g["status"] for g in result.evidence["measurements"]["gates"]}
    assert measurements["sync.hook_timing"] != _MISSING and measurements["policy.rights"] != _MISSING
    assert [g for g, _ in gates_for_lane("sideplot")][0] == "production"


def test_duplicate_topic_is_refused_and_own_rerun_allowed(tmp_path):
    package = _package()
    runner._refuse_duplicate_topic(package)  # empty ledger
    runner._record_topic(package, "run1", {"title_pattern": "statement"}, [{"id": "v1", "source_url": "https://x/1"}])
    runner._refuse_duplicate_topic(package)  # same content_id: a re-run, not a duplicate
    other = _package(content_id="other")
    with pytest.raises(ValueError, match="Near-duplicate"):
        runner._refuse_duplicate_topic(other)
    runner._refuse_duplicate_topic(_package(content_id="x", topic="lighthouse keeper diary", hook="THE LAMP WENT OUT", title="Last Light"))


def test_arm_labels_stamped_into_metadata():
    from pipeline.topic_ledger import stamp_arm_labels

    metadata: dict = {}
    arms = stamp_arm_labels(metadata, title="Why?", hook="Wait for it", cover_layout="text_overlay", pacing="sideplot_default")
    assert metadata["experiment_arms"] == arms
    assert arms["title_pattern"] == "question" and arms["pacing_preset"] == "sideplot_default"


@pytest.mark.ffmpeg
def test_opening_video_shot_gets_a_visible_change_in_three_seconds(tmp_path):
    from pipeline.qa import frame_checks as fc

    still = tmp_path / "still.mp4"  # a clip with a perfectly static picture
    subprocess.run([_ffmpeg(), "-y", "-v", "error", "-f", "lavfi", "-i", "gradients=s=540x960:r=30:d=6:speed=0",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(still)], check=True, capture_output=True)
    scenes = [{"id": "a", "start": 0.0, "end": 4.0, "purpose": "setup", "visual_asset_id": "v"}]
    package = {"scenes": [{"id": "a", "visual_motion": "static"}], "format": {"look": "none"}}
    raw = runner._render_visuals(package, scenes, {"v": still}, tmp_path, 4.0)
    assert fc.visual_change_in_window(fc.read_gray_frames(raw))["changed"]
