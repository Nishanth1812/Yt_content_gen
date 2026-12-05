import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/smoke_media.py'

@pytest.mark.ffmpeg
def test_smoke_media(tmp_path):
    env = {**os.environ, 'TMPDIR': str(tmp_path)}
    result = subprocess.run([sys.executable, str(SCRIPT)], check=True, capture_output=True, text=True, env=env)
    assert 'Video smoke passed:' in result.stdout
    assert not list(tmp_path.iterdir())

def test_output_dir_option_is_not_supported(tmp_path):
    result = subprocess.run([sys.executable, str(SCRIPT), '--output-dir', str(tmp_path)], capture_output=True, text=True)
    assert result.returncode == 2
    assert 'unrecognized arguments' in result.stderr
    assert not list(tmp_path.iterdir())

def test_windows_baseline_pending():
    assert 'Windows owner baseline: PENDING' in (ROOT / 'docs/V2_BASELINE_RESULTS.md').read_text()
