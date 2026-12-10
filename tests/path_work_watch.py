"""Watch where a request runs its blocking path calls.

``realpath``, ``isfile`` and ``isdir`` must run in a worker thread: an
``asyncio.to_thread`` worker or a ``DIRECTORY_WAITS`` worker. Never on the event
loop, never on asgiref's shared thread (``sync_to_async``).
"""

from __future__ import annotations

import asyncio
import os
import threading

_ALLOWED_THREAD_PREFIXES = ("asyncio_", "twicc-directory")


def watch_path_work(monkeypatch) -> dict:
    """Count the ``asyncio.to_thread`` hops and record misplaced path calls.

    Returns ``{"hops": int, "misplaced": [(function, thread name), …]}``.
    """
    calls: dict = {"hops": 0, "misplaced": []}
    real_to_thread = asyncio.to_thread

    async def to_thread(func, /, *args, **kwargs):
        calls["hops"] += 1
        return await real_to_thread(func, *args, **kwargs)

    def watched(name, real):
        def wrapper(*args, **kwargs):
            thread_name = threading.current_thread().name
            if not thread_name.startswith(_ALLOWED_THREAD_PREFIXES):
                calls["misplaced"].append((name, thread_name))
            return real(*args, **kwargs)

        return wrapper

    monkeypatch.setattr(asyncio, "to_thread", to_thread)
    for name in ("realpath", "isfile", "isdir"):
        monkeypatch.setattr(os.path, name, watched(name, getattr(os.path, name)))
    return calls
