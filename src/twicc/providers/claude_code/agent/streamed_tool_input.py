"""The live input of one streamed ``tool_use`` block, parsed only as far as the status line needs.

Claude streams a tool's input as ``input_json_delta`` chunks of a few dozen
characters. The status line ("Claude is …") shows small fields only (a path, a
pattern, a description): ``filter_tool_input`` drops the large ones. Parsing the
whole accumulated input at every chunk costs more than quadratic time on the
event loop (``json_repair`` in pure Python: 7.7 s for a 6 KB input), for fields
that are dropped right after.

So, while the block streams, only the first ``PARSE_PREFIX`` characters are
parsed, at most once per ``PARSE_INTERVAL``, and no more once the prefix is
complete. At the end of the block the input is complete JSON: one ``orjson``
parse gives it exactly, including a small field written after a large one
(the ``description`` of a long ``Bash`` command).

A streaming parse does not run ``json_repair`` either when it can avoid it: it
cost about 3 ms per parse of a 2 000-character prefix on the event loop (up to
1.7 s of CPU per minute while one tool input streams, measured 2026-12-01).
The prefix is a prefix of valid JSON, so ``_PrefixCloser`` scans each new chunk
once (container stack, string and escape state) and closes the prefix into
complete JSON for one ``orjson`` parse. It follows ``json_repair``'s rules for a
cut document, including its trailing-whitespace strip of the unterminated
string, and gives the exact JSON value where ``json_repair`` misreads the prefix
(a string ending with an escaped backslash, surrogate-pair escapes, an empty
string or object in an array). Where the end of the prefix is ambiguous (a
cut escape or number, a key without its value, an unterminated value ending
with ``,`` or ``}`` that ``json_repair`` cuts), ``json_repair`` still parses it.
"""

import re
import time
from collections.abc import Callable

import json_repair
import orjson

# The characters a streaming parse reads. The small fields come first in almost
# every call: measured on 21,020 local calls, 94 % need fewer, nearly all the
# others are long Bash commands, whose description comes after the command.
PARSE_PREFIX = 2000
# The shortest time between two streaming parses (seconds).
PARSE_INTERVAL = 0.1


class StreamedToolInput:
    """Accumulate the chunks of one ``tool_use`` input and parse them when the status line needs it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._chunks: list[str] = []
        self._prefix = ""
        self._closer = _PrefixCloser()
        self._parsed_length = 0
        self._parsed_at: float | None = None

    def add(self, chunk: str) -> dict | None:
        """Add *chunk*. Return the input parsed from the prefix when a parse is due, else None.

        A parse is due when the prefix grew since the last one, and either the
        interval has passed or the prefix is now complete (its last parse).
        """
        self._chunks.append(chunk)
        if len(self._prefix) < PARSE_PREFIX:
            added = chunk[:PARSE_PREFIX - len(self._prefix)]
            self._closer.feed(added, len(self._prefix))
            self._prefix += added
        if len(self._prefix) == self._parsed_length:
            return None
        now = self._clock()
        complete = len(self._prefix) == PARSE_PREFIX
        if self._parsed_at is not None and now - self._parsed_at < PARSE_INTERVAL and not complete:
            return None
        self._parsed_length, self._parsed_at = len(self._prefix), now
        parsed = self._closer.parse(self._prefix)
        if parsed is _AMBIGUOUS:
            parsed = json_repair.loads(self._prefix)
        return parsed if isinstance(parsed, dict) else None

    def final(self) -> dict | None:
        """The complete input, once the block ended: exact when it is valid JSON, else the prefix's."""
        try:
            parsed = orjson.loads("".join(self._chunks))
        except orjson.JSONDecodeError:
            parsed = json_repair.loads(self._prefix) if self._prefix else None
        return parsed if isinstance(parsed, dict) else None


# ``parse`` result when the end of the prefix is ambiguous: ``json_repair`` decides.
_AMBIGUOUS = object()
# The next character a string body stops at.
_STRING_STOP = re.compile(r'["\\]')
_WHITESPACE = " \t\r\n"
# Container phases: waiting for a key, for the colon, for a value, or after a value.
_KEY, _COLON, _VALUE, _AFTER = range(4)


