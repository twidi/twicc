"""Tests for the in-memory audio streams (twicc.tts.streams).

Every test runs its whole scenario inside one ``clock.run(...)``: streams,
futures and ``call_later`` timers belong to the loop that created them. The
loop follows a virtual clock: an expiry, a pace step or a lookahead takes its
exact delay on that clock and no real time.

A fake pump drives the stream's sink from an ``asyncio.Queue``.
"""

import asyncio
import logging
import re

import pytest

from tests.test_tts_part_audio import _frame
from tests.virtual_clock import VirtualClock
from twicc.tts import streams
from twicc.tts.audio_cache import speech_cache
from twicc.tts.openrouter import RATE_SCAN_BYTES, SpeechError
from twicc.tts.streams import (
    PART_TYPE_CHANGED,
    AudioStream,
    ending_of,
    get_stream,
    release_stream,
    start_stream,
    stream_from_bytes,
)

LOGGER_NAME = "twicc.tts.streams"
LABEL = {"model": "openai/gpt-4o-mini-tts", "voice": "Kore", "format": "mp3", "chars": 11}
HINTED_400 = "Provider returned 400. Check the model, the voice, the format and the text length."
# 1,000 samples per second, mono, 16 bits: 2,000 bytes per second.
PCM_TYPE = "audio/pcm;rate=1000;channels=1"


@pytest.fixture(autouse=True)
def _reset_streams_and_cache():
    streams._reset_for_tests()
    speech_cache.clear()
    yield
    streams._reset_for_tests()
    speech_cache.clear()


@pytest.fixture
def clock(monkeypatch):
    """The clock the streams read, and the loop of the scenario follows."""
    clock = VirtualClock()
    monkeypatch.setattr(streams, "time", clock)
    return clock


@pytest.fixture
def streams_log(caplog, monkeypatch):
    """Route the streams logger straight to caplog, at INFO.

    settings_test's ``disable_existing_loggers: True`` can disable this logger,
    depending on the suite's import order.
    """
    logger = logging.getLogger(LOGGER_NAME)
    monkeypatch.setattr(logger, "disabled", False)
    monkeypatch.setattr(logger, "propagate", False)
    monkeypatch.setattr(logger, "handlers", [caplog.handler])
    caplog.set_level(logging.INFO, logger=LOGGER_NAME)
    return caplog


def _speech_lines(caplog) -> list[str]:
    """The end-of-speech log lines (INFO), in order."""
    return [r.getMessage() for r in caplog.records if r.name == LOGGER_NAME and r.levelno == logging.INFO]


def _errors(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.name == LOGGER_NAME and r.levelno == logging.ERROR]


class FakePump:
    """A pump that runs the queued items in order.

    An item is a sink call ``(name, *args)`` (it returns after ``finish`` or
    ``fail``), ``("sleep", seconds)``, ``("raise", error)`` or ``("return",)``.
    """

    def __init__(self):
        self.queue = asyncio.Queue()
        self.cancelled = False

    def send(self, *item) -> None:
        self.queue.put_nowait(item)

    async def __call__(self, stream) -> None:
        try:
            while True:
                name, *args = await self.queue.get()
                if name == "sleep":
                    await asyncio.sleep(args[0])
                elif name == "raise":
                    raise args[0]
                elif name == "return":
                    return
                else:
                    getattr(stream, name)(*args)
                    if name in ("finish", "fail"):
                        return
        except asyncio.CancelledError:
            self.cancelled = True
            raise


async def _settle() -> None:
    """Let the ready tasks and callbacks run."""
    for _ in range(10):
        await asyncio.sleep(0)


async def _within(awaitable, seconds: float = 1.0):
    """Await *awaitable*, failing the test instead of hanging."""
    async with asyncio.timeout(seconds):
        return await awaitable


async def _await(future):
    """A coroutine that awaits *future*, for a waiter task (as the open view is)."""
    return await future


def _on_end_recorder():
    calls = []

    async def on_end(stream):
        calls.append((stream.id, stream.state))

    return calls, on_end


def test_ready_resolves_on_headers_and_fails_before_them(clock):
    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        assert stream.state == "opening"
        assert stream.label == LABEL
        assert get_stream(stream.id) is stream
        await _settle()
        assert not stream.ready.done()

        pump.send("set_headers", "audio/mpeg", "gen-1")
        assert await _within(stream.ready) is None
        assert (stream.state, stream.content_type, stream.generation_id) == ("running", "audio/mpeg", "gen-1")
        pump.send("finish")

        failing = FakePump()
        failed = start_stream(failing, label=LABEL)
        failing.send("fail", SpeechError(HINTED_400, upstream_status=400))
        with pytest.raises(SpeechError) as exc_info:
            await _within(failed.ready)
        assert exc_info.value.message == HINTED_400
        assert (failed.state, failed.error, failed.upstream_status) == ("failed", HINTED_400, 400)
        assert failed.content_type is None
        await _settle()

    clock.run(scenario())


