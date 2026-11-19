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
"""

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
        self._parsed_length = 0
        self._parsed_at: float | None = None

    def add(self, chunk: str) -> dict | None:
        """Add *chunk*. Return the input parsed from the prefix when a parse is due, else None.

        A parse is due when the prefix grew since the last one, and either the
        interval has passed or the prefix is now complete (its last parse).
        """
        self._chunks.append(chunk)
        if len(self._prefix) < PARSE_PREFIX:
            self._prefix += chunk[:PARSE_PREFIX - len(self._prefix)]
        if len(self._prefix) == self._parsed_length:
            return None
        now = self._clock()
        complete = len(self._prefix) == PARSE_PREFIX
        if self._parsed_at is not None and now - self._parsed_at < PARSE_INTERVAL and not complete:
            return None
        self._parsed_length, self._parsed_at = len(self._prefix), now
        parsed = json_repair.loads(self._prefix)
        return parsed if isinstance(parsed, dict) else None

    def final(self) -> dict | None:
        """The complete input, once the block ended: exact when it is valid JSON, else the prefix's."""
        try:
            parsed = orjson.loads("".join(self._chunks))
        except orjson.JSONDecodeError:
            parsed = json_repair.loads(self._prefix) if self._prefix else None
        return parsed if isinstance(parsed, dict) else None
