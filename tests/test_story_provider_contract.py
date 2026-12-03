import pytest

from pipeline import story_engine
from pipeline.story_contract import StoryProviderError


def test_provider_exception_raises_typed_error(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("401 invalid API key")

    monkeypatch.setattr(story_engine, "generate_gemini_text", fail)
    with pytest.raises(StoryProviderError) as caught:
        story_engine._request_story("p", "gemini")
    assert caught.value.attempts[0].provider == "gemini"
    assert "401" in caught.value.attempts[0].error


def test_success_returns_reply_text(monkeypatch):
    monkeypatch.setattr(story_engine, "generate_gemini_text", lambda *a, **k: '{"ok": 1}')
    assert story_engine._request_story("p", "gemini") == '{"ok": 1}'


def test_parse_failure_is_not_provider_error(monkeypatch):
    monkeypatch.setattr(story_engine, "generate_gemini_text", lambda *a, **k: "not json at all")
    assert story_engine._request_story("p", "gemini") == "not json at all"


def test_auth_failure_stops_candidate_loop_and_is_recorded(monkeypatch):
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("403 forbidden")

    monkeypatch.setattr(story_engine, "generate_gemini_text", fail)
    story_engine._STORY_CACHE.clear()
    with pytest.raises(StoryProviderError) as caught:
        story_engine.generate_candidates(object(), count=2)
    assert len(calls) <= 2
    assert caught.value.attempts
    assert "403" in caught.value.attempts[0].error
