"""Descriptive, age-matched learning proposals from existing metric snapshots.

Callers must group arms from the same platform, duration band and comparable
format before invoking this service. Directional bootstrap support is a
descriptive uncertainty measure, not a significance test or causal estimate.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path
from statistics import median
from typing import Iterable, Mapping

from filelock import FileLock

from core.atomic_io import atomic_write_json
from intelligence.contracts import LearningProposal, MetricSnapshot


class LearningsCorrupt(ValueError):
    """Learnings history exists but cannot be read; existing bytes must stay."""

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
    min_cohort_size: int = MIN_COHORT_SIZE,
) -> tuple[LearningProposal, ...]:
    """Compare supplied experimental arms at a matched upload age.

    Missing values, unknown availability, snapshots outside the age window and
    duplicate observations for one video are omitted. Every arm in a comparison
    needs at least ``min_cohort_size`` (default three) distinct videos; callers lower it
    only for young channels and must label the result directional. A proposal describes only the observed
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
    usable = {arm: rows for arm, rows in matched.items() if len(rows) >= max(1, min_cohort_size)}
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


# --------------------------------------------------------------------------- persistence

def _learnings_path(path: str | Path | None) -> Path:
    configured = os.environ.get("LEARNINGS_PATH", "").strip()
    return Path(path or configured or Path(__file__).resolve().parents[3] / "output" / "state" / "learnings.json")


def _stored(path: Path) -> list[dict]:
    """Lenient read for callers that treat unreadable history as empty."""
    try:
        return _stored_strict(path)
    except LearningsCorrupt:
        return []


def _stored_strict(path: Path) -> list[dict]:
    """Load learnings for a write. Missing files are empty; corrupt files raise."""
    if not path.is_file():
        if path.exists():
            raise LearningsCorrupt(
                f"learnings history is unreadable; refusing to overwrite: {path}"
            )
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise LearningsCorrupt(
            f"learnings history is unreadable or invalid; refusing to overwrite: {path}"
        ) from exc
    if not isinstance(data, dict):
        raise LearningsCorrupt(
            f"learnings history has an unexpected structure; refusing to overwrite: {path}"
        )
    rows = data.get("learnings")
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise LearningsCorrupt(
            f"learnings history has an unexpected structure; refusing to overwrite: {path}"
        )
    return rows


def store_learnings(proposals: Iterable[LearningProposal], *, path: str | Path | None = None) -> int:
    """Merge proposals into the learnings file by ``proposal_id``; returns how many are stored.

    Scope is ``"<lane>:<variable>"`` (for example ``sideplot:title_pattern``), which
    :func:`active_learnings` matches on the lane prefix. A present but unreadable
    file is left untouched and ``LearningsCorrupt`` is raised. Concurrent writers
    merge under a file lock so one run cannot drop another's proposals.
    """
    target = _learnings_path(path)
    incoming = list(proposals)
    target.parent.mkdir(parents=True, exist_ok=True)
    with FileLock(str(target) + ".lock"):
        rows = {row.get("proposal_id"): row for row in _stored_strict(target)}
        for proposal in incoming:
            rows[proposal.proposal_id] = proposal.model_dump()
        atomic_write_json(target, {"schema": "learnings/v1", "learnings": list(rows.values())})
        return len(rows)


def active_learnings(
    lane: str, *, path: str | Path | None = None, now: datetime | None = None
) -> tuple[LearningProposal, ...]:
    """Unexpired, non-rejected learnings for ``lane``; empty when nothing is stored or readable."""
    now = now or datetime.now(timezone.utc)
    active = []
    for row in _stored(_learnings_path(path)):
        scope = str(row.get("scope", ""))
        if scope != lane and not scope.startswith(lane + ":"):
            continue
        try:
            expiry = datetime.fromisoformat(str(row.get("expiry", "")).replace("Z", "+00:00"))
            expiry = expiry.replace(tzinfo=timezone.utc) if expiry.tzinfo is None else expiry
            if expiry < now or row.get("status") == "rejected":
                continue
            active.append(LearningProposal.model_validate(row))
        except (ValueError, TypeError):
            continue
    return tuple(active)
