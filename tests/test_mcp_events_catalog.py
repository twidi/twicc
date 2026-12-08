"""Frozen contracts, identities and deterministic external-events test seams."""

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import jsonschema
import orjson
import pytest

from tests.json_schema_helpers import validate_json
from tests.mcp_events_helpers import (
    Collector,
    ControlledVerification,
    FakeClock,
    FakeRegistry,
    FakeTransport,
    TransportResponse,
    append_assistant,
    assistant_content,
    write_transcript,
)
from twicc.mcp.events import SYSTEM_CLOCK
from twicc.mcp.events.catalog import (
    CAPABILITY_EXTENSION,
    EVENT_DEFINITION,
    EVENT_NAME,
    INPUT_SCHEMA,
    PAYLOAD_SCHEMA,
    canonical_identity,
    event_id,
    subscription_id,
)

AUTO_DENY_AT_SCHEMA = {
    "type": "string",
    "description": "ISO 8601 deadline; present only for an auto-deniable awaiting_user_input.",
}
AUTO_DENY_AT_DESCRIPTION = (
    "ISO 8601 deadline at which TwiCC resolves the request by itself (see auto_action); "
    "present only for an armed awaiting_user_input."
)
AUTO_ACTION_SCHEMA = {
    "type": "string",
    "enum": ["deny", "approve"],
    "description": "Only with auto_deny_at: what TwiCC does at that instant.",
}


def test_event_contract():
    assert EVENT_NAME == "session.concluded"
    assert CAPABILITY_EXTENSION == "io.modelcontextprotocol/events"
    assert EVENT_DEFINITION["name"] == EVENT_NAME
    assert EVENT_DEFINITION["delivery"] == ["webhook"]
    assert INPUT_SCHEMA["required"] == ["session_id"]
    assert INPUT_SCHEMA["additionalProperties"] is False
    assert set(INPUT_SCHEMA["properties"]) == {"session_id", "wait_background", "since_line_num"}
    assert INPUT_SCHEMA["properties"]["since_line_num"]["maximum"] == 2147483647
    assert INPUT_SCHEMA["properties"]["wait_background"]["description"] == (
        "A final message read while background work runs behind the agent (a subagent, background shell, Monitor, "
        "scheduled wake-up or goal) does not count; the event fires on the first confirmed logical answer read once that work "
        "has ended. If the agent then starts a new turn, the ignored message is skipped and the new turn's "
        "conclusion is delivered. If no new answer comes and the agent stays idle, no event fires; the ignored "
        "message stays readable with the session content tools (after a server restart it can still be delivered "
        "as replied once the background work has ended). A dead agent fires 'ended' carrying it."
    )
    assert "confirmed logical completion" in EVENT_DEFINITION["description"]
    assert "one second" in EVENT_DEFINITION["description"]
    assert "last relevant indexed answer" in EVENT_DEFINITION["description"]
    assert PAYLOAD_SCHEMA["required"] == ["session_id", "session_title", "reply"]
    assert "additionalProperties" not in PAYLOAD_SCHEMA
    assert PAYLOAD_SCHEMA["properties"]["reply"]["required"] == [
        "outcome",
        "line_num",
        "is_final",
        "since_line_num",
    ]


@pytest.mark.parametrize(
    "arguments",
    [
        {"session_id": "s"},
        {"session_id": "s", "wait_background": False, "since_line_num": 0},
        {"session_id": "s", "since_line_num": 2147483647},
        {"session_id": "s", "since_line_num": 3.0},
    ],
)
def test_valid_input(arguments):
    validate_json(arguments, INPUT_SCHEMA)


@pytest.mark.parametrize(
    "arguments",
    [
        {},
        {"session_id": ""},
        {"session_id": 1},
        {"session_id": "s", "outcome": "replied"},
        {"session_id": "s", "include_text": True},
        {"session_id": "s", "since_line_num": -1},
        {"session_id": "s", "since_line_num": 2147483648},
        {"session_id": "s", "since_line_num": True},
        {"session_id": "s", "wait_background": 1},
    ],
)
def test_invalid_input(arguments):
    with pytest.raises(jsonschema.ValidationError):
        validate_json(arguments, INPUT_SCHEMA)


@pytest.mark.parametrize("outcome", ["replied", "awaiting_user_input", "provider_error", "ended"])
def test_payload_contract(outcome):
    reply = {"outcome": outcome, "line_num": None, "is_final": None, "since_line_num": 0}
    data = {"session_id": "s", "session_title": None, "reply": reply}
    if outcome == "awaiting_user_input":
        data["request_type"] = "ask_user_question"
    elif outcome == "provider_error":
        reply["text"] = ""
    validate_json(data, PAYLOAD_SCHEMA)
    data["future_additive_field"] = True
    validate_json(data, PAYLOAD_SCHEMA)


