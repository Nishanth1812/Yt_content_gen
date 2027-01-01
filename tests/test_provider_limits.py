"""Spend-cap, reservation, and provider-attempt limits for the text client."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from core import ai_spend
from core import gemini_client as g
from core.api_keys import KeyRing


PAID = "google/gemini-2.5-flash"
FREE = "z-ai/glm-5.2:free"


class _Ring:
    def __init__(self, *keys: str):
        self._keys = list(keys)
        self.has_keys = bool(keys)
        self.count = len(keys)
        self._index = 0
        self.rotations = 0

    def current(self):
        return self._keys[self._index] if self._keys else None

    def rotate(self):
        self.rotations += 1
        if self._keys:
            self._index = (self._index + 1) % len(self._keys)
        return self.current()


def _ok_openrouter(text="hello", cost=0.01):
    response = Mock()
    response.ok = True
    response.status_code = 200
    response.headers = {}
    response.json.return_value = {
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
        "usage": {"cost": cost},
    }
    return response


def _ok_openrouter_no_usage(text="hello"):
    response = Mock()
    response.ok = True
    response.status_code = 200
    response.headers = {}
    response.json.return_value = {
        "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
    }
    return response


def _http_error(status, message="nope"):
    response = Mock()
    response.ok = False
    response.status_code = status
    response.headers = {}
    response.json.return_value = {"error": {"code": status, "message": message}}
    response.text = message
    return response


@pytest.fixture(autouse=True)
def _isolate_spend(tmp_path, monkeypatch):
    spend_path = tmp_path / "spend.json"
    monkeypatch.setenv("AI_SPEND_FILE", str(spend_path))
    monkeypatch.delenv("AI_DAILY_SPEND_CAP_USD", raising=False)
    monkeypatch.setenv("AI_SPEND_ESTIMATE_USD", "0.05")
    monkeypatch.setenv("AI_RETRY_ATTEMPTS", "2")
    monkeypatch.setenv("AI_TOTAL_ATTEMPTS", "12")
    monkeypatch.setattr(g.time, "sleep", lambda _seconds: None)
    g._breaker.clear()
    g._attempt_budget.set(None)
    ai_spend.reset_ledger_unsafe_for_tests()
    yield spend_path
    ai_spend.reset_ledger_unsafe_for_tests()
    g._attempt_budget.set(None)
    g._breaker.clear()


def test_no_cap_keeps_direct_gemini_fallback(monkeypatch):
    monkeypatch.setattr(g, "openrouter_keys", lambda: _Ring("or-key"))
    monkeypatch.setattr(g, "gemini_keys", lambda: _Ring("gem-key"))
    with patch.object(g, "_request_openrouter", side_effect=g.ProviderResponseError("OpenRouter", "down", status_code=404)):
        with patch.object(g, "_request_google_gemini", return_value="gemini-ok") as gemini:
            assert g.generate_gemini_text(None, "hello", model=FREE) == "gemini-ok"
            gemini.assert_called_once()


def test_record_spend_preserves_day_usd_contract(_isolate_spend, monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    g._record_spend({"usage": {"cost": 1.5}})
    payload = json.loads(Path(_isolate_spend).read_text(encoding="utf-8"))
    assert payload["day"]
    assert payload["usd"] == 1.5
    assert g._spend_cap_reached()


def test_corrupt_ledger_fails_closed(_isolate_spend, monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    Path(_isolate_spend).write_text("{not-json", encoding="utf-8")
    assert g._spent_today() == float("inf")
    assert g._spend_cap_reached()
    with pytest.raises(ai_spend.SpendLedgerError):
        ai_spend.reserve_estimate()
    assert Path(_isolate_spend).read_text(encoding="utf-8") == "{not-json"


def test_missing_usage_commits_estimate(_isolate_spend, monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    with patch.object(g.requests, "post", return_value=_ok_openrouter_no_usage()):
        assert g._request_openrouter("k", "hello", model=PAID, max_output_tokens=16) == "hello"
    payload = json.loads(Path(_isolate_spend).read_text(encoding="utf-8"))
    assert payload["usd"] == pytest.approx(0.05)
    assert payload["reserved"] == pytest.approx(0.0)


def test_actual_usage_replaces_estimate(_isolate_spend, monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    with patch.object(g.requests, "post", return_value=_ok_openrouter(cost=0.02)):
        assert g._request_openrouter("k", "hello", model=PAID, max_output_tokens=16) == "hello"
    payload = json.loads(Path(_isolate_spend).read_text(encoding="utf-8"))
    assert payload["usd"] == pytest.approx(0.02)
    assert payload["reserved"] == pytest.approx(0.0)


def test_retries_reserve_again_after_release(_isolate_spend, monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    monkeypatch.setenv("AI_RETRY_ATTEMPTS", "2")
    responses = [_http_error(429), _ok_openrouter(cost=0.03)]
    with patch.object(g.requests, "post", side_effect=responses) as post:
        text = g._request_openrouter_with_fallback_model(
            "k", "hello", model=PAID, max_output_tokens=16
        )
    assert text == "hello"
    assert post.call_count == 2
    payload = json.loads(Path(_isolate_spend).read_text(encoding="utf-8"))
    assert payload["usd"] == pytest.approx(0.03)


def test_concurrent_reservations_cannot_exceed_cap(_isolate_spend, monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "0.05")
    monkeypatch.setenv("AI_SPEND_ESTIMATE_USD", "0.05")

    def _reserve():
        try:
            return ai_spend.reserve_estimate()
        except ai_spend.SpendLedgerError:
            return None

    with ThreadPoolExecutor(max_workers=8) as pool:
        holds = list(pool.map(lambda _: _reserve(), range(8)))
    granted = [hold for hold in holds if hold]
    assert len(granted) == 1
    payload = json.loads(Path(_isolate_spend).read_text(encoding="utf-8"))
    assert payload["reserved"] == pytest.approx(0.05)
    assert payload["usd"] == pytest.approx(0.0)


def test_cap_reached_does_not_restore_paid_routes(monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    g._record_spend({"usage": {"cost": 1.5}})
    monkeypatch.setattr(g, "_breaker_open", lambda name: name.endswith(":free"))
    with patch.object(g, "_request_openrouter", return_value="should-not-run") as stub:
        with pytest.raises(RuntimeError, match="No usable OpenRouter routes"):
            g._request_openrouter_with_fallback_model("k", "hello", model=PAID, max_output_tokens=16)
        stub.assert_not_called()


def test_cap_enabled_refuses_unmetered_gemini(monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    monkeypatch.setattr(g, "openrouter_keys", lambda: _Ring("or-key"))
    monkeypatch.setattr(g, "gemini_keys", lambda: _Ring("gem-key"))
    with patch.object(g, "_request_openrouter", side_effect=g.ProviderResponseError("OpenRouter", "down", status_code=404)):
        with patch.object(g, "_request_google_gemini", return_value="gemini-ok") as gemini:
            with pytest.raises(RuntimeError, match="Direct Gemini fallback refused"):
                g.generate_gemini_text(None, "hello", model=PAID)
            gemini.assert_not_called()


def test_direct_gemini_request_refuses_when_cap_set(monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    with patch.object(g.requests, "post") as post:
        with pytest.raises(ai_spend.SpendLedgerError, match="unmetered"):
            g._request_google_gemini("k", "hello", model="gemini-3.6-flash", max_output_tokens=16)
        post.assert_not_called()


def test_401_aborts_current_key_without_switching_models(monkeypatch):
    calls = []

    def _fail(_key, _prompt, *, model, max_output_tokens):
        calls.append(model)
        raise g.ProviderResponseError("OpenRouter", "invalid", status_code=401)

    with patch.object(g, "_request_openrouter", side_effect=_fail):
        with pytest.raises(g.ProviderResponseError) as caught:
            g._request_openrouter_with_fallback_model("bad", "hello", model=PAID, max_output_tokens=16)
    assert caught.value.status_code == 401
    assert calls == [PAID]


def test_401_rotates_to_next_key_not_next_model(monkeypatch):
    ring = _Ring("bad", "good")
    monkeypatch.setattr(g, "openrouter_keys", lambda: ring)
    monkeypatch.setattr(g, "gemini_keys", lambda: _Ring())
    seen = []

    def _request(key, prompt, *, model, max_output_tokens):
        seen.append((key, model))
        if key == "bad":
            raise g.ProviderResponseError("OpenRouter", "invalid", status_code=401)
        return "ok"

    with patch.object(g, "_request_openrouter", side_effect=_request):
        assert g.generate_gemini_text(None, "hello", model=PAID) == "ok"
    assert seen == [("bad", PAID), ("good", PAID)]
    assert ring.rotations == 1


def test_open_breaker_is_not_retried(monkeypatch):
    monkeypatch.setenv("AI_BREAKER_THRESHOLD", "1")
    g._breaker_record(PAID, False)
    assert g._breaker_open(PAID)
    attempted = []

    def _request(_key, _prompt, *, model, max_output_tokens):
        attempted.append(model)
        return "free-ok"

    with patch.object(g, "_request_openrouter", side_effect=_request):
        assert g._request_openrouter_with_fallback_model("k", "hello", model=PAID, max_output_tokens=16) == "free-ok"
    assert PAID not in attempted
    assert attempted[0].endswith(":free")


def test_all_breakers_open_does_not_hammer_blocked_routes(monkeypatch):
    models = [
        PAID,
        g.OPENROUTER_FALLBACK_MODEL,
        g.OPENROUTER_FALLBACK_MODEL_2,
        g.OPENROUTER_FALLBACK_MODEL_3,
    ]
    monkeypatch.setattr(g, "_breaker_open", lambda _name: True)
    with patch.object(g, "_request_openrouter", return_value="nope") as stub:
        with pytest.raises(RuntimeError, match="No usable OpenRouter routes"):
            g._request_openrouter_with_fallback_model("k", "hello", model=PAID, max_output_tokens=16)
        stub.assert_not_called()
    assert models  # keep the configured chain referenced for the scenario


def test_total_attempt_budget_stops_key_and_provider_fanout(monkeypatch):
    monkeypatch.setenv("AI_TOTAL_ATTEMPTS", "2")
    monkeypatch.setenv("AI_RETRY_ATTEMPTS", "3")
    ring = _Ring("k1", "k2")
    monkeypatch.setattr(g, "openrouter_keys", lambda: ring)
    monkeypatch.setattr(g, "gemini_keys", lambda: _Ring("g1", "g2"))
    posts = []

    def _post(*_args, **_kwargs):
        posts.append(1)
        return _http_error(429)

    with patch.object(g.requests, "post", side_effect=_post):
        with pytest.raises(RuntimeError, match="attempt budget exhausted"):
            g.generate_gemini_text(None, "hello", model=FREE)
    assert len(posts) == 2


def test_spend_write_error_marks_ledger_unsafe(_isolate_spend, monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    with patch.object(ai_spend, "atomic_write_json", side_effect=OSError("disk full")):
        g._record_spend({"usage": {"cost": 0.2}})
    assert ai_spend.ledger_unsafe()
    assert g._spend_cap_reached()
    with patch.object(g.requests, "post") as post:
        with pytest.raises(ai_spend.SpendLedgerError):
            g._request_openrouter("k", "hello", model=PAID, max_output_tokens=16)
        post.assert_not_called()


def test_free_route_still_works_after_cap(_isolate_spend, monkeypatch):
    monkeypatch.setenv("AI_DAILY_SPEND_CAP_USD", "1")
    g._record_spend({"usage": {"cost": 1.5}})
    with patch.object(g.requests, "post", return_value=_ok_openrouter(text="free", cost=0)):
        assert g._request_openrouter("k", "hello", model=FREE, max_output_tokens=16) == "free"


def test_keyring_import_still_available():
    assert KeyRing