def test_append_wakes_waiting_readers(clock):
    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        pump.send("set_headers", "audio/mpeg", None)
        await _within(stream.ready)

        readers = [asyncio.create_task(stream.wait_for_more(0)) for _ in range(2)]
        await _settle()
        assert not any(reader.done() for reader in readers)

        pump.send("append", b"")  # an empty chunk is no new data
        await _settle()
        assert not any(reader.done() for reader in readers)

        pump.send("append", b"abc")
        await _within(asyncio.gather(*readers))
        assert bytes(stream.data) == b"abc"

        # Bytes past the offset are there already: no wait.
        await _within(stream.wait_for_more(2))
        later = asyncio.create_task(stream.wait_for_more(3))
        await _settle()
        assert not later.done()
        pump.send("append", b"d")
        await _within(later)
        assert bytes(stream.data) == b"abcd"

        # The end wakes a reader with nothing more to read.
        last = asyncio.create_task(stream.wait_for_more(4))
        await _settle()
        assert not last.done()
        pump.send("finish")
        await _within(last)
        assert stream.state == "complete"

    clock.run(scenario())


def test_first_audio_and_generation_times_are_measured(clock):
    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        pump.send("sleep", 0.05)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("append", b"")
        await _within(stream.ready)
        await _settle()
        assert stream.first_audio_ms is None  # an empty chunk is not audio

        pump.send("append", b"a")
        await _within(stream.wait_for_more(0))
        first_audio_ms = stream.first_audio_ms
        assert first_audio_ms >= 50
        assert stream.generation_ms is None

        pump.send("sleep", 0.05)
        pump.send("append", b"b")
        pump.send("finish")
        await _within(stream.wait_for_more(2))
        assert stream.state == "complete"
        assert stream.first_audio_ms == first_audio_ms  # set on the first audio only
        assert stream.generation_ms >= first_audio_ms + 50

    clock.run(scenario())


def test_a_finished_stream_lives_until_released(monkeypatch, clock):
    # A playback lasts far longer than its download: the id must outlive the pump.
    monkeypatch.setattr(streams, "UNCLAIMED_TTL", 0.05)

    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        stream.claimed = True
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("append", b"audio")
        pump.send("finish")
        await _within(stream.ready)
        await _settle()
        assert stream.state == "complete"

        await asyncio.sleep(0.2)
        assert get_stream(stream.id) is stream
        assert bytes(stream.data) == b"audio"
        assert ending_of(stream.id) == {"state": "complete", "error": None}

        release_stream(stream.id)
        assert get_stream(stream.id) is None
        assert ending_of(stream.id) == {"state": "unknown", "error": None}

    clock.run(scenario())


def test_release_cancels_a_running_pump(clock):
    async def scenario():
        calls, on_end = _on_end_recorder()

        # Before the headers: the open view's pending ready fails.
        pump = FakePump()
        stream = start_stream(pump, label=LABEL, on_end=on_end)
        waiter = asyncio.create_task(_await(stream.ready))
        await _settle()
        release_stream(stream.id)
        assert stream.state == "released"
        with pytest.raises(SpeechError) as exc_info:
            await _within(waiter)
        assert exc_info.value.message == "Text-to-speech stopped"
        await _settle()
        assert pump.cancelled
        assert stream._task.cancelled()
        assert ending_of(stream.id) == {"state": "unknown", "error": None}

        # While the audio streams.
        pump = FakePump()
        running = start_stream(pump, label=LABEL, on_end=on_end)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("append", b"abc")
        await _within(running.wait_for_more(0))
        release_stream(running.id)
        await _settle()
        assert pump.cancelled
        assert running.state == "released"
        assert get_stream(running.id) is None

        assert calls == []

    clock.run(scenario())


def test_release_wakes_a_waiting_reader(clock):
    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        pump.send("set_headers", "audio/mpeg", None)
        await _within(stream.ready)

        reader = asyncio.create_task(stream.wait_for_more(0))
        await _settle()
        assert not reader.done()
        release_stream(stream.id)
        await _within(reader)
        assert stream.state == "released"

        # A reader that comes after the release does not wait either.
        await _within(stream.wait_for_more(0))

    clock.run(scenario())


def test_release_after_complete_lets_on_end_finish(clock):
    async def scenario():
        ended = []

        async def slow_on_end(stream):
            await asyncio.sleep(0.05)
            ended.append(stream.state)

        pump = FakePump()
        stream = start_stream(pump, label=LABEL, on_end=slow_on_end)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("append", b"audio")
        pump.send("finish")
        await _within(stream.ready)
        await _settle()  # the pump returned, on_end sleeps
        assert stream.state == "complete"

        release_stream(stream.id)
        assert get_stream(stream.id) is None
        assert stream.state == "complete"  # the end state is kept for on_end
        await _within(stream._task)
        assert not stream._task.cancelled()
        assert not pump.cancelled
        assert ended == ["complete"]

        release_stream(stream.id)  # idempotent

    clock.run(scenario())


