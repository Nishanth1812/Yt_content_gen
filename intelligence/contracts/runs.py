"""Run state, checkpoint records and analytics contracts (§7, §14)."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from .base import Availability, Contract, ProductionStatus


class StepRecord(Contract):
    step_name: str
    artifact_id: str
    artifact_hash: str
    output: dict[str, Any] = Field(default_factory=dict)
    recorded_at: str = ""


class RunState(Contract):
    run_id: str
    production_id: str
    mode: str = "legacy"
    status: ProductionStatus = "queued"
    next_step: str = "prepare"
    completed_steps: dict[str, StepRecord] = Field(default_factory=dict)
    updated_at: str = ""
    lease_owner: str | None = None
    lease_expires_at: str | None = None
    error: str | None = None
    failure_count: int = Field(default=0, ge=0)
    budget_snapshot: dict[str, Any] | None = None


class MetricSnapshot(Contract):
    platform_video_id: str
    measured_at: str
    upload_age_seconds: int | None = Field(default=None, ge=0)
    values: dict[str, float | None] = Field(default_factory=dict)
    units: dict[str, str] = Field(default_factory=dict)
    source: str
    availability: Availability = "unknown"


class LearningProposal(Contract):
    proposal_id: str
    evidence_ids: list[str]
    cohort_size: int = Field(ge=0)
    hypothesis: str
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    scope: str
    expiry: str
    status: str = "proposed"


class PublishingPackage(Contract):
    production_id: str
    platform: str
    title: str
    description: str
    tags: list[str] = Field(default_factory=list)
    cover_candidate: str | None = None
    disclosures: list[str] = Field(default_factory=list)
    final_artifact_hash: str
