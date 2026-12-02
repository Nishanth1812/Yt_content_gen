import os
import signal
import sys
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Sequence

@dataclass
class RunResult:
    returncode: int
    stdout: str
    stderr_tail: str

class SubprocessTimeout(Exception):
    def __init__(self, label, timeout_s, stderr_tail=""):
        self.label, self.timeout_s = label, timeout_s
        self.stderr_tail = stderr_tail[-4000:]
        super().__init__(f'{label} timed out after {timeout_s}s: {self.stderr_tail}')

class SubprocessFailed(Exception):
    def __init__(self, label, returncode, stderr_tail):
        self.label, self.returncode, self.stderr_tail = label, returncode, stderr_tail
        super().__init__(f'{label} exited {returncode}: {stderr_tail}')

def _create_windows_job(p):
    # Windows-only APIs are loaded lazily; real Windows verification is owner-run.
    import ctypes
    from ctypes import wintypes
    class BasicLimits(ctypes.Structure):
        _fields_ = [('PerProcessUserTimeLimit', ctypes.c_longlong), ('PerJobUserTimeLimit', ctypes.c_longlong), ('LimitFlags', wintypes.DWORD), ('MinimumWorkingSetSize', ctypes.c_size_t), ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', wintypes.DWORD), ('Affinity', ctypes.c_size_t), ('PriorityClass', wintypes.DWORD), ('SchedulingClass', wintypes.DWORD)]
    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in ('ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount', 'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount')]
    class ExtendedLimits(ctypes.Structure):
        _fields_ = [('BasicLimitInformation', BasicLimits), ('IoInfo', IoCounters), ('ProcessMemoryLimit', ctypes.c_size_t), ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t), ('PeakJobMemoryUsed', ctypes.c_size_t)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job: raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(job, wintypes.HANDLE(p._handle)):
            raise ctypes.WinError(ctypes.get_last_error())
        return (kernel, job)
    except BaseException:
        kernel.CloseHandle(job)
        raise

def _close_windows_job(job):
    kernel, handle = job
    if not kernel.CloseHandle(handle): raise OSError('CloseHandle failed')

def _kill_tree_windows(p, job):
    if job is not None:
        kernel, handle = job
        if not kernel.TerminateJobObject(handle, 1): raise OSError('TerminateJobObject failed')
        _close_windows_job(job)
        return
    raise OSError('job unavailable')

def _fallback_windows(p):
    try:
        subprocess.run(['taskkill', '/F', '/T', '/PID', str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2, check=True)
    except Exception:
        pass
    if p.poll() is None:
        p.kill()

def _kill_tree(p, job=None):
    if sys.platform == 'win32':
        try: _kill_tree_windows(p, job)
        except Exception:
            try:
                if job is not None: _close_windows_job(job)
            except Exception: pass
            _fallback_windows(p)
    else:
        try: os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError: pass

def run_checked(cmd: Sequence[str], *, timeout_s: float, label: str, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> RunResult:
    start = time.monotonic()
    kwargs = {'start_new_session': True} if sys.platform != 'win32' else {'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
    p = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)
    job = None
    if sys.platform == 'win32':
        try: job = _create_windows_job(p)
        except Exception: pass
    out, err = [], []
    def read(pipe, target, tail=False):
        while True:
            chunk = pipe.read(4096)
            if not chunk: break
            target.append(chunk)
            if tail:
                target[:] = [b''.join(target)[-16000:]]
    threads = [threading.Thread(target=read, args=(p.stdout, out), daemon=True), threading.Thread(target=read, args=(p.stderr, err, True), daemon=True)]
    for t in threads: t.start()
    deadline = start + timeout_s
    try:
        p.wait(timeout=max(0, deadline-time.monotonic()))
        for t in threads: t.join(max(0, deadline-time.monotonic()))
        if any(t.is_alive() for t in threads): raise subprocess.TimeoutExpired(cmd, timeout_s)
    except subprocess.TimeoutExpired:
        _kill_tree(p, job)
        p.wait()
        for t in threads: t.join(timeout=1)
        raise SubprocessTimeout(label, timeout_s, b''.join(err).decode(errors='replace')[-4000:])
    if job is not None:
        try: _close_windows_job(job)
        except Exception: _fallback_windows(p)
    stdout = b''.join(out).decode(errors='replace')
    stderr = b''.join(err).decode(errors='replace')[-4000:]
    if p.returncode: raise SubprocessFailed(label, p.returncode, stderr)
    return RunResult(p.returncode, stdout, stderr)
