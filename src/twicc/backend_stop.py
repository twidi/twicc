"""Backend stop detection, for the crash classification of a provider process death.

A backend stop or restart signals the provider processes too (they share the
backend's process group), often before TwiCC sets ``kill_reason="shutdown"``.
Without this module, each turn running at that time would be announced as a
crash. Two conditions of the error stops spec
(``docs/plans/2026-11-21-timeline-speech-stop-errors-spec.md``, section 5.5)
live here:

1. **The process-wide "backend stop requested" flag.** uvicorn's
   ``capture_signals`` replaces TwiCC's own signal handler during ``serve()``.
   So TwiCC runs a ``uvicorn.Server`` subclass whose ``handle_exit`` sets the
   flag before uvicorn handles the signal, and ``request_shutdown()`` sets it
   for in-app stops. ``handle_exit`` runs on the main thread, which is also the
   thread that must run before the event loop processes the end of stream of a
   child process: the flag is set first in practice.
2. **The exit status of the provider process.** A clean exit or an end by a
   stop signal (``SIGTERM``, ``SIGINT``, ``SIGHUP``) is an external stop. This
   removes the race of condition 1. ``wait_exit_status`` reads the status
   with a bounded, non-blocking poll.

Standard library only: agents and the server boot both import it.
"""

import asyncio
import signal
import threading
from collections.abc import Callable

# Maximum wait for the exit status of a provider process that ended. Callers
# read it through the module (``backend_stop.EXIT_STATUS_WAIT_SECONDS``), so
# tests can patch it.
EXIT_STATUS_WAIT_SECONDS: float = 1.0

_STOP_REQUESTED = threading.Event()

_STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

# A child ended by signal ``s``: ``-s`` as a ``Popen``/asyncio return code,
# ``128 + s`` as a shell or wrapper exit status. ``0`` is a clean exit.
_EXTERNAL_EXIT_STATUSES = frozenset(
    {0}
    | {-int(stop_signal) for stop_signal in _STOP_SIGNALS}
    | {128 + int(stop_signal) for stop_signal in _STOP_SIGNALS}
)


def mark_backend_stop_requested() -> None:
    """Record that the backend is stopping (stop signal or in-app shutdown)."""
    _STOP_REQUESTED.set()


def backend_stop_requested() -> bool:
    """Return whether a backend stop was requested, from any thread."""
    return _STOP_REQUESTED.is_set()


def is_external_exit_status(status: object) -> bool:
    """Return whether an exit status means an external stop, not a crash.

    ``True`` for a clean exit (``0``) and for an end by ``SIGTERM``, ``SIGINT``
    or ``SIGHUP`` (``-s`` or ``128 + s``). ``False`` for an unknown status
    (``None``), a non-integer (``bool`` included) and every other value:
    ``SIGKILL``, ``SIGSEGV``, ``SIGABRT`` and any other non-zero exit stay
    crashes.
    """
    if isinstance(status, bool) or not isinstance(status, int):
        return False
    return status in _EXTERNAL_EXIT_STATUSES


async def wait_exit_status(
    read: Callable[[], int | None],
    *,
    timeout: float,
    interval: float = 0.05,
) -> int | None:
    """Return the exit status given by ``read``, polling at most ``timeout`` seconds.

    ``read`` returns the status, or ``None`` while it is not known yet. The
    first read is immediate; with ``timeout <= 0`` it is the only one. The
    poll awaits ``asyncio.sleep``, so it never blocks the event loop. Returns
    ``None`` when the status is still unknown at the deadline.
    """
    status = read()
    if status is not None or timeout <= 0:
        return status
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return None
        await asyncio.sleep(min(interval, remaining))
        status = read()
        if status is not None:
            return status
