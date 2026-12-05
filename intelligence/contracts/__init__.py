"""Versioned Pydantic contracts for Phase 1 (§7)."""

from .base import Contract
from .analytics import Experiment, Format, RegistrySnapshot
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
    GateWaiver,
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
    "Experiment",
    "GateWaiver",
    "EvidenceSource",
    "Format",
    "HookVariant",
    "LearningProposal",
    "MetricSnapshot",
    "PriorIssue",
    "PublishingPackage",
    "QaInput",
    "QaReport",
    "ResearchDossier",
    "ResearchRequest",
    "RegistrySnapshot",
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
