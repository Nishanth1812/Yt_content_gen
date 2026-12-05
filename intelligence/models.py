"""Capability-based routing over the existing provider config, plus a local fake.

No provider SDK is constructed at import time and no network or billable call is
made. ``model_spec`` only resolves the existing environment-overridable IDs from
``core.model_config``.

Deadline enforcement lives on the routed provider transport. ``Groq`` and the
OpenAI-compatible OpenRouter client are handed an httpx client whose every
request is capped at the remaining part of the agent's declared deadline, so a
hung transport read cannot outlive that deadline. No thread wrapper is used and
no uninterruptible call is leaked. The shared ``Budget`` still bounds the total
wall-clock time across steps.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from collections.abc import Iterable
from typing import Any, Callable

import httpx
from agno.models.base import Model
from agno.models.response import ModelResponse

from core import model_config as existing_config

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# OpenAI-compatible transports (OpenAILike/Groq) accept ``max_tokens``. Bound the
# generated response so a runaway completion cannot be handed to Agno as an
# unbounded document that fails to parse into the agent's output_schema.
MAX_OUTPUT_TOKENS = 8192


class ProviderError(RuntimeError):
    """A provider-boundary failure, classified for the workflow's retry policy."""


class ProviderTransportError(ProviderError):
    """Transient transport/provider fault: retrying the step may succeed."""


class ProviderConfigurationError(ProviderError):
    """Permanent: no usable transport or credentials for the routed profile."""


