"""Characterize session controls on the bundled Codex app-server and real rollouts."""

import asyncio
import os
import tomllib

import orjson
import pytest
from openai_codex import CodexConfig
from openai_codex.generated.v2_all import ThreadGoalSetResponse
from pydantic import BaseModel

from tests import session_move_provider_helpers
from twicc.providers.codex.runtime import codex_binary_path, is_runtime_ready
from twicc.providers.codex.sdk_wrappers import TwiccAsyncCodex


model_endpoint = session_move_provider_helpers.model_endpoint
pytestmark = pytest.mark.skipif(
    os.environ.get("TWICC_CODEX_INTEGRATION") != "1" or not is_runtime_ready(),
    reason="requires TWICC_CODEX_INTEGRATION=1 and the downloaded Codex runtime",
)


class EmptyResponse(BaseModel):
    pass


@pytest.fixture
def codex(tmp_path, model_endpoint):
    home = tmp_path / "home"
    config = home / ".codex"
    config.mkdir(parents=True)
    for project in ("source", "destination"):
        (tmp_path / project).mkdir()
    (config / "config.toml").write_text(f"""
model = "gpt-5.4"
model_provider = "localtest"
[features]
goals = true
[model_providers.localtest]
name = "Local test"
base_url = "{model_endpoint.url}/v1"
wire_api = "responses"
requires_openai_auth = false
supports_websockets = false
[projects."{tmp_path / "source"}"]
trust_level = "trusted"
[projects."{tmp_path / "destination"}"]
trust_level = "untrusted"
""")

    def client():
        return TwiccAsyncCodex(
            CodexConfig(
                codex_bin=str(codex_binary_path()),
                cwd=str(tmp_path / "source"),
                env={"HOME": str(home), "CODEX_HOME": str(config)},
            )
        )

    return client


async def move(client, thread, model, directory):
    before = len(model.calls)
    await client._client.request(
        "thread/settings/update",
        {"threadId": thread.id, "cwd": str(directory)},
        response_model=EmptyResponse,
    )
    async with asyncio.timeout(5):
        while (await client._client.thread_read(thread.id)).thread.cwd.root != str(directory):
            await asyncio.sleep(0.025)
    assert len(model.calls) == before


async def pwd(model, first, directory):
    first.reply(pwd=True)
    second = await model.next_call()
    outputs = [
        item["output"]
        for item in second.body["input"]
        if item.get("type") == "function_call_output" and item.get("call_id") == first.id
    ]
    assert len(outputs) == 1, outputs
    assert outputs[0].splitlines()[-1] == str(directory), outputs
    return second


def rollout(tmp_path, thread):
    (path,) = (tmp_path / "home/.codex/sessions").rglob(f"*{thread.id}.jsonl")
    return session_move_provider_helpers.transcript_rows(path)


@pytest.mark.asyncio
async def test_move_before_queued_turn(tmp_path, codex, model_endpoint):
    source, destination = tmp_path / "source", tmp_path / "destination"
    async with codex() as client:
        thread = await client.thread_start_with_policy(cwd=str(source))
        turn = await thread.turn("CURRENT_MARKER")
        first = await model_endpoint.next_call()
        await turn.steer("STEER_MARKER")
        first.reply()
        steered = await model_endpoint.next_call()
        assert orjson.dumps(steered.body["input"]).count(b"STEER_MARKER") == 1
        source_output = await pwd(model_endpoint, steered, source)
        source_output.reply()
        assert (await turn.run()).status.value == "completed"
        await move(client, thread, model_endpoint, destination)
        later = await thread.turn("NEXT_MARKER")
        assert later.id != turn.id
        output = await pwd(model_endpoint, await model_endpoint.next_call(), destination)
        output.reply()
        assert (await later.run()).status.value == "completed"
    rows = rollout(tmp_path, thread)
    events = [r["payload"] for r in rows if r["type"] == "event_msg"]
    messages = [
        (block.get("text"), r["payload"]["internal_chat_message_metadata_passthrough"]["turn_id"])
        for r in rows
        if r["type"] == "response_item" and r["payload"].get("role") == "user"
        for block in r["payload"]["content"]
        if block.get("text", "").endswith("_MARKER")
    ]
    assert messages == [("CURRENT_MARKER", turn.id), ("STEER_MARKER", turn.id), ("NEXT_MARKER", later.id)]
    contexts = [(r["payload"]["turn_id"], r["payload"]["cwd"]) for r in rows if r["type"] == "turn_context"]
    assert (turn.id, str(source)) in contexts and (later.id, str(destination)) in contexts
    settings = [e["thread_settings"]["cwd"] for e in events if e["type"] == "thread_settings_applied"]
    assert settings[-1] == str(destination)


