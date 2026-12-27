"""OpenRouter-first text generation with reliable provider failover."""

from __future__ import annotations

import os
import time
from typing import Any, Callable

import requests

from core.api_keys import gemini_keys, openrouter_keys
from core.model_config import (
    GEMINI_FALLBACK_MODEL,
    GEMINI_MODEL,
    OPENROUTER_FALLBACK_MODEL,
    OPENROUTER_FALLBACK_MODEL_2,
    OPENROUTER_FALLBACK_MODEL_3,
)


OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
GOOGLE_GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "{model}:generateContent"
)
TRANSIENT_STATUS_CODES = frozenset({429, 502, 503, 504})
DEFAULT_RETRY_ATTEMPTS = 3
MAX_RETRY_DELAY_SECONDS = 6.0


class ProviderResponseError(RuntimeError):
    """A provider returned a usable HTTP response containing an error."""

    def __init__(
        self,
        provider: str,
        message: str,
        *,
        status_code: int | None = None,
        retry_after: float | None = None,
    ):
        self.provider = provider
        self.status_code = status_code
        self.retry_after = retry_after
        super().__init__(message)

    @property
    def can_try_alternate_model(self) -> bool:
        """Whether another model may solve this without changing credentials."""
        # 401 means the credential itself is invalid. A model switch cannot
        # repair it; all other provider/model failures are worth one fallback.
        return self.status_code != 401


def _retry_attempts() -> int:
    try:
        return max(1, min(5, int(os.getenv("AI_RETRY_ATTEMPTS", "3"))))
    except ValueError:
        return DEFAULT_RETRY_ATTEMPTS


MAX_RETRY_AFTER_SECONDS = 60.0  # a provider's explicit Retry-After is honoured up to this


def _retry_delay(error: ProviderResponseError, attempt: int) -> float:
    if error.retry_after is not None:
        return min(max(0.25, error.retry_after), MAX_RETRY_AFTER_SECONDS)
    return min(1.0 * (2**attempt), MAX_RETRY_DELAY_SECONDS)


# --- per-model circuit breaker -------------------------------------------------
# After AI_BREAKER_THRESHOLD consecutive failed calls a model is skipped for
# AI_BREAKER_COOLDOWN_SECONDS, so a dead route stops burning the retry budget of every story.
_breaker: dict[str, list[float]] = {}  # model -> [consecutive_failures, open_until_monotonic]


def _env_number(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def _breaker_open(model: str) -> bool:
    state = _breaker.get(model)
    return bool(state and state[1] > time.monotonic())


def _breaker_record(model: str, ok: bool) -> None:
    state = _breaker.setdefault(model, [0, 0.0])
    if ok:
        state[0], state[1] = 0, 0.0
        return
    state[0] += 1
    if state[0] >= _env_number("AI_BREAKER_THRESHOLD", 3):
        state[1] = time.monotonic() + _env_number("AI_BREAKER_COOLDOWN_SECONDS", 300)


# --- optional daily spend cap ----------------------------------------------------
# AI_DAILY_SPEND_CAP_USD (unset = no cap). OpenRouter reports per-call cost when
# asked; once the day's total reaches the cap only ':free' routes are used.
def _spend_file():
    from pathlib import Path
    return Path(os.getenv("AI_SPEND_FILE") or Path.home() / ".yt_ai_spend.json")


def _spent_today() -> float:
    import json
    from datetime import date
    try:
        data = json.loads(_spend_file().read_text(encoding="utf-8"))
        return float(data.get("usd", 0.0)) if data.get("day") == date.today().isoformat() else 0.0
    except (OSError, ValueError, AttributeError):
        return 0.0


def _record_spend(data: dict[str, Any]) -> None:
    import json
    from datetime import date
    try:
        cost = float((data.get("usage") or {}).get("cost") or 0.0)
        if cost > 0:
            _spend_file().write_text(json.dumps({"day": date.today().isoformat(), "usd": _spent_today() + cost}), encoding="utf-8")
    except (OSError, ValueError, TypeError):
        pass


def _spend_cap_reached() -> bool:
    cap = _env_number("AI_DAILY_SPEND_CAP_USD", 0.0)
    return cap > 0 and _spent_today() >= cap


def _elapsed(start_time: float) -> str:
    return f"+{time.perf_counter() - start_time:.1f}s"


def _compact_error(value: Any) -> str:
    if isinstance(value, dict):
        code = value.get("code")
        message = value.get("message") or value.get("detail") or value.get("error")
        if message is not None:
            return f"code={code}, message={message}" if code else str(message)
    return str(value)[:500]


def _json_body(response: requests.Response) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        return {"raw": response.text[:500].replace("\n", " ")}
    return data if isinstance(data, dict) else {"raw": str(data)[:500]}


def _build_openrouter_request(
    *,
    api_key: str,
    model: str,
    prompt: str,
    max_output_tokens: int,
) -> tuple[dict[str, str], dict[str, Any]]:
    """Build an OpenRouter chat-completions request."""
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    referer = os.getenv("OPENROUTER_HTTP_REFERER", "").strip()
    title = os.getenv("OPENROUTER_TITLE", "PlotFlicks").strip()
    if referer:
        headers["HTTP-Referer"] = referer
    if title:
        headers["X-Title"] = title

    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_output_tokens,
        # These pipeline prompts need a final script, not exposed reasoning.
        # Disabling thinking also prevents a short free-model budget from
        # being consumed before any answer content is emitted.
        "reasoning": {"enabled": False},
    }
    if _env_number("AI_DAILY_SPEND_CAP_USD", 0.0) > 0:
        payload["usage"] = {"include": True}  # makes OpenRouter report the call's cost
    return headers, payload


