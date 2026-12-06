"""A lock that tells when a caller finds it held.

A test of two racing threads needs to know that the second one reached the
lock the first one holds. A fixed sleep only guesses it. This lock sets an
event at that point, then waits for the lock as ``threading.Lock`` does.
"""

from __future__ import annotations

import threading


class ObservedLock:
    def __init__(self, found_held: threading.Event) -> None:
        self._lock = threading.Lock()
        self._found_held = found_held

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if self._lock.acquire(blocking=False):
            return True
        self._found_held.set()
        return self._lock.acquire(blocking, timeout)

    def release(self) -> None:
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc_info) -> None:
        self.release()
