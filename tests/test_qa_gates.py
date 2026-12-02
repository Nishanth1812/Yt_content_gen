import pytest
from pipeline.qa.gates import *

def result(status, block=False): return GateResult('g', status, 'msg', {}, block)
def report(results): return QaReport('r', 'lane', results, 'now')
def test_blocking():
    assert report([]).blocks_publish
    assert report([result(Status.ERROR)]).blocks_publish
    assert report([result(Status.FAIL, True)]).blocks_publish
    assert not report([result(Status.WARN, True), result(Status.PASS, True)]).blocks_publish

def test_raised(tmp_path):
    def boom(ctx): raise ValueError('broken')
    r = run_gates([('g', boom)], GateContext('r', 'l', tmp_path, None, {}))
    assert r.blocks_publish and 'ValueError' in str(r.results[0].evidence)

def test_publish(tmp_path):
    with pytest.raises(PublishBlocked): require_publishable(tmp_path)
    (tmp_path / 'qa_report.json').write_text('{')
    with pytest.raises(PublishBlocked): require_publishable(tmp_path)
    r = report([result(Status.PASS)])
    assert finalize_qa_report(r, tmp_path) == tmp_path / 'qa_report.json'
    assert require_publishable(tmp_path) == r

def test_serialization_and_stale_report(tmp_path):
    p = tmp_path / 'qa_report.json'
    p.write_text('{"old": true}')
    with pytest.raises(TypeError):
        report([GateResult('g', Status.PASS, '', {'bad': object()}, False)]).write(p)
    assert p.read_text() == '{"old": true}'

def test_missing_fields(tmp_path):
    p = tmp_path / 'qa_report.json'
    p.write_text('{"run_id":"r","lane":"l","generated_at":"now","results":[{}]}')
    with pytest.raises(PublishBlocked): require_publishable(tmp_path)

def test_status_and_timestamp(tmp_path):
    import json
    from datetime import datetime, timezone
    ctx = GateContext('r', 'l', tmp_path, None, {})
    r = run_gates([('g', lambda c: result(Status.PASS))], ctx)
    assert datetime.fromisoformat(r.generated_at).utcoffset() == timezone.utc.utcoffset(None)
    finalize_qa_report(r, tmp_path)
    assert json.loads((tmp_path / 'qa_report.json').read_text())['results'][0]['status'] == 'PASS'

def test_keyboard_interrupt(tmp_path):
    def interrupt(ctx): raise KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt):
        run_gates([('g', interrupt)], GateContext('r', 'l', tmp_path, None, {}))
