"""The startup heap is collected, then frozen, once, after the startup work."""

import asyncio
from types import SimpleNamespace

import pytest

from twicc import startup_heap


@pytest.fixture
def fake_gc(monkeypatch, settings):
    calls = []
    monkeypatch.setattr(startup_heap.gc, "collect", lambda: calls.append("collect"))
    monkeypatch.setattr(startup_heap.gc, "freeze", lambda: calls.append("freeze"))
    monkeypatch.setattr(startup_heap.gc, "get_freeze_count", lambda: 7)
    monkeypatch.setattr(startup_heap, "_frozen", False)
    settings.GC_FREEZE_ENABLED = True
    return calls


def test_the_heap_is_collected_before_it_is_frozen_once(fake_gc):
    assert startup_heap.freeze_startup_heap() is True
    assert startup_heap.freeze_startup_heap() is False
    assert fake_gc == ["collect", "freeze"]


def test_the_switch_keeps_the_default_collector(fake_gc, settings):
    settings.GC_FREEZE_ENABLED = False
    assert startup_heap.freeze_startup_heap() is False
    assert fake_gc == []


def test_the_test_settings_never_freeze():
    from django.conf import settings

    assert settings.GC_FREEZE_ENABLED is False


@pytest.mark.parametrize("stopping", [False, True])
def test_the_startup_coordinator_freezes_after_the_search_indexing_kick_off(monkeypatch, stopping):
    from tests.cli_run_helpers import import_cli_run

    cli_run = import_cli_run()
    order = []

    async def kick_off():
        order.append("kick_off")

    monkeypatch.setattr(cli_run, "init_search_index", lambda: None)
    monkeypatch.setattr(cli_run, "remove_obsolete_session_documents", lambda: asyncio.sleep(0, result=0))
    monkeypatch.setattr(cli_run, "start_pending_session_reindexes", lambda: None)
    monkeypatch.setattr(cli_run, "kick_off_search_indexing", kick_off)
    monkeypatch.setattr(cli_run, "freeze_startup_heap", lambda: order.append("freeze"))
    shutdown = asyncio.Event()
    registry = SimpleNamespace(wait_initial_sync_done=lambda: asyncio.sleep(0),
                               wait_compute_done=lambda: _set_then_return(shutdown, stopping))

    asyncio.run(cli_run._orchestrate_global_search(registry, shutdown, asyncio.Event(), lambda: None))

    assert order == ([] if stopping else ["kick_off", "freeze"])


async def _set_then_return(event, stopping):
    if stopping:
        event.set()


def test_no_freeze_when_the_shutdown_comes_during_the_initial_sync(monkeypatch):
    from tests.cli_run_helpers import import_cli_run

    cli_run = import_cli_run()
    frozen = []
    monkeypatch.setattr(cli_run, "freeze_startup_heap", lambda: frozen.append(True))
    shutdown = asyncio.Event()
    registry = SimpleNamespace(wait_initial_sync_done=lambda: _set_then_return(shutdown, True),
                               wait_compute_done=lambda: asyncio.sleep(0))

    asyncio.run(cli_run._orchestrate_global_search(registry, shutdown, asyncio.Event(), lambda: None))

    assert frozen == []


def test_no_freeze_when_the_search_index_is_locked(monkeypatch):
    from tests.cli_run_helpers import import_cli_run
    from twicc.search import SearchIndexLockedError

    cli_run = import_cli_run()
    frozen, stopped = [], []
    monkeypatch.setattr(cli_run, "freeze_startup_heap", lambda: frozen.append(True))

    def locked():
        raise SearchIndexLockedError("/tmp/search-index")

    monkeypatch.setattr(cli_run, "init_search_index", locked)
    registry = SimpleNamespace(wait_initial_sync_done=lambda: asyncio.sleep(0),
                               wait_compute_done=lambda: asyncio.sleep(0))

    asyncio.run(cli_run._orchestrate_global_search(registry, asyncio.Event(), asyncio.Event(),
                                                   lambda: stopped.append(True)))

    assert frozen == [] and stopped == [True]
