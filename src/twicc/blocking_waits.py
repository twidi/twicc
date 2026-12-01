"""Dedicated thread pools for blocking jobs that wait on something external.

asyncio's default executor (``asyncio.to_thread``, ``loop.run_in_executor(None, ...)``,
``sync_to_async(thread_sensitive=False)`` without an executor) has
``min(32, CPUs + 4)`` threads for the whole process. Short blocking helpers
share it: file reads, git, search, Android push, the timeline decision cycle.
A job that waits for another party (an app-server answer, a polled session
reply, a remote host) holds one of those threads for its whole wait. Enough
such waits at once queue every short job behind them: the interface stalls.

Such a job runs on a :class:`WaitPool` instead. Each pool has its own threads
and its own limit, so its waits can only queue behind each other. A pool
starts no thread until its first job, then keeps its idle threads for reuse.
Prefer no thread at all when the waited state can wake an asyncio future
(see ``twicc.providers.codex.sdk_wrappers`` for the Codex turn streams).

Like the default executor, a pool has one set of threads per event loop: the
backend's loop has its own, and a short-lived loop (``asyncio.run`` in a
worker thread, a test) gets threads that end once that loop is collected. A
thread keeps its thread-local state (Django database connections) between
jobs, so that state never crosses from one loop to another.

Unlike the default executor, a finished loop does not wait for its pool jobs:
``asyncio.run`` drains only the default executor. That is harmless: a job
that ends after its loop closed finds no loop to report to (``wrap_future``
skips a closed loop), and the pool's threads exit once the loop is collected.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import threading
import weakref
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor


class WaitPool:
    """A named thread pool for blocking waits, awaited like ``asyncio.to_thread``."""

    def __init__(self, name: str, max_workers: int) -> None:
        self.name = name
        self.max_workers = max_workers
        # The executor of a loop goes with the loop; its idle threads then exit.
        self._executors: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, ThreadPoolExecutor] = (
            weakref.WeakKeyDictionary()
        )
        self._lock = threading.Lock()

    def _executor_for(self, loop: asyncio.AbstractEventLoop) -> ThreadPoolExecutor:
        with self._lock:
            executor = self._executors.get(loop)
            if executor is None:
                executor = ThreadPoolExecutor(max_workers=self.max_workers, thread_name_prefix=self.name)
                self._executors[loop] = executor
            return executor

    async def run[**P, R](self, function: Callable[P, R], /, *args: P.args, **kwargs: P.kwargs) -> R:
        """Run ``function(*args, **kwargs)`` on this pool with the caller's context variables.

        Same contract as ``asyncio.to_thread``: cancelling the caller does not
        stop the call, which keeps its thread until it returns.
        """
        loop = asyncio.get_running_loop()
        call = functools.partial(contextvars.copy_context().run, function, *args, **kwargs)
        return await loop.run_in_executor(self._executor_for(loop), call)


# Every blocking wait on the Codex app-server or binary: each in-flight RPC
# (start, initialize, every request, close) until the app-server answers
# (seconds for a resume, up to the process exit for ``close``), the model
# catalogue extraction and the runtime provisioning. A turn start uses the
# SDK's own pool; turn and goal streams wait without a thread. 64 covers
# every agent and hermetic call at once with headroom.
CODEX_WAITS = WaitPool("twicc-codex-wait", max_workers=64)

# TwiCC CLI commands that ``/rpc/`` and the MCP server run in-process. A
# mutating command waits for its coroutine on the event loop. That coroutine
# can itself need a default-executor thread: on that executor, such commands
# could deadlock until their timeout. MCP calls are not capped, so the limit
# is high.
COMMAND_WAITS = WaitPool("twicc-command", max_workers=64)

# The same commands when they wait for a session's reply (``wait-reply``,
# ``--wait-reply``): each polls for up to its timeout (300 s by default). The
# sessions they wait for often need short commands to finish (an orchestration
# child answers its parent through one): those must never queue behind polls.
REPLY_WAITS = WaitPool("twicc-reply-wait", max_workers=64)

# Other jobs bounded by an external party, not by local work: outbound HTTP
# (usage quotas, prices, Android push), another process or thread to exit
# (agent kills, executor shutdowns, compute joins), the initial sync producers
# (minutes on a large history, behind the database writer's back-pressure).
# Android push alone can run 64 deliveries at once, hence the higher limit.
EXTERNAL_WAITS = WaitPool("twicc-wait", max_workers=128)

# File browser listings. Reading a directory on a FUSE or network mount can take
# minutes (a Borg archive loads in full on first access).
DIRECTORY_WAITS = WaitPool("twicc-directory", max_workers=16)

# DNS lookups TwiCC resolves itself (artifact network broker, MCP webhook and
# client-metadata addresses). A cancelled lookup keeps its thread until the
# resolver gives up: a page that keeps aborting fetches to slow-DNS hosts can
# fill this pool, but never the one of agent kills and stop-time joins.
DNS_WAITS = WaitPool("twicc-dns", max_workers=16)
