"""Single-collector file lock for multi-worker runs.

Only the worker holding this lock may run the collectors; other
workers serve read-only from SQLite (see main.lifespan). POSIX uses
fcntl.flock, Windows uses msvcrt byte-range locking; both are
non-blocking and released automatically if the holder process dies,
so a crashed collector does not wedge the lock file forever.
"""
import os
import time


class CollectorLock:
    def __init__(self, path):
        self.path = path
        self._fh = None

    def acquire(self, blocking=False, timeout=30.0):
        """True if this process holds the lock, False if another worker
        holds it (non-blocking) or the blocking wait timed out. Other
        OS errors propagate so callers can fail closed.
        """
        if self._fh is not None:
            return True
        deadline = time.time() + timeout
        while True:
            if self._try_acquire():
                return True
            if not blocking or time.time() >= deadline:
                return False
            time.sleep(0.2)

    def _try_acquire(self):
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        fh = open(self.path, "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                fh.seek(0)
                if fh.read(1) == b"":
                    fh.write(b"0")
                    fh.flush()
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self):
        if self._fh is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self._fh.seek(0)
                msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            self._fh.close()
            self._fh = None

    @property
    def held(self):
        return self._fh is not None
