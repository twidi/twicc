"""Channel layer that never loses updates in silence.

``InMemoryChannelLayer`` discards messages in three ways, none of which the
client can detect and none of which raise or log:

1. **Queue full** — past ``capacity``, ``group_send`` swallows ``ChannelFull``
   and the frame is gone.
2. **Message expired** — past ``expiry``, ``_clean_expired`` drops the message
   *and* calls ``_remove_from_groups``, unsubscribing the channel from every
   group it belongs to.
3. **Group expired** — ``group_expiry`` seconds after ``group_add`` the channel
   is removed from the group whatever it does. The join timestamp is written
   once and never refreshed, so a perfectly healthy browser tab goes deaf
   24 hours (the library default) after connecting.

Modes 2 and 3 leave the socket open with the client subscribed to nothing: it
simply stops receiving, forever, with no way to notice. Mode 1 leaves a
half-applied stream, which is worse than a gap — a later frame can make no
sense without the one that was dropped.

This layer replaces silence with a signal. The first time a channel loses
anything, for any of these reasons, it is **broken**:

- its queue is flushed (everything in it belongs to a sequence already torn),
- a single ``resync_required`` frame is queued in its place,
- every later message for it is discarded.

The client receives that one frame and reloads, which opens a fresh connection
under a new channel name — a new, empty queue. Flushing is what makes the
delivery reliable: the queue that was full necessarily has room afterwards, so
the signal never needs to wait for the client to catch up.

Mode 3 is not handled here — it is switched off in ``settings.CHANNEL_LAYERS``
by setting ``group_expiry`` far beyond any real session. It exists to collect
consumers that vanish without notice, which cannot happen in-process: TwiCC's
consumers call ``group_discard`` on disconnect.

Stream delta coalescing
-----------------------

A streaming session broadcasts one ``stream_block_delta`` per token. The Claude
CLI and the Codex app-server emit tokens in bursts: about two thirds of the
deltas follow the previous one by less than a millisecond. Every frame costs
the event loop a consumer wake-up, a JSON encode and a socket write per open
tab (about 150 µs per tab, measured end to end), and the browser a parse and a
store update. So the layer merges the deltas of one block that arrive within
:data:`DEFAULT_STREAM_DELTA_WINDOW`:

- The first delta of a block goes out at once (first-token latency).
- A later delta opens a window. Each delta of the same block (same session,
  message, block index and type) that arrives before the window ends joins it.
  At the end of the window, one frame goes out: the first delta's fields, with
  the concatenated ``text``. The extra latency of a delta is at most the window.
- Any other message (another frame of any session, a direct ``send``, a send to
  another group) first sends every pending delta. So no frame ever overtakes a
  delta emitted before it, whatever its emitter (agent, watcher, manager...).
  A delta of another block of the same session does the same. Deltas of two
  sessions never merge, and their relative order does not matter.
- This order holds on one event loop: the server's, where every TwiCC sender
  runs (the ``async_to_sync`` group send of ``codex/question_snapshots.py``
  runs there too, through asgiref). A message sent from another running loop
  (a plain thread with its own loop) does not send the deltas held by the
  server loop: touching that loop's timers from another thread is not safe.
  Such a message can overtake a held delta, which goes out at the end of its
  window.

The window is short on purpose. The browser shows deltas through an adaptive
buffer (``frontend/src/utils/streamingBuffer.js``) whose drain rate comes from
the arrival times of the last deltas. A simulation that drives that buffer with
delta timings recorded from real sessions shows that windows of 8 to 50 ms make
the display jerkier and later. A 2 ms window merges the bursts and changes the
display no more than 0 to 2 ms of extra delivery jitter, which the real path
(event loop, proxy, browser main thread) already adds.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import math
import time
from typing import Any

from channels.exceptions import ChannelFull
from channels.layers import InMemoryChannelLayer

logger = logging.getLogger(__name__)


# Seconds between two log lines about the same broken channel. The first loss
# is logged at once; further discards are counted and summarised on this
# cadence, so a channel that keeps receiving traffic after it broke cannot
# flood the log.
DEFAULT_DROP_LOG_WINDOW = 30.0

# Seconds a stream delta may wait to be merged with the next ones of its block.
# Zero turns coalescing off. See "Stream delta coalescing" above for the value.
DEFAULT_STREAM_DELTA_WINDOW = 0.002

STREAM_DELTA_TYPE = "stream_block_delta"


class _DeltaStream:
    """The block a session is streaming, and its deltas waiting for the end of the window."""

    __slots__ = ("first", "group", "handle", "identity", "last_seen", "loop", "session", "texts")

    def __init__(self, session: Any, group: str, identity: tuple, loop: asyncio.AbstractEventLoop) -> None:
        self.session = session
        self.group = group
        # Every field of the delta but ``text``: deltas merge only when it is equal.
        self.identity = identity
        self.loop = loop
        # ``data`` of the first pending delta, and the texts of every pending delta.
        self.first: dict | None = None
        self.texts: list[str] = []
        self.handle: asyncio.TimerHandle | None = None
        self.last_seen = loop.time()


class TwiccChannelLayer(InMemoryChannelLayer):
    """In-memory layer that tells a client when it has missed updates."""

    #: ``data.type`` of the synthetic frame queued for a broken channel.
    RESYNC_MESSAGE_TYPE = "resync_required"

    #: Seconds after which the block state of a quiet session is forgotten.
    STREAM_STATE_IDLE_SECONDS = 60.0

    def __init__(
        self,
        *args: Any,
        drop_log_window: float = DEFAULT_DROP_LOG_WINDOW,
        stream_delta_window: float = DEFAULT_STREAM_DELTA_WINDOW,
        **kwargs: Any,
    ) -> None:
        # Consumed here so they never reach BaseChannelLayer.__init__, which
        # would reject them: CHANNEL_LAYERS["CONFIG"] is passed to the backend as
        # keyword arguments, so every key must be a parameter of some __init__.
        self.drop_log_window = drop_log_window
        self.stream_delta_window = stream_delta_window
        super().__init__(*args, **kwargs)

        # Channels whose stream is torn. They keep their group membership (so
        # the consumer's own bookkeeping stays coherent) but receive nothing
        # beyond the resync frame already queued for them.
        self._broken: set[str] = set()
        # Frames discarded for a broken channel since its last log line.
        self._discarded: dict[str, int] = {}
        self._last_log_at: dict[str, float] = {}
        # Per session id: the block it streams and its pending deltas.
        self._delta_streams: dict[Any, _DeltaStream] = {}
        # The same states, only while they hold deltas: what any other message must send first.
        self._pending: dict[Any, _DeltaStream] = {}

    # ------------------------------------------------------------------
    # Group delivery
    # ------------------------------------------------------------------

    #: Frames waiting in a channel's queue above which a group send yields once.
    BURST_THRESHOLD = 32

    async def group_send(self, group: str, message: dict) -> None:
        """Queue ``message`` for every channel of ``group``, inline.

        A stream delta may wait to be merged with the next deltas of its block;
        any other message first sends every pending delta (see the module
        docstring, "Stream delta coalescing").
        """
        assert isinstance(message, dict), "Message is not a dict"
        self.require_valid_group_name(group)
        # A group without channels receives nothing: no window, no timer to pay for.
        # The common paths (any other message while nothing is held, a delta to a
        # group without channels) pay one envelope check and nothing else.
        data = message.get("data")
        if (
            type(data) is dict and data.get("type") == STREAM_DELTA_TYPE
            and self.stream_delta_window > 0 and self.groups.get(group)
            and _coalescable_delta(message) is not None
        ):
            if self._hold_delta(group, data, asyncio.get_running_loop()):
                return
        elif self._pending or (self._delta_streams and type(data) is dict and data.get("session_id") in self._delta_streams):
            self._end_streams(asyncio.get_running_loop(), _session_of(message))
        if self._queue_to_group(group, message):
            await asyncio.sleep(0)

    def _queue_to_group(self, group: str, message: dict) -> bool:
        """Queue a copy of ``message`` for every channel of ``group``; whether one has a backlog.

        The base class sends through one task per channel and awaits them all:
        the caller is suspended, so every other ready coroutine runs before it
        resumes, often while it holds the DB write lock. Queuing in memory is
        synchronous (``send`` never suspends), so this delivers inline instead:
        the same frames, in the same queues, and two group sends can no longer
        interleave. Only when a queue already holds more than
        :attr:`BURST_THRESHOLD` frames (a burst its consumer has not drained
        yet) does it yield once, as the base class always did, so the consumer
        can catch up before its queue fills and breaks.
        """
        self._clean_expired()
        backlog = False
        # One expiry for the whole call. Each channel is queued directly: its name was
        # validated when it joined the group, so the per-channel ``send`` (two coroutines
        # and a name check, once per channel and per stream delta) is skipped.
        expires = time.time() + self.expiry
        for channel in list(self.groups.get(group, ())):
            if channel in self._broken:
                self._count_discard(channel)
                continue
            queue = self._queue_for(channel)
            try:
                queue.put_nowait((expires, _copy_message(message)))
            except asyncio.QueueFull:
                # Turned into a resync frame, ignored like the base class.
                self._break_channel(channel, "its queue is full", message)
                continue
            backlog = backlog or queue.qsize() > self.BURST_THRESHOLD
        return backlog

    # ------------------------------------------------------------------
    # Stream delta coalescing
    # ------------------------------------------------------------------

    def _hold_delta(self, group: str, data: dict, loop: asyncio.AbstractEventLoop) -> bool:
        """Whether the delta ``data`` waits for its window; ``False`` when it must go out now.

        It goes out now when it is the first delta of its block (the leading
        edge). A pending delta of another block of the same session goes out
        before it.
        """
        session = data.get("session_id")
        identity = tuple(item for item in data.items() if item[0] != "text")
        stream = self._delta_streams.get(session)
        if stream is not None and (stream.loop is not loop or stream.identity != identity or stream.group != group):
            self._close_stream(session, stream)
            stream = None
        if stream is None:
            self._prune_idle_streams(loop)
            self._delta_streams[session] = _DeltaStream(session, group, identity, loop)
            return False
        stream.last_seen = loop.time()
        if stream.first is None:
            stream.first = data
            stream.texts = [data["text"]]
            self._pending[session] = stream
            stream.handle = loop.call_later(self.stream_delta_window, self._end_window, session, stream)
        else:
            stream.texts.append(data["text"])
        return True

    def _end_window(self, session: Any, stream: _DeltaStream) -> None:
        """Timer callback: send the deltas merged during the window. The block state stays."""
        if self._delta_streams.get(session) is stream:
            stream.handle = None
            self._send_pending(stream)
            stream.last_seen = stream.loop.time()

    def _end_streams(self, loop: asyncio.AbstractEventLoop, session: Any) -> None:
        """Before any other message: send every pending delta; forget the block state of ``session``.

        A stream of another event loop is left alone (its own timer sends it),
        unless that loop is closed: then its timer never fires, and it is dropped.
        Only the states that hold deltas are visited: usually none.
        """
        if self._pending:
            for stream in list(self._pending.values()):
                if stream.loop is loop:
                    self._send_pending(stream)
                elif stream.loop.is_closed():
                    self._forget(stream)
        if session is not None and (stream := self._delta_streams.get(session)) is not None and stream.loop is loop:
            del self._delta_streams[session]

    def _close_stream(self, session: Any, stream: _DeltaStream) -> None:
        """Send the pending deltas of ``stream`` (when its loop still runs) and forget it."""
        if stream.loop.is_closed():
            self._forget(stream)
            return
        del self._delta_streams[session]
        self._send_pending(stream)

    def _forget(self, stream: _DeltaStream) -> None:
        """Drop a state of a closed loop, pending deltas included: its timer never fires."""
        if self._delta_streams.get(stream.session) is stream:
            del self._delta_streams[stream.session]
        if self._pending.get(stream.session) is stream:
            del self._pending[stream.session]

    def _send_pending(self, stream: _DeltaStream) -> None:
        """Queue the pending deltas of ``stream`` as one frame: the first one's fields, every text."""
        if stream.handle is not None:
            stream.handle.cancel()
            stream.handle = None
        if stream.first is None:
            return
        if self._pending.get(stream.session) is stream:
            del self._pending[stream.session]
        data = {**stream.first, "text": "".join(stream.texts)}
        stream.first = None
        stream.texts = []
        self._queue_to_group(stream.group, {"type": "broadcast", "data": data})

    def _prune_idle_streams(self, loop: asyncio.AbstractEventLoop) -> None:
        """Forget the block state of sessions quiet for :attr:`STREAM_STATE_IDLE_SECONDS`.

        A block state normally ends with the next message of its session
        (``stream_block_stop``, ``process_state``...). This bounds the table when
        that message never comes.
        """
        now = loop.time()
        for stream in list(self._delta_streams.values()):
            if stream.loop.is_closed() or (
                stream.loop is loop and stream.first is None and now - stream.last_seen > self.STREAM_STATE_IDLE_SECONDS
            ):
                self._forget(stream)

    async def flush(self) -> None:
        """Drop every queue and group (library behaviour) and every pending delta."""
        for stream in self._delta_streams.values():
            if stream.handle is not None:
                stream.handle.cancel()
        self._delta_streams.clear()
        self._pending.clear()
        await super().flush()

    # ------------------------------------------------------------------
    # Loss detection
    # ------------------------------------------------------------------

    async def send(self, channel: str, message: dict) -> None:
        """Queue a message, or record the loss when it cannot be queued.

        Every pending stream delta goes out first, so a direct send never
        overtakes one.
        """
        if self._pending or (self._delta_streams and _session_of(message) in self._delta_streams):
            self._end_streams(asyncio.get_running_loop(), _session_of(message))
        if channel in self._broken:
            self._count_discard(channel)
            return

        # The library's ``send``, with ``_copy_message`` instead of ``deepcopy``.
        assert isinstance(message, dict), "message is not a dict"
        self.require_valid_channel_name(channel)
        assert "__asgi_channel__" not in message
        try:
            self._queue_for(channel).put_nowait((time.time() + self.expiry, _copy_message(message)))
        except asyncio.QueueFull:
            self._break_channel(channel, "its queue is full", message)
            # Re-raised so the library contract holds.
            raise ChannelFull(channel) from None

    def _queue_for(self, channel: str) -> asyncio.Queue:
        """The channel's queue, created on first use (as the library's ``send`` does)."""
        queue = self.channels.get(channel)
        if queue is None:
            queue = self.channels.setdefault(channel, asyncio.Queue(maxsize=self.get_capacity(channel)))
        return queue

    def _remove_from_groups(self, channel: str) -> None:
        """Break the channel instead of unsubscribing it.

        The base class calls this from ``_clean_expired`` for every message
        that outlives ``expiry``, dropping the channel from every group it
        belongs to. Nothing ever adds it back — ``group_add`` only runs in the
        consumer's ``connect`` — so the client goes permanently deaf with its
        socket still open. Breaking it instead keeps the membership and hands
        the client a reason to reload.
        """
        self._break_channel(channel, "a message expired before it could be sent", None)

    # ------------------------------------------------------------------
    # Breaking a channel
    # ------------------------------------------------------------------

    def _break_channel(self, channel: str, reason: str, message: dict | None) -> None:
        """Flush the channel and leave a single ``resync_required`` behind."""
        if channel in self._broken:
            self._count_discard(channel)
            return

        self._broken.add(channel)
        self._discarded[channel] = 0
        self._last_log_at[channel] = time.time()

        logger.warning(
            "WebSocket updates lost for channel %s: %s (dropped %s). Its queue "
            "was flushed and a %s frame left in its place; further messages are "
            "discarded until the client reconnects.",
            channel, reason, _message_type(message) or "a frame",
            self.RESYNC_MESSAGE_TYPE,
        )

        queue = self.channels.get(channel)
        if queue is None:
            # Nothing queued yet — the next send is a no-op, and the client
            # will be told when it reconnects. Nothing to flush or inject.
            return

        while not queue.empty():
            queue.get_nowait()

        # math.inf, not the usual TTL: this frame is the client's only way to
        # learn it is out of sync. Letting it expire would put the channel back
        # in the silent state this whole class exists to remove.
        queue.put_nowait((math.inf, {
            "type": "broadcast",
            "data": {"type": self.RESYNC_MESSAGE_TYPE, "reason": reason},
        }))

    def _count_discard(self, channel: str) -> None:
        """Tally a message dropped for an already-broken channel."""
        self._discarded[channel] = self._discarded.get(channel, 0) + 1

        now = time.time()
        last = self._last_log_at.get(channel, 0.0)
        if now - last < self.drop_log_window:
            return

        logger.warning(
            "WebSocket updates still lost for channel %s: %d further frames "
            "discarded in the last %.0fs.",
            channel, self._discarded[channel], now - last,
        )
        self._discarded[channel] = 0
        self._last_log_at[channel] = now

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    async def group_discard(self, group: str, channel: str) -> None:
        """Forget a channel once it belongs to no group at all.

        Called from the consumer's ``disconnect``. Dropping the queue matters
        for a broken channel: its resync frame never expires, so the base
        class's own cleanup (which runs when a queue empties) would never
        reclaim it.
        """
        await super().group_discard(group, channel)

        if any(channel in channels for channels in self.groups.values()):
            return  # still subscribed elsewhere

        self._broken.discard(channel)
        self._discarded.pop(channel, None)
        self._last_log_at.pop(channel, None)
        self.channels.pop(channel, None)


