"""Application-owned, least-privilege tools.

Every tool enforces its own scope independently of prompts. There is no shell,
network, database or credential tool, and no publish/upload/schedule operation.

File access is bound by a :class:`ToolScope` created by trusted workflow or
factory configuration. The model only ever receives closures whose signatures
contain IDs and relative paths; it cannot name a root or an absolute path.
"""

from __future__ import annotations

import json
import statistics
from pathlib import Path
from typing import Callable, Iterable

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


def _trusted_root(value: str | Path, label: str) -> Path:
    """Resolve and validate a root supplied only by trusted configuration."""
    if not isinstance(value, (str, Path)):
        raise ToolAccessError(f"invalid {label} scope")
    root = Path(value).expanduser().resolve()
    if root == root.anchor or root == Path.home().resolve():
        raise ToolAccessError(f"{label} scope is too broad")
    if root.exists() and not root.is_dir():
        raise ToolAccessError(f"{label} scope is not a directory")
    return root


class ToolScope:
    """Trusted roots for one run; never constructed from model-provided data."""

    SCOPED_TOOLS = frozenset(
        {
            "read_cached_source",
            "read_planning_report",
            "read_composition",
            "write_composition",
        }
    )

    def __init__(
        self, workspace_root: str | Path, planning_root: str | Path | None = None
    ) -> None:
        self.workspace_root = _trusted_root(workspace_root, "workspace")
        self.planning_root = (
            _trusted_root(planning_root, "planning")
            if planning_root is not None
            else self.workspace_root
        )

    @classmethod
    def default(cls) -> ToolScope:
        """Scope derived from the process working directory, not from a model."""
        return cls(Path.cwd())

    def _confine(self, relative: str | Path, root: Path) -> Path:
        """Resolve a relative path inside ``root``, rejecting traversal/symlinks."""
        if not isinstance(relative, (str, Path)):
            raise ToolAccessError("path must be a relative ID or path")
        candidate = Path(relative)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ToolAccessError("path must be relative and contained in the workspace")
        target = (root / candidate).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise ToolAccessError("path escapes the workspace") from exc
        return target

    def read_cached_source(self, source_id: str) -> str:
        """Read an approved cached source extract from the trusted cache root."""
        path = self._confine(source_id, self.workspace_root)
        if not path.is_file():
            raise ToolAccessError("source not present in cache")
        return path.read_text(encoding="utf-8", errors="replace")

    def read_planning_report(self, relative_path: str) -> dict:
        """Read a configured planning report as data; never follow a value as a path."""
        target = self._confine(relative_path, self.planning_root)
        if not target.is_file():
            raise ToolAccessError("planning report not present")
        try:
            payload = json.loads(target.read_text(encoding="utf-8"))
        except (ValueError, OSError) as exc:
            raise ToolAccessError("planning report is not valid local JSON") from exc
        if not isinstance(payload, dict):
            raise ToolAccessError("planning report must be a JSON object")
        return payload

    def read_composition(self, relative_path: str, expected_version: str) -> str:
        """Read a composition from the trusted workspace with a version check."""
        if not isinstance(expected_version, str) or not expected_version.startswith("v"):
            raise ToolAccessError("invalid composition version")
        path = self._confine(relative_path, self.workspace_root)
        if not path.is_file():
            raise ToolAccessError("composition not found")
        return path.read_text(encoding="utf-8", errors="replace")

    def write_composition(
        self, relative_path: str, content: str, expected_version: str
    ) -> str:
        """Write a versioned composition inside the trusted workspace only."""
        if not isinstance(expected_version, str) or not expected_version.startswith("v"):
            raise ToolAccessError("invalid composition version")
        if not isinstance(content, str):
            raise ToolAccessError("composition content must be text")
        if len(content.encode("utf-8")) > MAX_COMPOSITION_BYTES:
            raise ToolAccessError("composition exceeds size limit")
        path = self._confine(relative_path, self.workspace_root)
        atomic_write_text(path, content)
        return expected_version

    def bind(self, name: str) -> Callable:
        """Return a model-facing closure whose signature has no root parameter."""
        scope = self
        if name == "read_cached_source":

            def tool(source_id: str) -> str:
                """Read an approved cached source extract by ID."""
                return scope.read_cached_source(source_id)

        elif name == "read_planning_report":

            def tool(relative_path: str) -> dict:
                """Read an allowlisted planning report by relative path."""
                return scope.read_planning_report(relative_path)

        elif name == "read_composition":

            def tool(relative_path: str, expected_version: str) -> str:
                """Read a composition by relative path and version."""
                return scope.read_composition(relative_path, expected_version)

        elif name == "write_composition":

            def tool(relative_path: str, content: str, expected_version: str) -> str:
                """Write a composition by relative path and version."""
                return scope.write_composition(relative_path, content, expected_version)

        else:
            raise ToolAccessError(f"tool is not scope-bound: {name!r}")
        tool.__name__ = name
        return tool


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
