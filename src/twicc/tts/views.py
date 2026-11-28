"""Text-to-speech REST endpoints: the speech audio by id, the speech model list, the peer speech facts, the open
waits and the unhandled stops.

A speech goes through four steps (design: ``docs/plans/2026-10-30-tts-streaming-design.md``):

- open (``POST /api/tts/speech/``): start the upstream call (OpenRouter, or the stored
  command of a script config) in the background, and answer an audio id once its headers
  arrive; a long text is sent in parts (:mod:`twicc.tts.parts`); a small model can adapt the
  text for speech first (:mod:`twicc.tts.adapt`);
- read (``GET /api/tts/audio/<id>/``): stream the audio bytes as they arrive, at the
  playback pace for a paced stream unless ``?buffered=1`` unpaces it (a 410 once the
  speech failed);
- ending (``GET /api/tts/audio/<id>/ending/``): how the speech ended;
- release (``DELETE /api/tts/audio/<id>/``): drop the audio id; a running upstream call stops.

The streams live in :mod:`twicc.tts.streams`. Every view is async and runs on the
one event loop of the ASGI server.

Every error before a body byte is a JSON ``{"error": ...}`` of these views, never
Django's error page (in DEBUG it shows frame locals, the key among them).
"""

import asyncio
import logging
import re

import orjson
from asgiref.sync import sync_to_async
from django.core.exceptions import RequestDataTooBig
from django.http import HttpResponse, JsonResponse, StreamingHttpResponse

from twicc.core.services.timeline_feed import FeedError
from twicc.tts import peer_speech_facts, stop_speech_facts, wait_speech_facts
from twicc.tts.openrouter import fetch_speech_models
from twicc.tts.service import SPEECH_FAILED, SpeechError, open_speech
from twicc.tts.streams import AudioStream, ending_of, get_stream, release_stream
from twicc.core.ui_messages import ui_message_text

logger = logging.getLogger(__name__)

# How a read with a ``Range`` header is answered (the decision of the plan's spike, Task 1):
# - "partial": a 206 with the received bytes from the offset, and ``Accept-Ranges: bytes``;
# - "full": the ``Range`` header is ignored (a plain read), and no ``Accept-Ranges`` is sent.
# "full" is the decision: Chrome on Android takes the end of a short ``206 bytes 0-L/*``
# answer to its first ``Range: bytes=0-`` as the end of the media.
RANGE_ANSWER = "full"

# The largest slice of audio that a read yields at once.
READ_SLICE = 64 * 1024

AUDIO_GONE = ui_message_text("The audio is no longer available", 'backend.tts.audioGone')
AUDIO_CUT = ui_message_text("The audio stopped before the end", 'backend.tts.audioCut')

_RANGE_PATTERN = re.compile(r"bytes=(\d+)-(\d*)")


def _error(message: str, status: int, **extra) -> JsonResponse:
    metadata = getattr(message, "ui_message", None)
    return JsonResponse({"error": message, **({"ui_message": metadata} if metadata else {}), **extra}, status=status)


def _method_not_allowed(allowed: str) -> JsonResponse:
    response = _error(ui_message_text("Method not allowed", 'backend.common.methodNotAllowed'), 405)
    response["Allow"] = allowed
    return response


def parse_range(header: str | None) -> tuple[int, int | None] | None:
    """``(N, M)`` from ``bytes=N-M``, ``(N, None)`` from ``bytes=N-``.

    None for anything else (another unit, a suffix range, several ranges, ``M < N``):
    the read is then a plain read.
    """
    if not header:
        return None
    match = _RANGE_PATTERN.fullmatch(header.strip())
    if match is None:
        return None
    start = int(match.group(1))
    end = int(match.group(2)) if match.group(2) else None
    if end is not None and end < start:
        return None
    return start, end


async def tts_speech(request):
    """POST /api/tts/speech/ — open existing text, script, or summary speech."""
    if request.method != "POST":
        return _method_not_allowed("POST")
    try:
        try:
            body = request.body
        except RequestDataTooBig:
            return _error(ui_message_text("The text is too long to send", 'backend.tts.textTooLong'), 413)
        try:
            data = orjson.loads(body)
        except orjson.JSONDecodeError:
            return _error(ui_message_text("Invalid JSON", 'backend.common.invalidJson'), 400)
        opened = await open_speech(data)
        return JsonResponse({"audio_id": opened.audio_id, "content_type": opened.content_type})
    except SpeechError as error:
        return _error(error.message, error.status, **({"ui_message": error.ui_message} if error.ui_message else {}), **error.extra)
    except Exception:
        logger.exception("TTS speech request failed")
        return _error(SPEECH_FAILED, 500)


