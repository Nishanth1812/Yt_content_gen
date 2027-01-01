"""Concurrency-safe daily AI spend ledger.

The on-disk contract stays ``{"day": "YYYY-MM-DD", "usd": <float>}``. Optional
``reserved`` / ``holds`` fields track in-flight paid-call estimates and are
ignored by older readers. Missing files mean zero spend. Unreadable or corrupt
files fail closed so a damaged ledger cannot reopen paid routes.
"""

from __future__ import annotations

import json
import math
import os
import uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Any, Iterator

from filelock import FileLock, Timeout

from core.atomic_io import atomic_write_json

DEFAULT_ESTIMATE_USD = 0.05
DEFAULT_LOCK_TIMEOUT_SECONDS = 30.0
_UNSAFE = False


class SpendLedgerError(RuntimeError):
    """The spend ledger cannot be trusted for paid-route accounting."""


def spend_file() -> Path:
    return Path(os.getenv("AI_SPEND_FILE") or Path.home() / ".yt_ai_spend.json")


def _lock_path(path: Path) -> Path:
    return Path(str(path) + ".lock")


def _env_number(name: str, default: float) -> float:
    try:
        raw = os.getenv(name, "")
        return float(raw) if raw else default
    except ValueError:
        return default


def daily_cap_usd() -> float:
    cap = _env_number("AI_DAILY_SPEND_CAP_USD", 0.0)
    return cap if math.isfinite(cap) and cap > 0 else 0.0


def cap_enabled() -> bool:
    return daily_cap_usd() > 0


def call_estimate_usd() -> float:
    estimate = _env_number("AI_SPEND_ESTIMATE_USD", DEFAULT_ESTIMATE_USD)
    if not math.isfinite(estimate) or estimate <= 0:
        return DEFAULT_ESTIMATE_USD
    return estimate


def mark_ledger_unsafe() -> None:
    global _UNSAFE
    _UNSAFE = True


def ledger_unsafe() -> bool:
    return _UNSAFE


def reset_ledger_unsafe_for_tests() -> None:
    global _UNSAFE
    _UNSAFE = False


def _today() -> str:
    return date.today().isoformat()


