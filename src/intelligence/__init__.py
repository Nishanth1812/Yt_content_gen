"""Sideplot 2.0 Phase 1 — additive, opt-in agent foundation.

Nothing in this package is active by default. The legacy generator in
``pipeline/run_pipeline`` and ``src/pipeline/sideplot.py`` remains the sole
executable path until ``SIDEPLOT_MODE=agentic`` is explicitly set and a
foundation workflow is invoked through ``intelligence.workflows``.
"""

__all__ = ["mode"]
