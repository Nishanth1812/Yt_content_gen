from pathlib import Path

import pytest

pytest_plugins = ["pytester"]
ROOT = Path(__file__).resolve().parents[1]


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
from tests.test_sideplot_startup import test_startup_displays_export_roots, preserve_sideplot_attribute

def test_isolation(tmp_path, capsys):
    sys.modules.pop('pipeline.sideplot', None)
    if hasattr(pipeline, 'sideplot'):
        delattr(pipeline, 'sideplot')
    with pytest.MonkeyPatch.context() as mp:
        fixture = preserve_sideplot_attribute.__wrapped__()
        next(fixture)
        try:
            test_startup_displays_export_roots(mp, tmp_path, capsys, False, None)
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
