"""Viewer-facing quality fixes: rights gate, asset ledger, standalone titles/hooks, TTS retry, encode defaults."""
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from pipeline.audio.openrouter_tts import OpenRouterTTSConfig, OpenRouterTTSProvider
from pipeline.sideplot_asset_ledger import AssetLedger
from pipeline.sideplot_assets import AssetCandidate, rights_rejection, score_candidate
from pipeline.sideplot_build import require_rights_resolved
from pipeline.sideplot_planner import _platform_title, plan_script, short_hook
from pipeline.sideplot_thumbnail import SAFE_BOTTOM_Y, compose_cover_candidates


def _candidate(**kw):
    base = dict(provider="pexels", media_type="video", url="https://x.test/a.mp4", title="night cafe window",
                license="Pexels License", query="night cafe", page_url="https://www.pexels.com/video/night-cafe-1/")
    base.update(kw)
    return AssetCandidate(**base)


# --- rights -----------------------------------------------------------------
def test_rights_rejects_unknown_license_watermarks_and_ia_youtube_mirrors(monkeypatch):
    assert rights_rejection(_candidate()) == ""
    assert rights_rejection(_candidate(license="unknown")) == "license unknown"
    assert "watermarked" in rights_rejection(_candidate(page_url="https://www.shutterstock.com/video/clip-1"))
    mirror = _candidate(provider="internet_archive", page_url="https://archive.org/details/youtube-AbCdEfGhIjK", license="cc_by")
    assert "YouTube mirror" in rights_rejection(mirror)
    monkeypatch.setenv("SIDEPLOT_IA_ALLOWLIST", "youtube-abcdefghijk")
    assert rights_rejection(mirror) == ""


def test_scoring_hard_rejects_rights_and_unverifiable_titles():
    scene = SimpleNamespace(preferred_asset="video", allow_image=True, allow_graphic=False, visual_queries=("night cafe",),
                            prefer_real_footage=True, estimated_duration=3.0, caveat="")
    assert score_candidate(scene, _candidate(license="unknown")).score < -100
    assert score_candidate(scene, _candidate(title="")).score < -100  # no alt/metadata: relevance cannot be verified
    assert score_candidate(scene, _candidate()).score > 0


def test_unresolved_rights_block_the_build():
    ok = SimpleNamespace(asset_id="v1", license="Pexels License")
    bad = SimpleNamespace(asset_id="v2", license="unknown")
    require_rights_resolved([ok])
    with pytest.raises(ValueError, match="v2"):
        require_rights_resolved([ok, bad])


# --- ledger -----------------------------------------------------------------
def test_ledger_blocks_recent_repeats_but_not_the_same_video_or_expired_entries(tmp_path):
    path = tmp_path / "asset_ledger.json"
    first = AssetLedger(path, video_id="video_a")
    first.record("id1", "sha1", 0b1010, now=1000.0)
    first.save()
    second = AssetLedger(path, cooldown_days=1, video_id="video_b")
    now = time.time()
    second.entries[0]["ts"] = now
    assert "id1" in second.recent_identities(now) and "sha1" in second.recent_hashes(now)
    assert second.is_similar(0b1011, now) and not second.is_similar(0xFFFFFFFFFFFF, now)
    assert "id1" not in AssetLedger(path, video_id="video_a").recent_identities(now)  # rebuild may reuse own media
    second.entries[0]["ts"] = now - 3 * 86400
    assert second.recent_identities(now) == set()


# --- titles / hooks ---------------------------------------------------------
LONG = ("At 3:07 every night the cafe phone rings once, and the owner has stopped answering because "
        "nobody has ever been on the line.")


def test_title_is_standalone_and_short():
    title = _platform_title(LONG, {"display": "horror"}, 2, ("cafe",))
    assert len(title) <= 55 and title.endswith("(Part 2)")
    body = title[: -len(" (Part 2)")]
    assert body.split()[-1].lower() not in {"the", "and", "because", "has", "a", "of"}
    assert body == "At 3:07 every night the cafe phone rings once"  # a whole clause, not a chopped sentence


def test_cover_and_overlay_hooks_are_short_and_not_chopped():
    assert len(short_hook(LONG, 6).split()) <= 6
    assert len(short_hook(LONG, 8).split()) <= 9  # trailing ellipsis never splits a word
    assert short_hook("Don't answer.", 6) == "Don't answer"


