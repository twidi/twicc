"""The TwiCC client id: ``tw1-<origin>-<admission ms, base 36>-<request_id>``."""

from datetime import UTC, datetime, timedelta

import pytest

from twicc.providers.codex.client_ids import (
    ParsedClientId,
    admission_instant,
    build_client_id,
    client_boundary,
    parse_client_id,
)

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
AT = datetime(2026, 11, 25, 10, 0, 0, 123000, tzinfo=UTC)


def to_base36(number: int) -> str:
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    text = ""
    while True:
        number, digit = divmod(number, 36)
        text = digits[digit] + text
        if not number:
            return text


def test_build_and_parse_round_trip():
    value = build_client_id("agent", AT, "req-1")
    assert value == f"tw1-a-{to_base36((AT - EPOCH) // timedelta(milliseconds=1))}-req-1"
    assert parse_client_id(value) == ParsedClientId("agent", AT, "req-1")


def test_parse_keeps_dashes_in_request_id():
    assert parse_client_id(build_client_id("human", AT, "4f1c-77-aa")).request_id == "4f1c-77-aa"


@pytest.mark.parametrize(
    "value",
    [
        None,
        12,
        "",
        "tw1",
        "tw1-h",
        "tw1-h-zz",
        "tw1-x-1abc-req",
        "tw1-h-!!-req",
        "tw1-h-1abc-",
        "tw2-h-1abc-req",
        "tw1-h-zzzzzzzzzzzzzz-r",
        "8f9e3c2a-1111-2222-3333-444455556666",
    ],
)
def test_parse_rejects_malformed_tw1_ids(value):
    assert parse_client_id(value) is None


def test_admission_instant_is_millisecond_precision():
    assert admission_instant().microsecond % 1000 == 0


def test_client_boundary_has_no_selection():
    parsed = parse_client_id(build_client_id("human", AT, "r"))
    assert client_boundary(parsed) == {"at": AT.isoformat(), "line": None, "batch_ids": [], "excluded_batch_ids": []}


@pytest.mark.parametrize("value", ["tw1-h-1ABC-req", "tw1-h-+1abc-req", "tw1-h-1_abc-req", "tw1-h- 1abc-req"])
def test_parse_rejects_non_canonical_base36(value):
    # `int(..., 36)` accepts each of these; the client id writes lower-case digits only.
    assert parse_client_id(value) is None


@pytest.mark.parametrize(
    ("origin", "admitted_at", "request_id"),
    [("robot", AT, "r"), ("human", AT, ""), ("human", EPOCH - timedelta(milliseconds=1), "r")],
)
def test_build_rejects_unknown_origin_empty_request_id_and_pre_epoch_admission(origin, admitted_at, request_id):
    with pytest.raises(ValueError):
        build_client_id(origin, admitted_at, request_id)


def test_build_drops_sub_millisecond_precision():
    assert parse_client_id(build_client_id("internal", AT + timedelta(microseconds=999), "r")).admitted_at == AT
