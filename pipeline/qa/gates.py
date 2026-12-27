import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Sequence
from core.atomic_io import atomic_write_json

class Status(str, Enum):
    PASS = 'PASS'
    WARN = 'WARN'
    FAIL = 'FAIL'
    ERROR = 'ERROR'

@dataclass(frozen=True)
class GateResult:
    gate_id: str
    status: Status
    message: str
    evidence: dict[str, Any]
    blocks_publish: bool

@dataclass
class QaReport:
    run_id: str
    lane: str
    results: list[GateResult]
    generated_at: str

    @property
    def blocks_publish(self):
        return not self.results or any(r.status == Status.ERROR or (r.status == Status.FAIL and r.blocks_publish) for r in self.results)

    def to_dict(self):
        return asdict(self)

    def write(self, path: Path) -> None:
        atomic_write_json(path, self.to_dict())

    @classmethod
    def load(cls, path: Path) -> 'QaReport':
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        if not isinstance(data, dict) or not all(isinstance(data.get(k), str) for k in ('run_id', 'lane', 'generated_at')) or not isinstance(data.get('results'), list):
            raise ValueError('invalid report')
        results = []
        for item in data['results']:
            if not isinstance(item, dict) or not isinstance(item.get('gate_id'), str) or not isinstance(item.get('message'), str) or not isinstance(item.get('evidence'), dict) or not isinstance(item.get('blocks_publish'), bool):
                raise ValueError('invalid gate result')
            results.append(GateResult(item['gate_id'], Status(item['status']), item['message'], item['evidence'], item['blocks_publish']))
        return cls(data['run_id'], data['lane'], results, data['generated_at'])

@dataclass
class GateContext:
    run_id: str
    lane: str
    run_dir: Path
    video_path: Path | None
    extra: dict[str, Any]

Gate = Callable[[GateContext], GateResult]

def run_gates(gates: Sequence[tuple[str, Gate]], ctx: GateContext) -> QaReport:
    results = []
    for gate_id, gate in gates:
        try: results.append(gate(ctx))
        except Exception as exc:
            results.append(GateResult(gate_id, Status.ERROR, str(exc), {'exception': f'{type(exc).__name__}: {exc}'}, True))
    return QaReport(ctx.run_id, ctx.lane, results, datetime.now(timezone.utc).isoformat())

def finalize_qa_report(report: QaReport, run_dir: Path) -> Path:
    path = Path(run_dir) / 'qa_report.json'
    report.write(path)
    return path

class PublishBlocked(Exception):
    pass

def require_publishable(run_dir: Path) -> QaReport:
    try:
        report = QaReport.load(Path(run_dir) / 'qa_report.json')
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise PublishBlocked('QA report missing or invalid') from exc
    if report.blocks_publish: raise PublishBlocked('QA report blocks publishing')
    return report


def p4_story_gates() -> list[tuple[str, Gate]]:
    """Return the P4 factual-claims and opening-timing publication gates."""
    from pipeline.claims import claims_gate
    from pipeline.story_timing_gate import first_two_seconds_gate

    return [('claims', claims_gate), ('story_timing', first_two_seconds_gate)]


#: Gates that block publish both when they FAIL and when their input is missing.
HARD_BLOCKERS: frozenset[str] = frozenset({
    "sync.hook_timing", "captions.hook_present", "policy.rights",
    "video.black_frames", "video.final_black", "video.frozen_frames",
    "video.hook_motion", "captions.safe_area",
})


def hard_gates_enabled() -> bool:
    """Hard-blocker defaults are ON; set ``QA_ALLOW_SOFT_GATES=1`` to restore the old advisory behaviour.

    The opt-out is read per call, so one shell can relax a single re-QA without code changes.
    """
    return os.environ.get("QA_ALLOW_SOFT_GATES", "").strip().lower() not in {"1", "true", "yes", "on"}


def gates_for_lane(lane: str) -> list[tuple[str, Gate]]:
    """The shared publish gates for ``lane`` (sideplot, fruit): production QA, lane-neutral content QA, then the P4 story gates.

    Lane-specific gates (render, deliverables, ...) stay with the lane runner and are added to this list.
    ``QA_ALLOW_SOFT_GATES=1`` drops the P4 story gates together with the hard-blocker defaults.
    """
    if str(lane).strip().lower() not in {"sideplot", "fruit"}:
        raise ValueError(f"unknown QA lane: {lane!r}")
    from pipeline.content_qa import content_gate
    from pipeline.qa.production_qa import production_gate

    gates: list[tuple[str, Gate]] = [("production", production_gate), ("content", content_gate)]
    if hard_gates_enabled():
        gates += p4_story_gates()
    return gates
