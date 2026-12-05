"""Factory for the Research agent (the only research role; slices are invocations)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from intelligence.agents.factory import build_agent
from intelligence.tools.safe import ToolScope


def build_research(
    model,
    *,
    scope: ToolScope,
    tools: Sequence[Callable] | None = None,
    instructions_version: str = "v1",
):
    return build_agent(
        "research",
        model,
        scope=scope,
        tools=tools,
        instructions_version=instructions_version,
    )