class ProviderBoundaryError(ProviderError):
    """A typed provider/model-boundary failure recovered from an Agno error event.

    Agno 3.2.1 catches model exceptions and returns ``RunOutput(status=ERROR)``
    with ``RunErrorEvent`` identifiers instead of raising the original cause.
    ``error_type`` keeps that identity and ``retryable`` records the decision made
    here, at the boundary, so the workflow never has to guess from message text.
    """

    def __init__(
        self,
        message: str,
        *,
        error_type: str | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.retryable = retryable


# Identifiers Agno records on a RunErrorEvent. ``error_type`` is the exception's
# type slug or class name; ``error_id`` is its more specific error_id (e.g. a
# rate-limit error still has error_type="model_provider_error" but
# error_id="model_rate_limit_error"). Both are considered so a specific cause
# wins over the generic provider-error slug.
_RETRYABLE_ERROR_IDENTIFIERS = frozenset(
    {
        "providertransporterror",  # our ProviderTransportError class name
        "model_rate_limit_error",
        "remote_server_unavailable_error",
        "retryablemodelprovidererror",
        "timeouterror",
        "timeoutexception",
        "connecterror",
        "readerror",
        "writeerror",
        "networkerror",
    }
)
_PERMANENT_ERROR_IDENTIFIERS = frozenset(
    {
        "providerconfigurationerror",  # our ProviderConfigurationError class name
        "model_authentication_error",
        "context_window_exceeded_error",
        "input_check_error",
        "output_check_error",
        "validationerror",
        "validation_error",
        "path_security_error",
        "schema_mismatch_error",
        "unsupportedmediaerror",
        "mediastagingerror",
        "agentrunexception",
        "stopagentrun",
    }
)
_GENERIC_ERROR_IDENTIFIERS = frozenset({"model_provider_error", "agno_error"})


def provider_error_from_event(
    identifiers: Iterable[str | None], message: str
) -> ProviderBoundaryError:
    """Recover a typed, classified boundary error from Agno's error identifiers.

    A generic provider-error slug is ignored when a specific cause is present, so
    a rate limit stays retryable while a context/auth failure stays permanent.
    Anything unrecognised (including a bare generic slug) fails closed: it is
    permanent, never a trigger for repeated billed calls.
    """
    seen = {str(value).strip().lower() for value in identifiers if value}
    if not seen:
        # Without a typed event (or a typed model-level exception retained by the
        # caller), do not assume a failure is transient: a retry can bill again.
        return ProviderBoundaryError(message, error_type="unknown", retryable=False)
    specific = seen - _GENERIC_ERROR_IDENTIFIERS
    effective = specific or seen
    retryable = bool(effective & _RETRYABLE_ERROR_IDENTIFIERS)
    return ProviderBoundaryError(
        message,
        error_type=",".join(sorted(seen)) or None,
        retryable=retryable,
    )


class DeadlineHttpClient(httpx.Client):
    """httpx client that caps every request at the remaining agent deadline.

    ``send`` is the single point every httpx request passes through, including
    SDK calls and streamed calls, so the remaining deadline is written into the
    request's own timeout extension. Once the deadline is spent no request is
    sent at all: the client raises ``httpx.TimeoutException``, which the provider
    SDKs surface as a retryable timeout.
    """

    def __init__(
        self,
        deadline_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self._clock = clock
        self._deadline = float(deadline_seconds)
        self._started = clock()
        self.deadline_hit = False

    def remaining_seconds(self) -> float:
        return self._deadline - (self._clock() - self._started)

    def reconfigure(
        self,
        deadline_seconds: float,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """Re-arm this client in place instead of constructing a second one."""
        if clock is not None:
            self._clock = clock
        self._deadline = float(deadline_seconds)
        self._started = self._clock()
        self.deadline_hit = False

    def _check_deadline(self, request: httpx.Request | None = None) -> None:
        if self.remaining_seconds() <= 0:
            self.deadline_hit = True
            raise httpx.TimeoutException("agent deadline exceeded", request=request)

    def send(self, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        self._check_deadline(request)
        remaining = self.remaining_seconds()
        request.extensions["timeout"] = httpx.Timeout(remaining).as_dict()
        response = super().send(request, **kwargs)
        if kwargs.get("stream"):
            # A read timeout is applied per socket read, so a slow stream could
            # otherwise outlive the whole deadline. Guard every chunk with the
            # same shared deadline while keeping the response a sync stream.
            response.stream = _DeadlineStream(response.stream, self, request)
        return response


class _DeadlineStream(httpx.SyncByteStream):
    """Wrap an httpx response stream so each chunk spends the shared deadline."""

    def __init__(
        self,
        stream: httpx.SyncByteStream,
        client: DeadlineHttpClient,
        request: httpx.Request,
    ) -> None:
        self._stream = stream
        self._client = client
        self._request = request

    def __iter__(self):
        for chunk in self._stream:
            self._client._check_deadline(self._request)
            yield chunk
        self._client._check_deadline(self._request)

    def close(self) -> None:
        self._stream.close()


AGENT_PROFILE = {
    "research": "research_tool",
    "strategy": "analytical",
    "script": "creative_text",
    "creative_director": "creative_text",
    "video_editor": "coding",
    "qa": "analytical",
}

PROFILE_MODELS = {
    "fast_text": ("groq", existing_config.GROQ_FAST_MODEL),
    "research_tool": ("openrouter", existing_config.OPENROUTER_MODEL),
    "creative_text": ("openrouter", existing_config.OPENROUTER_MODEL),
    "coding": ("openrouter", existing_config.OPENROUTER_MODEL),
    "vision": ("gemini", existing_config.GEMINI_FALLBACK_MODEL),
    # Agno adds response_format when output_schema is set; Groq rejects it
    # together with tools. The analytical agents (strategy/qa) need both, so
    # they route to the OpenRouter model that supports that request shape.
    "analytical": ("openrouter", existing_config.OPENROUTER_MODEL),
}


@dataclass(frozen=True)
class ModelSpec:
    """Non-sensitive description of the existing model a profile routes to."""

    provider: str
    model_id: str
    profile: str


def profile_for(agent_id: str) -> str:
    try:
        return AGENT_PROFILE[agent_id]
    except KeyError as exc:
        raise ValueError(f"unknown agent id: {agent_id!r}") from exc


def model_spec(agent_id: str) -> ModelSpec:
    """Resolve an agent's capability profile to an existing configured model."""
    profile = profile_for(agent_id)
    provider, model_id = PROFILE_MODELS[profile]
    return ModelSpec(provider=provider, model_id=model_id, profile=profile)


def enforced_deadline_seconds(agent_id: str) -> int:
    """The wall-clock ceiling the transport enforces for one agent call."""
    from intelligence.agents.registry import get_spec  # registry imports this module

    return get_spec(agent_id).deadline_seconds


def deadline_http_client(
    agent_id: str, *, clock: Callable[[], float] = time.monotonic
) -> DeadlineHttpClient:
    return DeadlineHttpClient(enforced_deadline_seconds(agent_id), clock=clock)


def transport_kwargs(
    agent_id: str, *, clock: Callable[[], float] = time.monotonic
) -> dict[str, Any]:
    """Constructor kwargs binding the declared deadline and output cap to a client.

    ``max_retries=0`` keeps the SDK from silently re-spending the deadline: Agno
    owns bounded retries and the deadline client already covers them.
    ``max_tokens`` bounds the provider response so an oversized completion cannot
    reach Agno's typed output_schema parsing (which fails on such a response).
    """
    deadline = enforced_deadline_seconds(agent_id)
    return {
        "timeout": deadline,
        "max_retries": 0,
        "max_tokens": MAX_OUTPUT_TOKENS,
        "http_client": DeadlineHttpClient(deadline, clock=clock),
    }


def apply_deadline(
    model: Any, agent_id: str, *, clock: Callable[[], float] = time.monotonic
) -> Any:
    """Bind the agent deadline to an already-built model's transport, in place.

    Offline fakes expose no ``timeout``: they have no transport that can hang, and
    the shared ``Budget`` still bounds their elapsed time.
    """
    if not hasattr(model, "timeout"):
        return model
    deadline = enforced_deadline_seconds(agent_id)
    model.timeout = deadline
    model.max_retries = 0
    existing = getattr(model, "http_client", None)
    if isinstance(existing, DeadlineHttpClient):
        # transport_kwargs already created one: re-arm it rather than leaking it
        # by replacing it with a second client that close_transport never sees.
        existing.reconfigure(deadline, clock=clock)
    else:
        model.http_client = DeadlineHttpClient(deadline, clock=clock)
    return model


def close_transport(model: Any) -> None:
    """Close a deadline client we created so no connection outlives the call."""
    client = getattr(model, "http_client", None)
    if isinstance(client, DeadlineHttpClient) and not client.is_closed:
        client.close()


def build_provider_model(
    agent_id: str, *, clock: Callable[[], float] = time.monotonic
) -> Model:
    """Build the real routed transport with the agent's deadline enforced."""
    spec = model_spec(agent_id)
    if spec.provider == "groq":
        try:
            from agno.models.groq import Groq
        except ImportError as exc:  # pragma: no cover - environment fault
            raise ProviderConfigurationError("groq SDK is not installed") from exc

        return Groq(id=spec.model_id, **transport_kwargs(agent_id, clock=clock))
    if spec.provider == "openrouter":
        try:
            from agno.models.openai import OpenAILike
        except ImportError as exc:  # pragma: no cover - environment fault
            raise ProviderConfigurationError(
                "openai SDK is required for the OpenRouter transport"
            ) from exc

        api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
        if not api_key:
            raise ProviderConfigurationError("OPENROUTER_API_KEY is not set")
        return OpenAILike(
            id=spec.model_id,
            base_url=OPENROUTER_BASE_URL,
            api_key=api_key,
            **transport_kwargs(agent_id, clock=clock),
        )
    raise ProviderConfigurationError(
        f"no Phase 1 transport for provider {spec.provider!r}"
    )


class FakeModel(Model):
    """Deterministic, offline Agno model for typed Phase 1 execution.

    It never contacts a provider. ``fail`` simulates a transient provider error
    so workflow failure and resume can be exercised without credentials.
    """

    def __init__(
        self,
        payload: dict | None = None,
        *,
        fail: bool = False,
        error: str | None = None,
        id: str = "fake/local",
    ) -> None:
        super().__init__(id=id)
        self.payload = payload if payload is not None else {}
        self.fail = fail
        self.error = error or "fake provider failure"
        self.calls = 0

    def invoke(self, **kwargs) -> ModelResponse:
        self.calls += 1
        self.last_error = None
        if self.fail:
            # Keep the simulated transient fault typed so its identity survives
            # Agno's catch-and-convert to a RunOutput(ERROR); an untyped error
            # would be unrecognisable and correctly fail closed.
            self.last_error = ProviderTransportError(self.error)
            raise self.last_error
        return ModelResponse(
            role="assistant",
            content=json.dumps(self.payload, sort_keys=True, default=str),
        )

    def invoke_stream(self, **kwargs):
        yield self.invoke(**kwargs)

    async def ainvoke(self, **kwargs) -> ModelResponse:
        return self.invoke(**kwargs)

    async def ainvoke_stream(self, **kwargs):
        yield self.invoke(**kwargs)

    def _parse_provider_response(self, response, **kwargs) -> ModelResponse:
        return ModelResponse(content=response)

    def _parse_provider_response_delta(self, response, **kwargs) -> ModelResponse:
        return ModelResponse(content=response)
