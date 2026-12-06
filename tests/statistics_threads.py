"""Threads that the statistics tests keep for the whole run.

A prepared query (:mod:`twicc.core.prepared_queries`) is compiled once per thread, and each thread opens
its own connection to the test database. The backend reads its statistics on one reader thread and writes
them on the writer's worker, both as old as the process: each statement is compiled once. A test that
starts a thread for each read, each batch or each consumer pays the connection and every compilation
again on each of them, several times the cost of the statements it runs.

The threads here end with the process. Each keeps the connection it opened (Django never closes a
connection of the in-memory test database) and holds no transaction between two jobs. Nothing else is
kept: a consumer's caches belong to the consumer, which each test creates.

A fixture can point the tests at another database (a WAL file, see ``lane_db``): every job runs
through :func:`_on_current_database`, which opens the thread's connection again when the database
changed since the thread's previous job.
"""

import asyncio
import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import pytest
from django.db import connections

_oracle = ThreadPoolExecutor(max_workers=1, thread_name_prefix='statistics-test-reader')
# Several workers, as the default executor of ``asyncio.to_thread``: a job that waits for another one
# never waits for its own thread.
_writers = ThreadPoolExecutor(max_workers=4, thread_name_prefix='statistics-test-thread')
# The worker threads no owner holds, by thread name prefix.
_idle_workers: dict[str, list[ThreadPoolExecutor]] = {}


# The database name each kept thread opened its connection on.
_opened = threading.local()


def _on_current_database(function, /, *args, **kwargs):
    """Run ``function`` on the database the settings name now, not on the one this thread opened."""
    database = connections['default']
    name = database.settings_dict['NAME']
    if database.connection is not None and getattr(_opened, 'name', name) != name:
        # Not ``database.close()``: Django keeps a connection open when the current name is the
        # in-memory database, whatever database the connection is on.
        database.connection.close()
        database.connection = None
    _opened.name = name
    return function(*args, **kwargs)


def on_reader(function, /, *args, **kwargs):
    """Run ``function`` on a reader thread and return its result.

    The statistics reads refuse the main thread and a thread inside a transaction: they open their own
    read snapshot. The thread is the same at every call, and never a consumer's.
    """
    return _oracle.submit(_on_current_database, function, *args, **kwargs).result()


async def to_kept_thread(function, /, *args, **kwargs):
    """``asyncio.to_thread`` (the caller's context included), on a thread that outlives the event loop."""
    context = contextvars.copy_context()
    return await asyncio.get_running_loop().run_in_executor(
        _writers, partial(context.run, _on_current_database, function, *args, **kwargs))


async def admitted(function, /, *args):
    """Stand-in for ``db_writer.publish_statistics_sync`` without a DB writer: the function runs at once."""
    return await to_kept_thread(function, *args)


class _KeptWorker:
    """A ``ThreadPoolExecutor`` of one worker thread, its owner's own until ``shutdown``.

    The thread comes from the idle ones and goes back to them once every job of the owner has run:
    two owners never share a thread while both are open, as in production.
    """

    def __init__(self, max_workers, thread_name_prefix, initializer=None):
        if max_workers != 1:
            raise ValueError('A kept worker is a single thread')
        self._idle = _idle_workers.setdefault(thread_name_prefix, [])
        try:
            self._executor = self._idle.pop()
        except IndexError:
            self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix=thread_name_prefix)
        self._open = True
        if initializer is not None:
            # A new executor runs it when its thread starts, before any job.
            self._executor.submit(_on_current_database, initializer)

    def submit(self, function, /, *args, **kwargs):
        if not self._open:
            raise RuntimeError('cannot schedule new futures after shutdown')
        return self._executor.submit(_on_current_database, function, *args, **kwargs)

    def shutdown(self, wait=True):
        if not self._open:
            return
        self._open = False
        # Queued behind every job of this owner: the thread is idle when another owner takes it.
        released = self._executor.submit(self._idle.append, self._executor)
        if wait:
            released.result()


def keep_reader_threads(monkeypatch):
    """Give each ``StatisticsConsumer`` created during the test a kept reader thread of its own."""
    from twicc.providers import statistics_runtime

    monkeypatch.setattr(statistics_runtime, 'ThreadPoolExecutor', _KeptWorker)


def keep_writer_threads(monkeypatch):
    """Give each DB writer started during the test kept compute workers of its own, and a kept reader.

    A writer starts two workers and a statistics consumer, and ends them when it stops: every test that
    starts a writer would otherwise compile on new threads the statements its jobs run.
    """
    from twicc.providers import compute_executor

    monkeypatch.setattr(compute_executor, 'ThreadPoolExecutor', _KeptWorker)
    keep_reader_threads(monkeypatch)


def drain_statistics(monkeypatch=None):
    """Run the real statistics consumer on the captured queue, with direct writer admission."""
    if monkeypatch is None:
        with pytest.MonkeyPatch.context() as patch:
            return drain_statistics(patch)
    from twicc.providers import db_writer
    from twicc.providers.statistics_queue import capture_queue
    from twicc.providers.statistics_runtime import StatisticsConsumer

    batch = capture_queue()
    if batch is None:
        return
    monkeypatch.setattr(db_writer, 'publish_statistics_sync', admitted)
    keep_reader_threads(monkeypatch)

    async def run():
        consumer = StatisticsConsumer()
        try:
            await consumer.run_batch(batch)
        finally:
            await consumer.close()
    asyncio.run(run())