def test_unclaimed_timer_starts_when_ready_resolves(monkeypatch, clock):
    # The wait for the headers can last up to the upstream timeout: it never counts.
    monkeypatch.setattr(streams, "UNCLAIMED_TTL", 0.05)

    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        pump.send("sleep", 0.2)
        pump.send("set_headers", "audio/mpeg", None)
        await _within(stream.ready)
        assert get_stream(stream.id) is stream
        assert stream.state == "running"

        await asyncio.sleep(0.2)
        assert get_stream(stream.id) is None  # it expires from the headers on

    clock.run(scenario())


def test_unclaimed_stream_expires_and_cancels_its_pump(monkeypatch, clock):
    monkeypatch.setattr(streams, "UNCLAIMED_TTL", 0.05)

    async def scenario():
        calls, on_end = _on_end_recorder()
        pump = FakePump()
        stream = start_stream(pump, label=LABEL, on_end=on_end)
        pump.send("set_headers", "audio/mpeg", None)
        await _within(stream.ready)

        claimed_pump = FakePump()
        claimed = start_stream(claimed_pump, label=LABEL)
        claimed_pump.send("set_headers", "audio/mpeg", None)
        await _within(claimed.ready)
        claimed.claimed = True

        cached = stream_from_bytes(b"audio", "audio/mpeg", label=LABEL)

        await asyncio.sleep(0.2)
        assert pump.cancelled
        assert stream.state == "released"
        assert get_stream(stream.id) is None
        assert get_stream(cached.id) is None  # a cache hit has the same timer
        assert calls == []

        assert get_stream(claimed.id) is claimed
        assert not claimed_pump.cancelled
        claimed_pump.send("finish")
        await _settle()

    clock.run(scenario())


def test_safety_expiry_counts_from_the_last_touch(monkeypatch, clock):
    # Wide margins: the touches must land well before each deadline, even on a busy machine.
    monkeypatch.setattr(streams, "SAFETY_TTL", 0.2)

    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        stream.claimed = True
        pump.send("set_headers", "audio/mpeg", None)
        await _within(stream.ready)

        for _ in range(4):  # 0.4 s in all: twice the TTL
            await asyncio.sleep(0.1)
            assert get_stream(stream.id) is stream
            stream.touch()

        await asyncio.sleep(0.35)
        assert get_stream(stream.id) is None
        assert stream.state == "released"
        assert pump.cancelled

        cached = stream_from_bytes(b"audio", "audio/mpeg", label=LABEL)
        cached.claimed = True
        await asyncio.sleep(0.35)
        assert get_stream(cached.id) is None  # a cache hit has the same timer

    clock.run(scenario())


def test_the_log_line_writes_the_log_message(streams_log, clock):
    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        pump.send("fail", SpeechError("shown", log_message="logged"))
        with pytest.raises(SpeechError):
            await _within(stream.ready)
        await _within(stream._task)
        assert ending_of(stream.id) == {"state": "failed", "error": "shown"}

    clock.run(scenario())
    [line] = _speech_lines(streams_log)
    assert line.endswith("error='logged' outcome=failed")
    assert "shown" not in line


def test_unexpected_pump_error_fails_ready_and_logs(streams_log, clock):
    async def scenario():
        calls, on_end = _on_end_recorder()

        # An exception before the headers reaches the pending ready.
        boom = RuntimeError("boom")
        pump = FakePump()
        raised = start_stream(pump, label=LABEL, on_end=on_end)
        pump.send("raise", boom)
        with pytest.raises(RuntimeError) as exc_info:
            await _within(raised.ready)
        assert exc_info.value is boom
        await _within(raised._task)
        assert (raised.state, raised.error) == ("failed", "Text-to-speech failed")

        # A pump that returns without finish() or fail(), after its headers.
        pump = FakePump()
        returned = start_stream(pump, label=LABEL, on_end=on_end)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("append", b"abc")
        pump.send("return")
        await _within(returned.ready)
        await _within(returned._task)
        assert (returned.state, returned.error) == ("failed", "Text-to-speech failed")

        # The same before its headers: the pending ready gets the exception.
        pump = FakePump()
        early = start_stream(pump, label=LABEL, on_end=on_end)
        pump.send("return")
        with pytest.raises(RuntimeError):
            await _within(early.ready)
        await _within(early._task)
        assert (early.state, early.error) == ("failed", "Text-to-speech failed")

        # A failed stream still runs on_end, like any failed stream.
        assert calls == [(raised.id, "failed"), (returned.id, "failed"), (early.id, "failed")]

    clock.run(scenario())

    errors = _errors(streams_log)
    assert len(errors) == 3
    assert all(record.exc_info for record in errors)
    assert errors[0].exc_info[1].args == ("boom",)
    lines = _speech_lines(streams_log)
    assert len(lines) == 3
    assert all(line.endswith("outcome=failed") for line in lines)
    assert "bytes=3" in lines[1]


