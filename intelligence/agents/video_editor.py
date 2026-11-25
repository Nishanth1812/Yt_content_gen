"""Factory for the Video Editor agent."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from intelligence.agents.factory import build_agent


def build_video_editor(
    model, *, tools: Sequence[Callable] | None = None, instructions_version: str = "v1"
):
    return build_agent(
        "video_editor", model, tools=tools, instructions_version=instructions_version
    )
