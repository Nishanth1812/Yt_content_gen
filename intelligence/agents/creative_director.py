"""Factory for the Creative Director agent."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from intelligence.agents.factory import build_agent
from intelligence.tools.safe import ToolScope


def build_creative_director(
    model,
    *,
    scope: ToolScope,
    tools: Sequence[Callable] | None = None,
    instructions_version: str = "v1",
):
    return build_agent(
        "creative_director",
        model,
        scope=scope,
        tools=tools,
        instructions_version=instructions_version,
    )
