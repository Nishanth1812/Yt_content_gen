import sys
import pytest
from core.subprocess_runner import run_checked, SubprocessFailed, SubprocessTimeout

def test_success():
    assert run_checked([sys.executable, '-c', 'print(42)'], timeout_s=2, label='ok').stdout.strip() == '42'

def test_failure():
    with pytest.raises(SubprocessFailed) as exc:
        run_checked([sys.executable, '-c', 'import sys; sys.stderr.write("x"*5000); sys.exit(3)'], timeout_s=2, label='bad')
    assert exc.value.returncode == 3 and len(exc.value.stderr_tail) == 4000

def test_timeout():
    with pytest.raises(SubprocessTimeout):
        run_checked([sys.executable, '-c', 'import time; time.sleep(10)'], timeout_s=.2, label='slow')

def test_windows_tree_command(monkeypatch):
    # Real Windows process-tree behavior must be verified on Windows.
    import core.subprocess_runner as runner
    calls = []
    class Proc:
        pid = 123
        def poll(self): return None
        def kill(self): calls.append(('kill',))
    monkeypatch.setattr(runner.sys, 'platform', 'win32')
    monkeypatch.setattr(runner.subprocess, 'run', lambda cmd, **kw: calls.append((cmd, kw)))
    runner._kill_tree(Proc())
    assert calls[0][0] == ['taskkill', '/F', '/T', '/PID', '123']
    assert calls[0][1]['timeout'] == 2
    assert calls[1] == ('kill',)

@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX process groups required')
def test_descendant_holding_pipes_is_killed(tmp_path):
    import os
    import time
    pidfile = tmp_path / 'pids'
    code = """import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
with open(sys.argv[1], 'w') as f: f.write(str(os.getpid()) + ' ' + str(child.pid))
time.sleep(60)
"""
    start = time.monotonic()
    with pytest.raises(SubprocessTimeout):
        run_checked([sys.executable, '-c', code, str(pidfile)], timeout_s=1, label='tree')
    assert time.monotonic() - start < 3
    pids = [int(x) for x in pidfile.read_text().split()]
    assert len(pids) == 2
    for pid in pids:
        deadline = time.monotonic() + 2
        while True:
            try: os.kill(pid, 0)
            except ProcessLookupError: break
            # Orphans can remain zombies when container PID 1 does not reap them.
            stat = f'/proc/{pid}/stat'
            if os.path.exists(stat) and open(stat).read().split()[2] == 'Z': break
            if time.monotonic() >= deadline: pytest.fail(f'process {pid} still alive')
            time.sleep(.05)


def test_windows_job_and_fallback_order(monkeypatch):
    import core.subprocess_runner as runner
    events = []
    monkeypatch.setattr(runner.sys, 'platform', 'win32')
    monkeypatch.setattr(runner, '_kill_tree_windows', lambda p, job: events.append(('job', job)))
    monkeypatch.setattr(runner, '_fallback_windows', lambda p: events.append(('fallback', p)))
    runner._kill_tree('process', 'handle')
    assert events == [('job', 'handle')]
    events.clear()
    def fail(p, job):
        events.append(('job', job))
        raise OSError('failed')
    monkeypatch.setattr(runner, '_kill_tree_windows', fail)
    monkeypatch.setattr(runner, '_close_windows_job', lambda job: events.append(('close', job)))
    runner._kill_tree('process', 'handle')
    assert events == [('job', 'handle'), ('close', 'handle'), ('fallback', 'process')]

@pytest.mark.windows
@pytest.mark.skipif(sys.platform != 'win32', reason='requires Windows job objects')
def test_windows_child_and_grandchild_terminated(tmp_path):
    # Owner runs this on Windows to verify real job-object behavior.
    import os
    import time
    import ctypes
    from ctypes import wintypes
    pidfile = tmp_path / 'pids'
    code = """import os, subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
with open(sys.argv[1], 'w') as f: f.write(str(os.getpid()) + ' ' + str(child.pid))
time.sleep(60)
"""
    with pytest.raises(SubprocessTimeout):
        run_checked([sys.executable, '-c', code, str(pidfile)], timeout_s=2, label='windows tree')
    pids = [int(x) for x in pidfile.read_text().split()]
    assert len(pids) == 2
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    for pid in pids:
        handle = kernel.OpenProcess(0x100000, False, pid)
        if handle:
            try: assert kernel.WaitForSingleObject(handle, 3000) == 0
            finally: kernel.CloseHandle(handle)


def test_timeout_preserves_stderr_tail():
    code = 'import sys,time; sys.stderr.write("x"*5000 + " diagnostic"); sys.stderr.flush(); time.sleep(10)'
    with pytest.raises(SubprocessTimeout) as exc:
        run_checked([sys.executable, '-c', code], timeout_s=.3, label='slow stderr')
    assert len(exc.value.stderr_tail) == 4000
    assert exc.value.stderr_tail.endswith(' diagnostic')
