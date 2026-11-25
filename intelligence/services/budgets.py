"""Shared per-production accounting; tool-call ceilings are not cost ceilings."""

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


class BudgetController:
    """Thread-safe accounting shared by every step of one production."""

    def __init__(self, budget: Budget | None = None) -> None:
        self.budget = budget or Budget()
        self._lock = threading.Lock()
        self._tool_calls = 0
        self._elapsed = 0.0
        self._charges = 0
        self._failures = 0

    def charge(
        self,
        agent_id: str,
        *,
        tool_calls: int = 0,
        elapsed_seconds: float = 0.0,
        failed: bool = False,
    ) -> None:
        with self._lock:
            if self._tool_calls + tool_calls > self.budget.max_tool_calls:
                raise BudgetExceeded(f"tool-call ceiling exceeded by {agent_id}")
            if self._elapsed + elapsed_seconds > self.budget.max_elapsed_seconds:
                raise BudgetExceeded(f"deadline exceeded by {agent_id}")
            if self._charges + 1 > self.budget.max_charges:
                raise BudgetExceeded(f"charge ceiling exceeded by {agent_id}")
            self._tool_calls += tool_calls
            self._elapsed += elapsed_seconds
            self._charges += 1
            self._failures += int(failed)

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "tool_calls": self._tool_calls,
                "elapsed_seconds": round(self._elapsed, 3),
                "charges": self._charges,
                "failures": self._failures,
            }
