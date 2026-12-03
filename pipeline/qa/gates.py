import json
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
