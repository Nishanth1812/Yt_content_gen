"""Creative Director agent I/O contract (§7)."""

from __future__ import annotations

from pydantic import Field

from .base import Contract
from .editorial import VideoScript
from .strategy import ContentBrief


class DirectionInput(Contract):
    script: VideoScript
    brief: ContentBrief
    catalog_refs: list[str] = Field(default_factory=list)


class CreativeBrief(Contract):
    identity: str
    typography: str
    color: str
    pacing: str
    accessibility: str = ""


class Scene(Contract):
    scene_id: str
    beat_ids: list[str]
    visual_objective: str
    asset_requests: list[str] = Field(default_factory=list)
    transitions: list[str] = Field(default_factory=list)
    estimated_timing_ms: int = Field(default=0, ge=0)


class Storyboard(Contract):
    scenes: list[Scene] = Field(default_factory=list)


class CreativePackage(Contract):
    creative_brief: CreativeBrief
    storyboard: Storyboard
    asset_manifest_requests: list[str] = Field(default_factory=list)
    audio_manifest_requests: list[str] = Field(default_factory=list)
