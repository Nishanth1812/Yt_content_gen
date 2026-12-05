"""Per-agent tool allowlists. Denied operations are absent, not just prompt-blocked."""

from __future__ import annotations

from typing import Callable

from . import safe

FORBIDDEN_TOOL_NAMES = frozenset(
    {
        "publish",
        "schedule_upload",
        "publish_now",
        "token_read",
        "read_token",
        "shell",
        "network_fetch",
        "sql_query",
        "render_final",
    }
)

TOOL_ALLOWLIST = {
    "research": frozenset(
        {
            "read_cached_source",
            "read_planning_report",
            "outlier_score",
            "cohort_summary",
            "similarity_check",
            "timestamp_conversion",
        }
    ),
    "strategy": frozenset(
        {
            "read_cached_source",
            "read_planning_report",
            "outlier_score",
            "cohort_summary",
            "timestamp_conversion",
        }
    ),
    "script": frozenset(
        {"read_cached_source", "similarity_check", "read_style_profile"}
    ),
    "creative_director": frozenset(
        {"list_components", "read_style_profile", "inspect_asset", "read_transcript"}
    ),
    "video_editor": frozenset(
        {
            "list_components",
            "inspect_asset",
            "read_transcript",
            "read_composition",
            "write_composition",
        }
    ),
    "qa": frozenset(
        {
            "read_cached_source",
            "read_planning_report",
            "outlier_score",
            "cohort_summary",
            "list_components",
            "read_style_profile",
            "inspect_asset",
            "read_transcript",
        }
    ),
}

# Tools that take file paths are scope-bound closures; the rest are pure helpers.
SCOPED_TOOL_NAMES = frozenset(safe.ToolScope.SCOPED_TOOLS)

TOOL_FUNCTIONS: dict[str, Callable] = {
    name: getattr(safe, name)
    for allowlist in TOOL_ALLOWLIST.values()
    for name in allowlist
    if name not in SCOPED_TOOL_NAMES
}


def tool_names_for(agent_id: str) -> frozenset[str]:
    try:
        return TOOL_ALLOWLIST[agent_id]
    except KeyError as exc:
        raise ValueError(f"unknown agent id: {agent_id!r}") from exc


def tools_for(
    agent_id: str, scope: safe.ToolScope | None = None
) -> list[Callable]:
    """Build the explicit tool list for one agent (never a wildcard toolkit).

    ``scope`` is application-owned configuration and is mandatory: the registry
    never invents a fallback root. A model can only ever see the bound closures,
    whose signatures contain IDs and relative paths.
    """
    if not isinstance(scope, safe.ToolScope):
        raise safe.ToolAccessError("an explicit ToolScope is required")
    tools: list[Callable] = []
    for name in sorted(tool_names_for(agent_id)):
        tools.append(
            scope.bind(name) if name in SCOPED_TOOL_NAMES else TOOL_FUNCTIONS[name]
        )
    return tools