def test_a_cancelled_pump_task_settles_ready(clock):
    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        waiter = asyncio.create_task(_await(stream.ready))
        reader = asyncio.create_task(stream.wait_for_more(0))
        await _settle()

        stream._task.cancel()  # not through release_stream (a server shutdown, say)
        with pytest.raises(SpeechError) as exc_info:
            await _within(waiter)
        assert exc_info.value.message == "Text-to-speech stopped"
        await _within(reader)
        assert pump.cancelled
        assert stream._task.cancelled()
        assert ending_of(stream.id) == {"state": "failed", "error": "Text-to-speech stopped", "ui_message": {"key": "backend.tts.stopped", "params": {}}}

    clock.run(scenario())


def test_a_task_cancelled_before_its_first_step_ends_the_stream(streams_log, clock):
    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        # Cancelled before the task ran at all: ``_run`` never starts.
        stream._task.cancel()
        reader = asyncio.create_task(stream.wait_for_more(0))
        with pytest.raises(SpeechError) as exc_info:
            await _within(stream.ready)
        assert exc_info.value.message == "Text-to-speech stopped"
        await _within(reader)
        assert stream._task.cancelled()
        assert not pump.cancelled  # the pump never started
        assert ending_of(stream.id) == {"state": "failed", "error": "Text-to-speech stopped", "ui_message": {"key": "backend.tts.stopped", "params": {}}}

    clock.run(scenario())
    [line] = _speech_lines(streams_log)
    assert line.endswith("error='Text-to-speech stopped' outcome=failed")


def test_a_settle_after_a_cancelled_waiter_does_not_raise(clock):
    # A cancelled open view cancels the ready future it awaits.
    async def cancel_a_waiter(stream):
        waiter = asyncio.create_task(_await(stream.ready))
        await _settle()
        waiter.cancel()
        await _settle()
        assert stream.ready.cancelled()

    async def scenario():
        pump = FakePump()
        headers = start_stream(pump, label=LABEL)
        await cancel_a_waiter(headers)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("finish")
        await _within(headers._task)
        assert headers.state == "complete"
        assert headers._task.exception() is None

        pump = FakePump()
        failed = start_stream(pump, label=LABEL)
        await cancel_a_waiter(failed)
        pump.send("fail", SpeechError("Could not reach OpenRouter"))
        await _within(failed._task)
        assert failed.state == "failed"
        assert failed._task.exception() is None

        pump = FakePump()
        released = start_stream(pump, label=LABEL)
        await cancel_a_waiter(released)
        release_stream(released.id, outcome="cancelled")
        await _settle()
        assert released.state == "released"
        assert pump.cancelled

    clock.run(scenario())


def test_on_end_runs_for_complete_and_failed_only(clock):
    async def scenario():
        calls, on_end = _on_end_recorder()

        pump = FakePump()
        complete = start_stream(pump, label=LABEL, on_end=on_end)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("append", b"audio")
        pump.send("finish")
        await _within(complete._task)

        pump = FakePump()
        failed = start_stream(pump, label=LABEL, on_end=on_end)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("fail", SpeechError("OpenRouter did not answer in time"))
        await _within(failed._task)

        pump = FakePump()
        released = start_stream(pump, label=LABEL, on_end=on_end)
        pump.send("set_headers", "audio/mpeg", None)
        await _within(released.ready)
        release_stream(released.id)
        await _settle()

        pump = FakePump()
        cancelled = start_stream(pump, label=LABEL, on_end=on_end)
        await _settle()
        cancelled._task.cancel()
        await _settle()

        assert calls == [(complete.id, "complete"), (failed.id, "failed")]

        # Without on_end, a stream ends the same.
        pump = FakePump()
        plain = start_stream(pump, label=LABEL)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("finish")
        await _within(plain._task)
        assert plain.state == "complete"

    clock.run(scenario())


def test_on_end_error_is_logged_not_raised(streams_log, clock):
    async def scenario():
        async def broken_on_end(stream):
            raise RuntimeError("on_end broke")

        pump = FakePump()
        stream = start_stream(pump, label=LABEL, on_end=broken_on_end)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("finish")
        await _within(stream._task)
        assert stream._task.exception() is None
        assert stream.state == "complete"

    clock.run(scenario())

    errors = _errors(streams_log)
    assert len(errors) == 1
    assert errors[0].exc_info[1].args == ("on_end broke",)