def _build_google_gemini_request(
    *,
    api_key: str,
    model: str,
    prompt: str,
    max_output_tokens: int,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Build a direct Gemini GenerateContent request."""
    return (
        GOOGLE_GEMINI_URL.format(model=model),
        {"x-goog-api-key": api_key, "Content-Type": "application/json"},
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": max_output_tokens},
        },
    )


def _text_from_content(content: Any) -> str | None:
    if isinstance(content, str):
        return content.strip() or None
    if isinstance(content, dict):
        return _text_from_content(content.get("text"))
    if isinstance(content, list):
        chunks = []
        for item in content:
            if isinstance(item, str):
                chunks.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    chunks.append(text)
        text = "".join(chunks).strip()
        return text or None
    return None


def _extract_openrouter_text(data: dict[str, Any]) -> str | None:
    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return None
    message = choices[0].get("message") or {}
    return _text_from_content(message.get("content"))


def _extract_google_gemini_text(data: dict[str, Any]) -> str | None:
    candidates = data.get("candidates") or []
    if not candidates or not isinstance(candidates[0], dict):
        return None
    content = candidates[0].get("content") or {}
    parts = content.get("parts") or []
    return _text_from_content([part.get("text") for part in parts if isinstance(part, dict)])


def _openrouter_embedded_error(
    data: dict[str, Any],
) -> tuple[str, int | None] | None:
    if data.get("error"):
        error = data["error"]
        code = error.get("code") if isinstance(error, dict) else None
        return _compact_error(error), code if isinstance(code, int) else None

    choices = data.get("choices") or []
    if choices and isinstance(choices[0], dict):
        choice = choices[0]
        if choice.get("error"):
            error = choice["error"]
            code = error.get("code") if isinstance(error, dict) else None
            return _compact_error(error), code if isinstance(code, int) else None
        if choice.get("finish_reason") == "error":
            return "finish_reason=error", None
    return None


def _request_openrouter(
    api_key: str,
    prompt: str,
    *,
    model: str,
    max_output_tokens: int,
) -> str:
    headers, payload = _build_openrouter_request(
        api_key=api_key,
        model=model,
        prompt=prompt,
        max_output_tokens=max_output_tokens,
    )
    response = requests.post(
        OPENROUTER_URL, headers=headers, json=payload, timeout=90
    )
    data = _json_body(response)
    if not response.ok:
        detail = _compact_error(data.get("error") or data)
        retry_after = _parse_retry_after(
            getattr(response, "headers", {}).get("Retry-After")
        )
        raise ProviderResponseError(
            "OpenRouter",
            f"OpenRouter HTTP {response.status_code}: {detail}",
            status_code=response.status_code,
            retry_after=retry_after,
        )

    embedded_error = _openrouter_embedded_error(data)
    if embedded_error:
        detail, status_code = embedded_error
        raise ProviderResponseError(
            "OpenRouter",
            f"OpenRouter provider error: {detail}",
            status_code=status_code,
        )

    _record_spend(data)
    text = _extract_openrouter_text(data)
    if text:
        return text

    choices = data.get("choices") or []
    finish_reason = choices[0].get("finish_reason") if choices else None
    message = choices[0].get("message") or {} if choices else {}
    reasoning_present = bool(message.get("reasoning") or message.get("reasoning_details"))
    detail = (
        f"choices={len(choices)}, finish_reason={finish_reason}, "
        f"reasoning_present={reasoning_present}, model={data.get('model', model)}"
    )
    raise ProviderResponseError(
        "OpenRouter", f"OpenRouter returned no final text ({detail})"
    )


def _request_openrouter_with_fallback_model(
    api_key: str,
    prompt: str,
    *,
    model: str,
    max_output_tokens: int,
) -> str:
    models = list(
        dict.fromkeys(
            (model, OPENROUTER_FALLBACK_MODEL, OPENROUTER_FALLBACK_MODEL_2, OPENROUTER_FALLBACK_MODEL_3)
        )
    )
    # Skip routes whose breaker is open and (once the daily cap is hit) paid routes; if that
    # leaves nothing, fall back to the full list rather than failing without trying.
    usable = [m for m in models if not _breaker_open(m) and not (_spend_cap_reached() and not m.endswith(":free"))]
    models = usable or models
    errors: list[str] = []
    attempts = _retry_attempts()
    started = time.perf_counter()

    for model_index, model_name in enumerate(models):
        for attempt in range(attempts):
            print(
                f"      [AI {_elapsed(started)}] OpenRouter {model_name} "
                f"attempt {attempt + 1}/{attempts}"
            )
            try:
                result = _request_openrouter(
                    api_key,
                    prompt,
                    model=model_name,
                    max_output_tokens=max_output_tokens,
                )
                print(
                    f"      [AI {_elapsed(started)}] OpenRouter {model_name} succeeded"
                )
                _breaker_record(model_name, True)
                return result
            except ProviderResponseError as error:
                transient = error.status_code in TRANSIENT_STATUS_CODES
                if transient and attempt < attempts - 1:
                    delay = _retry_delay(error, attempt)
                    print(
                        f"      [AI {_elapsed(started)}] {model_name} returned "
                        f"HTTP {error.status_code}; retrying in {delay:.1f}s"
                    )
                    time.sleep(delay)
                    continue
                errors.append(f"{model_name}: {error}")
                _breaker_record(model_name, False)
                if not error.can_try_alternate_model:
                    break
                print(
                    f"      [AI {_elapsed(started)}] {model_name} unavailable; "
                    "switching to the next OpenRouter model"
                )
                break
            except Exception as error:
                if attempt < attempts - 1:
                    delay = _retry_delay(
                        ProviderResponseError("OpenRouter", str(error)), attempt
                    )
                    print(
                        f"      [AI {_elapsed(started)}] transport error; "
                        f"retrying in {delay:.1f}s"
                    )
                    time.sleep(delay)
                    continue
                errors.append(f"{model_name}: transport error: {error}")
                _breaker_record(model_name, False)
                print(
                    f"      [AI {_elapsed(started)}] {model_name} failed; "
                    "switching to the next OpenRouter model"
                )
                break
        else:
            continue
        if model_index < len(models) - 1:
            continue
    raise RuntimeError("OpenRouter fallback chain exhausted: " + " | ".join(errors))


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None


def _request_google_gemini(
    api_key: str,
    prompt: str,
    *,
    model: str,
    max_output_tokens: int,
) -> str:
    url, headers, payload = _build_google_gemini_request(
        api_key=api_key,
        model=model,
        prompt=prompt,
        max_output_tokens=max_output_tokens,
    )
    response = requests.post(url, headers=headers, json=payload, timeout=90)
    data = _json_body(response)
    if not response.ok:
        detail = _compact_error(data.get("error") or data)
        hint = " Check Google AI Studio project access and API restrictions." if response.status_code == 403 else ""
        retry_after = _parse_retry_after(
            getattr(response, "headers", {}).get("Retry-After")
        )
        raise ProviderResponseError(
            "Google Gemini",
            f"Google Gemini HTTP {response.status_code}: {detail}.{hint}",
            status_code=response.status_code,
            retry_after=retry_after,
        )
    if data.get("error"):
        raise ProviderResponseError(
            "Google Gemini",
            f"Google Gemini provider error: {_compact_error(data['error'])}",
        )

    text = _extract_google_gemini_text(data)
    if text:
        return text

    candidates = data.get("candidates") or []
    finish_reason = candidates[0].get("finishReason") if candidates else None
    block_reason = (data.get("promptFeedback") or {}).get("blockReason")
    raise ProviderResponseError(
        "Google Gemini",
        "Google Gemini returned no text "
        f"(candidates={len(candidates)}, finish_reason={finish_reason}, "
        f"block_reason={block_reason})",
    )


def _request_google_gemini_with_retry(
    api_key: str,
    prompt: str,
    *,
    model: str,
    max_output_tokens: int,
) -> str:
    attempts = _retry_attempts()
    started = time.perf_counter()
    for attempt in range(attempts):
        print(
            f"      [AI {_elapsed(started)}] Google Gemini {model} "
            f"attempt {attempt + 1}/{attempts}"
        )
        try:
            result = _request_google_gemini(
                api_key,
                prompt,
                model=model,
                max_output_tokens=max_output_tokens,
            )
            print(f"      [AI {_elapsed(started)}] Google Gemini succeeded")
            return result
        except ProviderResponseError as error:
            if error.status_code in TRANSIENT_STATUS_CODES and attempt < attempts - 1:
                delay = _retry_delay(error, attempt)
                print(
                    f"      [AI {_elapsed(started)}] Google Gemini returned "
                    f"HTTP {error.status_code}; retrying in {delay:.1f}s"
                )
                time.sleep(delay)
                continue
            raise


def _try_provider_keys(
    ring,
    request: Callable[[str], str],
    *,
    provider_name: str,
) -> tuple[str | None, Exception | None]:
    """Try each configured key once and rotate future calls if needed."""
    if not ring.has_keys:
        return None, None

    last_error: Exception | None = None
    for _ in range(ring.count):
        key = ring.current()
        if not key:
            break
        try:
            return request(key), None
        except Exception as error:
            last_error = error
        if ring.count > 1:
            ring.rotate()
    return None, last_error


def generate_gemini_text(
    api_key: str | None,
    prompt: str,
    *,
    model: str = GEMINI_MODEL,
    max_output_tokens: int = 768,
) -> str:
    """Generate through OpenRouter models, then direct Google Gemini."""
    errors: list[str] = []
    openrouter_ring = openrouter_keys()
    openrouter_request = lambda key: _request_openrouter_with_fallback_model(
        key,
        prompt,
        model=model,
        max_output_tokens=max_output_tokens,
    )

    if api_key:
        try:
            return openrouter_request(api_key)
        except Exception as error:
            errors.append(str(error))
    else:
        result, error = _try_provider_keys(
            openrouter_ring,
            openrouter_request,
            provider_name="OpenRouter",
        )
        if result:
            return result
        if error:
            errors.append(str(error))

    result, error = _try_provider_keys(
        gemini_keys(),
        lambda key: _request_google_gemini_with_retry(
            key,
            prompt,
            model=GEMINI_FALLBACK_MODEL,
            max_output_tokens=max_output_tokens,
        ),
        provider_name="Google Gemini",
    )
    if result:
        return result
    if error:
        errors.append(str(error))

    if errors:
        raise RuntimeError("; ".join(errors))
    raise RuntimeError(
        "No AI text provider is configured. Add OPENROUTER_API_KEY or "
        "GEMINI_API_KEY/GOOGLE_API_KEY to .env."
    )
