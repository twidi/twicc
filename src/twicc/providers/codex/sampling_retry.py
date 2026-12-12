"""Detect a Codex turn that waits for a model-request retry.

Codex retries a failed model request on its own, inside the turn. Two
sources describe the wait:

- **The ``error`` notification with ``willRetry: true``.** Codex sends it
  from the second attempt on (``"Reconnecting... 2/5"``), for the first one
  when the server asks for a wait of 10 s or more, or while it waits for the
  network. It never carries the delay.
- **Codex's own log database** (``$CODEX_HOME/logs_<N>.sqlite``). It is the
  only source of the delay, and of the first retry when Codex keeps it quiet
  (a short wait): a ``codex_core::responses_retry`` warning ``retrying
  response stream`` whose fields give the attempt (``retries``,
  ``max_retries``), the ``delay`` and the ``http_status_code``. A ``429 Too
  Many Requests`` with a server-given delay can keep a turn waiting for
  several minutes, with the user seeing only "thinking".

The log database is an internal Codex format: every read is best effort and
returns ``None`` on any surprise (no file, other schema, other wording).
"""

from __future__ import annotations

import logging
import math
import re
import sqlite3
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from typing import NamedTuple

from twicc import provider_homes
from twicc.core.ui_messages import ui_message

logger = logging.getLogger(__name__)

# The ``tracing`` target of the retry warning in the log database.
RETRY_LOG_TARGET = "codex_core::responses_retry"

# Shorter waits are normal retries: no label, so nothing flashes.
MIN_SHOWN_DELAY_SECONDS = 10.0

# The message of the retry warning. The same target also logs a network wait
# ("stream connection failed; waiting to retry"), which is not a retry.
_RETRY_MESSAGE = "retrying response stream"
# The warning's fields, written ``name=value`` after the message. A field name
# is preceded by a space, so ``retries`` never matches inside ``max_retries``.
_RETRIES = re.compile(r"(?:^|\s)retries=(\d+)\b")
_MAX_RETRIES = re.compile(r"(?:^|\s)max_retries=(\d+)\b")
_HTTP_STATUS = re.compile(r"(?:^|\s)http_status_code=(\d{3})\b")
# ``delay`` is a Rust ``Duration`` in its debug form: ``449.999771347s``,
# ``250ms``, ``500µs``.
_DELAY = re.compile(r"(?:^|\s)delay=(\d+(?:\.\d+)?)(ns|µs|us|ms|s)(?=\s|$)")
_DELAY_UNIT_SECONDS = {"ns": 1e-9, "µs": 1e-6, "us": 1e-6, "ms": 1e-3, "s": 1.0}
_ATTEMPT = re.compile(r"\b(\d+)/(\d+)\b")
_LOG_DB_NAME = re.compile(r"^logs_(\d+)\.sqlite$")


class SamplingRetry(NamedTuple):
    """One announced retry of the turn's model request."""

    # Epoch seconds of the announcement.
    announced_at: float
    # Epoch seconds of the next attempt; ``None`` when Codex did not say.
    retry_at: float | None
    # HTTP status of the failed request, when known.
    status: int | None
    attempt: int | None
    max_attempts: int | None


def parse_retry_warning(body: str, announced_at: float) -> SamplingRetry | None:
    """Read a ``codex_core::responses_retry`` warning, or ``None`` for other wording."""
    if _RETRY_MESSAGE not in body:
        return None
    delay = _DELAY.search(body)
    if delay is None:
        return None
    retries = _RETRIES.search(body)
    max_retries = _MAX_RETRIES.search(body)
    status = _HTTP_STATUS.search(body)
    return SamplingRetry(
        announced_at=announced_at,
        retry_at=announced_at + float(delay.group(1)) * _DELAY_UNIT_SECONDS[delay.group(2)],
        status=int(status.group(1)) if status else None,
        attempt=int(retries.group(1)) if retries else None,
        max_attempts=int(max_retries.group(1)) if max_retries else None,
    )


def retry_from_notification(message: str, status: int | None, announced_at: float) -> SamplingRetry:
    """Describe a ``willRetry`` error notification (``"Reconnecting... 2/5"``)."""
    match = _ATTEMPT.search(message or "")
    return SamplingRetry(
        announced_at=announced_at,
        retry_at=None,
        status=status,
        attempt=int(match.group(1)) if match else None,
        max_attempts=int(match.group(2)) if match else None,
    )


def _log_database() -> Path | None:
    """The newest ``logs_<N>.sqlite`` of the Codex home, or ``None``."""
    best: tuple[int, Path] | None = None
    try:
        for path in provider_homes.codex_home().path.iterdir():
            match = _LOG_DB_NAME.match(path.name)
            if match and (best is None or int(match.group(1)) > best[0]):
                best = (int(match.group(1)), path)
    except OSError:
        return None
    return best[1] if best else None


def latest_logged_retry(thread_id: str, since: float) -> SamplingRetry | None:
    """Read the newest retry warning of ``thread_id`` logged after ``since``.

    Blocking (SQLite): run it off the event loop. The query uses Codex's
    ``(thread_id, ts)`` index and reads one row.
    """
    database = _log_database()
    if database is None:
        return None
    try:
        connection = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True, timeout=0.5)
    except sqlite3.Error:
        return None
    try:
        row = connection.execute(
            "SELECT ts, ts_nanos, feedback_log_body FROM logs"
            " WHERE thread_id = ? AND ts >= ? AND target = ? AND feedback_log_body LIKE ?"
            " ORDER BY ts DESC, ts_nanos DESC, id DESC LIMIT 1",
            (thread_id, math.floor(since), RETRY_LOG_TARGET, f"%{_RETRY_MESSAGE}%"),
        ).fetchone()
    except sqlite3.Error:
        logger.debug("Cannot read the Codex log database %s", database, exc_info=True)
        return None
    finally:
        connection.close()
    if row is None:
        return None
    announced_at = row[0] + (row[1] or 0) / 1e9
    if announced_at <= since or not isinstance(row[2], str):
        return None
    return parse_retry_warning(row[2], announced_at)


def retry_label(retry: SamplingRetry, now: float) -> tuple[str, dict] | None:
    """English status label and its UI message, or ``None`` when nothing is due.

    A known delay reads as the time of the next attempt, so the label never
    needs a refresh while it waits. ``time`` is the server's local ``HH:MM``;
    ``retry_at_ms`` lets the browser show it in its own time zone. Once the
    delay is over, the new attempt is in flight: no label (the next failure
    announces itself again).
    """
    if retry.retry_at is not None:
        if retry.retry_at <= now:
            return None
        clock = datetime.fromtimestamp(retry.retry_at).strftime("%H:%M")
        params = {"time": clock, "retry_at_ms": round(retry.retry_at * 1000)}
        if retry.status == HTTPStatus.TOO_MANY_REQUESTS:
            return (
                f"waiting after reaching a request limit, retrying around {clock}",
                ui_message("backend.codex.retryAfterRequestLimit", params),
            )
        if retry.status is not None:
            return (
                f"waiting after an HTTP {retry.status} error, retrying at about {clock}",
                ui_message("backend.codex.retryAfterHttpError", {"status": retry.status, **params}),
            )
        return f"waiting, retrying at about {clock}", ui_message("backend.codex.retryAfterDelay", params)
    if retry.attempt is not None and retry.max_attempts is not None:
        return (
            f"reconnecting (attempt {retry.attempt} of {retry.max_attempts})",
            ui_message("backend.codex.reconnectingAttempt",
                       {"attempt": retry.attempt, "max": retry.max_attempts}),
        )
    return "reconnecting", ui_message("backend.codex.reconnecting")
