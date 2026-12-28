"""Fail-closed publication gate for measured opening evidence."""

from __future__ import annotations

from numbers import Real

from pipeline.qa.gates import GateContext, GateResult, Status


def first_two_seconds_gate(ctx: GateContext) -> GateResult:
    evidence = ctx.extra if isinstance(ctx.extra, dict) else {}
    hook = evidence.get("hook_start_s")
    anomaly = evidence.get("anomaly_start_s")
    description = evidence.get("anomaly_description")
    alignment = evidence.get("alignment")
    measured = (
        isinstance(hook, Real) and not isinstance(hook, bool)
        and isinstance(anomaly, Real) and not isinstance(anomaly, bool)
        and hook >= 0 and anomaly >= 0
    )
    aligned = isinstance(alignment, dict) and alignment.get("aligned") is True
    valid = measured and aligned and isinstance(description, str) and bool(description.strip())
    passed = valid and hook <= 2.0 and anomaly <= 2.0
    status = Status.PASS if passed else Status.FAIL
    message = "Opening evidence is measured and aligned within two seconds" if passed else "Opening evidence is missing, malformed, unaligned, or later than two seconds"
    return GateResult("first_two_seconds", status, message, {
        "hook_start_s": hook, "anomaly_start_s": anomaly,
        "anomaly_description": description, "alignment": alignment,
    }, not passed)
