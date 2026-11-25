"""Versioned Pydantic contracts for Phase 1 (§7)."""

from .base import Contract
from .creative import (
    CreativeBrief,
    CreativePackage,
    DirectionInput,
    Scene,
    Storyboard,
)
from .editorial import Beat, HookVariant, PriorIssue, ScriptInput, VideoScript
from .quality import (
    CompositionArtifact,
    EditInput,
    QaInput,
    QaReport,
    ReviewIssue,
)
from .research import Claim, EvidenceSource, ResearchDossier, ResearchRequest
from .runs import (
    LearningProposal,
    MetricSnapshot,
    PublishingPackage,
    RunState,
    StepRecord,
)
from .strategy import ContentBrief, StrategyInput

__all__ = [
    "Beat",
    "Claim",
    "CompositionArtifact",
    "ContentBrief",
    "CreativeBrief",
    "CreativePackage",
    "DirectionInput",
    "EditInput",
    "EvidenceSource",
    "HookVariant",
    "LearningProposal",
    "MetricSnapshot",
    "PriorIssue",
    "PublishingPackage",
    "QaInput",
    "QaReport",
    "ResearchDossier",
    "ResearchRequest",
    "ReviewIssue",
    "RunState",
    "Scene",
    "ScriptInput",
    "StepRecord",
    "Storyboard",
    "StrategyInput",
    "VideoScript",
    "Contract",
]
