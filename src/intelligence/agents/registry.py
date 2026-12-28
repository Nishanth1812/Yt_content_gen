"""The exactly six specialized agent specifications and their ceilings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Type

from pydantic import BaseModel

from intelligence.contracts import (
    CompositionArtifact,
    ContentBrief,
    CreativePackage,
    DirectionInput,
    EditInput,
    QaInput,
    QaReport,
    ResearchDossier,
    ResearchRequest,
    ScriptInput,
    StrategyInput,
    VideoScript,
)
from intelligence.models import profile_for
from intelligence.tools.registry import TOOL_ALLOWLIST


@dataclass(frozen=True)
class AgentSpec:
    agent_id: str
    name: str
    role: str
    input_schema: Type[BaseModel]
    output_schema: Type[BaseModel]
    tools: frozenset[str]
    tool_call_limit: int
    retries: int
    # Enforced on the routed provider transport: the Groq / OpenAI-compatible
    # client is given an httpx client capped at this deadline for the whole call
    # (see ``intelligence.models``), so a hung read cannot outlive it and no
    # thread wrapper or uninterruptible call is left behind. The shared
    # Budget.max_elapsed_seconds still bounds total time across steps.
    deadline_seconds: int
    max_revisions: int
    instructions_version: str = "v1"

    @property
    def profile(self) -> str:
        return profile_for(self.agent_id)


def _spec(
    agent_id: str,
    name: str,
    role: str,
    input_schema: Type[BaseModel],
    output_schema: Type[BaseModel],
    tool_call_limit: int,
    deadline_seconds: int,
    max_revisions: int,
    retries: int = 1,
) -> AgentSpec:
    return AgentSpec(
        agent_id=agent_id,
        name=name,
        role=role,
        input_schema=input_schema,
        output_schema=output_schema,
        tools=TOOL_ALLOWLIST[agent_id],
        tool_call_limit=tool_call_limit,
        retries=retries,
        deadline_seconds=deadline_seconds,
        max_revisions=max_revisions,
    )


AGENT_SPECS = {
    spec.agent_id: spec
    for spec in (
        _spec(
            "research",
            "Research",
            "Evidence-based trend, demand, source and competitor research",
            ResearchRequest,
            ResearchDossier,
            12,
            180,
            1,
        ),
        _spec(
            "strategy",
            "Strategy",
            "Select one distinct opportunity and one controlled experiment",
            StrategyInput,
            ContentBrief,
            4,
            120,
            1,
        ),
        _spec(
            "script",
            "Script",
            "Hooks, beats and full narration with claim IDs",
            ScriptInput,
            VideoScript,
            4,
            120,
            2,
        ),
        _spec(
            "creative_director",
            "Creative Director",
            "Topic-specific direction, storyboard and asset/audio requests",
            DirectionInput,
            CreativePackage,
            12,
            240,
            1,
        ),
        _spec(
            "video_editor",
            "Video Editor",
            "Deterministic composition editing and preview inspection",
            EditInput,
            CompositionArtifact,
            16,
            300,
            2,
        ),
        _spec(
            "qa",
            "QA",
            "Independent script, fact, multimodal and compliance review",
            QaInput,
            QaReport,
            12,
            180,
            0,
        ),
    )
}

AGENT_IDS = tuple(AGENT_SPECS)


def get_spec(agent_id: str) -> AgentSpec:
    try:
        return AGENT_SPECS[agent_id]
    except KeyError as exc:
        raise ValueError(f"unknown agent id: {agent_id!r}") from exc
