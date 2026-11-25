"""Phase 1: exactly six bounded agents with no supervisor or unrestricted chat."""

import inspect
import tempfile
import unittest

from agno.agent import Agent

from intelligence.agents.factory import build_agent
from intelligence.agents.instructions.loader import (
    INSTRUCTION_VERSION,
    load_versioned_instructions,
)
from intelligence.agents.registry import AGENT_IDS, AGENT_SPECS, get_spec
from intelligence.models import FakeModel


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
        for agent_id in AGENT_IDS:
            with self.subTest(agent_id=agent_id):
                spec = get_spec(agent_id)
                agent = build_agent(agent_id, model=FakeModel({}))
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

        for agent_id in AGENT_IDS:
            with self.subTest(agent_id=agent_id):
                agent = build_agent(agent_id, model=FakeModel({}))
                self.assertEqual(
                    {fn.__name__ for fn in agent.tools or []},
                    TOOL_ALLOWLIST[agent_id],
                )
                self.assertEqual({fn.__name__ for fn in agent.tools or []}, tool_names_for(agent_id))

    def test_instructions_are_versioned_and_confined(self):
        for agent_id in AGENT_IDS:
            with self.subTest(agent_id=agent_id):
                text = load_versioned_instructions(agent_id, INSTRUCTION_VERSION)
                self.assertTrue(text.strip())
                self.assertIn("INSTRUCTIONS", text)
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

    def test_declared_deadline_is_not_mistaken_for_an_enforced_timeout(self):
        # Agno 3.2.1 (pinned) exposes no run/constructor timeout, and cancel_run
        # is cooperative. A thread wrapper would leak an uninterruptible call,
        # so the only enforced wall-clock ceiling is the shared budget.
        self.assertNotIn("timeout", inspect.signature(Agent.run).parameters)
        self.assertNotIn("timeout", inspect.signature(Agent.__init__).parameters)
        from intelligence.services.budgets import Budget

        self.assertGreater(Budget().max_elapsed_seconds, 0)
        for spec in AGENT_SPECS.values():
            self.assertGreater(spec.deadline_seconds, 0)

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
            agent = build_agent("research", model=FakeModel({}))
            serialized = str(agent.to_dict())
            for token_name in ("API_KEY", "ACCESS_TOKEN", "CLIENT_SECRET"):
                self.assertNotIn(token_name, serialized)


if __name__ == "__main__":
    unittest.main()
