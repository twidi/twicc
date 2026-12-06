"""Long-lived worker threads keep their database connection; only a broken one is closed."""
import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from channels import consumer as channels_consumer
from channels.consumer import AsyncConsumer
from django.db import connection, connections

from twicc import db_connections
from twicc.db_connections import KeptConnectionConsumerMixin, close_if_broken

pytestmark = pytest.mark.django_db(transaction=True)


def _use_file_database(path) -> None:
    """Point this thread's connection to a file: an in-memory SQLite connection ignores close()."""
    if connection.settings_dict['NAME'] != str(path):
        connection.close()
        connection.settings_dict = {**connection.settings_dict, 'NAME': str(path)}


def _open_connection(path):
    _use_file_database(path)
    with connection.cursor() as cursor:
        cursor.execute('select 1')
    return connection.connection


def _in_a_thread(function, *args):
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(function, *args).result()


def test_a_healthy_connection_is_kept(tmp_path):
    def scenario():
        opened = _open_connection(tmp_path / 'kept.sqlite3')
        close_if_broken()
        kept = connection.connection
        connections.close_all()
        return opened, kept

    opened, kept = _in_a_thread(scenario)
    assert kept is opened


def test_a_connection_left_inside_a_transaction_is_closed(tmp_path):
    def scenario():
        _open_connection(tmp_path / 'broken.sqlite3')
        connection.set_autocommit(False)  # a transaction nobody ended
        close_if_broken()
        return connection.connection

    assert _in_a_thread(scenario) is None


def test_the_compute_worker_keeps_its_connection_and_drops_a_broken_one(tmp_path):
    from twicc.providers import compute_executor

    path = tmp_path / 'compute.sqlite3'

    def leave_a_transaction():
        _open_connection(path)
        connection.set_autocommit(False)

    async def scenario():
        compute_executor.start_compute_executor()
        try:
            first = await compute_executor.run_compute_sync(_open_connection, path)
            second = await compute_executor.run_compute_sync(_open_connection, path)
            await compute_executor.run_compute_sync(leave_a_transaction)
            third = await compute_executor.run_compute_sync(_open_connection, path)
        finally:
            await compute_executor.stop_compute_executor()
        return first, second, third

    first, second, third = asyncio.run(scenario())
    assert second is first  # Channels' database_sync_to_async closed it after every call
    assert third is not first  # closed after the call that left it in a transaction


def test_a_codec_call_checks_its_connection_even_when_it_fails(monkeypatch):
    from twicc import content_maintenance_task

    checks = []
    monkeypatch.setattr(content_maintenance_task, 'close_if_broken', lambda: checks.append(True))

    def fails():
        raise ValueError('codec failure')

    assert content_maintenance_task._run_then_close_if_broken(lambda value: value * 2, 21) == 42
    with pytest.raises(ValueError):
        content_maintenance_task._run_then_close_if_broken(fails)
    assert checks == [True, True]


class _Consumer(KeptConnectionConsumerMixin, AsyncConsumer):
    def __init__(self):
        self.handled = []

    async def ping_message(self, message):
        self.handled.append(message)


def test_a_message_does_not_clean_the_shared_thread_connection_any_more(monkeypatch):
    cleanups = []

    async def cleanup():
        cleanups.append(True)

    monkeypatch.setattr(channels_consumer, 'aclose_old_connections', cleanup)
    consumer = _Consumer()

    async def scenario():
        for _ in range(3):
            await consumer.dispatch({'type': 'ping.message'})
        with pytest.raises(ValueError):
            await consumer.dispatch({'type': 'unknown.message'})

    asyncio.run(scenario())
    assert len(consumer.handled) == 3
    assert cleanups == []


def test_every_twicc_consumer_keeps_the_connection():
    from twicc.asgi import WSConsumer
    from twicc.share.consumer import ShareConsumer
    from twicc.tts.native_consumer import NativeTtsConsumer

    for consumer_class in (WSConsumer, ShareConsumer, NativeTtsConsumer):
        assert consumer_class.dispatch is KeptConnectionConsumerMixin.dispatch, consumer_class


def test_the_shared_thread_connection_is_checked_periodically(monkeypatch):
    from asgiref.sync import SyncToAsync

    monkeypatch.setattr(db_connections, 'SHARED_THREAD_CHECK_INTERVAL', 0.005)
    threads = []
    monkeypatch.setattr(db_connections, 'close_if_broken', lambda: threads.append(threading.get_ident()))

    async def scenario():
        stop = asyncio.Event()
        task = asyncio.create_task(db_connections.check_shared_thread_connection(stop))
        # A second check proves the period; a check that never comes again ends the wait on the deadline.
        async with asyncio.timeout(5):
            while len(threads) < 2:
                await asyncio.sleep(0.001)
        stop.set()
        await asyncio.wait_for(task, 1.0)

    asyncio.run(scenario())
    assert len(threads) >= 2
    shared = SyncToAsync.single_thread_executor.submit(threading.get_ident).result()
    assert set(threads) == {shared}
