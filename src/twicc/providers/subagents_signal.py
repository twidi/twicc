"""The light "these subagent rows changed" frame (statistics refresh traffic design 2026-11-28, section 4.5).

``broadcast_session_updated`` pushes only visible root rows with a user message. For a visible subagent
row it calls :func:`note_subagent_changed` instead. The note arms a trailing window on the event loop; when
it ends, ONE ``subagents_changed`` message carrying the unique ids noted in the window goes to the
``updates`` group. Clients then re-read the rows they hold. A compute-version bump that completes hundreds
of subagents at once therefore stays a few frames.

Rules of the module (the same as ``twicc.core.services.timeline_signal``):

* Nothing here ever raises into a caller: a failure is logged and the row stays written.
* No loop (tests, CLI, the boot before startup) means the note is a no-op. A closed loop (shutdown) is
  caught.
* A note is thread-safe: it reaches the loop through ``call_soon_threadsafe``.
"""

from __future__ import annotations

import asyncio
import logging

from channels.layers import get_channel_layer

logger = logging.getLogger(__name__)

#: Seconds of the coalescing window (trailing): two frames per second at most.
COALESCE_SECONDS = 0.5
#: ``type`` of the WebSocket message.
MESSAGE_TYPE = "subagents_changed"

_loop: asyncio.AbstractEventLoop | None = None
_timer: asyncio.TimerHandle | None = None
_flushes: set[asyncio.Task] = set()
#: Ids noted in the current window, unique, in note order (a dict keeps the order).
_pending_ids: dict[str, None] = {}


def start_subagents_signal(loop: asyncio.AbstractEventLoop | None = None) -> None:
    """Remember the loop the frame runs on (the running one by default). Called at startup."""
    global _loop
    _loop = loop or asyncio.get_running_loop()


def stop_subagents_signal() -> None:
    """Forget the loop, the pending ids and a pending timer. Called at shutdown; safe to call twice."""
    global _loop, _timer
    timer, _timer, _loop = _timer, None, None
    _pending_ids.clear()
    if timer is not None:
        try:
            timer.cancel()
        except Exception:
            logger.debug("Subagents signal timer could not be cancelled", exc_info=True)


def note_subagent_changed(session_id: str) -> None:
    """Add a subagent row to the next frame. Thread-safe; a no-op without a loop. Never raises."""
    loop = _loop
    if loop is None:
        return
    try:
        loop.call_soon_threadsafe(_arm, session_id)
    except RuntimeError:
        logger.debug("Subagents signal dropped: the event loop is closed")
    except Exception:
        logger.exception("Subagents signal could not be requested")


def _arm(session_id: str) -> None:
    """On the loop: record the id and start the window unless one is already running (the notes coalesce)."""
    global _timer
    loop = _loop
    if loop is None:
        return
    _pending_ids[session_id] = None
    if _timer is not None:
        return
    _timer = loop.call_later(COALESCE_SECONDS, _fire)


def _fire() -> None:
    """On the loop: the window ended. A note from now on opens the next window."""
    global _timer
    _timer = None
    loop = _loop
    if loop is None or not _pending_ids:
        return
    session_ids = list(_pending_ids)
    _pending_ids.clear()
    task = loop.create_task(_flush(session_ids))
    _flushes.add(task)
    task.add_done_callback(_flushes.discard)


async def _flush(session_ids: list[str]) -> None:
    """Send the frame for one window."""
    try:
        layer = get_channel_layer()
        if layer is None:
            return
        await layer.group_send("updates", {"type": "broadcast", "data": {
            "type": MESSAGE_TYPE, "session_ids": session_ids,
        }})
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("Subagents signal could not be sent")