def _finite_non_negative(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _empty_state() -> dict[str, Any]:
    return {"day": _today(), "usd": 0.0, "reserved": 0.0, "holds": {}}


def _parse_state(raw: str) -> dict[str, Any]:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as error:
        raise SpendLedgerError("AI spend ledger is not valid JSON") from error
    if not isinstance(data, dict):
        raise SpendLedgerError("AI spend ledger is not an object")
    day = data.get("day")
    usd = _finite_non_negative(data.get("usd", 0.0))
    if not isinstance(day, str) or usd is None:
        raise SpendLedgerError("AI spend ledger is missing a valid day or usd total")
    reserved = _finite_non_negative(data.get("reserved", 0.0))
    if reserved is None:
        raise SpendLedgerError("AI spend ledger has an invalid reserved total")
    holds_raw = data.get("holds") or {}
    if not isinstance(holds_raw, dict):
        raise SpendLedgerError("AI spend ledger has invalid holds")
    holds: dict[str, float] = {}
    for key, value in holds_raw.items():
        amount = _finite_non_negative(value)
        if not isinstance(key, str) or amount is None:
            raise SpendLedgerError("AI spend ledger has an invalid hold")
        holds[key] = amount
    if day != _today():
        return _empty_state()
    return {"day": day, "usd": usd, "reserved": reserved, "holds": holds}


def _read_state(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _empty_state()
    except OSError as error:
        raise SpendLedgerError(f"AI spend ledger cannot be read: {error}") from error
    if not raw.strip():
        raise SpendLedgerError("AI spend ledger is empty")
    return _parse_state(raw)


def _write_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "day": state["day"],
        "usd": round(float(state["usd"]), 10),
        "reserved": round(float(state["reserved"]), 10),
        "holds": {key: round(float(value), 10) for key, value in state["holds"].items()},
    }
    try:
        atomic_write_json(path, payload)
    except OSError as error:
        mark_ledger_unsafe()
        raise SpendLedgerError(f"AI spend ledger cannot be written: {error}") from error


@contextmanager
def _locked_state() -> Iterator[tuple[Path, dict[str, Any]]]:
    path = spend_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    timeout = _env_number("AI_SPEND_LOCK_TIMEOUT_SECONDS", DEFAULT_LOCK_TIMEOUT_SECONDS)
    if not math.isfinite(timeout) or timeout <= 0:
        timeout = DEFAULT_LOCK_TIMEOUT_SECONDS
    lock = FileLock(str(_lock_path(path)), timeout=timeout)
    try:
        lock.acquire()
    except Timeout as error:
        raise SpendLedgerError("AI spend ledger lock timed out") from error
    try:
        yield path, _read_state(path)
    finally:
        lock.release()


def _committed(state: dict[str, Any]) -> float:
    return float(state["usd"]) + float(state["reserved"])


def spent_today() -> float:
    if ledger_unsafe():
        raise SpendLedgerError("AI spend ledger is unsafe after a write failure")
    with _locked_state() as (_path, state):
        return _committed(state)


def cap_reached() -> bool:
    cap = daily_cap_usd()
    if cap <= 0:
        return False
    if ledger_unsafe():
        return True
    try:
        return spent_today() >= cap
    except SpendLedgerError:
        return True


def paid_routes_allowed() -> bool:
    """Paid routes need a configured cap to be off, or a trusted ledger under it."""
    if not cap_enabled():
        return True
    return not cap_reached()


def record_cost(cost: float) -> None:
    amount = _finite_non_negative(cost)
    if amount is None:
        raise SpendLedgerError("AI spend cost is not a finite non-negative number")
    if amount == 0:
        return
    with _locked_state() as (path, state):
        state["usd"] = float(state["usd"]) + amount
        _write_state(path, state)


def record_usage(data: dict[str, Any]) -> None:
    usage = data.get("usage") if isinstance(data, dict) else None
    cost = 0.0
    if isinstance(usage, dict) and usage.get("cost") is not None:
        parsed = _finite_non_negative(usage.get("cost"))
        if parsed is None:
            raise SpendLedgerError("AI usage cost is not a finite non-negative number")
        cost = parsed
    record_cost(cost)


def reserve_estimate() -> str | None:
    """Reserve the configured estimate before a paid request.

    Returns a hold id when a cap is enabled, otherwise ``None``.
    """
    if not cap_enabled():
        return None
    if ledger_unsafe():
        raise SpendLedgerError("AI spend ledger is unsafe after a write failure")
    estimate = call_estimate_usd()
    cap = daily_cap_usd()
    with _locked_state() as (path, state):
        if _committed(state) + estimate > cap + 1e-12:
            raise SpendLedgerError("Daily AI spend cap reached; paid routes refused")
        hold_id = uuid.uuid4().hex
        state["holds"][hold_id] = estimate
        state["reserved"] = float(state["reserved"]) + estimate
        _write_state(path, state)
        return hold_id


def _usage_cost(data: dict[str, Any] | None) -> float | None:
    if not isinstance(data, dict):
        return None
    usage = data.get("usage")
    if not isinstance(usage, dict) or usage.get("cost") is None:
        return None
    return _finite_non_negative(usage.get("cost"))


def reconcile_hold(
    hold_id: str | None,
    data: dict[str, Any] | None = None,
    *,
    missing_usage: str = "estimate",
) -> None:
    """Replace a reservation with actual usage, or keep the estimate if missing.

    ``missing_usage``:
    - ``estimate``: commit the reserved estimate (successful unmetered paid call)
    - ``release``: drop the reservation (request failed before a billable result)
    - ``keep``: leave the reservation in place (timeout / unknown billing)
    """
    if not hold_id:
        if cap_enabled() and data is not None:
            actual = _usage_cost(data)
            if actual:
                record_cost(actual)
        return
    actual = _usage_cost(data)
    with _locked_state() as (path, state):
        reserved_amount = state["holds"].pop(hold_id, None)
        if reserved_amount is None:
            if actual:
                state["usd"] = float(state["usd"]) + actual
                _write_state(path, state)
            return
        state["reserved"] = max(0.0, float(state["reserved"]) - float(reserved_amount))
        if actual is not None:
            state["usd"] = float(state["usd"]) + actual
        elif missing_usage == "estimate":
            state["usd"] = float(state["usd"]) + float(reserved_amount)
        elif missing_usage == "keep":
            state["holds"][hold_id] = reserved_amount
            state["reserved"] = float(state["reserved"]) + float(reserved_amount)
        _write_state(path, state)
