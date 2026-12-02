import os
import subprocess
import sys

import pytest


def test_lock_excludes_other_process_and_releases_after_kill(tmp_path):
    from core.run_lock import RunLocked, run_lock
    script = ('from pathlib import Path; from core.run_lock import run_lock; '
              'import sys,time; '
              'lock=run_lock(Path(sys.argv[1])); lock.__enter__(); '
              'print("ready", flush=True); time.sleep(60)')
    proc = subprocess.Popen([sys.executable, '-c', script, str(tmp_path)], stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == 'ready'
        with pytest.raises(RunLocked, match='locked'):
            with run_lock(tmp_path):
                pass
    finally:
        proc.kill()
        proc.wait(timeout=10)
    with run_lock(tmp_path):
        assert (tmp_path / '.run.lock').read_text().strip() == str(os.getpid())


def test_lock_diagnostic_read_failure_reports_unknown_pid(tmp_path, monkeypatch):
    from pathlib import Path
    from core.run_lock import RunLocked, run_lock
    original_open = Path.open

    class UnreadableDiagnostic:
        def __init__(self, handle):
            self.handle = handle
        def __enter__(self):
            return self
        def __exit__(self, *args):
            self.handle.close()
        def fileno(self):
            return self.handle.fileno()
        def seek(self, *args):
            return self.handle.seek(*args)
        def read(self, *args):
            raise OSError('locked region cannot be read')

    with run_lock(tmp_path):
        def open_unreadable(path, *args, **kwargs):
            return UnreadableDiagnostic(original_open(path, *args, **kwargs))
        monkeypatch.setattr(Path, 'open', open_unreadable)
        with pytest.raises(RunLocked, match='locked.*PID unknown'):
            with run_lock(tmp_path):
                pass