def test_ending_of_maps_states(clock):
    async def scenario():
        pump = FakePump()
        stream = start_stream(pump, label=LABEL)
        assert ending_of(stream.id) == {"state": "running", "error": None}  # opening
        pump.send("set_headers", "audio/mpeg", None)
        await _within(stream.ready)
        assert ending_of(stream.id) == {"state": "running", "error": None}
        pump.send("finish")
        await _within(stream._task)
        assert ending_of(stream.id) == {"state": "complete", "error": None}

        pump = FakePump()
        failed = start_stream(pump, label=LABEL)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("fail", SpeechError("Could not reach OpenRouter"))
        await _within(failed._task)
        assert ending_of(failed.id) == {"state": "failed", "error": "Could not reach OpenRouter"}

        cached = stream_from_bytes(b"audio", "audio/mpeg", label=LABEL)
        assert ending_of(cached.id) == {"state": "complete", "error": None}

        assert ending_of("no-such-id") == {"state": "unknown", "error": None}

    clock.run(scenario())


def test_stream_from_bytes_is_complete_and_ready(clock):
    async def scenario():
        stream = stream_from_bytes(b"ID3audio", "audio/mpeg", label=LABEL)
        assert get_stream(stream.id) is stream
        assert await _within(stream.ready) is None
        assert (stream.state, stream.content_type, bytes(stream.data)) == ("complete", "audio/mpeg", b"ID3audio")
        assert stream.generation_id is None
        await _within(stream.wait_for_more(len(stream.data)))  # nothing more will come
        other = stream_from_bytes(b"ID3audio", "audio/mpeg", label=LABEL)
        assert other.id != stream.id
        assert len(stream.id) >= 32  # token_urlsafe(24): unguessable

    clock.run(scenario())


def test_one_log_line_per_speech_without_the_key(monkeypatch, streams_log, clock):
    monkeypatch.setattr(streams, "UNCLAIMED_TTL", 0.05)
    monkeypatch.setattr(streams, "SAFETY_TTL", 0.3)
    key = "sk-or-XYZ"

    async def scenario():
        def keyed_pump():
            pump = FakePump()

            async def run(stream):  # the closure holds the key, as the real pump does
                assert key
                await pump(stream)

            return pump, run

        # ok, then a release: one line.
        pump, run = keyed_pump()
        ok = start_stream(run, label=LABEL)
        ok.claimed = True
        pump.send("set_headers", "audio/mpeg", "gen-1")
        pump.send("append", b"12345")
        pump.send("finish")
        await _within(ok._task)
        release_stream(ok.id)
        release_stream(ok.id)

        # A release while the upstream runs, and the outcome the open view passes.
        for outcome in ("released", "cancelled"):
            pump, run = keyed_pump()
            stream = start_stream(run, label=LABEL)
            pump.send("set_headers", "audio/mpeg", "gen-2")
            await _within(stream.ready)
            release_stream(stream.id, *([] if outcome == "released" else [outcome]))
            await _settle()

        # An upstream error, then the open view's release: one line.
        pump, run = keyed_pump()
        error = start_stream(run, label=LABEL)
        pump.send("fail", SpeechError(HINTED_400, upstream_status=400))
        with pytest.raises(SpeechError):
            await _within(error.ready)
        release_stream(error.id)

        # A failure during the stream.
        pump, run = keyed_pump()
        failed = start_stream(run, label=LABEL)
        pump.send("set_headers", "audio/mpeg", None)
        pump.send("fail", SpeechError("Could not reach OpenRouter"))
        await _within(failed._task)

        # The two expiries.
        pump, run = keyed_pump()
        unread = start_stream(run, label=LABEL)
        pump.send("set_headers", "audio/mpeg", None)
        await _within(unread.ready)
        pump, run = keyed_pump()
        unreleased = start_stream(run, label=LABEL)
        unreleased.claimed = True
        pump.send("set_headers", "audio/mpeg", None)
        await _within(unreleased.ready)
        await asyncio.sleep(0.5)
        assert get_stream(unread.id) is None
        assert get_stream(unreleased.id) is None

        # A cache hit, then its release: one line.
        cached = stream_from_bytes(b"ID3audio", "audio/mpeg", label=LABEL)
        release_stream(cached.id)

        # The failed stream's release adds no line.
        release_stream(failed.id)

        # A speech in two parts: every part's generation id.
        pump, run = keyed_pump()
        split = start_stream(run, label=LABEL)
        pump.send("begin_part")
        pump.send("set_headers", "audio/mpeg", "g1")
        pump.send("append", b"12")
        pump.send("end_part")
        pump.send("begin_part")
        pump.send("add_part_headers", "audio/mpeg", "g2")
        pump.send("append", b"34")
        pump.send("end_part")
        pump.send("finish")
        await _within(split._task)

    clock.run(scenario())

    lines = _speech_lines(streams_log)
    outcomes = [line.rsplit("outcome=", 1)[1] for line in lines]
    assert outcomes == [
        "ok",
        "released",
        "cancelled",
        "upstream_error 400",
        "failed",
        "expired_unread",
        "expired_unreleased",
        "cached",
        "ok",
    ]
    for line in lines:
        assert line.startswith("TTS speech model=openai/gpt-4o-mini-tts voice=Kore format=mp3 chars=11 parts=")
    assert " parts=0 bytes=5 " in lines[0]  # a pump that marks no part
    assert " parts=2 bytes=4 " in lines[8]
    assert "generation=g1,g2 " in lines[8]
    assert "bytes=5 first_audio_ms=" in lines[0]
    assert "generation=gen-1" in lines[0]
    assert "generation_ms=None" not in lines[0]
    assert "generation=gen-2" in lines[1]
    assert re.search(r"bytes=8 first_audio_ms=None generation_ms=None duration_ms=\d+ generation=None ", lines[7])
    # Every line has its duration, and the user-safe error of a failed speech.
    assert all(re.search(r" duration_ms=\d+ ", line) for line in lines)
    errors = [line.split(" error=", 1)[1].rsplit(" outcome=", 1)[0] for line in lines]
    assert errors == [
        "None",
        "None",
        "None",
        repr(HINTED_400),
        "'Could not reach OpenRouter'",
        "None",
        "None",
        "None",
        "None",
    ]
    assert key not in streams_log.text