class _PrefixCloser:
    """Incremental scan of a prefix of a JSON object, closed on demand into complete JSON.

    ``feed`` reads each new character once. ``parse`` closes the prefix (the
    unterminated string, a trailing comma, the open containers) and parses it
    with ``orjson``, or returns ``_AMBIGUOUS`` when only ``json_repair`` knows
    what it would make of the end.
    """

    def __init__(self) -> None:
        self._stack: list[str] = []     # "{" or "["
        self._phases: list[int] = []    # phase of each open container
        self._started = False           # the top-level object opened
        self._done = False              # the top-level object closed
        self._broken = False            # not a prefix of one JSON object
        self._in_string = False
        self._string_is_key = False
        self._string_start = 0          # index of the opening quote of the current string
        self._escape = 0                # 0; 1 after a backslash; 2 to 5 inside \uXXXX
        self._scalar = False            # inside a number or a literal
        self._last = ""                 # last token: a structural character, '"' (a string), "s" (a scalar)
        self._closed_empty = False      # the last token closed an empty container

    def feed(self, text: str, offset: int) -> None:
        """Scan ``text``, the characters of the prefix from index ``offset``."""
        index, length = 0, len(text)
        while index < length and not self._broken:
            if self._in_string:
                if self._escape == 1:
                    self._escape = 2 if text[index] == "u" else 0
                    index += 1
                    continue
                if self._escape:
                    self._escape = self._escape + 1 if self._escape < 5 else 0
                    index += 1
                    continue
                stop = _STRING_STOP.search(text, index)
                if stop is None:
                    return
                index = stop.end()
                if stop.group() == "\\":
                    self._escape = 1
                else:
                    self._in_string = False
                    self._phases[-1] = _COLON if self._string_is_key else _AFTER
                    self._last = '"'
                continue
            char = text[index]
            index += 1
            if self._scalar:
                if char not in _WHITESPACE and char not in ",]}":
                    continue
                self._scalar = False
                self._phases[-1] = _AFTER
                self._last = "s"
            if char in _WHITESPACE:
                continue
            last, self._last = self._last, char
            if self._done:
                self._broken = True
            elif char == "{" or char == "[":
                # Only one top-level object, and an inner container only where a value goes.
                if (self._started and (not self._stack or self._phases[-1] != _VALUE)) or (
                        not self._started and char != "{"):
                    self._broken = True
                else:
                    self._started = True
                    self._stack.append(char)
                    self._phases.append(_KEY if char == "{" else _VALUE)
            elif not self._stack:
                self._broken = True
            elif char == "}" or char == "]":
                phase = self._phases[-1]
                if (char == "}") != (self._stack[-1] == "{") or phase == _COLON or (
                        phase == _VALUE and self._stack[-1] == "{"):
                    self._broken = True
                    continue
                self._stack.pop()
                self._phases.pop()
                self._closed_empty = last in ("{", "[")
                if self._stack:
                    self._phases[-1] = _AFTER
                else:
                    self._done = True
            elif char == '"':
                phase = self._phases[-1]
                if phase not in (_KEY, _VALUE):
                    self._broken = True
                    continue
                self._in_string = True
                self._string_is_key = phase == _KEY
                self._string_start = offset + index - 1
            elif char == ":":
                if self._phases[-1] != _COLON:
                    self._broken = True
                    continue
                self._phases[-1] = _VALUE
            elif char == ",":
                if self._phases[-1] != _AFTER:
                    self._broken = True
                    continue
                self._phases[-1] = _KEY if self._stack[-1] == "{" else _VALUE
            else:
                if self._phases[-1] != _VALUE:
                    self._broken = True
                    continue
                self._scalar = True

    def parse(self, prefix: str) -> object:
        """The prefix parsed as ``json_repair`` would, or ``_AMBIGUOUS``."""
        if self._broken or not self._started or self._scalar:
            return _AMBIGUOUS
        if self._done:
            text = prefix
        else:
            text = self._closed(prefix)
            if text is None:
                return _AMBIGUOUS
        try:
            parsed = orjson.loads(text)
        except orjson.JSONDecodeError:
            return _AMBIGUOUS
        # In a cut document, json_repair strips the end of every string value ending with a newline.
        return parsed if self._done else _strip_newline_ends(parsed)

    def _closed(self, prefix: str) -> str | None:
        """``prefix`` closed into complete JSON, or None when its end is ambiguous."""
        if self._in_string:
            if self._string_is_key or self._escape:
                return None
            try:
                value = orjson.loads(prefix[self._string_start:] + '"')
            except orjson.JSONDecodeError:
                return None
            # json_repair strips the end of an unterminated string, and may read a trailing comma
            # or closing bracket as the end of the value: let it decide those.
            value = value.rstrip()
            if value.endswith((",", "}", "]")):
                return None
            body = prefix[:self._string_start] + orjson.dumps(value).decode()
        else:
            if self._json_repair_quirk(prefix):
                return None
            body = prefix.rstrip(_WHITESPACE)
            phase = self._phases[-1]
            if phase in (_KEY, _VALUE) and body.endswith(","):
                body = body[:-1]
            elif not (phase == _AFTER or (phase == _KEY and body.endswith("{"))
                      or (phase == _VALUE and body.endswith("["))):
                return None
        return body + "".join("}" if container == "{" else "]" for container in reversed(self._stack))

    def _json_repair_quirk(self, prefix: str) -> bool:
        """Ends where ``json_repair`` departs from the JSON it was given: let it decide.

        It drops an empty object or array in an array (``[{`` → ``[]``).
        """
        in_array = len(self._stack) >= 2 and self._stack[-2] == "["
        if self._last in ("{", "[") and in_array:
            return True
        return self._last in ("}", "]") and self._closed_empty and self._stack[-1] == "["


def _strip_newline_ends(value: object) -> object:
    """``value`` with every string value (not key) that ends with a newline right-stripped."""
    if isinstance(value, str):
        return value.rstrip() if value.endswith("\n") else value
    if isinstance(value, dict):
        return {key: _strip_newline_ends(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_strip_newline_ends(item) for item in value]
    return value
