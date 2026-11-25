"""Shared per-production accounting; tool-call ceilings are not cost ceilings.

The tool-call ceiling is charged from the tool executions Agno reports for a
completed (or failed) run, so it refuses the *next* reservation instead of
pretending to cancel a call already in flight. Agno's per-agent
``tool_call_limit`` bounds the in-flight call; ``max_elapsed_seconds`` is checked
before each reservation and the per-agent deadline is enforced on the provider
transport.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass


@dataclass(frozen=True)
class Budget:
    max_tool_calls: int = 48
    max_elapsed_seconds: float = 900.0
    max_charges: int = 200


class BudgetExceeded(RuntimeError):
    """A run exceeded a hard, shared ceiling."""


@dataclass(frozen=True)
class Reservation:
    """One reserved model call. Recording it twice must not double-charge."""

    agent_id: str
    index: int


class BudgetController:
    """Thread-safe accounting shared by every step of one production."""

    def __init__(self, budget: Budget | None = None) -> None:
        self.budget = budget or Budget()
        self._lock = threading.Lock()
        self._tool_calls = 0
        self._elapsed = 0.0
        self._charges = 0
        self._failures = 0

    def reserve(self, agent_id: str) -> Reservation:
        """Atomically reserve one model call *before* invoking the agent."""
        with self._lock:
            if self._charges + 1 > self.budget.max_charges:
                raise BudgetExceeded(f"charge ceiling exceeded by {agent_id}")
            self._check(agent_id)
            self._charges += 1
            return Reservation(agent_id, self._charges)

    def record(
        self,
        reservation: Reservation,
        *,
        tool_calls: int = 0,
        elapsed_seconds: float = 0.0,
        failed: bool = False,
    ) -> None:
        """Finalize a reserved call. Never raises: bookkeeping must survive."""
        with self._lock:
            self._tool_calls += max(0, tool_calls)
            self._elapsed += max(0.0, elapsed_seconds)
            self._failures += int(failed)

    def charge(
        self,
        agent_id: str,
        *,
        tool_calls: int = 0,
        elapsed_seconds: float = 0.0,
        failed: bool = False,
    ) -> None:
        """Direct accounting for callers outside the workflow."""
        with self._lock:
            if self._tool_calls + tool_calls > self.budget.max_tool_calls:
                raise BudgetExceeded(f"tool-call ceiling exceeded by {agent_id}")
            self._check(agent_id, extra_elapsed=elapsed_seconds)
            if self._charges + 1 > self.budget.max_charges:
                raise BudgetExceeded(f"charge ceiling exceeded by {agent_id}")
            self._tool_calls += tool_calls
            self._elapsed += elapsed_seconds
            self._charges += 1
            self._failures += int(failed)

    def _check(self, agent_id: str, *, extra_elapsed: float = 0.0) -> None:
        """Called with the lock held."""
        if self._tool_calls > self.budget.max_tool_calls:
            raise BudgetExceeded(f"tool-call ceiling exceeded by {agent_id}")
        if self._elapsed + extra_elapsed > self.budget.max_elapsed_seconds:
            raise BudgetExceeded(f"deadline exceeded by {agent_id}")

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "tool_calls": self._tool_calls,
                "elapsed_seconds": round(self._elapsed, 3),
                "charges": self._charges,
                "failures": self._failures,
                "budget": {
                    "max_tool_calls": self.budget.max_tool_calls,
                    "max_elapsed_seconds": self.budget.max_elapsed_seconds,
                    "max_charges": self.budget.max_charges,
                },
            }

    @classmethod
    def from_snapshot(
        cls, snapshot: dict | None, budget: Budget | None = None
    ) -> BudgetController:
        """Rebuild accounting (including the ceiling) from a checkpoint."""
        if not isinstance(snapshot, dict):
            return cls(budget)
        saved_budget = snapshot.get("budget")
        if budget is None and isinstance(saved_budget, dict):
            try:
                budget = Budget(
                    max_tool_calls=int(saved_budget["max_tool_calls"]),
                    max_elapsed_seconds=float(saved_budget["max_elapsed_seconds"]),
                    max_charges=int(saved_budget["max_charges"]),
                )
            except (KeyError, TypeError, ValueError):
                budget = None
        controller = cls(budget)
        controller._tool_calls = int(snapshot.get("tool_calls", 0))
        controller._elapsed = float(snapshot.get("elapsed_seconds", 0.0))
        controller._charges = int(snapshot.get("charges", 0))
        controller._failures = int(snapshot.get("failures", 0))
        return controller