# -- Parts, pacing and lookahead. ----------------------------------------------


@pytest.fixture
def fast_pacing(monkeypatch):
    """Pacing on a test scale: a 0.1 s margin, a 0.05 s step, a 0.2 s lookahead."""
    monkeypatch.setattr(streams, "PACE_MARGIN", 0.1)
    monkeypatch.setattr(streams, "PACE_STEP", 0.05)
    monkeypatch.setattr(streams, "LOOKAHEAD_SECONDS", 0.2)


def _paced_stream(content_type: str) -> AudioStream:
    """A paced stream with its first part started and its headers (not registered: no timer)."""
    stream = AudioStream(LABEL)
    stream.begin_part()
    stream.set_headers(content_type, None)
    stream.pace()
    return stream


async def _returns_at_once(awaitable) -> None:
    """Await *awaitable*: it must not wait for a pace tick (0.05 s under ``fast_pacing``)."""
    await _within(awaitable, 0.02)


@pytest.fixture
def slow_pacing(monkeypatch):
    """Pacing with a 1 s step: a test that must not wait for a step can use a wide bound."""
    monkeypatch.setattr(streams, "PACE_MARGIN", 0.1)
    monkeypatch.setattr(streams, "PACE_STEP", 1.0)
    monkeypatch.setattr(streams, "LOOKAHEAD_SECONDS", 0.2)


async def _returns_before_a_slow_wait(awaitable) -> None:
    """Await *awaitable*: it must not wait for a 1 s step (``slow_pacing``) or a lookahead of 1 s or more."""
    await _within(awaitable, 0.5)


