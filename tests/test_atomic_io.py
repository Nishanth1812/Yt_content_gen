import json
import pytest
from core.atomic_io import atomic_write_json

def test_replace(tmp_path):
    p = tmp_path / 'x.json'
    p.write_text('{}')
    atomic_write_json(p, {'x': 1})
    assert json.loads(p.read_text()) == {'x': 1}

def test_failure_preserves(tmp_path, monkeypatch):
    p = tmp_path / 'x.json'
    p.write_text('{}')
    def fail(*args): raise OSError('failure')
    monkeypatch.setattr('core.atomic_io.os.replace', fail)
    with pytest.raises(OSError): atomic_write_json(p, {'x': 1})
    assert json.loads(p.read_text()) == {}
    assert list(tmp_path.iterdir()) == [p]
