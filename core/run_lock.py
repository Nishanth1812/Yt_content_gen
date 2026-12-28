"""Crash-released, nonblocking exclusive ownership of a run directory."""
from __future__ import annotations

from contextlib import contextmanager
import errno
import os
from pathlib import Path

_NT_LOCK_OFFSET = 1 << 20


def _lock_nt(handle, grace_seconds: float = 1.0) -> None:
    """Nonblocking byte-range lock; retries briefly because Windows frees a killed process's locks a beat after it exits."""
    import msvcrt
    import time
    deadline = time.monotonic() + grace_seconds
    while True:
        handle.seek(_NT_LOCK_OFFSET)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.05)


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
                _lock_nt(handle)  # lock past the PID text so readers can still read it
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
                handle.seek(_NT_LOCK_OFFSET)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


class GlobalLockHeld(RuntimeError):
    """Another live process owns the global single-flight lock."""


@contextmanager
def global_lock(path: Path, *, stale_after_seconds: float = 6 * 3600):
    """Cross-process single-flight lock that survives crashes.

    An OS lock on ``path`` is the real exclusion (released by the kernel when a
    process dies, so a crash never wedges the next run). The file also records
    PID and start time; a holder older than ``stale_after_seconds`` is reported
    in the error so the operator can see a hung run, never stolen silently.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as handle:
        try:
            if os.name == 'nt':
                import msvcrt
                _lock_nt(handle)  # lock past the text so the holder info stays readable
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            info = ''
            try:
                info = path.read_text(encoding='ascii', errors='replace').strip()
            except OSError:
                pass
            stale = ''
            try:
                started = float(info.split()[1])
                import time
                if time.time() - started > stale_after_seconds:
                    stale = ' (holder exceeds the stale threshold; investigate a hung run)'
            except (IndexError, ValueError):
                pass
            raise GlobalLockHeld(f"global lock held by '{info or 'unknown'}'{stale}: {path}") from error
        try:
            import time
            handle.seek(0)
            handle.truncate()
            handle.write(f'{os.getpid()} {time.time():.0f}'.encode('ascii'))
            handle.flush()
            yield
        finally:
            if os.name == 'nt':
                handle.seek(_NT_LOCK_OFFSET)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
