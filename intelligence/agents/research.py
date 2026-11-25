"""Factory for the Research agent (the only research role; slices are invocations)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from intelligence.agents.factory import build_agent


def build_research(
    model, *, tools: Sequence[Callable] | None = None, instructions_version: str = "v1"
):
    return build_agent(
        "research", model, tools=tools, instructions_version=instructions_version
    )
