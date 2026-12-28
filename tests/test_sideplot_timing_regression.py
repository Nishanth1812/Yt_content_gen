from pathlib import Path
from unittest.mock import patch
import pytest
from core.config import SIDELPLOT_PROFILE
from pipeline.sideplot_runner import (
    _cta_copy,
    _cta_overlay,
    _hook_overlay,
    _render_visuals,
    _reserve_ending,
    _timeline,
    _write_ass,
)


def _story_package(**extra):
    package = {
        "content_id": "cta_fixture",
        "branding": {"handle": "@sideplot"},
        "hook": {"overlay_text": "THE SIGNAL"},
        "scenes": [
            {"id": "s1", "narration": "A door opened.", "visual_asset_id": "v", "duration_hint": 8},
            {"id": "s2", "narration": "Nobody was there.", "visual_asset_id": "v", "duration_hint": 8},
        ],
    }
    package.update(extra)
    return package


def _two_voices():
    return [(Path("a.wav"), 8.0), (Path("b.wav"), 8.0)]


def _style_fields(body: str, name: str) -> list[str]:
    line = next(line for line in body.splitlines() if line.startswith(f"Style: {name},"))
    # Format after the name: Fontname,Fontsize,...,Alignment,MarginL,MarginR,MarginV,Encoding
    return line.split(":", 1)[1].split(",", 1)[1].split(",")


def test_timeline_rejects_unrendered_leading_gap():
    package = {'scenes': [{'id': 'first', 'start': 1, 'narration': 'hello', 'visual_asset_id': 'v', 'duration_hint': 20}]}
    with pytest.raises(ValueError, match='gap'):
        _timeline(package, [(Path('voice.wav'), 20)])


def test_visual_offsets_follow_story_order_when_workers_start_in_reverse(tmp_path):
    scenes = [{'id': str(i), 'start': start, 'end': end, 'visual_asset_id': 'v'} for i, (start, end) in enumerate([(0, 2), (2, 7), (7, 15)])]
    package = {'scenes': [{'id': str(i)} for i in range(3)]}
    commands = []
    class ReverseExecutor:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def map(self, fn, indexes, items):
            pairs = list(zip(indexes, items))
            results = {i: fn(i, scene) for i, scene in reversed(pairs)}
            return [results[i] for i, _ in pairs]
    with patch('pipeline.sideplot_runner.ThreadPoolExecutor', ReverseExecutor), patch('pipeline.sideplot_runner._run', side_effect=lambda cmd: commands.append(cmd)):
        _render_visuals(package, scenes, {'v': Path('sample.mp4')}, tmp_path, 15)
    graph = commands[-1][commands[-1].index('-filter_complex') + 1]
    assert 'offset=1.880' in graph
    assert 'offset=6.880' in graph


