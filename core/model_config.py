"""Centralized, environment-overridable model IDs for external providers."""

from __future__ import annotations

import os


def get_model(env_var: str, default: str) -> str:
    """Return a non-empty model override or the safe project default."""
    value = os.getenv(env_var, "").strip()
    return value or default


# Existing Gemini call sites are routed through OpenRouter first. Keep the
# historical name for compatibility while making the provider boundary clear.
# The structured-output route needs a model accepting both response_format and
# tools (Agno 3.2.1 emits both for typed agents carrying an output_schema).
# Gemini 2.5 Flash supports both; the free OpenRouter routes tried here were
# rate-limited (429) or emitted truncated ContentBrief output.
OPENROUTER_MODEL = get_model("OPENROUTER_MODEL", "nvidia/nemotron-3.5-super-vl:free")
GEMINI_MODEL = OPENROUTER_MODEL
OPENROUTER_FALLBACK_MODEL = get_model(
    "OPENROUTER_FALLBACK_MODEL", "z-ai/glm-5.2:free"
)
OPENROUTER_FALLBACK_MODEL_2 = get_model(
    "OPENROUTER_FALLBACK_MODEL_2", "nvidia/nemotron-3.5-lightning:free"
)

# Direct Google Gemini is the automatic failover when OpenRouter is missing,
# unavailable, rate-limited, or rejects the configured request.
GEMINI_FALLBACK_MODEL = get_model(
    "GEMINI_FALLBACK_MODEL", "gemini-3.6-flash"
)

# Groq retired the previous Llama defaults on 2026-08-16. GPT-OSS is current
# production inventory; the smaller model is a fast, lower-cost fallback.
GROQ_MODEL = get_model("GROQ_MODEL", "openai/gpt-oss-120b")
GROQ_FALLBACK_MODEL = get_model(
    "GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b"
)
GROQ_FAST_MODEL = get_model("GROQ_FAST_MODEL", GROQ_FALLBACK_MODEL)
