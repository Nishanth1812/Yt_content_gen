"""Persistent ledger of every generated/scheduled/published title, premise, hook and asset.

One JSON file (``output/state/topic_ledger.json``, override with
``TOPIC_LEDGER_PATH``) so the generators can refuse a near-duplicate of anything
the channel already made. Similarity is Jaccard over normalised word shingles.

    from pipeline.topic_ledger import check, record, arm_labels
    verdict = check({"title": t, "premise": p, "hook": h})
    if not verdict.duplicate:
        record({"lane": "sideplot", "title": t, "premise": p, "hook": h,
                "assets": ["pexels:123"], "status": "generated",
                "arm_labels": arm_labels(title=t, hook=h, cover_layout="split", pacing="fast")})

shortcut: read-modify-write behind an atomic replace, no cross-process lock; two
runs recording at the same instant can lose one entry. Add run_lock if that matters.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from core.atomic_io import atomic_write_text

TEXT_FIELDS = ("title", "premise", "hook")
DEFAULT_THRESHOLD = 0.6
SHINGLE_SIZE = 2
_STOPWORDS = frozenset("a an the and or of to in on at is it this that for with you your".split())
_REPO_ROOT = Path(__file__).resolve().parents[2]


def default_path() -> Path:
    configured = os.environ.get("TOPIC_LEDGER_PATH", "").strip()
    return Path(configured) if configured else _REPO_ROOT / "output" / "state" / "topic_ledger.json"


def shingles(text: str, size: int = SHINGLE_SIZE) -> frozenset[str]:
    """Normalised word shingles; texts shorter than ``size`` words fall back to single words."""
    words = [w for w in re.findall(r"[a-z0-9]+", str(text or "").lower()) if w not in _STOPWORDS]
    if len(words) < size:
        return frozenset(words)
    return frozenset(" ".join(words[i:i + size]) for i in range(len(words) - size + 1))


def similarity(a: str, b: str) -> float:
    sa, sb = shingles(a), shingles(b)
    return len(sa & sb) / len(sa | sb) if sa and sb else 0.0


@dataclass
class LedgerCheck:
    duplicate: bool
    matches: list[dict[str, Any]] = field(default_factory=list)
    reused_assets: list[str] = field(default_factory=list)


class TopicLedger:
    def __init__(self, path: Path | str | None = None, threshold: float = DEFAULT_THRESHOLD) -> None:
        self.path = Path(path) if path else default_path()
        self.threshold = threshold

    def entries(self) -> list[dict[str, Any]]:
        """All entries; a missing or corrupt ledger reads as empty (never blocks generation)."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        items = data.get("entries") if isinstance(data, dict) else None
        return [e for e in items if isinstance(e, dict)] if isinstance(items, list) else []

    def check(self, candidate: Mapping[str, Any] | str, *, lane: str | None = None) -> LedgerCheck:
        """Compare title/premise/hook (and asset ids) of ``candidate`` with everything recorded."""
        if isinstance(candidate, str):
            candidate = {"title": candidate}
        result = LedgerCheck(False)
        assets = {str(a) for a in candidate.get("assets") or []}
        for entry in self.entries():
            if lane and entry.get("lane") not in (None, lane):
                continue
            for name in TEXT_FIELDS:
                new, old = candidate.get(name), entry.get(name)
                if new and old:
                    score = similarity(str(new), str(old))
                    if score >= self.threshold:
                        result.matches.append({"field": name, "similarity": round(score, 3),
                                               "entry_id": entry.get("id"), "against": str(old)})
            result.reused_assets += sorted(assets & {str(a) for a in entry.get("assets") or []})
        result.reused_assets = sorted(set(result.reused_assets))
        result.duplicate = bool(result.matches)
        return result

    def record(self, entry: Mapping[str, Any]) -> dict[str, Any]:
        """Append ``entry`` (or merge into the entry with the same ``id``); returns the stored entry."""
        stored = dict(entry)
        stored.setdefault("id", uuid.uuid4().hex[:12])
        stored.setdefault("status", "generated")
        stored["updated_at"] = datetime.now(timezone.utc).isoformat()
        stored.setdefault("created_at", stored["updated_at"])
        entries = self.entries()
        for i, old in enumerate(entries):
            if old.get("id") == stored["id"]:
                entries[i] = {**old, **stored, "created_at": old.get("created_at", stored["created_at"])}
                stored = entries[i]
                break
        else:
            entries.append(stored)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_text(self.path, json.dumps({"schema": "topic_ledger/v1", "entries": entries}, indent=2, ensure_ascii=False))
        return stored

    def recent(self, name: str, *, lane: str | None = None, limit: int = 40) -> list[str]:
        """Most recent non-empty values of one text field (``hook``, ``premise``, ...), oldest first."""
        rows = [e for e in self.entries() if e.get(name) and (not lane or e.get("lane") in (None, lane))]
        return [str(e[name]) for e in rows[-limit:]]


def check(candidate: Mapping[str, Any] | str, *, lane: str | None = None) -> LedgerCheck:
    return TopicLedger().check(candidate, lane=lane)


def record(entry: Mapping[str, Any]) -> dict[str, Any]:
    return TopicLedger().record(entry)


def recent(name: str, *, lane: str | None = None, limit: int = 40) -> list[str]:
    return TopicLedger().recent(name, lane=lane, limit=limit)


# --------------------------------------------------------------------------- experiment arms

def _text_style(text: str) -> str:
    t = str(text or "").strip()
    low = t.lower()
    if not t:
        return "none"
    if t.endswith("?"):
        return "question"
    if re.search(r"\d", t):
        return "number"
    if re.match(r"(watch|wait|look|listen|don't|do not|stop)\b", low):
        return "command"
    if re.search(r"\b(never|nobody|no one|wrong|secret|truth|lied)\b", low):
        return "claim"
    return "statement"


def arm_labels(*, title: str = "", hook: str = "", cover_layout: str = "", pacing: str = "") -> dict[str, str]:
    """Experiment arm labels: title pattern, hook style, cover layout, pacing preset."""
    return {
        "title_pattern": _text_style(title),
        "hook_style": _text_style(hook),
        "cover_layout": cover_layout or "unknown",
        "pacing_preset": pacing or "unknown",
    }


def stamp_arm_labels(metadata: dict[str, Any], **kwargs: str) -> dict[str, Any]:
    """Write ``arm_labels(**kwargs)`` onto run metadata under ``experiment_arms`` and return it."""
    metadata["experiment_arms"] = arm_labels(**kwargs)
    return metadata["experiment_arms"]
