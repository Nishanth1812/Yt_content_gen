"""Script agent I/O contract (§7)."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from .base import Contract, OwnerStage, Severity
from .strategy import ContentBrief

# Keep the hook gate in the output contract so the provider JSON schema makes
# these values mandatory before any billed retry. policy.py reuses this value.
MIN_HOOK_VARIANTS = 3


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
    hook_variants: list[HookVariant] = Field(min_length=MIN_HOOK_VARIANTS)
    selected_hook_id: str
    beats: list[Beat] = Field(default_factory=list)
    full_narration: str = ""
    duration_ms: int = Field(default=30000, ge=1000, le=60000)
    fiction_disclosure: str | None = None
