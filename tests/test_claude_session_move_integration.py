"""Characterize session controls on the bundled Claude CLI with an isolated home."""

import asyncio
import os
import subprocess
from pathlib import Path
from uuid import uuid4

import claude_agent_sdk
import orjson
import pytest
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient, ResultMessage

from tests import session_move_provider_helpers
from twicc.paths import cwd_encodes_to_project


model_endpoint = session_move_provider_helpers.model_endpoint
pytestmark = pytest.mark.skipif(
    os.environ.get("TWICC_CLAUDE_INTEGRATION") != "1",
    reason="requires TWICC_CLAUDE_INTEGRATION=1",
)


@pytest.fixture
def claude(tmp_path, model_endpoint, monkeypatch):
    binary = Path(claude_agent_sdk.__file__).parent / "_bundled" / "claude"
    assert binary.is_file()
    home = tmp_path / "home"
    config = home / "config"
    config.mkdir(parents=True)
    for project in ("source", "destination", "neutral"):
        (tmp_path / project).mkdir()
    (config / ".claude.json").write_bytes(
        orjson.dumps(
            {"projects": {str(tmp_path / name): {"hasTrustDialogAccepted": True} for name in ("source", "destination")}}
        )
    )
    monkeypatch.chdir(tmp_path / "neutral")
    for key in list(os.environ):
        if key.startswith(("CLAUDE", "ANTHROPIC", "AI_AGENT")):
            monkeypatch.delenv(key)
    env = {
        "HOME": str(home),
        "CLAUDE_CONFIG_DIR": str(config),
        "CLAUDE_SECURESTORAGE_CONFIG_DIR": str(config),
        "ANTHROPIC_API_KEY": "local-test-key",
        "ANTHROPIC_BASE_URL": model_endpoint.url,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1",
    }
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    def client(cwd=None, resume=None):
        return ClaudeSDKClient(
            ClaudeAgentOptions(
                cli_path=binary,
                cwd=cwd,
                resume=resume,
                model="sonnet",
                env=env,
                setting_sources=[],
                tools=["Bash"],
                allowed_tools=["Bash"],
                permission_mode="default",
                extra_args={"strict-mcp-config": None},
                mcp_servers={},
            )
        )

    return client


async def send(client, marker, message_id):
    async def prompt():
        yield {
            "type": "user",
            "message": {"role": "user", "content": marker},
            "parent_tool_use_id": None,
            "uuid": message_id,
        }

    await client.query(prompt())


async def result(client):
    async with asyncio.timeout(12):
        async for message in client.receive_response():
            if isinstance(message, ResultMessage):
                assert not message.is_error, message
                return message
    pytest.fail("Missing Claude result")


async def control(client, **request):
    return await client._query._send_control_request(request, timeout=8)


async def move(client, model, destination, **grant):
    before = len(model.calls)
    response = await control(client, subtype="set_cwd", path=str(destination), **grant)
    assert len(model.calls) == before
    return response


async def pwd(model, first, directory):
    first.reply(pwd=True)
    second = await model.next_call()
    results = [
        block
        for msg in second.body["messages"]
        if isinstance(msg["content"], list)
        for block in msg["content"]
        if block.get("tool_use_id") == first.id
    ]
    assert len(results) == 1, results
    assert results[0]["content"] == str(directory), results
    return second


async def cancel(client, message_id):
    return await control(client, subtype="cancel_async_message", message_uuid=message_id)


@pytest.mark.asyncio
async def test_move_before_queued_turn(tmp_path, claude, model_endpoint):
    """Withdraw a queued UUID while the current model request is held."""
    source, destination = tmp_path / "source", tmp_path / "destination"
    current, queued = str(uuid4()), str(uuid4())
    async with claude(source) as client:
        await send(client, "SOURCE_MARKER", current)
        first = await model_endpoint.next_call()
        await send(client, "DESTINATION_MARKER", queued)
        withdrawal = await cancel(client, queued)
        assert withdrawal == {"cancelled": True, "message_uuid": queued}
        refusal = await move(client, model_endpoint, destination)
        assert (refusal["status"], refusal["reason"]) == ("rejected", "busy")
        source_output = await pwd(model_endpoint, first, source)
        assert b"DESTINATION_MARKER" not in orjson.dumps(source_output.body["messages"])
        source_output.reply()
        assert (await result(client)).user_message_uuids == [current]
        assert (await move(client, model_endpoint, destination))["status"] == "ok"
        # A changed cwd enqueues a local notice that emits its own zero-model result.
        notice = await result(client)
        assert notice.user_message_uuids is None and notice.num_turns == 0
        before = len(model_endpoint.calls)
        await send(client, "DESTINATION_MARKER", queued)
        replacement = str(uuid4())
        await send(client, "DESTINATION_MARKER", replacement)
        next_input = await model_endpoint.next_call()
        assert orjson.dumps(next_input.body["messages"]).count(b"DESTINATION_MARKER") == 1
        output = await pwd(model_endpoint, next_input, destination)
        output.reply()
        completed = await result(client)
        assert completed.user_message_uuids == [replacement]
        assert len(model_endpoint.calls) == before + 2
    (path,) = (tmp_path / "home/config/projects").glob(f"*/{completed.session_id}.jsonl")
    assert cwd_encodes_to_project(str(destination), path.parent.name)
    users = [row["uuid"] for row in session_move_provider_helpers.transcript_rows(path) if row["type"] == "user"]
    assert users.count(current) == users.count(replacement) == 1
    assert queued not in users


