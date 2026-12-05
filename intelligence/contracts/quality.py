"""Video Editor and QA contracts (§7)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, field_validator

from .base import Contract, OwnerStage, Severity, Verdict
from .creative import CreativePackage


class EditInput(Contract):
    creative_package: CreativePackage
    word_timings: list[dict[str, Any]] = Field(default_factory=list)
    assets: list[str] = Field(default_factory=list)
    qa_issues: list[str] = Field(default_factory=list)


class CompositionArtifact(Contract):
    source_version: str
    entry_file: str
    composition_id: str
    fps: int = Field(default=30, ge=1, le=120)
    dimensions: tuple[int, int] = (1080, 1920)
    duration_frames: int = Field(default=0, ge=0)
    dependency_lock_hash: str = ""
    asset_manifest_id: str = ""
    preview_ids: list[str] = Field(default_factory=list)
    validation_status: Literal["pending", "valid", "invalid"] = "pending"
    change_log: list[str] = Field(default_factory=list)


class QaInput(Contract):
    artifacts: dict[str, Any] = Field(default_factory=dict)
    deterministic_gate_results: dict[str, str] = Field(default_factory=dict)
    media_refs: list[str] = Field(default_factory=list)


class ReviewIssue(Contract):
    severity: Severity
    category: str
    start_ms: int | None = Field(default=None, ge=0)
    end_ms: int | None = Field(default=None, ge=0)
    observation: str
    required_action: str
    owner_stage: OwnerStage


class GateWaiver(Contract):
    """An explicit, user-approved waiver for one otherwise unmeasured gate."""

    reason: str = Field(min_length=1)
    authorization: str = Field(min_length=1)

    @field_validator("reason", "authorization")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("waiver reason and authorization must be non-empty")
        return value


class QaReport(Contract):
    composition_version: str
    inspected_modalities: list[str] = Field(default_factory=list)
    scores: dict[str, float] = Field(default_factory=dict)
    issues: list[ReviewIssue] = Field(default_factory=list)
    hard_failures: list[str] = Field(default_factory=list)
    gate_waivers: dict[str, GateWaiver] = Field(default_factory=dict)
    verdict: Verdict

    @field_validator("scores")
    @classmethod
    def _scores_are_bounded(cls, values: dict[str, float]) -> dict[str, float]:
        for name, score in values.items():
            if not 0.0 <= score <= 10.0:
                raise ValueError(f"score {name}={score} is outside 0..10")
        return values
