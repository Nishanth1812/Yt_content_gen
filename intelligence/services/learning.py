"""Descriptive, age-matched learning proposals from existing metric snapshots.

Callers must group arms from the same platform, duration band and comparable
format before invoking this service. Directional bootstrap support is a
descriptive uncertainty measure, not a significance test or causal estimate.
"""

from __future__ import annotations

import hashlib
import math
import random
from itertools import combinations
from statistics import median
from typing import Iterable, Mapping

from intelligence.contracts import LearningProposal, MetricSnapshot

MIN_COHORT_SIZE = 3
MIN_DIRECTION_CONFIDENCE = 0.8
BOOTSTRAP_SAMPLES = 512


def _observations(
    snapshots: Iterable[MetricSnapshot],
    metric: str,
    target_age_seconds: int,
    tolerance_seconds: int,
) -> dict[str, tuple[int, float, str, str]]:
    """Select one available measurement per video, nearest the target age."""
    selected: dict[str, tuple[int, float, str]] = {}
    for snapshot in snapshots:
        age = snapshot.upload_age_seconds
        value = snapshot.values.get(metric)
        if (
            snapshot.availability != "available"
            or age is None
            or abs(age - target_age_seconds) > tolerance_seconds
            or isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            continue
        record = (age, float(value), snapshot.units.get(metric, ""), snapshot.measured_at)
        previous = selected.get(snapshot.platform_video_id)
        candidate_key = (abs(age - target_age_seconds), snapshot.measured_at, age, float(value))
        previous_key = (
            abs(previous[0] - target_age_seconds), previous[3], previous[0], previous[1]
        ) if previous is not None else None
        if previous_key is None or candidate_key < previous_key:
            selected[snapshot.platform_video_id] = record
    return selected


def _direction_support(
    lower: list[float], higher: list[float], seed_material: str
) -> float:
    seed = int.from_bytes(hashlib.sha256(seed_material.encode("utf-8")).digest()[:8], "big")
    rng = random.Random(seed)
    higher_wins = 0
    for _ in range(BOOTSTRAP_SAMPLES):
        lower_sample = [rng.choice(lower) for _ in lower]
        higher_sample = [rng.choice(higher) for _ in higher]
        higher_wins += median(higher_sample) > median(lower_sample)
    return higher_wins / BOOTSTRAP_SAMPLES


def propose_learnings(
    cohorts: Mapping[str, Iterable[MetricSnapshot]],
    *,
    metric: str,
    target_age_seconds: int,
    tolerance_seconds: int,
    scope: str,
    expiry: str,
) -> tuple[LearningProposal, ...]:
    """Compare supplied experimental arms at a matched upload age.

    Missing values, unknown availability, snapshots outside the age window and
    duplicate observations for one video are omitted. Every arm in a comparison
    needs at least three distinct videos. A proposal describes only the observed
    median difference; it makes no claim that the tested variable caused it.
    """
    if not metric.strip() or not scope.strip() or not expiry.strip():
        raise ValueError("metric, scope and expiry are required")
    if target_age_seconds < 0 or tolerance_seconds < 0:
        raise ValueError("target age and tolerance must be non-negative")
    if len(cohorts) < 2:
        return ()

    matched = {
        arm: _observations(values, metric, target_age_seconds, tolerance_seconds)
        for arm, values in sorted(cohorts.items())
        if arm.strip()
    }
    usable = {arm: rows for arm, rows in matched.items() if len(rows) >= MIN_COHORT_SIZE}
    if len(usable) < 2:
        return ()
    units = {
        unit
        for rows in usable.values()
        for _age, _value, unit, _measured_at in rows.values()
    }
    if len(units) > 1:
        return ()

    proposals: list[LearningProposal] = []
    for first_arm, second_arm in combinations(sorted(usable), 2):
        first = usable[first_arm]
        second = usable[second_arm]
        first_values = [first[video_id][1] for video_id in sorted(first)]
        second_values = [second[video_id][1] for video_id in sorted(second)]
        first_median, second_median = median(first_values), median(second_values)
        if first_median == second_median:
            continue
        if first_median > second_median:
            higher_arm, lower_arm = first_arm, second_arm
            higher_rows, lower_rows = first, second
            higher_values, lower_values = first_values, second_values
            higher_median, lower_median = first_median, second_median
        else:
            higher_arm, lower_arm = second_arm, first_arm
            higher_rows, lower_rows = second, first
            higher_values, lower_values = second_values, first_values
            higher_median, lower_median = second_median, first_median

        evidence_ids = sorted((*lower_rows.keys(), *higher_rows.keys()))
        seed_material = repr((scope, metric, target_age_seconds, evidence_ids, lower_values, higher_values))
        confidence = _direction_support(lower_values, higher_values, seed_material)
        if confidence < MIN_DIRECTION_CONFIDENCE:
            continue
        proposal_material = repr((scope, metric, target_age_seconds, lower_arm, higher_arm, evidence_ids))
        proposal_id = "learn-" + hashlib.sha256(proposal_material.encode("utf-8")).hexdigest()[:20]
        age_hours = target_age_seconds / 3600
        hypothesis = (
            f"At about {age_hours:g}h, arm {higher_arm!r} had higher median {metric} "
            f"({higher_median:g}) than arm {lower_arm!r} ({lower_median:g}); "
            f"directional bootstrap support was {confidence:.0%}. Descriptive only, not causal."
        )
        proposals.append(
            LearningProposal(
                proposal_id=proposal_id,
                evidence_ids=evidence_ids,
                cohort_size=len(lower_rows) + len(higher_rows),
                hypothesis=hypothesis,
                confidence=confidence,
                scope=scope,
                expiry=expiry,
            )
        )
    return tuple(proposals)