def _gone() -> JsonResponse:
    return _error(AUDIO_GONE, 404)


def _cut() -> JsonResponse:
    return _error(AUDIO_CUT, 410)


def _audio_headers(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store"
    if RANGE_ANSWER == "partial":
        response["Accept-Ranges"] = "bytes"
    return response


async def _audio_body(stream: AudioStream, start: int, last: int | None):
    """The audio bytes of *stream* from *start*, as they become deliverable, in slices of ``READ_SLICE`` at most.

    A paced stream delivers its bytes at the playback pace (``AudioStream.deliverable``),
    also once it is complete or failed.

    *last* set: a range body, which ends after the byte *last*, already deliverable.
    *last* None: the body ends with the stream.

    Each slice is followed by one turn of the event loop. Sending a slice suspends
    nothing while the socket accepts it: without that turn, a body with bytes left
    to send would hold the loop, and every other task of the server, until its end.
    """
    offset = start
    while True:
        limit = stream.deliverable() if last is None else last + 1
        if offset < limit:
            end = min(limit, offset + READ_SLICE)
            yield bytes(stream.data[offset:end])
            offset = end
            await asyncio.sleep(0)
            continue
        # A released stream ends the body too: its reader is gone, or does not matter any more.
        if last is not None or stream.state == "released":
            return
        if stream.state == "complete" and offset >= len(stream.data):
            return
        if stream.state == "failed" and offset >= len(stream.data):
            # The abnormal end: the ASGI server closes the connection without the final
            # chunk, so the browser sees a cut audio, not a complete one. Uvicorn then logs
            # "Exception in ASGI application" with a traceback, once per failed stream that
            # still has a reader. This is expected, and rare.
            raise ConnectionAbortedError("The speech failed")
        await stream.wait_for_more(offset)


async def tts_audio(request, audio_id: str):
    """GET /api/tts/audio/<id>/ — read the audio. DELETE — release it.

    A plain read streams the audio from its start, as it arrives (at the playback
    pace for a paced stream). With ``?buffered=1``, it unpaces the stream first
    (``AudioStream.unpace``): every received byte comes at once, and the answer
    carries ``X-TwiCC-TTS-Unpaced: 1``. A ``Range`` read (with ``RANGE_ANSWER == "partial"``)
    answers the deliverable bytes from its offset, after waiting for the first one.

    A read of a failed speech is a 410: Chrome retries a cut read, and given the
    same bytes then the same cut, it hangs without an ``error`` event. A read
    already streaming when the speech fails ends abnormally instead.
    """
    if request.method == "DELETE":
        return _release(audio_id)
    if request.method != "GET":
        return _method_not_allowed("GET, DELETE")
    try:
        stream = get_stream(audio_id)
        if stream is None:
            return _gone()
        stream.claimed = True
        stream.touch()
        if stream.state == "failed":
            return _cut()
        requested = parse_range(request.headers.get("Range")) if RANGE_ANSWER == "partial" else None
        if requested is None:
            unpaced = request.GET.get("buffered") == "1"
            if unpaced:
                stream.unpace()
            response = StreamingHttpResponse(_audio_body(stream, 0, None), content_type=stream.content_type)
            if stream.state == "complete":
                response["Content-Length"] = str(len(stream.data))
            if unpaced:
                response["X-TwiCC-TTS-Unpaced"] = "1"
            return _audio_headers(response)
        start, end = requested
        await stream.wait_for_more(start)
        if stream.state == "released":
            return _gone()
        # The received bytes a read may send now: all of them, unless the stream is paced.
        received = stream.deliverable()
        if received <= start and stream.state == "failed":
            return _cut()
        if received > start:
            last = received - 1 if end is None else min(received - 1, end)
            total = len(stream.data) if stream.state == "complete" else "*"
            response = StreamingHttpResponse(
                _audio_body(stream, start, last), status=206, content_type=stream.content_type
            )
            response["Content-Range"] = f"bytes {start}-{last}/{total}"
            response["Content-Length"] = str(last - start + 1)
            return _audio_headers(response)
        # No byte from the offset: the speech completed before it.
        response = HttpResponse(status=416, content_type=stream.content_type)
        response["Content-Range"] = f"bytes */{len(stream.data)}"
        return _audio_headers(response)
    except Exception:
        logger.exception("TTS audio read failed")
        return _error(SPEECH_FAILED, 500)


def _release(audio_id: str) -> HttpResponse:
    """Drop the audio id; a running upstream call stops. A 204, also for an unknown id."""
    try:
        stream = get_stream(audio_id)
        if stream is not None:
            stream.touch()
        release_stream(audio_id)
        return HttpResponse(status=204)
    except Exception:
        logger.exception("TTS audio release failed")
        return _error(SPEECH_FAILED, 500)


async def tts_audio_ending(request, audio_id: str):
    """GET /api/tts/audio/<id>/ending/ — ``{"state", "error"}``: how the speech ended, without waiting."""
    if request.method != "GET":
        return _method_not_allowed("GET")
    try:
        stream = get_stream(audio_id)
        if stream is not None:
            stream.touch()
        return JsonResponse(ending_of(audio_id))
    except Exception:
        logger.exception("TTS audio ending failed")
        return _error(SPEECH_FAILED, 500)


async def tts_models(request):
    """GET /api/tts/models/ — the speech models (the settings pickers' choices); an empty list when unavailable."""
    if request.method != "GET":
        return _method_not_allowed("GET")
    return JsonResponse({"models": await fetch_speech_models()})


async def tts_peer_speech(request):
    """GET /api/tts/peer-speech/?event_ids=1,2 — ``{"items": [...]}``: the current facts of peer speech rows.

    One item per cited row of a peer speech kind (:func:`twicc.tts.peer_speech_facts.peer_speech_facts`), in
    request order; the other ids are absent. The web reader asks for them when it builds a peer sentence.
    """
    if request.method != "GET":
        return _method_not_allowed("GET")

    def read() -> list[dict]:
        event_ids = peer_speech_facts.parse_request(request.GET)
        facts = peer_speech_facts.peer_speech_facts(event_ids)
        return [facts[event_id]._asdict() for event_id in event_ids if event_id in facts]

    try:
        items = await sync_to_async(read)()
    except FeedError as error:
        return JsonResponse({"error": str(error), "ui_message": error.ui_message}, status=400)
    return JsonResponse({"items": items})


async def tts_wait_speech(request):
    """GET /api/tts/wait-speech/?event_ids=1,2 — ``{"items": [{"event_id", "open"}, ...]}``: whether waits are open.

    One item per cited ``awaiting_input.started`` row (:func:`twicc.tts.wait_speech_facts.open_waits`), in request
    order; the other ids are absent. The web reader asks for it just before it reads a wait.
    """
    if request.method != "GET":
        return _method_not_allowed("GET")

    def read() -> list[dict]:
        event_ids = peer_speech_facts.parse_request(request.GET)
        waits = wait_speech_facts.open_waits(event_ids)
        return [{"event_id": event_id, "open": waits[event_id]} for event_id in event_ids if event_id in waits]

    try:
        items = await sync_to_async(read)()
    except FeedError as error:
        return JsonResponse({"error": str(error), "ui_message": error.ui_message}, status=400)
    return JsonResponse({"items": items})


async def tts_stop_speech(request):
    """GET /api/tts/stop-speech/?event_ids=1,2 — ``{"items": [{"event_id", "unhandled"}, ...]}``: whether stops are
    unhandled.

    One item per cited ``turn.ended`` row (:func:`twicc.tts.stop_speech_facts.unhandled_stops`), in request order;
    the other ids are absent. The web reader asks for it just before it reads an error stop.
    """
    if request.method != "GET":
        return _method_not_allowed("GET")

    def read() -> list[dict]:
        event_ids = peer_speech_facts.parse_request(request.GET)
        stops = stop_speech_facts.unhandled_stops(event_ids)
        return [{"event_id": event_id, "unhandled": stops[event_id]} for event_id in event_ids if event_id in stops]

    try:
        items = await sync_to_async(read)()
    except FeedError as error:
        return JsonResponse({"error": str(error), "ui_message": error.ui_message}, status=400)
    return JsonResponse({"items": items})
