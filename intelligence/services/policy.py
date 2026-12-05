"""Deterministic policy gates applied at the application boundary.

Schema validity is not factual correctness and a verdict is never trusted alone.
"""

from __future__ import annotations

from typing import Iterable

from intelligence.agents.registry import get_spec
from intelligence.contracts.editorial import MIN_HOOK_VARIANTS
from intelligence.mode import AGENTIC_MODE
from intelligence.tools.registry import FORBIDDEN_TOOL_NAMES
from intelligence.tools.safe import similarity_check

# Documented deterministic hook gate: three variants, no near-duplicate opening
# lines (token Jaccard < 0.8), and an explicitly selected, existing hook ID.
# MIN_HOOK_VARIANTS lives in the output contract so it is enforced by the
# provider JSON schema before a billed call; this gate is the second line.
MAX_HOOK_SIMILARITY = 0.8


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
        variants = output.hook_variants
        if len(variants) < MIN_HOOK_VARIANTS:
            raise PolicyViolation(
                f"a script requires at least {MIN_HOOK_VARIANTS} hook variants"
            )
        hook_ids: list[str] = []
        openings: list[str] = []
        for variant in variants:
            hook_id = (variant.hook_id or "").strip()
            mechanism = (variant.mechanism or "").strip()
            opening = (variant.opening_line or "").strip()
            if not hook_id or not mechanism or not opening:
                raise PolicyViolation("hook variants must be nonempty")
            hook_ids.append(hook_id)
            openings.append(opening)
        if len(set(hook_ids)) != len(hook_ids):
            raise PolicyViolation("hook variant IDs must be distinct")
        if not output.selected_hook_id or output.selected_hook_id not in hook_ids:
            raise PolicyViolation("selected hook is not among the variants")
        for index, left in enumerate(openings):
            for right in openings[index + 1 :]:
                if similarity_check(left, right) >= MAX_HOOK_SIMILARITY:
                    raise PolicyViolation("hook variants must be meaningfully distinct")
