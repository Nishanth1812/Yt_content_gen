"""Script agent I/O contract (§7)."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from .base import Contract, OwnerStage, Severity
from .strategy import ContentBrief


class HookVariant(Contract):
    hook_id: str
    mechanism: str
    opening_line: str


class Beat(Contract):
    beat_id: str
    claim_ids: list[str] = Field(default_factory=list)
    visual_intent: str = ""


class PriorIssue(Contract):
    severity: Severity
    observation: str
    required_action: str
    owner_stage: OwnerStage


class ScriptInput(Contract):
    brief: ContentBrief
    claims: list[dict[str, Any]] = Field(default_factory=list)
    style_profile: str = "docs/SIDEPLOT_STYLE.md"
    prior_issues: list[PriorIssue] = Field(default_factory=list)


class VideoScript(Contract):
    script_id: str
    version: str
    hook_variants: list[HookVariant] = Field(default_factory=list)
    selected_hook_id: str | None = None
    beats: list[Beat] = Field(default_factory=list)
    full_narration: str = ""
    duration_ms: int = Field(default=30000, ge=1000, le=60000)
    fiction_disclosure: str | None = None