def test_subscription_identity_exact_digest():
    arguments = {"wait_background": True, "session_id": "session-é", "since_line_num": 99}
    expected = b'{"session_id":"session-\xc3\xa9","wait_background":true}'
    assert canonical_identity(arguments) == expected
    identity = b"connection\x00https://callback.example/x\x00session.concluded\x00" + expected
    assert subscription_id("connection", "https://callback.example/x", EVENT_NAME, arguments) == (
        "sub_" + sha256(identity).hexdigest()[:32]
    )


def test_identity_defaults_key_order_and_cursor_independence():
    identify = lambda arguments: subscription_id("c", "https://example.com/", EVENT_NAME, arguments)
    assert identify({"session_id": "s"}) == identify({"wait_background": False, "session_id": "s"})
    assert identify({"session_id": "s", "since_line_num": 1}) == identify(
        {
            "since_line_num": 999,
            "session_id": "s",
            "wait_background": False,
        }
    )
    assert identify({"wait_background": True, "session_id": "s"}) == identify(
        {
            "session_id": "s",
            "wait_background": True,
        }
    )
    assert identify({"session_id": "s"}) != identify({"session_id": "s", "wait_background": True})
    assert identify({"session_id": "s"}) != identify({"session_id": "other"})


@pytest.mark.parametrize(
    "connection,url,name",
    [
        ("other", "https://example.com/", EVENT_NAME),
        ("c", "https://EXAMPLE.com/", EVENT_NAME),
        ("c", "https://example.com:443/", EVENT_NAME),
        ("c", "https://example.com", EVENT_NAME),
        ("c", "https://example.com/x", EVENT_NAME),
        ("c", "https://example.com/?a=1&b=2", EVENT_NAME),
        ("c", "https://example.com/", "other.event"),
    ],
)
def test_identity_connection_url_and_name_sensitivity(connection, url, name):
    base = subscription_id("c", "https://example.com/", EVENT_NAME, {"session_id": "s"})
    assert base != subscription_id(connection, url, name, {"session_id": "s"})


def test_event_identity_exact_digest_and_keys():
    assert event_id("sub_id", "replied", "0:42") == ("evt_" + sha256(b"sub_id\x00replied\x000:42").hexdigest()[:32])
    base = event_id("sub_id", "replied", "0:42")
    assert base != event_id("sub_other", "replied", "0:42")
    assert base != event_id("sub_id", "ended", "0:42")
    assert base != event_id("sub_id", "replied", "1:42")
    assert event_id("sub_id", "awaiting_user_input", "request-a") != event_id(
        "sub_id",
        "awaiting_user_input",
        "request-b",
    )
    assert event_id("sub_id", "ended", "last_line:0:10") != event_id(
        "sub_id",
        "ended",
        "last_line:0:11",
    )


def test_clock_domains_move_independently():
    fake = FakeClock()
    before = fake.clock.utcnow()
    fake.advance(2, monotonic=False)
    assert fake.clock.utcnow().timestamp() == before.timestamp() + 2
    assert fake.clock.epoch() == before.timestamp() + 2
    assert fake.clock.monotonic() == 100
    fake.advance(3, wall=False)
    assert fake.clock.monotonic() == 103
    assert fake.clock.utcnow().tzinfo is UTC
    assert isinstance(SYSTEM_CLOCK.utcnow(), datetime)
    assert isinstance(SYSTEM_CLOCK.epoch(), float)
    assert isinstance(SYSTEM_CLOCK.monotonic(), float)


def test_controlled_async_boundaries():
    async def run():
        verifier = ControlledVerification()
        pending = asyncio.create_task(verifier("connection", "url"))
        await verifier.entered.wait()
        assert not pending.done()
        verifier.succeed("verified")
        assert await pending == "verified"
        transport = FakeTransport([TransportResponse(200, b"ok"), TimeoutError("injected")])
        transport.release.clear()
        attempt = asyncio.create_task(transport("url", body=b"payload"))
        await transport.entered.wait()
        assert not attempt.done()
        transport.release.set()
        assert await attempt == TransportResponse(200, b"ok")
        with pytest.raises(TimeoutError, match="injected"):
            await transport("url")
        assert transport.calls[0] == (("url",), {"body": b"payload"})

    asyncio.run(run())


def test_collector():
    collector = Collector()
    collector({"event": 1})
    assert collector.arrived.is_set()
    assert collector.snapshot() == [{"event": 1}]


