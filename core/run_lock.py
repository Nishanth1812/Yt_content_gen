"""Crash-released, nonblocking exclusive ownership of a run directory."""
from __future__ import annotations

from contextlib import contextmanager
import errno
import os
from pathlib import Path


class RunLocked(RuntimeError):
    """Another process owns the run directory."""


@contextmanager
def run_lock(run_dir: Path):
    """Hold an OS lock for the whole attempt; the PID is diagnostic only."""
    path = Path(run_dir) / '.run.lock'
    with path.open('a+b') as handle:
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            holder = ''
            if os.name != 'nt':
                try:
                    handle.seek(0)
                    holder = handle.read(64).decode('ascii', errors='replace').strip()
                except OSError:
                    pass  # The PID is diagnostic; lock contention is the real error.
            raise RunLocked(f"Run is locked by another attempt (PID {holder or 'unknown'}): {run_dir}") from error
        try:
            handle.seek(0)
            handle.truncate()
            handle.write(str(os.getpid()).encode('ascii'))
            handle.flush()
            yield
        finally:
            if os.name == 'nt':
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
