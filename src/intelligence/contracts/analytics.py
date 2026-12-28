"""Metric, format and experiment contracts for analytics workflows."""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from .base import Contract


class Format(Contract):
    format_id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=160)
    hook_mechanism: str | None = Field(default=None, max_length=120)
    narrative_structure: str | None = Field(default=None, max_length=160)
    version: int = Field(default=1, ge=1)


class Experiment(Contract):
    experiment_id: str = Field(min_length=1, max_length=80)
    hypothesis: str = Field(min_length=1, max_length=500)
    primary_variable: str = Field(min_length=1, max_length=120)
    format_ids: list[str] = Field(default_factory=list)
    status: Literal["planned", "active", "complete", "cancelled"] = "planned"


class RegistrySnapshot(Contract):
    formats: list[Format] = Field(default_factory=list)
    experiments: list[Experiment] = Field(default_factory=list)