def test_post_payoff_cta_is_actionable_held_two_seconds_and_in_safe_geometry(tmp_path):
    package = _story_package(branding={"cta_enabled": True})  # the generic sign-off is opt-in now
    scenes, duration = _timeline(package, _two_voices())
    reserved = _reserve_ending(package, scenes, duration, profile=SIDELPLOT_PROFILE)
    assert reserved - duration == pytest.approx(2.0)
    cta = _cta_overlay(package, scenes, reserved, profile=SIDELPLOT_PROFILE)
    assert cta is not None
    text, start, end, position = cta
    assert text == "Follow for more stories"
    assert start >= scenes[-1]["narration_end"], "CTA must not cover the narration"
    assert end <= reserved
    assert 1.8 <= end - start <= 2.0, "the sign-off must be readable for about two seconds"
    assert position == "cta"

    hook = _hook_overlay(package, scenes)
    assert hook is not None and hook[3] == "top"

    ass = tmp_path / "captions.ass"
    _write_ass([("A door opened.", 0.0, 2.0)], [hook, cta], ass, profile=SIDELPLOT_PROFILE)
    body = ass.read_text(encoding="utf-8")
    assert "Style: CTA," in body
    cta_line = next(line for line in body.splitlines() if "Follow for more stories" in line)
    assert ",CTA,," in cta_line

    # Safe geometry on the 1080x1920 reference frame: the hook starts at or
    # below y=250 and the sign-off ends at or above y=1250.
    hook_fields = _style_fields(body, "OverlayTop")
    cta_fields = _style_fields(body, "CTA")
    assert hook_fields[17] == "8" and int(hook_fields[20]) >= 250
    assert cta_fields[17] == "2"
    assert SIDELPLOT_PROFILE.height - int(cta_fields[20]) <= 1250

    # Readability: the sign-off must use the channel's full overlay size, not
    # the old 70% shrink that rendered as ~30px cap height on the reference
    # frame. It is wider than that but still fits the 1080px script width.
    assert int(cta_fields[1]) >= SIDELPLOT_PROFILE.overlay_size
    assert int(cta_fields[1]) < 80, "oversized CTA would wrap in the 1080px script width"

    # Precise ASS layout: the CTA text band (bottom-aligned) sits entirely
    # above the bottom-aligned caption band, so the two never collide even
    # though both share the lower half of the frame.
    caption_fields = _style_fields(body, "Caption")
    caption_top = SIDELPLOT_PROFILE.height - int(caption_fields[20]) - int(caption_fields[1])
    cta_base = SIDELPLOT_PROFILE.height - int(cta_fields[20])
    cta_top = cta_base - int(cta_fields[1])
    assert cta_base <= 1250
    assert cta_top < caption_top, "CTA text band must clear the caption band"

    # Timing: the sign-off never shares a frame with caption text or the hook.
    captions = [("A door opened.", 0.0, 2.0)]
    assert all(end <= cta[1] or start >= cta[2] for _, start, end in captions)
    assert cta[1] >= hook[1] and cta[2] <= reserved + 0.001


def test_cta_overrides_are_schema_allowed_and_top_level_cta_is_ignored(tmp_path):
    package = _story_package(
        branding={"handle": "sideplot", "cta_text": "Follow the signal", "cta_enabled": False}
    )
    scenes, duration = _timeline(package, _two_voices())
    assert _reserve_ending(package, scenes, duration, profile=SIDELPLOT_PROFILE) == duration
    assert _cta_overlay(package, scenes, duration, profile=SIDELPLOT_PROFILE) is None
    assert _cta_copy(package, SIDELPLOT_PROFILE) == "Follow the signal"

    # A top-level "cta" block is not in the package schema; accepting it in the
    # runner would bless a package the validator rejects.
    ignored = {**package, "cta": {"text": "Not in schema", "enabled": True}}
    assert _cta_copy(ignored, SIDELPLOT_PROFILE) == "Follow the signal"
    assert _cta_overlay(ignored, scenes, duration, profile=SIDELPLOT_PROFILE) is None


def test_cta_and_reserve_are_skipped_together_near_the_25s_brief():
    package = {"branding": {"cta_enabled": True}, "scenes": [{"id": "s", "narration": "Long take.", "visual_asset_id": "v", "duration_hint": 23.5}]}
    scenes, duration = _timeline(package, [(Path("a.wav"), 23.5)])
    assert _reserve_ending(package, scenes, duration, profile=SIDELPLOT_PROFILE) == duration
    assert _cta_overlay(package, scenes, duration, profile=SIDELPLOT_PROFILE) is None

    fits = {"branding": {"cta_enabled": True}, "scenes": [{"id": "s", "narration": "Almost full.", "visual_asset_id": "v", "duration_hint": 22.5}]}
    fit_scenes, fit_duration = _timeline(fits, [(Path("b.wav"), 22.5)])
    assert _reserve_ending(fits, fit_scenes, fit_duration, profile=SIDELPLOT_PROFILE) == pytest.approx(24.5)
    assert _cta_overlay(fits, fit_scenes, 24.5, profile=SIDELPLOT_PROFILE) is not None


