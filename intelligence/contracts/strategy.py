"""Strategy agent I/O contract (§7)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .base import Contract
from .research import ResearchDossier


class StrategyInput(Contract):
    dossier: ResearchDossier
    learnings: list[dict[str, Any]] = Field(default_factory=list)
    capabilities: dict[str, str] = Field(default_factory=dict)


class ContentBrief(Contract):
    production_id: str
    opportunity_id: str
    format_id: str
    premise: str
    original_angle: str
    audience_intent: str
    payoff: str
    experiment_id: str
    target_duration_ms: int = Field(default=30000, ge=1000, le=60000)
    evidence_ids: list[str] = Field(default_factory=list)
    budget_units: int = Field(default=1, ge=1, le=100)
    status: Literal["approved", "no_viable_opportunity"] = "approved"
