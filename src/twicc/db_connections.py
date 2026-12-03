"""Database connections kept by long-lived worker threads, closed only when left broken.

``CONN_MAX_AGE`` stays 0: Django's default, and its advice under ASGI, where each
HTTP request runs in a new thread. Every cleanup then closes a thread's
connection: Channels' ``database_sync_to_async`` before and after each call,
and ``AsyncConsumer.dispatch`` before each WebSocket message, on asgiref's
shared thread. On long-lived threads (the compute and codec workers, the shared
thread) that reopened SQLite hundreds of times a minute, each time with its
PRAGMAs and an empty page cache.

Those threads keep their connection. With SQLite, the one part of Django's
cleanup that matters there is a connection left inside a transaction
(``is_usable()`` is always true): :func:`close_if_broken` keeps that part.
"""

import asyncio
import logging

from asgiref.sync import sync_to_async
from channels.consumer import get_handler_name
from django.db import connections

from twicc.periodic_ticks import stopped_before_tick

logger = logging.getLogger(__name__)

# How often the shared thread's connection is checked (seconds).
SHARED_THREAD_CHECK_INTERVAL = 30.0


def close_if_broken() -> None:
    """Close this thread's connections left inside a transaction; never touch a healthy one.

    A connection whose autocommit differs from the setting is still in a
    transaction someone did not end: the next caller of the thread would run
    inside it. That is the case Django's cleanup closes too. A healthy
    connection runs no query here and is not reopened.
    """
    for connection in connections.all(initialized_only=True):
        if connection.connection is not None and connection.autocommit != connection.settings_dict["AUTOCOMMIT"]:
            logger.warning("Closing a database connection left inside a transaction (%s)", connection.alias)
            connection.close()


class KeptConnectionConsumerMixin:
    """A Channels consumer that does not close the shared thread's connection before each message.

    ``AsyncConsumer.dispatch`` awaits ``aclose_old_connections()`` before every
    handler: one call on asgiref's shared thread per message received or
    broadcast, which closed its connection every time. This is that dispatch
    without the cleanup; :func:`check_shared_thread_connection` keeps the
    broken-connection part. List it first among the bases.
    """

    async def dispatch(self, message):
        handler = getattr(self, get_handler_name(message), None)
        if handler:
            await handler(message)
        else:
            raise ValueError(f"No handler for message type {message['type']}")


async def check_shared_thread_connection(stop_event: asyncio.Event) -> None:
    """Every ``SHARED_THREAD_CHECK_INTERVAL``, close the shared thread's connection if left broken."""
    while not stop_event.is_set():
        # On the shared ticks (``twicc.periodic_ticks``): one loop wake-up with the other periodic tasks.
        if await stopped_before_tick(stop_event, SHARED_THREAD_CHECK_INTERVAL):
            return
        try:
            # thread_sensitive, outside any request: asgiref's shared thread.
            await sync_to_async(close_if_broken)()
        except Exception:
            logger.exception("Shared thread connection check failed")
