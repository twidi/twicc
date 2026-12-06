import asyncio
import signal
import threading
import time
from email.utils import formatdate

import pytest
from twicc import backend_stop
from tests.cli_run_helpers import import_cli_run
from tests.virtual_clock import VirtualClock

# The autouse fixture of tests/conftest.py gives every test a fresh flag.

def test_the_flag_is_process_wide():
    assert not backend_stop.backend_stop_requested()
    thread = threading.Thread(target=backend_stop.mark_backend_stop_requested)
    thread.start()
    thread.join()
    assert backend_stop.backend_stop_requested()

def test_each_test_starts_with_a_clear_flag():
    # Runs after test_the_flag_is_process_wide in file order: the conftest fixture reset the flag.
    assert not backend_stop.backend_stop_requested()

@pytest.mark.parametrize(("status", "external"), [
    (0, True), (-15, True), (-2, True), (-1, True), (143, True), (130, True), (129, True),
    (-9, False), (-11, False), (-6, False), (1, False), (137, False), (139, False), (134, False),
    (None, False), (True, False), ("-15", False),
])
def test_stop_signals_and_a_clean_exit_are_external(status, external):
    assert backend_stop.is_external_exit_status(status) is external

def test_wait_exit_status_returns_at_once_when_known_or_not_waiting():
    reads = []
    def read():
        # Returns None: the status is not known yet.
        reads.append(1)
    assert asyncio.run(backend_stop.wait_exit_status(lambda: -15, timeout=1.0)) == -15
    assert asyncio.run(backend_stop.wait_exit_status(read, timeout=0.0)) is None
    assert reads == [1]

def test_wait_exit_status_polls_without_blocking_the_loop():
    # The poll takes its time from the event loop: the loop's clock is the only one to move.
    clock = VirtualClock()

    async def scenario():
        values = iter([None, None, -15])
        ticks = []
        async def ticker():
            for _ in range(3):
                ticks.append(1)
                await asyncio.sleep(0.01)
        ticking = asyncio.create_task(ticker())
        assert await backend_stop.wait_exit_status(lambda: next(values), timeout=1.0, interval=0.02) == -15
        # A blocking wait (time.sleep) would leave the ticker at 0 ticks here.
        assert len(ticks) >= 2
        await ticking
        started = clock.monotonic()
        assert await backend_stop.wait_exit_status(lambda: None, timeout=0.1, interval=0.02) is None
        assert 0.09 <= clock.monotonic() - started < 0.5
    clock.run(scenario())

def test_the_server_marks_the_backend_stop_before_uvicorn_handles_the_signal():
    import uvicorn
    run = import_cli_run()
    server = run._stop_aware_server(uvicorn.Config(app=lambda scope, receive, send: None, log_config=None))
    assert isinstance(server, uvicorn.Server)
    server.handle_exit(signal.SIGTERM, None)
    assert backend_stop.backend_stop_requested()
    assert server.should_exit is True

def test_the_factory_subclasses_the_server_class_found_at_call_time(monkeypatch):
    class Fake:
        def __init__(self, config):
            self.config = config
    monkeypatch.setattr("uvicorn.Server", Fake)
    run = import_cli_run()
    server = run._stop_aware_server("config")
    assert isinstance(server, Fake) and server.config == "config"


def _idle_server(run):
    """A server of ``_stop_aware_server`` ready for ``main_loop`` (no socket, no lifespan)."""
    import uvicorn

    async def app(scope, receive, send):
        pass

    config = uvicorn.Config(app, lifespan="off", log_config=None)
    config.load()
    return run._stop_aware_server(config)


@pytest.mark.parametrize("request_stop", ["coroutine", "thread", "signal"])
def test_a_stop_request_ends_the_server_loop_at_once(request_stop):
    server = _idle_server(import_cli_run())

    async def scenario():
        loop_task = asyncio.create_task(server.main_loop())
        # 30 ms after the start: uvicorn's own loop would poll 70 ms later.
        await asyncio.sleep(0.03)
        if request_stop == "coroutine":
            server.should_exit = True  # what request_shutdown does
        elif request_stop == "thread":
            threading.Thread(target=setattr, args=(server, "should_exit", True)).start()
        else:
            server.handle_exit(signal.SIGTERM, None)  # uvicorn's signal handler
        started = time.monotonic()
        await asyncio.wait_for(loop_task, 2)
        return time.monotonic() - started

    # uvicorn's own loop would notice it at its next 100 ms poll.
    assert asyncio.run(scenario()) < 0.05


def test_the_server_loop_ticks_once_per_second_with_a_current_date_header(monkeypatch):
    server = _idle_server(import_cli_run())
    clock = VirtualClock()
    # The loop aligns its ticks on the wall clock's seconds, and uvicorn dates its header with it:
    # both read ``time.time`` of the module itself.
    monkeypatch.setattr(time, "time", clock.time)
    ticks: list[tuple[bytes, set[bytes]]] = []
    original_tick = server.on_tick

    async def on_tick(counter):
        should_exit = await original_tick(counter)
        # The tick may compute its header just before a second boundary that this read crosses.
        now = time.time()
        current = {formatdate(now, usegmt=True).encode(), formatdate(now - 1, usegmt=True).encode()}
        ticks.append((dict(server.server_state.default_headers)[b"date"], current))
        return should_exit

    server.on_tick = on_tick

    async def scenario():
        loop_task = asyncio.create_task(server.main_loop())
        await asyncio.sleep(2.5)
        server.should_exit = True
        await loop_task

    started = clock.monotonic()
    clock.run(scenario())
    assert 2.5 <= clock.monotonic() - started < 2.6
    # uvicorn's own loop ticks 10 times a second: about 26 ticks here.
    assert 2 <= len(ticks) <= 6
    assert all(header in current for header, current in ticks)
