"""Factory for the Video Editor agent."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from intelligence.agents.factory import build_agent
from intelligence.tools.safe import ToolScope


def build_video_editor(
    model,
    *,
    scope: ToolScope,
    tools: Sequence[Callable] | None = None,
    instructions_version: str = "v1",
):
    return build_agent(
        "video_editor",
        model,
        scope=scope,
        tools=tools,
        instructions_version=instructions_version,
    )
