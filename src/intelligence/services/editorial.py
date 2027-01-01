"""Deterministic evidence, repetition and handoff gates for approved scripts."""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable

from filelock import FileLock

from intelligence.agents.script import build_script
from intelligence.contracts import ContentBrief, PriorIssue, ResearchDossier, ScriptInput, VideoScript
from intelligence.models import apply_deadline, close_transport, provider_error_from_event
from intelligence.mode import AGENTIC_MODE
from intelligence.services.budgets import BudgetController
from intelligence.services.policy import PolicyViolation, validate_agent_output
from intelligence.tools.safe import similarity_check
from intelligence.tools.safe import ToolScope
from pipeline.artifacts import atomic_write_json, atomic_write_text

MAX_SCRIPT_REVISIONS = 2
MAX_PREMISE_SIMILARITY = 0.82
_SAFE_PRODUCTION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")


class NoViableOpportunity(ValueError):
    """The strategy agent explicitly declined all researched opportunities."""


@dataclass(frozen=True)
class EditorialResult:
    status: str
    brief: ContentBrief | None = None
    dossier: ResearchDossier | None = None
    script: VideoScript | None = None
    error: str | None = None
    handoff_path: Path | None = None
    approval_record: dict[str, Any] | None = None


def validate_brief_evidence(
    brief: ContentBrief,
    dossier: ResearchDossier,
    *,
    prior_premises: Iterable[str] = (),
) -> None:
    if brief.status == "no_viable_opportunity":
        raise NoViableOpportunity("NO_VIABLE_OPPORTUNITY")
    sources = {source.source_id for source in dossier.sources}
    selected = next(
        (item for item in dossier.opportunities if item.get("opportunity_id") == brief.opportunity_id),
        None,
    )
    if selected is None:
        raise PolicyViolation("selected opportunity is not in the research dossier")
    opportunity_sources = selected.get("source_ids", selected.get("evidence_ids", []))
    if isinstance(opportunity_sources, str):
        opportunity_sources = [opportunity_sources]
    if not isinstance(opportunity_sources, (list, tuple, set)):
        raise PolicyViolation("selected opportunity has no source-backed evidence")
    opportunity_sources = set(opportunity_sources)
    if not opportunity_sources or not opportunity_sources.issubset(sources):
        raise PolicyViolation("selected opportunity has no source-backed evidence")
    evidence_ids = set(brief.evidence_ids)
    if not evidence_ids or not evidence_ids.issubset(opportunity_sources):
        raise PolicyViolation("approved brief must cite source-backed opportunity evidence")
    if any(similarity_check(brief.premise, prior) >= MAX_PREMISE_SIMILARITY for prior in prior_premises):
        raise PolicyViolation("premise repeats a prior premise")


def validate_script_evidence(
    brief: ContentBrief,
    dossier: ResearchDossier,
    script: VideoScript,
    *,
    prior_premises: Iterable[str] = (),
) -> None:
    validate_brief_evidence(brief, dossier, prior_premises=prior_premises)
    validate_agent_output("script", script, AGENTIC_MODE)
    if not script.full_narration.strip():
        raise PolicyViolation("script narration is empty")
    if script.duration_ms > brief.target_duration_ms:
        raise PolicyViolation("script exceeds the approved brief duration")
    selected_hook = next(
        hook for hook in script.hook_variants if hook.hook_id == script.selected_hook_id
    )
    narration = " ".join(script.full_narration.split()).casefold()
    if not narration.startswith(" ".join(selected_hook.opening_line.split()).casefold()):
        raise PolicyViolation("narration must open with the selected hook")
    claims = {claim.claim_id: claim for claim in dossier.claims}
    source_ids = {source.source_id for source in dossier.sources}
    for beat in script.beats:
        for claim_id in beat.claim_ids:
            claim = claims.get(claim_id)
            if claim is None or claim.status != "supported":
                raise PolicyViolation(f"script uses an unsupported claim: {claim_id}")
            if not claim.source_ids or not set(claim.source_ids).issubset(source_ids):
                raise PolicyViolation(f"script claim has missing source provenance: {claim_id}")


