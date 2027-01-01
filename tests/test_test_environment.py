from pathlib import Path

import pytest

pytest_plugins = ["pytester"]
ROOT = Path(__file__).resolve().parents[1]


def test_ci_fetches_fonts_and_reads_known_failures():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    known = ROOT / "tests" / "known_failures.txt"
    assert known.is_file()
    assert "tests/known_failures.txt" in workflow
    assert "scripts/fetch_fonts.py" in workflow
    assert "continue-on-error: true" in workflow
    # Font fetch must stay blocking so caption tests can run on a fresh checkout.
    fetch_block = workflow.split("scripts/fetch_fonts.py", 1)[1].split("- name:", 1)[0]
    assert "continue-on-error" not in fetch_block


def test_missing_ffmpeg_skips_marked_test(pytester):
    pytester.makeconftest((ROOT / "tests" / "conftest.py").read_text() + '\nshutil.which = lambda name: None\n')
    pytester.makepyfile('import pytest\n@pytest.mark.ffmpeg\ndef test_media():\n    assert False\n')
    result = pytester.runpytest_subprocess('-q', '-rs')
    result.assert_outcomes(skipped=1)
    result.stdout.fnmatch_lines(['*ffmpeg executable is not available on PATH*'])


def test_network_marker_is_deselected(pytester):
    pytester.makepyfile('import pytest\n@pytest.mark.network\ndef test_network():\n    assert False\ndef test_offline():\n    pass\n')
    result = pytester.runpytest_subprocess('-q', '-m', 'not ffmpeg and not windows and not network')
    result.assert_outcomes(passed=1, deselected=1)


def test_available_ffmpeg_and_unmarked_test_run(pytester):
    pytester.makeconftest((ROOT / "tests" / "conftest.py").read_text() + "\nshutil.which = lambda name: '/usr/bin/ffmpeg'\n")
    pytester.makepyfile("import pytest\n@pytest.mark.ffmpeg\ndef test_media(): pass\ndef test_plain(): pass\n")
    result = pytester.runpytest_subprocess('-q')
    result.assert_outcomes(passed=2)


def test_unmarked_test_runs_without_ffmpeg(pytester):
    pytester.makeconftest((ROOT / "tests" / "conftest.py").read_text() + "\nshutil.which = lambda name: None\n")
    pytester.makepyfile("def test_plain(): pass\n")
    result = pytester.runpytest_subprocess('-q')
    result.assert_outcomes(passed=1)


def test_startup_restores_absent_package_attribute(pytester):
    pytester.makepyfile(f"""
import sys
import importlib
import pytest
sys.path.insert(0, {str(ROOT)!r})
import pipeline
from tests.test_sideplot_startup import preserve_sideplot_attribute

def test_isolation():
    sys.modules.pop('pipeline.sideplot', None)
    if hasattr(pipeline, 'sideplot'):
        delattr(pipeline, 'sideplot')
    fixture = preserve_sideplot_attribute.__wrapped__()
    next(fixture)
    try:
        imported = importlib.import_module('pipeline.sideplot')
        assert imported is not None
        assert pipeline.sideplot is imported
    finally:
        try:
            next(fixture)
        except StopIteration:
            pass
    assert not hasattr(pipeline, 'sideplot')
    from pipeline import sideplot
    assert sideplot is importlib.import_module('pipeline.sideplot')
""")
    result = pytester.runpytest_subprocess('-q', '-k', 'test_isolation')
    result.assert_outcomes(passed=1)
