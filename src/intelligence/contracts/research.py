"""Research agent I/O and evidence contracts (§7)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field

from .base import ClaimStatus, Contract, Coverage, Materiality, Reliability

ResearchSlice = Literal["trend_demand", "competitor_format", "topics_sources"]


class ResearchRequest(Contract):
    run_id: str
    slice: ResearchSlice
    window: str = "24h"
    capability_refs: list[str] = Field(default_factory=list)


class EvidenceSource(Contract):
    source_id: str
    canonical_url: str
    title: str
    publisher: str
    fetched_at: str
    published_at: str | None = None
    excerpt: str
    content_hash: str
    access_method: Literal[
        "cached", "approved_fetch", "read_only_adapter", "planning_report"
    ]
    reliability: Reliability


class Claim(Contract):
    claim_id: str
    statement: str
    source_ids: list[str]
    status: ClaimStatus
    uncertainty: float = Field(default=0.0, ge=0.0, le=1.0)
    materiality: Materiality


class ResearchDossier(Contract):
    run_id: str
    slice: ResearchSlice
    coverage: Coverage = "insufficient_coverage"
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    sources: list[EvidenceSource] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    demand_signals: list[dict[str, Any]] = Field(default_factory=list)
    outlier_estimates: list[dict[str, Any]] = Field(default_factory=list)
    format_attributes: list[dict[str, Any]] = Field(default_factory=list)
    opportunities: list[dict[str, Any]] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
