from pathlib import Path

from pipeline.audio.mixdown import build_clipnova_mix


def test_highlight_audio_uses_source_offset_and_speech_sidechain():
    graph = build_clipnova_mix(Path('game.mp4'), Path('narration.wav'), 60000, 65000)
    joined = ' '.join(graph)
    assert '[0:a]atrim=start=60:end=65,asetpts=PTS-STARTPTS' in joined
    assert 'start=0' not in joined
    assert 'sidechaincompress=' in joined
    assert '[1:a]' in joined and 'amix=' in joined


def test_narration_is_carried_to_output():
    graph = build_clipnova_mix(Path('game.mp4'), Path('narration.wav'), 0, 5000)
    joined = ' '.join(graph)
    assert '[1:a]' in joined
    assert 'sidechaincompress=' in joined
    assert '[out]' in joined


