from pathlib import Path
from pipeline.audio.qa import audio_timeline_gate
from pipeline.qa.gates import GateContext, Status


def test_missing_evidence_blocks():
    ctx = GateContext('run', 'lane', Path('.'), None, {})
    result = audio_timeline_gate(ctx)
    assert result.status == Status.ERROR
    assert result.message == 'Missing final video path'

import hashlib
from unittest.mock import patch
from pipeline.audio.aligner import AlignedWord, WordAlignment, align_narration
from pipeline.audio.timeline import AudioTimeline, TimedNarrationSegment


def context(tmp_path, segments=True, captions=True, alignment=None):
    video = tmp_path / 'video.mp4'
    video.write_bytes(b'video')
    segment = TimedNarrationSegment('one', 0, 1, 'neutral', 'hook')
    return GateContext('run', 'lane', tmp_path, video, {
        'audio_timeline': AudioTimeline(1, (segment,) if segments else ()),
        'captions': [('hello', 0, 1)] if captions else [],
        'alignment': alignment,
    })


def measured():
    return WordAlignment((AlignedWord('hello', 0, 1),), 1, 'faster-whisper', 1)


def test_empty_timeline_and_captions_block(tmp_path):
    for kwargs in ({'segments': False}, {'captions': False}):
        assert audio_timeline_gate(context(tmp_path, alignment=measured(), **kwargs)).status == Status.FAIL


def test_estimated_and_missing_provenance_block(tmp_path):
    fallback = WordAlignment((AlignedWord('hello', 0, 1),), 0, 'segment-fallback', 1)
    for alignment in (fallback,):
        assert audio_timeline_gate(context(tmp_path, alignment=alignment)).status == Status.FAIL


def test_measured_evidence_and_hash(tmp_path):
    result = audio_timeline_gate(context(tmp_path, alignment=measured()))
    assert result.status == Status.PASS
    assert result.evidence['sha256'] == hashlib.sha256(b'video').hexdigest()
    assert result.evidence['timing_provenance'] == 'measured'
    assert result.evidence['segment_count'] == 1
    assert result.evidence['caption_count'] == 1
    assert result.evidence['recognized_word_count'] == 1
    assert result.evidence['duration_seconds'] == 1
    assert result.evidence['script_ratio'] == 1


def test_cached_fallback_retries_transcription(tmp_path):
    audio = tmp_path / 'audio.wav'
    audio.write_bytes(b'audio')
    with patch('pipeline.audio.aligner._transcribe_words', side_effect=[([], 1), ([('hello', 0, 1, 1)], 1)]), patch('pipeline.audio.aligner._resolve_duration', return_value=1):
        first = align_narration(audio, 'hello', tmp_path)
        second = align_narration(audio, 'hello', tmp_path)
    assert first.timing_provenance == 'estimated'
    assert second.timing_provenance == 'measured'
    assert second.words[0].text == 'hello'


def test_missing_required_context_and_video(tmp_path):
    ctx = context(tmp_path, alignment=measured())
    for field in ("audio_timeline", "captions", "alignment"):
        saved = ctx.extra.pop(field)
        result = audio_timeline_gate(ctx)
        assert result.status == Status.ERROR and result.blocks_publish
        assert result.message == f"Missing required context field: {field}"
        ctx.extra[field] = saved
    ctx.video_path = tmp_path / "missing.mp4"
    result = audio_timeline_gate(ctx)
    assert result.status == Status.ERROR and result.blocks_publish
    assert result.message == "Cannot read final video for SHA-256"


def test_words_without_provenance_block(tmp_path):
    from types import SimpleNamespace
    unknown = SimpleNamespace(words=(AlignedWord('hello', 0, 1),), script_ratio=1)
    result = audio_timeline_gate(context(tmp_path, alignment=unknown))
    assert result.status == Status.ERROR and result.blocks_publish
    assert result.message == "Missing alignment timing provenance"
