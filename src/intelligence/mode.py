"""Explicit opt-in mode dispatch for the additive Sideplot 2.0 workflow.

The legacy pipeline is the fail-safe default. No flag in this module alters
``run_pipeline.py`` or ``src/pipeline/sideplot.py``; it is consumed only by the new
workflow (``intelligence.workflows.foundation``).
"""

from __future__ import annotations

import os
from typing import Mapping

LEGACY_MODE = "legacy"
AGENTIC_MODE = "agentic"
VALID_MODES = frozenset({LEGACY_MODE, AGENTIC_MODE})
MODE_ENV_VAR = "SIDEPLOT_MODE"


def resolve_mode(environ: Mapping[str, str] | None = None) -> str:
    """Return the resolved mode; anything unexpected degrades to ``legacy``."""
    env = os.environ if environ is None else environ
    value = str(env.get(MODE_ENV_VAR, "")).strip().lower()
    return value if value in VALID_MODES else LEGACY_MODE


def agentic_mode_enabled(environ: Mapping[str, str] | None = None) -> bool:
    return resolve_mode(environ) == AGENTIC_MODE


def mode_gate(environ: Mapping[str, str] | None = None) -> str:
    """Gate consumed by the new workflow before any agent or model is built."""
    return resolve_mode(environ)
