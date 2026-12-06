"""A default executor whose threads outlive the event loop of a test.

``asyncio.to_thread`` runs its job on the default executor of the running loop. Each asynchronous test
has its own loop, and a loop starts the threads of its default executor: every test pays, on each of
them, a new connection to the test database and a new compilation of each prepared query
(:mod:`twicc.core.prepared_queries` compiles once per thread). The backend has one loop for its whole
life: its threads pay once.

:func:`keep_default_executor_threads` gives the running loop an executor that the whole run shares. Its
threads end with the process. Each keeps the connection it opened (Django never closes a connection of
the in-memory test database) and holds no transaction between two jobs, as in the backend.

Not for a test that points the settings at another database, nor for a test about the default executor
itself (its size, its jobs, its shutdown).
"""

import asyncio
import concurrent.futures
from concurrent.futures import ThreadPoolExecutor


class _KeptDefaultExecutor(ThreadPoolExecutor):

    def __init__(self):
        super().__init__(thread_name_prefix='kept-default')
        self._jobs = set()

    def submit(self, fn, /, *args, **kwargs):
        future = super().submit(fn, *args, **kwargs)
        self._jobs.add(future)
        future.add_done_callback(self._jobs.discard)
        return future

    def shutdown(self, wait=True, *, cancel_futures=False):
        # A loop that closes shuts its default executor down. The threads stay for the next loop; the
        # jobs of the closing loop end first, as with an executor of its own.
        if wait:
            concurrent.futures.wait(list(self._jobs))


_executor = _KeptDefaultExecutor()


def keep_default_executor_threads() -> None:
    """Make ``asyncio.to_thread`` of the running loop use threads that the whole run shares."""
    asyncio.get_running_loop().set_default_executor(_executor)