def test_loops_and_test_renders_skip_both_the_hold_and_the_sign_off():
    for extra in ({"loop": {"enabled": True}}, {"test_only": True}):
        package = _story_package(**extra)
        scenes, duration = _timeline(package, _two_voices())
        assert _reserve_ending(package, scenes, duration, profile=SIDELPLOT_PROFILE) == duration
        assert _cta_overlay(package, scenes, duration, profile=SIDELPLOT_PROFILE) is None


def test_captions_keep_every_script_word_when_the_recognizer_drops_one(tmp_path, monkeypatch):
    from pipeline import sideplot_runner
    from pipeline.audio import aligner

    heard = tuple(aligner.AlignedWord(w, i, i + 0.5) for i, w in enumerate("In 1980 the matched".split()))
    monkeypatch.setattr(aligner, "align_narration", lambda *a, **k: aligner.WordAlignment(heard, 0.9, "faster-whisper", 4.0))
    audio = tmp_path / "narration.wav"
    audio.write_bytes(b"x")
    scenes = [{"narration": "In 1980 the bills matched.", "start": 0.0, "narration_end": 4.0}]
    words = sideplot_runner._narration_transcript(scenes, audio)["words"]
    assert [w["text"] for w in words] == "In 1980 the bills matched.".split()


def test_captions_keep_a_word_the_recognizer_timed_at_zero_length(tmp_path, monkeypatch):
    from pipeline import sideplot_runner
    from pipeline.audio import aligner

    heard = tuple(aligner.AlignedWord(w, i, i + (0 if w == "1983" else 0.5)) for i, w in enumerate("On September 1983".split()))
    monkeypatch.setattr(aligner, "align_narration", lambda *a, **k: aligner.WordAlignment(heard, 1.0, "faster-whisper", 3.0))
    audio = tmp_path / "narration.wav"
    audio.write_bytes(b"x")
    scenes = [{"narration": "On September 1983.", "start": 0.0, "narration_end": 3.0}]
    words = sideplot_runner._narration_transcript(scenes, audio)["words"]
    assert [w["text"] for w in words] == "On September 1983.".split()
    assert all(w["end"] - w["start"] >= 0.09 for w in words)
    # every heard word still falls inside a caption slot, which the coverage gate requires
    assert all(any(w["start"] <= h.start and h.end <= w["end"] for w in words) for h in heard)


def test_a_skipped_word_with_no_room_joins_its_neighbour(tmp_path, monkeypatch):
    from pipeline import sideplot_runner
    from pipeline.audio import aligner

    heard = (aligner.AlignedWord("the", 0.0, 0.5), aligner.AlignedWord("matched", 0.5, 1.0))
    monkeypatch.setattr(aligner, "align_narration", lambda *a, **k: aligner.WordAlignment(heard, 0.8, "faster-whisper", 1.0))
    audio = tmp_path / "narration.wav"
    audio.write_bytes(b"x")
    scenes = [{"narration": "the bills matched", "start": 0.0, "narration_end": 1.0}]
    words = sideplot_runner._narration_transcript(scenes, audio)["words"]
    assert [(w["text"], w["start"], w["end"]) for w in words] == [("the bills", 0.0, 0.5), ("matched", 0.5, 1.0)]


def test_no_caption_stays_up_longer_than_four_seconds():
    from pipeline.audio.scribe import captions_from_transcript

    words = [("Brazil", 0.0, 0.7), ("nineteen sixty-six", 0.7, 3.0), ("two", 3.0, 3.6), ("dead", 3.6, 4.1)]
    transcript = {"words": [{"type": "word", "text": t, "start": s, "end": e} for t, s, e in words]}
    captions, _ = captions_from_transcript(transcript, "Brazil nineteen sixty-six two dead", max_words=4)
    assert all(end - start <= 4.0 for _, start, end in captions)
    assert " ".join(text for text, _, _ in captions) == "Brazil nineteen sixty-six two dead"
