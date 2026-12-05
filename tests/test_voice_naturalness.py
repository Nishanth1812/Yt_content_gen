import hashlib
from pathlib import Path

from pipeline import sideplot_runner as sideplot


def test_add_prosody_preserves_good_text_and_adds_beats():
    assert sideplot._add_prosody("She knew \u2014 it was too late.") == "She knew \u2014 it was too late."
    assert sideplot._add_prosody("She knew. It was too late.") == "She knew \u2014 it was too late."
    long_line = "She ran through the door while the old lights flickered in the hall, and the power suddenly went out"
    assert sideplot._add_prosody(long_line) == "She ran through the door while the old lights flickered in the hall. The power suddenly went out"
    # A long opening is not turned into a dash beat: the pause only lands after a short punch.
    assert sideplot._add_prosody("The signal is still active today. You can tune in and hear it.") == "The signal is still active today. You can tune in and hear it."
    assert sideplot._add_prosody("[calm] She knew. It was too late.") == "[calm] She knew. It was too late."


def test_per_scene_and_single_take_paths(monkeypatch, tmp_path):
    package = {"content_id": "story", "voice": {"provider": "openrouter", "single_take": False}, "scenes": [{"id": "one", "emotion": "fearful", "narration": "First line."}, {"id": "two", "narration": "Second line."}]}
    monkeypatch.delenv("SIDEPLOT_TTS_PROVIDER", raising=False)
    calls = []
    monkeypatch.setattr(sideplot, "_tts_segment", lambda text, dest, pkg, **kwargs: (calls.append((text, kwargs)) or (tmp_path / "segment.wav", 2.0, True)))
    segments, hits = sideplot._generate_narration(package, tmp_path, force=False)
    assert [call[1]["emotion"] for call in calls] == ["fearful", "calm"]
    assert len(segments) == 2 and hits == 2

    monkeypatch.setattr(sideplot, "_split_narration", lambda path, texts, out: [(path, 4.0)] * len(texts))
    package["voice"] = {"provider": "openrouter", "single_take": True}
    calls.clear()
    segments, hits = sideplot._generate_narration(package, tmp_path, force=False)
    assert calls == [("First line. Second line.", {"force": False})]
    assert len(segments) == 2 and hits == 1


def test_reference_pool_is_deterministic_and_falls_back(monkeypatch, tmp_path):
    voice_dir = tmp_path / "assets" / "voice"
    voice_dir.mkdir(parents=True)
    files = [voice_dir / "reference_01.wav", voice_dir / "reference_02.mp3"]
    for path in files:
        path.touch()
    monkeypatch.chdir(tmp_path)
    package = {"content_id": "story", "voice": {}}
    selected = sideplot._reference_audio(package, "environment.wav")
    expected = sorted(files)[int(hashlib.sha256(b"story").hexdigest(), 16) % len(files)]
    assert Path(selected) == Path("assets/voice") / expected.name
    assert sideplot._reference_audio(package, "environment.wav") == selected
    assert sideplot._reference_audio({**package, "voice": {"resolved_reference_audio": "explicit.wav"}}, "environment.wav") == "explicit.wav"
    for path in files:
        path.unlink()
    assert sideplot._reference_audio(package, "environment.wav") == "environment.wav"
