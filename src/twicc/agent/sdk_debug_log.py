"""Append-only JSONL debug logs of the raw SDK traffic, shared by the Claude Code and Codex loggers.

Each line is ``{"direction": "sent"|"received", "timestamp": ISO 8601, "data": ...}``, serialized
with ``orjson`` (compact separators).

The loggers write one line per SDK message, stream deltas included, on the event loop: tens of
lines per second while a session streams. Opening and closing the file for each line, and
encoding it with the stdlib ``json`` module, cost about 200 µs of event-loop CPU per line
(measured, ``CLAUDE_MSG_LOOP_REPORT.md`` of 2026-12-01). So each file stays open between lines:

- A file opens at its first line, unbuffered (``buffering=0``): each line is written in append
  mode, on disk at once, as before.
- The agent closes its session's file when it dies (``BaseAgent._transition_to_dead``). A line
  written later (a late SDK message) reopens it.
- At most :data:`MAX_OPEN_FILES` files stay open. A new file closes the least recently written one,
  which reopens at its next line.
- One lock guards the table and the writes: the Codex approval lines come from an SDK worker
  thread.

A failed write (disk full, quota, file size limit) is logged and closes the handle. When it left a
part of its line in the file, the next line of that file starts on a new line, so only the torn
line is unreadable.

A file that is deleted or renamed while it is open keeps the lines written to its open handle,
until that handle closes.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from datetime import datetime, UTC
from io import FileIO
from pathlib import Path
from typing import Any

import orjson

logger = logging.getLogger(__name__)

#: Most files kept open at the same time, over every provider.
MAX_OPEN_FILES = 64

# The integers ``orjson`` encodes natively: signed and unsigned 64-bit.
_INT_MIN, _INT_MAX = -(2**63), 2**64 - 1

_lock = threading.Lock()
_open_files: OrderedDict[Path, FileIO] = OrderedDict()
# Files whose last write failed after a part of its line reached the disk.
_torn: set[Path] = set()


def encode_line(direction: str, data: Any) -> bytes:
    """One log line, newline included.

    ``orjson`` refuses integers beyond 64 bits and non-string dict keys (``default`` is not called
    for them). The CLI is JavaScript: it can write integers up to about 1e21 without an exponent.
    Then the line is encoded again from a copy where each such integer is an exact JSON number
    (``orjson.Fragment`` of its digits, as the stdlib ``json`` module wrote it) and dict keys are
    converted like the stdlib does (``OPT_NON_STR_KEYS``).
    """
    line = {"direction": direction, "timestamp": datetime.now(UTC).isoformat(), "data": data}
    try:
        return orjson.dumps(line, default=str) + b"\n"
    except TypeError:
        return orjson.dumps(_exact_big_ints(line), default=str, option=orjson.OPT_NON_STR_KEYS) + b"\n"


def _exact_big_ints(value: Any) -> Any:
    """A copy of ``value`` where every integer ``orjson`` refuses is a JSON number fragment."""
    if isinstance(value, dict):
        return {str(key) if _big_int(key) else key: _exact_big_ints(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_exact_big_ints(item) for item in value]
    if _big_int(value):
        return orjson.Fragment(str(value))
    return value


def _big_int(value: Any) -> bool:
    return type(value) is int and not _INT_MIN <= value <= _INT_MAX


def append_line(path: Path, direction: str, data: Any) -> None:
    """Append one line to ``path``. Never raises: a failure is logged, the line is lost."""
    try:
        line = encode_line(direction, data)
    except Exception:
        logger.exception("Failed to encode SDK log line for %s", path)
        return
    with _lock:
        if path in _torn:
            line = b"\n" + line
        try:
            file = _file_for(path)
        except Exception:
            logger.exception("Failed to open SDK log file %s", path)
            return
        written = 0
        try:
            # An unbuffered write may write a part only (disk full, quota, file size limit).
            while written < len(line):
                count = file.write(line[written:])
                if not count:
                    raise OSError(f"short write: {written} of {len(line)} bytes")
                written += count
        except Exception:
            logger.exception("Failed to write SDK log line to %s", path)
            _close_locked(path)
            if written:
                _torn.add(path)
        else:
            _torn.discard(path)


def close(path: Path) -> None:
    """Close the open file of ``path``, if any (its next line reopens it)."""
    with _lock:
        _close_locked(path)


def _file_for(path: Path) -> FileIO:
    """The open file of ``path``, opened on first use; the caller holds ``_lock``."""
    file = _open_files.get(path)
    if file is not None:
        _open_files.move_to_end(path)
        return file
    while len(_open_files) >= MAX_OPEN_FILES:
        _close_locked(next(iter(_open_files)))
    path.parent.mkdir(parents=True, exist_ok=True)
    file = _open_files[path] = open(path, "ab", buffering=0)  # noqa: SIM115 - kept open on purpose
    return file


def _close_locked(path: Path) -> None:
    file = _open_files.pop(path, None)
    if file is not None:
        try:
            file.close()
        except Exception:
            logger.exception("Failed to close SDK log file %s", path)
