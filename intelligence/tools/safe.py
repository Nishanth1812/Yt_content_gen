"""Application-owned, least-privilege tools.

Every tool enforces its own scope independently of prompts. There is no shell,
network, database or credential tool, and no publish/upload/schedule operation.
"""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Iterable

from pipeline.artifacts import atomic_write_text


class ToolAccessError(PermissionError):
    """Raised when a tool is used outside its allowlisted scope."""


MAX_COMPOSITION_BYTES = 512 * 1024

TRUSTED_COMPONENTS = (
    "media-frame",
    "timed-caption",
    "typography",
    "diagram",
    "chart",
    "transition",
    "safe-zone",
)


def _confine(root: str | Path, relative: str) -> Path:
    """Resolve a relative path inside ``root``, rejecting traversal/symlinks."""
    base = Path(root).expanduser().resolve()
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ToolAccessError("path must be relative and contained in the workspace")
    target = (base / candidate).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise ToolAccessError("path escapes the workspace") from exc
    return target


def read_cached_source(root: str | Path, source_id: str) -> str:
    """Read an approved cached source extract from an allowlisted local root."""
    path = _confine(root, source_id)
    if not path.is_file():
        raise ToolAccessError("source not present in cache")
    return path.read_text(encoding="utf-8", errors="replace")


def read_planning_report(path: str | Path, root: str | Path | None = None) -> dict:
    """Read the local planning report as data; never follow a value as a path."""
    target = _confine(root, str(path)) if root is not None else Path(path).expanduser().resolve()
    if not target.is_file():
        raise ToolAccessError("planning report not present")
    import json

    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise ToolAccessError("planning report is not valid local JSON") from exc
    if not isinstance(payload, dict):
        raise ToolAccessError("planning report must be a JSON object")
    return payload


def cohort_summary(values: Iterable[float | None]) -> dict:
    """Descriptive statistics with explicit missing coverage."""
    present = [float(v) for v in values if v is not None]
    missing = sum(1 for v in values if v is None)
    return {
        "cohort_size": len(present),
        "missing": missing,
        "median": statistics.median(present) if present else None,
        "min": min(present) if present else None,
        "max": max(present) if present else None,
    }


def outlier_score(value: float, cohort_values: Iterable[float], min_cohort: int = 5) -> dict:
    """Compare a value to an equal-age/similar-format cohort with a nonzero floor."""
    values = [float(v) for v in cohort_values]
    summary = cohort_summary(values)
    size = summary["cohort_size"]
    median = summary["median"] or 0.0
    ratio = value / max(median, 1.0)
    confidence = round(min(0.9, 0.2 + 0.1 * size), 2) if size >= min_cohort else 0.2
    return {
        "ratio": round(ratio, 4),
        "cohort_size": size,
        "confidence": confidence,
        "cohort_declared": size >= min_cohort,
    }


def similarity_check(left: str, right: str) -> float:
    """Deterministic token Jaccard similarity for repetition checks."""
    a = {token.lower() for token in left.split() if token.strip()}
    b = {token.lower() for token in right.split() if token.strip()}
    if not a and not b:
        return 1.0
    return round(len(a & b) / len(a | b), 4)


def timestamp_conversion(duration_ms: int, fps: int) -> int:
    """Convert milliseconds to whole frames using the declared fps."""
    if fps <= 0:
        raise ToolAccessError("fps must be positive")
    return round((duration_ms / 1000.0) * fps)


def list_components(format: str | None = None, keywords: list[str] | None = None) -> list[str]:
    """Return trusted catalog entries only (no arbitrary modules or paths)."""
    terms = {term.lower() for term in (keywords or [])}
    return [
        name
        for name in TRUSTED_COMPONENTS
        if not terms or any(term in name for term in terms)
    ]


def read_style_profile(profile: str = "docs/SIDEPLOT_STYLE.md") -> dict:
    """Return the bounded Sideplot identity constraints, not a file path read."""
    return {
        "profile": profile,
        "identity": "restrained noir documentary",
        "caption_max_words": 5,
        "one_overlay_at_a_time": True,
        "no_logo_intro": True,
    }


def inspect_asset(asset_id: str) -> dict:
    """Return deterministic metadata for a catalog asset ID."""
    return {"asset_id": asset_id, "rights": "unknown", "preview": None}


def read_transcript(production_id: str) -> list[dict]:
    """Return aligned phrases for a production, empty when not yet available."""
    return []


def read_composition(root: str | Path, relative_path: str, expected_version: str) -> str:
    """Read a composition from the production workspace with a version check."""
    if not expected_version.startswith("v"):
        raise ToolAccessError("invalid composition version")
    path = _confine(root, relative_path)
    if not path.is_file():
        raise ToolAccessError("composition not found")
    return path.read_text(encoding="utf-8", errors="replace")


def write_composition(root: str | Path, relative_path: str, content: str, expected_version: str) -> str:
    """Write a versioned composition inside the production workspace only."""
    if not expected_version.startswith("v"):
        raise ToolAccessError("invalid composition version")
    if len(content.encode("utf-8")) > MAX_COMPOSITION_BYTES:
        raise ToolAccessError("composition exceeds size limit")
    path = _confine(root, relative_path)
    atomic_write_text(path, content)
    return expected_version
