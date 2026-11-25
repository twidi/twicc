"""The TwiCC client id of a delivered Codex send: ``tw1-<origin>-<admission ms, base 36>-<request_id>``.

The source user line carries the client id, so it tells the origin of the send and its admission instant.
Any value that does not parse as a ``tw1-`` id (a bare id, a foreign client id) reads as a plain client id.
Design: ``docs/plans/2026-11-24-codex-question-state-design.md`` §5.3.
"""

from datetime import UTC, datetime, timedelta
from typing import NamedTuple

ORIGIN_CODES: dict[str, str] = {"human": "h", "agent": "a", "internal": "i"}
_ORIGINS_BY_CODE = {code: origin for origin, code in ORIGIN_CODES.items()}

_PREFIX = "tw1"
_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
_MILLISECOND = timedelta(milliseconds=1)
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class ParsedClientId(NamedTuple):
    origin: str  # "human", "agent" or "internal"
    admitted_at: datetime
    request_id: str


def admission_instant() -> datetime:
    """Now, in UTC, truncated to the millisecond: the precision the client id keeps."""
    now = datetime.now(UTC)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def _to_base36(number: int) -> str:
    text = ""
    while True:
        number, digit = divmod(number, 36)
        text = _DIGITS[digit] + text
        if not number:
            return text


def build_client_id(origin: str, admitted_at: datetime, request_id: str) -> str:
    """Build the client id; sub-millisecond precision of ``admitted_at`` is dropped."""
    code = ORIGIN_CODES.get(origin)
    if code is None:
        raise ValueError(f"unknown client id origin: {origin!r}")
    if not request_id:
        raise ValueError("a client id needs a request id")
    milliseconds = (admitted_at - EPOCH) // _MILLISECOND
    if milliseconds < 0:
        raise ValueError(f"a client id needs an admission after the epoch, not {admitted_at!r}")
    return f"{_PREFIX}-{code}-{_to_base36(milliseconds)}-{request_id}"


def parse_client_id(value: object) -> ParsedClientId | None:
    """The parts of a ``tw1-`` client id, or ``None`` for any other or malformed value."""
    if not isinstance(value, str):
        return None
    parts = value.split("-", 3)
    if len(parts) != 4:
        return None
    prefix, code, milliseconds, request_id = parts
    origin = _ORIGINS_BY_CODE.get(code)
    if prefix != _PREFIX or origin is None or not request_id:
        return None
    # `int(…, 36)` alone also takes upper case, signs, spaces and underscores.
    if not milliseconds or any(character not in _DIGITS for character in milliseconds):
        return None
    try:
        admitted_at = EPOCH + timedelta(milliseconds=int(milliseconds, 36))
    except (ValueError, OverflowError, OSError):
        return None
    return ParsedClientId(origin, admitted_at, request_id)


def client_boundary(parsed: ParsedClientId) -> dict:
    """The admission boundary of a ``tw1-`` line: its admission instant, no batch selected."""
    return {"at": parsed.admitted_at.isoformat(), "line": None, "batch_ids": [], "excluded_batch_ids": []}
