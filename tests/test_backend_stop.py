import asyncio
import signal
import threading
import time

import pytest
from twicc import backend_stop
from tests.cli_run_helpers import import_cli_run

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
        started = time.monotonic()
        assert await backend_stop.wait_exit_status(lambda: None, timeout=0.1, interval=0.02) is None
        assert 0.09 <= time.monotonic() - started < 0.5
    asyncio.run(scenario())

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