@pytest.mark.django_db
@pytest.mark.parametrize("provider", ["claude_code", "codex"])
def test_provider_transcript_fixture_uses_real_wait(provider, tmp_path, monkeypatch):
    from twicc.cli._drop_request import transport
    from twicc.cli._wait_reply import _SessionWait
    from twicc.core.models import Project, Session

    project = Project.objects.create(id="events-project", directory=str(tmp_path))
    session = Session.objects.create(
        id=f"events-{provider}",
        project=project,
        provider=provider,
        created_at=datetime.now(UTC),
        user_message_count=1,
    )
    registry = FakeRegistry()
    registry.set_agent(session.id)
    registry.install(monkeypatch)
    token = transport.backend_loop.set(object())
    try:
        record = assistant_content(provider, "Events answer")
        path = write_transcript(tmp_path, session, [record])
        assert orjson.loads(path.read_bytes()) == record
        append_assistant(session, 2)
        clock = FakeClock()
        wait = _SessionWait(session.id, 0, started=clock.monotonic(), twicc_pid=None, want_text=True)
        reply = wait.step()
        assert reply["outcome"] == "replied"
        assert reply["line_num"] == 2
        assert reply["text"] == "Events answer"
    finally:
        transport.backend_loop.reset(token)


def test_complete_catalog_matches_authoritative_spec_json():
    """Compare all descriptions and nested fields, not a sampled contract."""
    spec = (Path(__file__).parents[1] / "docs/plans/2026-10-03-mcp-events-session-concluded-spec.md").read_text()
    listing = spec.split("#### `events/list`", 1)[1].split("```json\n", 1)[1].split("```", 1)[0]
    payload = spec.split("### 6.3 `payloadSchema`", 1)[1].split("```json\n", 1)[1].split("```", 1)[0]
    expected = orjson.loads(listing)["events"][0]
    expected["payloadSchema"] = orjson.loads(payload)
    # Added after that spec by docs/plans/2026-10-08-bypass-approval-auto-deny-spec.md
    # (§6.3); the historical spec is never edited, so the addition is declared here.
    expected["payloadSchema"]["properties"]["auto_deny_at"] = dict(AUTO_DENY_AT_SCHEMA)
    # Added by docs/plans/2026-11-23-approval-timeout-setting-spec.md (§5.6).
    expected["payloadSchema"]["properties"]["auto_action"] = AUTO_ACTION_SCHEMA
    # The same spec supersedes the auto_deny_at description: the deadline can approve too.
    expected["payloadSchema"]["properties"]["auto_deny_at"]["description"] = AUTO_DENY_AT_DESCRIPTION
    # The confirmed completion specification (2026-11-02) supersedes only these descriptions.
    expected["description"] += (
        " Managed sessions require confirmed logical completion, "
        "initially one second without root activity, pending delivery, or assistant holds. "
        "Return the last relevant indexed answer. A pending request takes priority over intermediate text."
    )
    # A Codex app-server crash also concludes on provider_error (2026-11-21 error stops spec §5.4).
    expected["description"] = expected["description"].replace(
        "the provider refused the turn", "the turn stopped on an error",
    )
    background = expected["inputSchema"]["properties"]["wait_background"]
    background["description"] = background["description"].replace(
        "first final message", "first confirmed logical answer",
    )
    properties = expected["payloadSchema"]["properties"]
    properties["history_epoch"] = {"type": "integer", "description": "Transcript numbering for the reply lines."}
    properties["request_id"] = {"type": "string", "description": "Live request id, only for awaiting_user_input."}
    # The hybrid CLI removal (docs/plans/2026-12-08-remove-hybrid-claude-cli-design.md §4.2) drops hybrid_terminal.
    properties["request_type"]["description"] = "Only for awaiting_user_input: ask_user_question or tool_approval."
    reply = properties["reply"]["properties"]
    reply["outcome"]["enum"].append("wait_failed")
    reply["outcome"]["description"] = "Conclusion from the wait detector. wait_failed reports a detector failure."
    reply["error"] = {"type": "string", "description": "Optional detector diagnostic for wait_failed."}
    reply["logical_turn_id"] = {
        "type": "string",
        "description": "Logical turn id, when known. Matches the id on timeline turn boundaries.",
    }
    reply["resume_from_line"] = {
        "type": "integer",
        "description": "Transcript cursor to use with the concluded logical turn id.",
    }
    assert EVENT_DEFINITION == expected
    assert INPUT_SCHEMA == expected["inputSchema"]
    assert PAYLOAD_SCHEMA == expected["payloadSchema"]