def test_parts_sum_their_generation_time(clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.begin_part()
        await asyncio.sleep(0.05)
        stream.set_headers(PCM_TYPE, "g1")
        stream.append(b"ab")
        stream.end_part()
        await asyncio.sleep(0.2)  # the wait between two parts is not generation time
        stream.begin_part()
        await asyncio.sleep(0.05)
        assert stream.add_part_headers(PCM_TYPE, "g2") is True
        stream.append(b"cd")
        stream.end_part()
        stream.finish()
        assert 100 <= stream.generation_ms < 250

    clock.run(scenario())


def test_added_generation_seconds_count_in_the_generation_time(clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.add_generation_seconds(1.5)  # the wait for the first part's text, before its request
        stream.begin_part()
        stream.set_headers(PCM_TYPE, None)
        stream.append(b"ab")
        stream.end_part()
        stream.add_generation_seconds(0.25)
        stream.finish()
        assert 1750 <= stream.generation_ms < 1850

    clock.run(scenario())


def test_fail_if_live_keeps_the_first_failure(clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.fail_if_live(SpeechError("first"))
        stream.fail_if_live(SpeechError("second"))
        assert (stream.state, stream.error) == ("failed", "first")

        complete = AudioStream(LABEL)
        complete.begin_part()
        complete.set_headers(PCM_TYPE, None)
        complete.finish()
        complete.fail_if_live(SpeechError("late"))
        assert (complete.state, complete.error) == ("complete", None)

    clock.run(scenario())


def test_finish_counts_a_part_still_open(clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.begin_part()
        await asyncio.sleep(0.05)
        stream.set_headers(PCM_TYPE, None)
        stream.finish()  # no end_part: the open part counts up to now
        assert stream.generation_ms >= 50

    clock.run(scenario())


def test_every_part_brings_its_generation_id(clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.begin_part()
        stream.set_headers("audio/mpeg", "g1")
        stream.begin_part()
        assert stream.add_part_headers("audio/mpeg", "g2") is True
        stream.begin_part()
        assert stream.add_part_headers("audio/mpeg", None) is True
        assert stream.generation_ids == ["g1", "g2"]
        assert stream.generation_id == "g1"
        assert stream.parts_sent == 3
        assert stream.state == "running"

    clock.run(scenario())


def test_begin_part_is_allowed_while_opening_or_running_only(clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.begin_part()  # the first part comes before any headers
        stream.set_headers("audio/mpeg", None)
        stream.end_part()
        stream.begin_part()
        stream.end_part()
        stream.finish()
        with pytest.raises(RuntimeError):
            stream.begin_part()
        assert stream.parts_sent == 2

    clock.run(scenario())


def test_end_part_needs_a_started_part(clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.begin_part()
        stream.set_headers("audio/mpeg", None)
        stream.end_part()
        with pytest.raises(RuntimeError):
            stream.end_part()  # that part ended already

    clock.run(scenario())


def test_a_later_part_with_another_type_fails_the_stream(clock):
    async def scenario():
        stream = AudioStream(LABEL)
        streams._register(stream)  # for ending_of
        stream.begin_part()
        stream.set_headers("audio/pcm;rate=44100;channels=1", "g1")
        stream.append(b"ab")
        stream.end_part()
        stream.begin_part()
        assert stream.add_part_headers("audio/pcm;rate=24000;channels=1", None) is False
        assert stream.state == "failed"
        assert ending_of(stream.id) == {"state": "failed", "error": PART_TYPE_CHANGED, "ui_message": {"key": "backend.tts.partFormatChanged", "params": {}}}
        assert stream.generation_ids == ["g1"]

    clock.run(scenario())


def test_an_unpaced_stream_delivers_everything_received(fast_pacing, clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.begin_part()
        stream.set_headers(PCM_TYPE, None)
        stream.append(b"\x00" * 2000)
        assert stream.deliverable() == len(stream.data) == 2000
        await _returns_at_once(stream.wait_for_more(1999))

    clock.run(scenario())


def test_a_paced_stream_delivers_up_to_the_position_plus_the_margin(fast_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        assert stream.byte_rate() == 2000.0
        assert stream.deliverable() == 0  # no audio yet
        stream.append(b"\x00" * 2000)
        assert 200 <= stream.deliverable() < 400  # (0 s + 0.1 s margin) * 2,000 B/s
        await asyncio.sleep(1)
        assert stream.deliverable() == 2000

    clock.run(scenario())


def test_a_paced_reader_wakes_as_the_position_advances(fast_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        stream.append(b"\x00" * 2000)
        offset = stream.deliverable() + 100  # 50 ms ahead at 2,000 B/s: not reached while settling
        reader = asyncio.create_task(stream.wait_for_more(offset))
        await _settle()
        assert not reader.done()  # no new append: only the position wakes it
        await _within(reader, 0.3)
        assert stream.deliverable() > offset

    clock.run(scenario())


def test_the_paced_limit_advances_by_whole_steps(fast_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        stream.append(b"\x00" * 2000)
        # 0.125 s after the first audio byte: in the middle of the third 0.05 s step.
        stream._first_audio_at = clock.monotonic() - 0.125
        within_step = stream.deliverable()
        assert 395 <= within_step <= 400  # (0.10 s step + 0.1 s margin) * 2,000 B/s
        await asyncio.sleep(0.01)  # still the same step: not one more byte
        assert stream.deliverable() == within_step
        stream._first_audio_at -= 0.05  # one step later
        assert 95 <= stream.deliverable() - within_step <= 105  # one 0.05 s step at 2,000 B/s

    clock.run(scenario())


def test_a_paced_reader_waits_for_the_step_that_delivers_its_offset(fast_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        stream.append(b"\x00" * 2000)
        stream._first_audio_at = clock.monotonic() - 0.025  # the middle of the first step
        offset = stream.deliverable() + 150  # delivered two steps later (100 bytes per step)
        started = clock.monotonic()
        await _within(stream.wait_for_more(offset), 0.3)
        assert stream.deliverable() > offset
        # The second next step starts 0.075 s later: never a busy wait before it, never much later.
        assert 0.07 <= clock.monotonic() - started <= 0.15

    clock.run(scenario())


def test_a_finished_paced_stream_still_paces_then_ends(fast_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        stream.append(b"\x00" * 2000)
        stream.end_part()
        stream.finish()
        offset = stream.deliverable() + 100  # 50 ms ahead at 2,000 B/s: not reached while settling
        assert offset < len(stream.data)
        reader = asyncio.create_task(stream.wait_for_more(offset))
        await _settle()
        assert not reader.done()
        await _within(reader, 0.3)
        assert stream.deliverable() > offset
        await _returns_at_once(stream.wait_for_more(len(stream.data)))  # nothing more comes

    clock.run(scenario())


def test_wait_for_lookahead_sleeps_until_the_audio_ahead_drops_below_the_lookahead(fast_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        stream.append(b"\x00" * 1000)  # 0.5 s of audio, 0.3 s past the 0.2 s lookahead
        started = clock.monotonic()
        await _within(stream.wait_for_lookahead())
        assert 0.25 <= clock.monotonic() - started < 0.6

    clock.run(scenario())


def test_unpace_delivers_everything_received(fast_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        stream.append(b"\x00" * 8000)  # 4 s of audio, far past the 0.1 s margin
        assert stream.deliverable() < len(stream.data)
        stream.unpace()
        assert stream.paced is False
        assert stream.deliverable() == len(stream.data)

    clock.run(scenario())


def test_pace_after_unpace_does_nothing(fast_pacing, clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.begin_part()
        stream.set_headers(PCM_TYPE, None)
        stream.unpace()
        stream.pace()
        assert stream.paced is False

    clock.run(scenario())


def test_unpace_wakes_a_paced_reader(slow_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        stream.append(b"\x00" * 2000)
        offset = stream.deliverable() + 100  # a received byte held by the pace until the 1 s step
        assert offset < len(stream.data)
        reader = asyncio.create_task(stream.wait_for_more(offset))
        await _settle()
        assert not reader.done()
        stream.unpace()
        await _returns_before_a_slow_wait(reader)
        assert stream.deliverable() > offset

    clock.run(scenario())


def test_unpace_wakes_a_pump_waiting_for_the_lookahead(slow_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        stream.append(b"\x00" * 8000)  # 4 s of audio, 3.8 s past the 0.2 s lookahead
        pump = asyncio.create_task(stream.wait_for_lookahead())
        await asyncio.sleep(0.01)
        assert not pump.done()
        stream.unpace()
        await _returns_before_a_slow_wait(pump)

    clock.run(scenario())


def test_wait_for_lookahead_returns_at_once_when_not_paced(fast_pacing, clock):
    async def scenario():
        stream = AudioStream(LABEL)
        stream.begin_part()
        stream.set_headers(PCM_TYPE, None)
        stream.append(b"\x00" * 1000)
        await _returns_at_once(stream.wait_for_lookahead())

    clock.run(scenario())


def test_wait_for_lookahead_without_audio_returns_at_once(fast_pacing, clock):
    async def scenario():
        stream = _paced_stream(PCM_TYPE)
        await _returns_at_once(stream.wait_for_lookahead())

    clock.run(scenario())


def test_an_unknown_byte_rate_disables_pacing_and_lookahead(fast_pacing, clock):
    async def scenario():
        stream = _paced_stream("audio/mpeg")
        stream.append(b"xxxx" * 1000)
        stream.end_part()
        assert stream.byte_rate() is None
        assert stream.deliverable() == len(stream.data)
        await _returns_at_once(stream.wait_for_lookahead())
        await _returns_at_once(stream.wait_for_more(len(stream.data) - 1))

    clock.run(scenario())


def test_an_unreadable_byte_rate_is_given_up_after_the_scan_size(monkeypatch, fast_pacing, clock):
    calls = []

    def counting(head):
        calls.append(len(head))
        return original(head)

    original = streams.mp3_frame_bitrates
    monkeypatch.setattr(streams, "mp3_frame_bitrates", counting)

    async def scenario():
        stream = _paced_stream("audio/mpeg")
        stream.append(b"x" * RATE_SCAN_BYTES)
        assert stream.byte_rate() is None
        stream.append(_frame())
        assert stream.byte_rate() is None  # no rescan of a growing buffer
        stream.end_part()
        assert stream.byte_rate() is None
        assert stream.deliverable() == len(stream.data)

    clock.run(scenario())
    assert calls == [RATE_SCAN_BYTES]


def test_a_constant_rate_stream_is_paced(fast_pacing, clock):
    async def scenario():
        frames = _frame() * 160  # past RATE_SCAN_BYTES: the rate is decided on the bytes alone
        constant = _paced_stream("audio/mpeg")
        constant.append(frames)
        assert constant.byte_rate() == 16000.0
        assert constant.deliverable() < len(constant.data)

    clock.run(scenario())


def test_frames_with_different_bitrates_make_the_rate_unknown(fast_pacing, clock):
    async def scenario():
        mixed = _paced_stream("audio/mpeg")
        mixed.append(_frame(bitrate_index=5) + _frame())
        mixed.end_part()
        assert mixed.byte_rate() is None
        assert mixed.deliverable() == len(mixed.data)

        same = _paced_stream("audio/mpeg")
        same.append(_frame() + _frame())
        same.end_part()
        assert same.byte_rate() == 16000.0

    clock.run(scenario())


def test_an_mp3_rate_is_not_decided_before_the_scan_size_or_the_part_end(fast_pacing, clock):
    async def scenario():
        running = _paced_stream("audio/mpeg")
        running.append(_frame())
        assert running.byte_rate() is None  # the first part still runs
        assert running.deliverable() == len(running.data)
        running.end_part()
        assert running.byte_rate() == 16000.0

        empty_first = _paced_stream("audio/mpeg")
        empty_first.end_part()  # no audio came: still undecided
        assert empty_first.byte_rate() is None
        empty_first.begin_part()
        assert empty_first.add_part_headers("audio/mpeg", None) is True
        empty_first.append(_frame())
        empty_first.end_part()
        assert empty_first.byte_rate() == 16000.0

    clock.run(scenario())