@pytest.mark.asyncio
async def test_cold_resume_only_moves_an_unloaded_thread(tmp_path, codex, model_endpoint):
    source, destination = tmp_path / "source", tmp_path / "destination"
    async with codex() as client:
        thread = await client.thread_start_with_policy(cwd=str(source))
        seed = await thread.turn("SEED")
        (await model_endpoint.next_call()).reply()
        assert (await seed.run()).status.value == "completed"
        before = len(model_endpoint.calls)
        await client.thread_resume(thread.id, cwd=str(destination))
        assert (await client._client.thread_read(thread.id)).thread.cwd.root == str(source)
    async with codex() as client:
        await client.thread_resume(thread.id, cwd=str(destination))
    async with codex() as client:
        resumed = await client.thread_resume(thread.id)
        assert (await client._client.thread_read(thread.id)).thread.cwd.root == str(destination)
        assert len(model_endpoint.calls) == before
        turn = await resumed.turn("REOPEN_MARKER")
        output = await pwd(model_endpoint, await model_endpoint.next_call(), destination)
        output.reply()
        assert (await turn.run()).status.value == "completed"
    rows = rollout(tmp_path, thread)
    settings = [
        r["payload"]["thread_settings"]["cwd"] for r in rows if r["payload"].get("type") == "thread_settings_applied"
    ]
    assert settings[-1] == str(destination)
    config = tomllib.loads((tmp_path / "home/.codex/config.toml").read_text())
    assert config["projects"][str(destination)]["trust_level"] == "untrusted"


async def goal_status(client, thread, **changes):
    response = await client._client.request(
        "thread/goal/set",
        {"threadId": thread.id, **changes},
        response_model=ThreadGoalSetResponse,
    )
    return response.goal


async def wait_idle(client, thread):
    async with asyncio.timeout(10):
        while (await client._client.thread_read(thread.id)).thread.status.root.type != "idle":
            await asyncio.sleep(0.025)


@pytest.mark.asyncio
async def test_move_before_native_goal_continuation(tmp_path, codex, model_endpoint):
    source, destination = tmp_path / "source", tmp_path / "destination"
    async with codex() as client:
        thread = await client.thread_start_with_policy(cwd=str(source))
        objective = "Record the working directory on each continuation."
        await goal_status(client, thread, objective=objective, tokenBudget=50000, origin="user")
        (await model_endpoint.next_call()).reply()
        first = await model_endpoint.next_call()
        original = await thread.goal_get()
        assert original.tokens_used > 0
        paused = await goal_status(client, thread, status="paused", origin="automatic")
        assert paused.status.value == "paused"
        current = await pwd(model_endpoint, first, source)
        current.reply()
        await wait_idle(client, thread)
        await move(client, thread, model_endpoint, destination)
        resumed = await goal_status(client, thread, status="active", origin="automatic")
        assert resumed.status.value == "active"
        assert resumed.objective == original.objective and resumed.created_at == original.created_at
        assert resumed.token_budget == original.token_budget
        assert resumed.tokens_used == paused.tokens_used == original.tokens_used
        assert resumed.time_used_seconds >= original.time_used_seconds
        next_input = await model_endpoint.next_call()
        assert await thread.goal_clear()
        output = await pwd(model_endpoint, next_input, destination)
        output.reply()
        await wait_idle(client, thread)
    rows = rollout(tmp_path, thread)
    contexts = [(r["payload"]["turn_id"], r["payload"]["cwd"]) for r in rows if r["type"] == "turn_context"]
    assert [cwd for _, cwd in contexts] == [str(source), str(source), str(destination)]
    completed = [r["payload"]["turn_id"] for r in rows if r["payload"].get("type") == "task_complete"]
    assert completed == [turn_id for turn_id, _ in contexts]
    assert len(set(completed)) == 3


@pytest.mark.asyncio
async def test_unpaused_goal_can_start_the_next_turn_in_the_source(tmp_path, codex, model_endpoint):
    """A settings update after native continuation admission only affects later turns."""
    source, destination = tmp_path / "source", tmp_path / "destination"
    async with codex() as client:
        thread = await client.thread_start_with_policy(cwd=str(source))
        await thread.goal_set("Record the working directory on each continuation.")
        first = await model_endpoint.next_call()
        first.reply()
        continuation = await model_endpoint.next_call()
        assert await thread.goal_clear()
        await move(client, thread, model_endpoint, destination)
        output = await pwd(model_endpoint, continuation, source)
        output.reply()
        await wait_idle(client, thread)
        later = await thread.turn("CHECK_DESTINATION")
        output = await pwd(model_endpoint, await model_endpoint.next_call(), destination)
        output.reply()
        assert (await later.run()).status.value == "completed"
    contexts = [r["payload"] for r in rollout(tmp_path, thread) if r["type"] == "turn_context"]
    assert [ctx["cwd"] for ctx in contexts] == [str(source), str(source), str(destination)]
    assert len({ctx["turn_id"] for ctx in contexts}) == 3