@pytest.mark.asyncio
async def test_absorbed_input_belongs_to_the_source_turn(tmp_path, claude, model_endpoint):
    source = tmp_path / "source"
    current, absorbed = str(uuid4()), str(uuid4())
    async with claude(source) as client:
        await send(client, "SOURCE_MARKER", current)
        first = await model_endpoint.next_call()
        await send(client, "STEER_MARKER", absorbed)
        # The CLI consumes stdin in order. Wait for its response to the control after this input.
        refusal = await move(client, model_endpoint, tmp_path / "destination")
        assert (refusal["status"], refusal["reason"]) == ("rejected", "busy")
        output = await pwd(model_endpoint, first, source)
        assert orjson.dumps(output.body["messages"]).count(b"STEER_MARKER") == 1
        assert (await cancel(client, absorbed))["cancelled"] is False
        output.reply()
        completed = await result(client)
        assert completed.user_message_uuids == [current, absorbed]


@pytest.mark.asyncio
async def test_cold_move_trust_and_transcript(tmp_path, claude, model_endpoint):
    source = tmp_path / "source"
    exact = tmp_path / "exact"
    exact.mkdir()
    repo = tmp_path / "repo"
    nested = repo / "nested"
    nested.mkdir(parents=True)
    await asyncio.to_thread(subprocess.run, ["git", "init", "-q", str(repo)], check=True)
    async with claude(source) as client:
        await client.query("SEED")
        (await model_endpoint.next_call()).reply()
        session_id = (await result(client)).session_id
    before = len(model_endpoint.calls)
    async with claude(source, session_id) as client:
        assert await move(client, model_endpoint, exact) == {"status": "needs_trust", "directory": str(exact)}
        moved = await move(client, model_endpoint, exact, trust_accepted=True, trusted_directory=str(exact))
        assert moved["status"] == "ok" and moved["transcript_relocated"]
        challenge = {"status": "needs_trust", "directory": str(nested), "trust_root": str(repo)}
        assert await move(client, model_endpoint, nested) == challenge
        assert await move(client, model_endpoint, nested, trust_accepted=True, trusted_directory=str(repo)) == challenge
        moved = await move(client, model_endpoint, nested, trust_accepted=True, trusted_directory=str(nested))
        assert moved["status"] == "ok" and moved["cwd"] == str(nested)
    assert len(model_endpoint.calls) == before
    config = tmp_path / "home/config"
    trust = orjson.loads((config / ".claude.json").read_bytes())["projects"]
    assert all(trust[str(path)]["hasTrustDialogAccepted"] for path in (exact, repo))
    async with claude(resume=session_id) as client:
        await client.query("REOPEN_MARKER")
        initial = await model_endpoint.next_call()
        final = await pwd(model_endpoint, initial, tmp_path / "neutral")
        final.reply()
        assert (await result(client)).session_id == session_id
    (path,) = (config / "projects").glob(f"*/{session_id}.jsonl")
    assert cwd_encodes_to_project(str(nested), path.parent.name)
    locations = [row["relocatedCwd"] for row in session_move_provider_helpers.transcript_rows(path) if row["type"] == "relocated"]
    assert locations[-1] == str(nested)


@pytest.mark.asyncio
async def test_unclaimed_queued_input_can_start_before_host_relocates(tmp_path, claude, model_endpoint):
    """The CLI can open its queued turn before the host handles the previous result."""
    source, destination = tmp_path / "source", tmp_path / "destination"
    current, queued = str(uuid4()), str(uuid4())
    async with claude(source) as client:
        await send(client, "FIRST_MARKER", current)
        first = await model_endpoint.next_call()
        await send(client, "QUEUED_MARKER", queued)
        # This reply proves the CLI processed control traffic while the first model response was held.
        refusal = await move(client, model_endpoint, destination)
        assert (refusal["status"], refusal["reason"]) == ("rejected", "busy")
        first.reply()
        next_input = await model_endpoint.next_call()
        assert (await result(client)).user_message_uuids == [current]
        assert orjson.dumps(next_input.body["messages"]).count(b"QUEUED_MARKER") == 1
        assert (await cancel(client, queued))["cancelled"] is False
        refusal = await move(client, model_endpoint, destination)
        assert (refusal["status"], refusal["reason"]) == ("rejected", "busy")
        output = await pwd(model_endpoint, next_input, source)
        output.reply()
        assert (await result(client)).user_message_uuids == [queued]
