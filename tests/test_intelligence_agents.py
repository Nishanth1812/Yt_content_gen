"""Phase 1: exactly six bounded agents with no supervisor or unrestricted chat."""

import inspect
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from agno.agent import Agent

from intelligence.agents.factory import build_agent
from intelligence.agents.instructions.loader import (
    INSTRUCTION_VERSION,
    load_versioned_instructions,
)
from intelligence.agents.registry import AGENT_IDS, AGENT_SPECS, get_spec
from intelligence.models import (
    MAX_OUTPUT_TOKENS,
    DeadlineHttpClient,
    FakeModel,
    apply_deadline,
    build_provider_model,
    close_transport,
    enforced_deadline_seconds,
    model_spec,
    transport_kwargs,
)
from intelligence.tools.safe import ToolScope


class TestIntelligenceAgents(unittest.TestCase):
    def test_exactly_six_specialized_agents(self):
        self.assertEqual(
            set(AGENT_IDS),
            {"research", "strategy", "script", "creative_director", "video_editor", "qa"},
        )
        self.assertEqual(len(AGENT_SPECS), 6)
        for name in ("supervisor", "catch_all", "chat", "orchestrator", "team_leader"):
            self.assertNotIn(name, AGENT_SPECS)

    def test_each_factory_builds_a_bounded_typed_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            scope = ToolScope(Path(tmp) / "workspace")
            for agent_id in AGENT_IDS:
                with self.subTest(agent_id=agent_id):
                    spec = get_spec(agent_id)
                    agent = build_agent(agent_id, model=FakeModel({}), scope=scope)
                    self.assertIsInstance(agent, Agent)
                    self.assertEqual(agent.id, agent_id)
                    self.assertIs(agent.input_schema, spec.input_schema)
                    self.assertIs(agent.output_schema, spec.output_schema)
                    self.assertEqual(agent.tool_call_limit, spec.tool_call_limit)
                    self.assertGreater(agent.tool_call_limit, 0)
                    self.assertGreaterEqual(agent.retries, 0)
                    self.assertFalse(agent.telemetry)
                    self.assertFalse(agent.add_history_to_context)
                    self.assertFalse(agent.search_past_sessions)
                    self.assertFalse(agent.read_chat_history)
                    self.assertIsNone(agent.db)

    def test_agents_get_only_allowlisted_tools(self):
        from intelligence.tools.registry import TOOL_ALLOWLIST, tool_names_for

        with tempfile.TemporaryDirectory() as tmp:
            scope = ToolScope(Path(tmp) / "workspace")
            for agent_id in AGENT_IDS:
                with self.subTest(agent_id=agent_id):
                    agent = build_agent(agent_id, model=FakeModel({}), scope=scope)
                    self.assertEqual(
                        {fn.__name__ for fn in agent.tools or []},
                        TOOL_ALLOWLIST[agent_id],
                    )
                    self.assertEqual(
                        {fn.__name__ for fn in agent.tools or []},
                        tool_names_for(agent_id),
                    )

    def test_instructions_are_versioned_and_confined(self):
        for agent_id in AGENT_IDS:
            with self.subTest(agent_id=agent_id):
                text = load_versioned_instructions(agent_id, INSTRUCTION_VERSION)
                self.assertTrue(text.strip())
                self.assertIn("INSTRUCTIONS", text)
        # Regression: the approval gate rejects narration that does not open
        # with the selected hook's line, so the prompt must require it verbatim.
        script_instructions = load_versioned_instructions("script", INSTRUCTION_VERSION)
        self.assertIn(
            "selected hook's opening line, copied verbatim", script_instructions
        )
        # The approval gate enforces the structured hook contract, so the prompt
        # must name the exact fields and minimums, not just describe them in prose.
        self.assertTrue(
            all(
                phrase in script_instructions
                for phrase in (
                    "hook_variants` must contain at least three distinct HookVariant entries",
                    "`selected_hook_id` must equal exactly one entry's hook_id",
                    "must begin with that selected hook's opening line",
                )
            ),
            script_instructions,
        )
        # Output boundary: narration is plain spoken text, claim IDs stay in the
        # structured beats, and a factual research script carries no disclosure.
        self.assertTrue(
            all(
                phrase in script_instructions
                for phrase in (
                    "Only make factual assertions supported by the supplied claims",
                    "Attach claim IDs only to `Beat.claim_ids`, never to narration",
                    "Keep narration plain spoken text with no bracketed or source annotations",
                    "For factual, research-backed scripts, set `fiction_disclosure` to null",
                )
            ),
            script_instructions,
        )
        # Regression: a hook once asserted a station "doesn't exist" when the
        # dossier says the FCC describes existing stations, and narration
        # escalated "portions" of records redacted to "whole sections". The
        # prompt must forbid unsupported dramatic denial and intensity drift.
        self.assertTrue(
            all(
                phrase in script_instructions
                for phrase in (
                    "The hook's factual assertion must be directly supported by a supplied claim",
                    "never add an unsupported dramatic negation or denial",
                    "Preserve each source's qualifiers and scope exactly as supplied",
                    "never intensify, generalize or exaggerate a claim",
                )
            ),
            script_instructions,
        )
        with self.assertRaises(ValueError):
            load_versioned_instructions("../research")
        with self.assertRaises(ValueError):
            load_versioned_instructions("research", "v999")

    def test_budgets_match_the_plan_ceiling(self):
        ceilings = {
            "research": (12, 180),
            "strategy": (4, 120),
            "script": (4, 120),
            "creative_director": (12, 240),
            "video_editor": (16, 300),
            "qa": (12, 180),
        }
        for agent_id, (tools, seconds) in ceilings.items():
            with self.subTest(agent_id=agent_id):
                spec = get_spec(agent_id)
                self.assertEqual(spec.tool_call_limit, tools)
                self.assertEqual(spec.deadline_seconds, seconds)

    def test_declared_deadline_is_enforced_on_the_routed_provider_transport(self):
        # Agno 3.2.1 has no run/constructor timeout and cancel_run is
        # cooperative, so the declared deadline is enforced where a call can
        # actually hang: the provider's httpx transport. No thread wrapper.
        self.assertNotIn("timeout", inspect.signature(Agent.run).parameters)
        self.assertNotIn("timeout", inspect.signature(Agent.__init__).parameters)
        for agent_id in AGENT_IDS:
            with self.subTest(agent_id=agent_id):
                spec = get_spec(agent_id)
                self.assertEqual(enforced_deadline_seconds(agent_id), spec.deadline_seconds)
                kwargs = transport_kwargs(agent_id)
                self.assertEqual(kwargs["timeout"], spec.deadline_seconds)
                self.assertEqual(kwargs["max_retries"], 0)
                self.assertEqual(kwargs["max_tokens"], MAX_OUTPUT_TOKENS)
                self.assertIsInstance(kwargs["http_client"], DeadlineHttpClient)
                self.assertAlmostEqual(
                    kwargs["http_client"].remaining_seconds(),
                    spec.deadline_seconds,
                    delta=1.0,
                )
                kwargs["http_client"].close()

    def test_deadline_client_caps_each_request_at_the_remaining_deadline(self):
        now = [0.0]
        seen = []

        def handler(request):
            seen.append(request.extensions["timeout"])
            return httpx.Response(200, json={"ok": True})

        client = DeadlineHttpClient(
            30, clock=lambda: now[0], transport=httpx.MockTransport(handler)
        )
        try:
            client.get("https://example.test/one")
            self.assertEqual(seen[-1]["read"], 30)
            now[0] = 25.0
            client.get("https://example.test/two")
            self.assertEqual(seen[-1]["read"], 5)
            now[0] = 30.5
            with self.assertRaises(httpx.TimeoutException):
                client.get("https://example.test/three")
            self.assertEqual(len(seen), 2)  # nothing is sent after the deadline
            self.assertTrue(client.deadline_hit)
        finally:
            client.close()

    def test_apply_deadline_binds_a_transport_and_leaves_offline_fakes_alone(self):
        class Transport:
            def __init__(self):
                self.timeout = None
                self.max_retries = 7
                self.http_client = None

        transport = Transport()
        self.assertIs(apply_deadline(transport, "strategy"), transport)
        self.assertEqual(transport.timeout, get_spec("strategy").deadline_seconds)
        self.assertEqual(transport.max_retries, 0)
        self.assertIsInstance(transport.http_client, DeadlineHttpClient)
        transport.http_client.close()

        fake = FakeModel({})
        self.assertIs(apply_deadline(fake, "strategy"), fake)
        self.assertFalse(hasattr(fake, "timeout"))

    def test_deadline_client_enforces_total_deadline_across_streamed_chunks(self):
        # A per-chunk read timeout alone lets a slow stream outlive the overall
        # deadline. Every streamed chunk must spend the shared budget.
        now = [0.0]
        chunks = []

        class SlowStream(httpx.SyncByteStream):
            def __iter__(self):
                for i in range(6):
                    now[0] += 10.0  # each chunk costs 10s of wall clock
                    chunks.append(i)
                    yield b"x"

            def close(self):
                pass

        def handler(request):
            return httpx.Response(200, stream=SlowStream())

        client = DeadlineHttpClient(
            25, clock=lambda: now[0], transport=httpx.MockTransport(handler)
        )
        try:
            with self.assertRaises(httpx.TimeoutException):
                with client.stream("GET", "https://example.test/slow") as response:
                    list(response.iter_bytes())
            self.assertEqual(len(chunks), 3)  # 30s spent exceeds the 25s deadline
            self.assertTrue(client.deadline_hit)
        finally:
            client.close()

    def test_apply_deadline_reuses_existing_transport_and_closes_exactly_one(self):
        # transport_kwargs already creates a DeadlineHttpClient. Replacing it in
        # apply_deadline leaked the first client; the same object must be reused.
        class CountingClient(DeadlineHttpClient):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.close_calls = 0

            def close(self):
                self.close_calls += 1
                super().close()

        class Transport:
            def __init__(self):
                self.timeout = None
                self.max_retries = 9
                self.http_client = CountingClient(999)
                self.id = "stub/transport"

        transport = Transport()
        original = transport.http_client
        apply_deadline(transport, "strategy")
        self.assertIs(transport.http_client, original)
        self.assertEqual(transport.timeout, get_spec("strategy").deadline_seconds)
        self.assertAlmostEqual(
            original.remaining_seconds(), get_spec("strategy").deadline_seconds, delta=1.0
        )
        close_transport(transport)
        self.assertEqual(original.close_calls, 1)
        close_transport(transport)
        self.assertEqual(original.close_calls, 1)  # idempotent

    def test_transport_kwargs_client_is_reused_by_apply_deadline(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            model = build_provider_model("strategy")
        client = model.http_client
        self.assertIsInstance(client, DeadlineHttpClient)
        apply_deadline(model, "strategy")
        self.assertIs(model.http_client, client)  # no second client was constructed
        client.close()

    def test_openrouter_route_builds_a_transport_with_the_declared_timeout(self):
        # Strategy/QA carry tools plus output_schema, so Agno 3.2.1 adds
        # response_format to the request. That is valid on the OpenRouter
        # route, and the transport must still enforce the declared deadline.
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            model = build_provider_model("strategy")
        self.assertEqual(model.id, model_spec("strategy").model_id)
        self.assertEqual(model.timeout, get_spec("strategy").deadline_seconds)
        self.assertEqual(model.max_retries, 0)
        self.assertIsInstance(model.http_client, DeadlineHttpClient)
        model.http_client.close()

    def test_build_provider_model_carries_a_bounded_output_cap(self):
        # Regression: a provider once returned ~978 KB for strategy and Agno
        # failed to parse it as ContentBrief. The cap must reach the real routed
        # transport (offline: only the client is constructed, no inference).
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key"}):
            model = build_provider_model("strategy")
        try:
            self.assertEqual(model.max_tokens, MAX_OUTPUT_TOKENS)
            self.assertLessEqual(model.max_tokens, 8192)
        finally:
            close_transport(model)

    def test_strategy_and_qa_route_through_openrouter(self):
        from core import model_config as config

        for agent_id in ("strategy", "qa"):
            with self.subTest(agent_id=agent_id):
                spec = model_spec(agent_id)
                self.assertEqual(spec.profile, "analytical")
                self.assertEqual(spec.provider, "openrouter")
                self.assertEqual(spec.model_id, config.OPENROUTER_MODEL)

    def test_model_routing_uses_existing_provider_config(self):
        from intelligence.models import model_spec

        spec = model_spec("research")
        self.assertEqual(spec.profile, "research_tool")
        self.assertTrue(spec.model_id)
        self.assertIn(spec.provider, {"openrouter", "gemini", "groq"})

    def test_factory_name_collision_is_impossible(self):
        # Importing every factory module must not register a seventh agent.
        import intelligence.agents.creative_director  # noqa: F401
        import intelligence.agents.qa  # noqa: F401
        import intelligence.agents.research  # noqa: F401
        import intelligence.agents.script  # noqa: F401
        import intelligence.agents.strategy  # noqa: F401
        import intelligence.agents.video_editor  # noqa: F401

        self.assertEqual(len(AGENT_SPECS), 6)

    def test_no_secrets_are_attached_to_agents(self):
        with tempfile.TemporaryDirectory() as tmp:
            agent = build_agent(
                "research",
                model=FakeModel({}),
                scope=ToolScope(Path(tmp) / "workspace"),
            )
            serialized = str(agent.to_dict())
            for token_name in ("API_KEY", "ACCESS_TOKEN", "CLIENT_SECRET"):
                self.assertNotIn(token_name, serialized)

    def test_build_agent_and_every_wrapper_require_an_explicit_scope(self):
        from intelligence.agents import (
            creative_director,
            qa,
            research,
            script,
            strategy,
            video_editor,
        )

        wrappers = {
            "research": research.build_research,
            "strategy": strategy.build_strategy,
            "script": script.build_script,
            "creative_director": creative_director.build_creative_director,
            "video_editor": video_editor.build_video_editor,
            "qa": qa.build_qa,
        }
        for agent_id, wrapper in wrappers.items():
            with self.subTest(agent_id=agent_id):
                # No scope and no fallback: the call must fail before any tool
                # is bound, instead of silently using a default root.
                with self.assertRaises(TypeError):
                    build_agent(agent_id, model=FakeModel({}))
                with self.assertRaises(TypeError):
                    wrapper(FakeModel({}))

        with tempfile.TemporaryDirectory() as tmp:
            scope = ToolScope(Path(tmp) / "workspace")
            for agent_id, wrapper in wrappers.items():
                with self.subTest(agent_id=agent_id):
                    agent = wrapper(FakeModel({}), scope=scope)
                    self.assertEqual(agent.id, agent_id)

    def test_supplied_scoped_tools_must_be_bound_to_the_agent_scope(self):
        from intelligence.agents.factory import build_agent

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            scope_a = ToolScope(base / "a")
            scope_b = ToolScope(base / "b")
            foreign_tool = scope_b.bind("read_cached_source")
            foreign_tool.__name__ = "outlier_score"
            with self.assertRaisesRegex(PermissionError, "scope"):
                build_agent(
                    "research",
                    model=FakeModel({}),
                    scope=scope_a,
                    tools=[foreign_tool],
                )


if __name__ == "__main__":
    unittest.main()
