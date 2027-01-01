"""Regression tests for provider and renderer compatibility defaults."""

import importlib
import os
import tomllib
import unittest
from unittest.mock import patch

from core.model_config import get_model
from core.api_keys import KeyRing
from core.gemini_client import (
    _build_openrouter_request,
    _extract_openrouter_text,
    _openrouter_embedded_error,
    ProviderResponseError,
    generate_gemini_text,
)
from pipeline.ai_story_generator import AIConfig


class _FakeRing:
    def __init__(self, key: str):
        self.key = key
        self.has_keys = True
        self.count = 1

    def current(self):
        return self.key

    def rotate(self):
        return self.key


class TestModelConfig(unittest.TestCase):
    def test_empty_environment_uses_current_provider_defaults(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENROUTER_MODEL", None)
            os.environ.pop("GROQ_MODEL", None)
            os.environ.pop("GROQ_FALLBACK_MODEL", None)
            self.assertEqual(
                get_model("OPENROUTER_MODEL", "nvidia/nemotron-3.5-super-vl:free"),
                "nvidia/nemotron-3.5-super-vl:free",
            )
            self.assertEqual(get_model("GROQ_MODEL", "openai/gpt-oss-120b"), "openai/gpt-oss-120b")
            self.assertEqual(get_model("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b"), "openai/gpt-oss-20b")

    def test_environment_can_override_provider_model(self):
        with patch.dict(os.environ, {"OPENROUTER_MODEL": " openrouter-test "}):
            self.assertEqual(
                get_model("OPENROUTER_MODEL", "google/gemma-4-31b-it:free"),
                "openrouter-test",
            )

    def test_openrouter_default_model_is_reliable_paid_with_free_fallbacks(self):
        # The analytical profile depends on this default accepting both
        # response_format and tools, so assert the configured default itself
        # rather than only get_model's fallback behaviour.
        from core import model_config

        try:
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("OPENROUTER_MODEL", None)
                importlib.reload(model_config)
                self.assertEqual(
            model_config.OPENROUTER_MODEL, "google/gemini-2.5-flash"
                )
                self.assertEqual(
            model_config.GEMINI_MODEL, "google/gemini-2.5-flash"
                )
                # The free routes are kept as fallbacks, not the daily default.
                self.assertTrue(model_config.OPENROUTER_FALLBACK_MODEL.endswith(":free"))
        finally:
            importlib.reload(model_config)

    def test_story_generator_uses_current_provider_defaults(self):
        config = AIConfig()
        self.assertEqual(config.gemini_model, "google/gemini-2.5-flash")
        self.assertEqual(config.groq_model, "openai/gpt-oss-120b")
        self.assertEqual(config.groq_fallback_model, "openai/gpt-oss-20b")

    def test_openrouter_request_uses_compatible_chat_shape(self):
        headers, request = _build_openrouter_request(
            api_key="sk-test",
            model="z-ai/glm-5.2:free",
            prompt="hello",
            max_output_tokens=64,
        )

        self.assertEqual(headers["Authorization"], "Bearer sk-test")
        self.assertEqual(request["model"], "z-ai/glm-5.2:free")
        self.assertEqual(request["messages"], [{"role": "user", "content": "hello"}])
        self.assertEqual(request["max_tokens"], 64)
        self.assertEqual(request["reasoning"], {"enabled": False})
        self.assertNotIn("temperature", request)

    def test_openrouter_error_and_content_shapes_are_not_masked(self):
        error = _openrouter_embedded_error(
            {
                "choices": [
                    {
                        "finish_reason": "error",
                        "message": {"content": None},
                        "error": {"code": 404, "message": "model unavailable"},
                    }
                ]
            }
        )
        self.assertEqual(error, ("code=404, message=model unavailable", 404))
        self.assertEqual(
            _extract_openrouter_text(
                {"choices": [{"message": {"content": [{"text": "hello"}]}}]}
            ),
            "hello",
        )

    def test_placeholder_keys_are_not_reported_as_configured(self):
        with patch.dict(os.environ, {"TEST_PROVIDER_KEY": "your_provider_key_here"}, clear=False):
            ring = KeyRing("TEST_PROVIDER_KEY")
        self.assertFalse(ring.has_keys)

    @patch(
        "core.gemini_client._request_openrouter",
        side_effect=ProviderResponseError(
            "OpenRouter", "model unavailable", status_code=404
        ),
    )
    @patch("core.gemini_client._request_google_gemini", return_value="direct Gemini result")
    @patch("core.gemini_client.openrouter_keys", return_value=_FakeRing("openrouter-key"))
    @patch("core.gemini_client.gemini_keys", return_value=_FakeRing("gemini-key"))
    def test_openrouter_failure_falls_back_to_google_gemini(
        self, _gemini_keys, _openrouter_keys, google_request, _openrouter_request
    ):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AI_DAILY_SPEND_CAP_USD", None)
            result = generate_gemini_text(None, "hello", model="z-ai/glm-5.2:free")

        self.assertEqual(result, "direct Gemini result")
        google_request.assert_called_once()
        self.assertEqual(google_request.call_args.args[0], "gemini-key")

    def test_openrouter_request_asks_for_usage_when_spend_cap_is_set(self):
        with patch.dict(os.environ, {"AI_DAILY_SPEND_CAP_USD": "1.5"}):
            _headers, request = _build_openrouter_request(
                api_key="sk-test",
                model="google/gemini-2.5-flash",
                prompt="hello",
                max_output_tokens=64,
            )
        self.assertEqual(request["usage"], {"include": True})

    def test_moviepy_dependency_is_pinned_to_renderer_api(self):
        with open("pyproject.toml", "rb") as handle:
            dependencies = tomllib.load(handle)["project"]["dependencies"]

        moviepy_requirement = next(item for item in dependencies if item.startswith("moviepy"))
        self.assertIn("<2.0", moviepy_requirement)


if __name__ == "__main__":
    unittest.main()
