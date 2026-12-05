"""Single hardened factory used by all six agent-specific factories.

History, cross-run memory, telemetry and a database are deliberately disabled:
traces must not carry prompts containing secrets or private analytics.

A ``ToolScope`` is required, not defaulted: an agent's file tools are only ever
bound to roots the application constructed. There is no process-working-directory
or fallback-root path through this factory.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from agno.agent import Agent

from intelligence.tools.registry import (
    FORBIDDEN_TOOL_NAMES,
    tools_for,
)
from intelligence.tools.safe import ToolScope

from .instructions.loader import INSTRUCTION_VERSION, load_versioned_instructions
from .registry import AgentSpec, get_spec


def build_agent(
    agent_id: str,
    model,
    *,
    scope: ToolScope,
    tools: Sequence[Callable] | None = None,
    instructions_version: str = INSTRUCTION_VERSION,
) -> Agent:
    """Build one bounded Agent from a registered spec and an injected model.

    ``scope`` is required and must come from trusted workflow/factory
    configuration, never from a model.
    """
    spec: AgentSpec = get_spec(agent_id)
    tool_list = (
        list(tools) if tools is not None else tools_for(agent_id, scope=scope)
    )
    tool_names = {getattr(fn, "__name__", "") for fn in tool_list}
    denied = tool_names & FORBIDDEN_TOOL_NAMES
    if denied:
        raise PermissionError(f"agent {agent_id} was given forbidden tools: {sorted(denied)}")
    foreign_scoped_tools = {
        getattr(fn, "__name__", "")
        for fn in tool_list
        if getattr(fn, "__sideplot_scope__", scope) is not scope
    }
    if foreign_scoped_tools:
        raise PermissionError(
            f"agent {agent_id} was given tools bound to a different scope: "
            f"{sorted(foreign_scoped_tools)}"
        )
    if not tool_names.issubset(spec.tools):
        raise PermissionError(
            f"agent {agent_id} was given tools outside its allowlist: "
            f"{sorted(tool_names - set(spec.tools))}"
        )

    return Agent(
        id=spec.agent_id,
        name=spec.name,
        role=spec.role,
        model=model,
        input_schema=spec.input_schema,
        output_schema=spec.output_schema,
        tools=tool_list,
        tool_call_limit=spec.tool_call_limit,
        retries=spec.retries,
        exponential_backoff=True,
        instructions=load_versioned_instructions(agent_id, instructions_version),
        add_history_to_context=False,
        search_past_sessions=False,
        read_chat_history=False,
        read_tool_call_history=False,
        add_memories_to_context=False,
        enable_agentic_memory=False,
        update_memory_on_run=False,
        enable_session_summaries=False,
        update_knowledge=False,
        search_knowledge=False,
        store_history_messages=False,
        store_tool_messages=False,
        markdown=False,
        telemetry=False,
        db=None,
    )