def generate_approved_script(
    brief: ContentBrief,
    dossier: ResearchDossier,
    generate: Callable[[ScriptInput], VideoScript],
    *,
    prior_premises: Iterable[str] = (),
    budgets: BudgetController | None = None,
) -> EditorialResult:
    """Generate once, then allow at most two evidence-gate revisions."""
    if brief.status == "no_viable_opportunity":
        return EditorialResult("skipped", brief=brief, dossier=dossier, error="NO_VIABLE_OPPORTUNITY")
    validate_brief_evidence(brief, dossier, prior_premises=prior_premises)
    issues: list[PriorIssue] = []
    claims = [claim.model_dump() for claim in dossier.claims]
    last_error: PolicyViolation | None = None
    for _attempt in range(MAX_SCRIPT_REVISIONS + 1):
        reservation = budgets.reserve("script") if budgets is not None else None
        started = time.monotonic()
        try:
            output = generate(ScriptInput(brief=brief, claims=claims, prior_issues=issues))
            validate_script_evidence(brief, dossier, output, prior_premises=prior_premises)
        except PolicyViolation as exc:
            last_error = exc
            issues.append(
                PriorIssue(
                    severity="blocking",
                    observation="Deterministic script approval gate failed.",
                    required_action=str(exc),
                    owner_stage="script",
                )
            )
            if reservation is not None:
                budgets.record(reservation, elapsed_seconds=time.monotonic() - started, failed=True)
            continue
        except Exception:
            if reservation is not None:
                budgets.record(reservation, elapsed_seconds=time.monotonic() - started, failed=True)
            raise
        else:
            if reservation is not None:
                budgets.record(reservation, elapsed_seconds=time.monotonic() - started)
            return EditorialResult("approved", brief=brief, dossier=dossier, script=output)
    raise PolicyViolation(
        f"script revision limit reached after {MAX_SCRIPT_REVISIONS} revisions: {last_error}"
    )


def run_editorial_workflow(
    brief: ContentBrief,
    dossier: ResearchDossier,
    *,
    model,
    scope: ToolScope,
    output_root: str | Path,
    prior_premises: Iterable[str] = (),
    budgets: BudgetController | None = None,
) -> EditorialResult:
    """Run the bounded Script agent, enforce editorial gates, and export its handoff."""
    if brief.status == "no_viable_opportunity":
        return EditorialResult("skipped", brief=brief, dossier=dossier, error="NO_VIABLE_OPPORTUNITY")
    validate_brief_evidence(brief, dossier, prior_premises=prior_premises)

    apply_deadline(model, "script")
    try:
        agent = build_script(model, scope=scope)

        def generate(script_input: ScriptInput) -> VideoScript:
            apply_deadline(model, "script")
            run_output = agent.run(script_input)
            status = getattr(run_output, "status", None)
            if str(getattr(status, "value", status)).upper() == "ERROR":
                identifiers = []
                for event in getattr(run_output, "events", None) or []:
                    identifiers.extend(
                        (getattr(event, "error_id", None), getattr(event, "error_type", None))
                    )
                raise provider_error_from_event(
                    identifiers,
                    str(getattr(run_output, "content", "script agent failed")),
                )
            content = getattr(run_output, "content", None)
            return content if isinstance(content, VideoScript) else VideoScript.model_validate(content)

        result = generate_approved_script(
            brief,
            dossier,
            generate,
            prior_premises=prior_premises,
            budgets=budgets,
        )
        if result.status != "approved":
            return result
        handoff_path, approval = export_approved_script(result, output_root)
        return replace(result, handoff_path=handoff_path, approval_record=approval)
    finally:
        close_transport(model)


def export_approved_script(result: EditorialResult, output_root: str | Path) -> tuple[Path, dict]:
    """Write a hash-bound narration handoff; refuse overwrites and non-approved scripts."""
    if (
        result.status != "approved"
        or result.script is None
        or result.brief is None
        or result.dossier is None
    ):
        raise PolicyViolation("only an approved script can enter the production handoff")
    validate_script_evidence(result.brief, result.dossier, result.script)
    script = result.script
    content_brief = result.brief
    production_id = content_brief.production_id
    if not _SAFE_PRODUCTION_ID.fullmatch(production_id):
        raise PolicyViolation("approved script has no safe production ID")
    root = Path(output_root).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    target = root / production_id
    with FileLock(str(target) + ".lock"):
        target.mkdir(exist_ok=False)
        script_path = target / "script.txt"
        approval = {
            "schema": "approved_script/v1",
            "production_id": production_id,
            "opportunity_id": content_brief.opportunity_id,
            "format_id": content_brief.format_id,
            "experiment_id": content_brief.experiment_id,
            "evidence_ids": content_brief.evidence_ids,
            "original_angle": content_brief.original_angle,
            "premise": content_brief.premise,
            "script_id": script.script_id,
            "version": script.version,
            "status": "approved",
            "script_sha256": hashlib.sha256(script.full_narration.encode("utf-8")).hexdigest(),
            "selected_hook_id": script.selected_hook_id,
            "duration_ms": script.duration_ms,
            "fiction_disclosure": script.fiction_disclosure,
        }
        try:
            atomic_write_text(script_path, script.full_narration)
            atomic_write_json(target / "approval.json", approval)
        except Exception:
            for path in (script_path, target / "approval.json"):
                if path.exists():
                    path.unlink()
            target.rmdir()
            raise
    return script_path, approval
