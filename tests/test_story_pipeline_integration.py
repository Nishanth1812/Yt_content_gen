import pytest
import ast
from pathlib import Path


def _gate_ids(source_path, call_name="run_gates"):
    tree = ast.parse(Path(source_path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == call_name:
            if node.args and isinstance(node.args[0], ast.List):
                ids = [
                    elt.elts[0].value
                    for elt in node.args[0].elts
                    if isinstance(elt, ast.Tuple) and isinstance(elt.elts[0], ast.Constant)
                ]
                for elt in node.args[0].elts:
                    if isinstance(elt, ast.Starred) and isinstance(elt.value, ast.Call):
                        if isinstance(elt.value.func, ast.Name) and elt.value.func.id == "p4_story_gates":
                            ids.extend(("claims", "story_timing"))
                return ids
    return []


@pytest.mark.xfail(strict=True, reason="P4 story gates are not wired into Sideplot QA: no claim-ledger or timed-opening evidence is produced yet, so wiring them blocks every run")
def test_sideplot_gate_list_includes_p4_gates():
    ids = _gate_ids("src/pipeline/sideplot_runner.py")
    assert "claims" in ids
    assert "story_timing" in ids


def test_other_lanes_unchanged():
    for source_path in ("run_pipeline.py", "src/pipeline/brief_runner.py"):
        ids = _gate_ids(source_path)
        assert "claims" not in ids
        assert "story_timing" not in ids


def test_changed_script_changes_metadata_fingerprint():
    from pipeline.metadata_generator import metadata_inputs_fingerprint

    base = {"script": "An apple lifts weights.", "title": "Apple Gym"}
    changed = {"script": "An apple runs a marathon.", "title": "Apple Gym"}
    assert metadata_inputs_fingerprint(base) != metadata_inputs_fingerprint(changed)