def _copy_message(message: dict) -> dict:
    """A copy of ``message`` that shares no mutable value with it, like the library's ``deepcopy``.

    Broadcast payloads are JSON trees: ``_copy_tree`` copies them several times
    faster than ``deepcopy`` (no memo, no per-type dispatch through ``copy``).
    Unlike ``deepcopy``, a sub-object referenced twice is copied twice: the
    consumers only serialize what they receive. A tree too deep for the
    recursion limit goes through ``deepcopy``, as before.
    """
    try:
        return _copy_tree(message)
    except RecursionError:
        return copy.deepcopy(message)


def _copy_tree(value: Any) -> Any:
    """Copy dicts and lists (exact types) level by level; keep immutable scalars; ``deepcopy`` the rest."""
    kind = type(value)
    if kind is dict:
        return {key: _copy_tree(item) for key, item in value.items()}
    if kind is list:
        return [_copy_tree(item) for item in value]
    if kind is str or kind is int or kind is float or kind is bool or value is None:
        return value
    return copy.deepcopy(value)


def _coalescable_delta(message: dict) -> dict | None:
    """The ``data`` of a broadcast stream delta that may be merged, else ``None``.

    Only the exact envelope the agents build qualifies: ``{"type": "broadcast",
    "data": {"type": "stream_block_delta", ..., "text": <str>}}``. Anything else
    is sent as it is, like any other message.
    """
    data = message.get("data")
    # Most frequent miss first: any other message stops at its ``data.type``.
    if type(data) is not dict or data.get("type") != STREAM_DELTA_TYPE:
        return None
    if type(data.get("text")) is not str or message.get("type") != "broadcast" or len(message) != 2:
        return None
    return data


def _session_of(message: dict) -> Any:
    """``data.session_id`` of a broadcast envelope, or ``None``."""
    data = message.get("data")
    return data.get("session_id") if type(data) is dict else None


def _message_type(message: dict | None) -> str | None:
    """Best-effort ``data.type`` of a broadcast envelope, for logging only.

    Never the payload itself: a single ``session_items_added`` carries the full
    content of its items, which runs to megabytes.
    """
    if not isinstance(message, dict):
        return None
    data = message.get("data")
    if isinstance(data, dict) and isinstance(data.get("type"), str):
        return data["type"]
    kind = message.get("type")
    return kind if isinstance(kind, str) else None
