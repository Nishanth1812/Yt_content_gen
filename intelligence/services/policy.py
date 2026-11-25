"""Deterministic policy gates applied at the application boundary.

Schema validity is not factual correctness and a verdict is never trusted alone.
"""

from __future__ import annotations

from typing import Iterable

from intelligence.agents.registry import get_spec
from intelligence.mode import AGENTIC_MODE
from intelligence.tools.registry import FORBIDDEN_TOOL_NAMES


class PolicyViolation(ValueError):
    """An output or tool set failed a hard, deterministic gate."""


def validate_tool_allowlist(agent_id: str, names: Iterable[str]) -> None:
    supplied = set(names)
    if supplied & FORBIDDEN_TOOL_NAMES:
        raise PolicyViolation(f"agent {agent_id} requested a forbidden tool")
    if not supplied.issubset(set(get_spec(agent_id).tools)):
        raise PolicyViolation(f"agent {agent_id} requested tools outside its allowlist")


def validate_agent_output(agent_id: str, output: object, mode: str) -> None:
    """Validate type, schema version and modality/routing invariants."""
    spec = get_spec(agent_id)
    if mode != AGENTIC_MODE:
        raise PolicyViolation("agent outputs are only accepted in agentic mode")
    if not isinstance(output, spec.output_schema):
        raise PolicyViolation(
            f"expected {spec.output_schema.__name__}, got {type(output).__name__}"
        )
    if getattr(output, "schema_version", None) != 1:
        raise PolicyViolation("unsupported schema version")

    if agent_id == "qa":
        if output.verdict == "pass" and not output.inspected_modalities:
            raise PolicyViolation("pass verdict requires at least one inspected modality")
        for issue in output.issues:
            if (
                issue.start_ms is not None
                and issue.end_ms is not None
                and issue.end_ms < issue.start_ms
            ):
                raise PolicyViolation("issue timestamps are inverted")
        if output.verdict == "pass" and output.hard_failures:
            raise PolicyViolation("hard failures cannot be routed away by a pass verdict")

    if agent_id == "script":
        if output.selected_hook_id and output.hook_variants:
            ids = {variant.hook_id for variant in output.hook_variants}
            if output.selected_hook_id not in ids:
                raise PolicyViolation("selected hook is not among the variants")
