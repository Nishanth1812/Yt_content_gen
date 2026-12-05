"""Strict, versioned base and bounded shared vocabulary for Sideplot 2.0."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

SchemaVersion = Literal[1]

Coverage = Literal["sufficient", "partial", "insufficient_coverage", "unknown"]
Reliability = Literal["high", "medium", "low", "unknown"]
ClaimStatus = Literal["supported", "contradicted", "uncertain", "not_applicable"]
Materiality = Literal["high", "medium", "low"]
Severity = Literal["blocking", "major", "minor"]
OwnerStage = Literal["script", "creative_director", "video_editor", "deterministic"]
Verdict = Literal["pass", "revise", "reject", "insufficient_review"]
Availability = Literal["available", "missing", "unknown"]
ProductionStatus = Literal[
    "queued",
    "researching",
    "editorial",
    "script_approved",
    "assets_ready",
    "editing",
    "preview_ready",
    "quality_review",
    "final_rendering",
    "ready_to_publish",
    "publishing",
    "published",
    "rejected",
    "failed_retryable",
    "failed_permanent",
    "held_quality",
    "held_policy",
    "held_budget",
    "publish_unknown",
    "partially_published",
    "cancelled",
]


class Contract(BaseModel):
    """All persisted artifacts forbid unknown fields and carry a schema version."""

    model_config = ConfigDict(extra="forbid")

    schema_version: SchemaVersion = 1
