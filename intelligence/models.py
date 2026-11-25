"""Capability-based routing over the existing provider config, plus a local fake.

No provider SDK is constructed here and no network or billable call is made.
``model_spec`` only resolves the existing environment-overridable IDs from
``core.model_config``. A real provider adapter is a later, narrow step; Phase 1
executes against ``FakeModel`` injected by callers/tests.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from agno.models.base import Model
from agno.models.response import ModelResponse

from core import model_config as existing_config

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
    "analytical": ("groq", existing_config.GROQ_MODEL),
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
        if self.fail:
            raise RuntimeError(self.error)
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
