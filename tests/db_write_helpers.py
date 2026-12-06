"""Run lock-guarded writes in tests: directly (the default), or with the real DB writer."""

import asyncio
import sys
from contextlib import asynccontextmanager

from twicc.providers import db_writer
from twicc.providers.compute_executor import start_compute_executor, stop_compute_executor


def run_with_writer(factory):
    """Run ``await factory()`` with the real DB writer (and its write lock) started.

    Only for a test about the writer itself (lock holding, admission, priorities, lifecycle);
    every other test uses :func:`run_with_direct_writes`.
    """

    async def runner():
        db_writer.start_db_writer()
        try:
            return await factory()
        finally:
            await db_writer.stop_db_writer()

    return asyncio.run(runner())


async def _direct_write(coro_factory, *, content_activity=False):
    """Stand-in for ``run_under_db_write_lock``: run the factory at once, without a lock.

    ``content_activity=True`` keeps the real behaviour: the active-session snapshot from the agent registry.
    """
    if content_activity:
        return await db_writer._run_with_content_activity(coro_factory)
    return await coro_factory()


@asynccontextmanager
async def _direct_admission():
    """Stand-in for ``storage_admission``: no fence to acquire without a writer."""
    yield


#: The writer-owned entry points :func:`run_with_direct_writes` replaces, with their stand-ins.
_DIRECT_STAND_INS = {"run_under_db_write_lock": _direct_write, "storage_admission": _direct_admission}


# The loaded ``twicc`` modules, with the number of loaded modules when they were listed.
_twicc_listed: tuple[int, tuple] = (-1, ())


def _twicc_modules() -> tuple:
    """The loaded ``twicc`` modules, as ``(name, module)``.

    Listed again only when ``sys.modules`` changed: another number of modules, or a listed
    module no longer loaded under its name. A run loads a few thousand modules, a few hundred
    of them ``twicc`` ones, and this runs twice per test call.
    """
    global _twicc_listed
    count, listed = _twicc_listed
    if count != len(sys.modules) or any(sys.modules.get(name) is not module for name, module in listed):
        listed = tuple(
            (name, module) for name, module in list(sys.modules.items())
            if module is not None and (name == "twicc" or name.startswith("twicc."))
        )
        _twicc_listed = (len(sys.modules), listed)
    return listed


def _swap(replacements):
    """Point every ``twicc`` module attribute that holds an ``old`` at its ``new`` (``{name: (old, new)}``).

    Services import the function at module level (one attribute per module) or lazily
    from ``db_writer`` at call time (the ``db_writer`` attribute covers them).

    One pass over the modules for all the names, reading each module's namespace.
    """
    for _, module in _twicc_modules():
        namespace = vars(module)
        for name, (old, new) in replacements.items():
            if namespace.get(name) is old:
                setattr(module, name, new)


def run_with_direct_writes(factory):
    """Run ``await factory()`` with lock-guarded writes run directly: no DB writer, no statistics consumer.

    ``run_under_db_write_lock`` becomes a passthrough, ``storage_admission`` a no-op, and the
    compute executor (``run_compute_sync``) runs for the call. Use :func:`run_with_writer` only
    for a test about the writer itself.
    """
    reals = {name: getattr(db_writer, name) for name in _DIRECT_STAND_INS}

    async def runner():
        start_compute_executor()
        try:
            return await factory()
        finally:
            await stop_compute_executor()

    _swap({name: (reals[name], stand_in) for name, stand_in in _DIRECT_STAND_INS.items()})
    try:
        return asyncio.run(runner())
    finally:
        # Also restores a module first imported during the call (it bound the stand-in).
        _swap({name: (stand_in, reals[name]) for name, stand_in in _DIRECT_STAND_INS.items()})


def use_database_file(path) -> None:
    """Point this thread's default connection to the database file *path*.

    Worker threads keep their connection from one call to the next, so switching
    the file closes the open one first. Django's SQLite close() ignores an
    in-memory connection (the test database): close it through the base class.
    """
    from django.db import connections
    from django.db.backends.base.base import BaseDatabaseWrapper

    db = connections['default']
    if db.settings_dict['NAME'] != str(path):
        BaseDatabaseWrapper.close(db)
        db.settings_dict = {**db.settings_dict, 'NAME': str(path)}