def test_plan_always_has_a_punchy_hook_overlay():
    text = LONG + " The line goes quiet. Then it rings again. " + "Nobody moved. " * 12
    plan = plan_script(text, topic="cafe", content_id="cafe_x")
    assert plan.hook_overlay and len(plan.hook_overlay.split()) <= 9
    assert "keyword" not in plan.metadata["youtube_description"].lower()
    assert " about " not in plan.metadata["youtube_description"].split("\n")[1]


# --- TTS retry --------------------------------------------------------------
def _provider(responses, **kw):
    sleeps = []
    requester = Mock(side_effect=responses)
    provider = OpenRouterTTSProvider("k", OpenRouterTTSConfig(retry_base_seconds=1.0), requester=requester,
                                     duration_reader=lambda p: 1.0, sleeper=sleeps.append, **kw)
    return provider, requester, sleeps


def test_tts_retries_429_with_growing_jittered_backoff(tmp_path):
    ok = Mock(status_code=200, content=b"ID3x", headers={})
    provider, requester, sleeps = _provider([Mock(status_code=429, headers={}, text="slow"), Mock(status_code=503, headers={}, text=""), ok])
    result = provider.synthesize("hi", tmp_path / "v.mp3")
    assert result.path.is_file() and requester.call_count == 3
    assert 1.0 <= sleeps[0] <= 2.0 and 2.0 <= sleeps[1] <= 4.0


def test_tts_falls_back_after_retries_exhausted(tmp_path):
    bad = Mock(status_code=500, headers={}, text="")
    sentinel = object()
    provider, requester, sleeps = _provider([bad] * 4, fallback=lambda text, out: sentinel)
    assert provider.synthesize("hi", tmp_path / "v.mp3") is sentinel
    assert requester.call_count == 4 and len(sleeps) == 3
    provider, *_ = _provider([bad] * 4)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        provider.synthesize("hi", tmp_path / "v.mp3")


def test_tts_non_retryable_error_fails_immediately(tmp_path):
    provider, requester, sleeps = _provider([Mock(status_code=400, headers={}, text="bad", content=b"")])
    with pytest.raises(RuntimeError, match="HTTP 400"):
        provider.synthesize("hi", tmp_path / "v.mp3")
    assert requester.call_count == 1 and not sleeps


# --- runner defaults --------------------------------------------------------
def test_runner_defaults(monkeypatch):
    from pipeline import sideplot_runner as r

    scenes = [{"narration_end": 2.0, "start": 0.0, "end": 2.0}]
    assert r._cta_decision({"scenes": []}, scenes, 20.0, profile=r.SIDELPLOT_PROFILE)["show"] is False
    on = {"branding": {"cta_enabled": True}}
    assert r._cta_decision(on, scenes, 20.0, profile=r.SIDELPLOT_PROFILE)["show"] is True
    monkeypatch.delenv("SIDEPLOT_STRICT_QA", raising=False)
    assert "sync.hook_timing" in r._default_blocking_gates() and "captions.hook_present" in r._default_blocking_gates()
    monkeypatch.setenv("SIDEPLOT_STRICT_QA", "0")
    assert r._default_blocking_gates() == frozenset()


def test_turn_gets_a_micro_pause_before_it():
    from pipeline import sideplot_runner as r

    package = {"scenes": [
        {"id": "a", "narration": "x", "visual_asset_id": "v", "duration_hint": 4},
        {"id": "b", "narration": "y", "visual_asset_id": "v", "duration_hint": 4, "purpose": "turn"},
        {"id": "c", "narration": "z", "visual_asset_id": "v", "duration_hint": 4},
    ]}
    scenes, _ = r._timeline(package, [(Path("a.wav"), 6.0), (Path("b.wav"), 5.0), (Path("c.wav"), 5.0)])
    assert scenes[0]["end"] - scenes[0]["narration_end"] >= 0.25
    assert scenes[1]["end"] - scenes[1]["narration_end"] == 0


# --- cover safe zone --------------------------------------------------------
def test_cover_text_sits_inside_the_safe_zone_and_records_candidates(tmp_path):
    from PIL import Image

    src = tmp_path / "frame.jpg"
    Image.new("RGB", (1080, 1920), (90, 100, 120)).save(src)
    path, info = compose_cover_candidates(src, tmp_path / "cover.jpg", "THE SIGNAL THAT NEVER STOPS")
    assert path.is_file() and info["path"] == str(path) and len(info["candidates"]) == 3
    assert max(c["y"] for c in info["candidates"]) + 100 < SAFE_BOTTOM_Y
    assert info["contrast"] >= 3.0
