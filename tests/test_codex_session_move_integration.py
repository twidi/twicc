"""Characterize session controls on the bundled Codex app-server and real rollouts."""

import asyncio
import os
import tomllib
from unittest.mock import AsyncMock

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


async def move_reserved_thread(client, thread, model, directory, use_adapter):
    if not use_adapter:
        return await move(client, thread, model, directory)
    from twicc.core.enums import Provider
    from twicc.providers.codex import session_move
    from twicc.providers.codex.agent.agent import CodexAgent
    from twicc.providers.helpers import AgentSettings

    target = session_move_provider_helpers.target_for(directory.parent, Provider.CODEX, thread.id)
    agent = CodexAgent(thread.id, target.source_id, target.source_directory, AgentSettings(permission_mode="auto"),
                       client, thread, work_dirs=[])
    before = len(model.calls)
    try:
        await wait_idle(client, thread)
        assert (await session_move.move_session(target, agent, effective_trust=False)).kind == "applied"
        async with asyncio.timeout(5):
            while await session_move.locate_session(target, agent) != "destination":
                await asyncio.sleep(0.025)
    finally:
        agent._request_lane_close()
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
@pytest.mark.parametrize("use_adapter", [False, True])
async def test_move_before_queued_turn(tmp_path, codex, model_endpoint, use_adapter):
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
        await move_reserved_thread(client, thread, model_endpoint, destination, use_adapter)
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
@pytest.mark.parametrize("use_adapter", [False, True])
async def test_move_before_native_goal_continuation(tmp_path, codex, model_endpoint, use_adapter):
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
        await move_reserved_thread(client, thread, model_endpoint, destination, use_adapter)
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


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("hot", [True, False])
async def test_move_adapter_keeps_thread_and_untrusted_policy(tmp_path, codex, model_endpoint, monkeypatch, hot):
    from twicc import provider_homes
    from twicc.core.enums import Provider
    from twicc.core.models import Project, Session, TimelineEvent
    from twicc.providers.codex import session_move
    from twicc.providers.codex.agent.agent import CodexAgent
    from twicc.providers.helpers import AgentSettings

    # Adapter startup reads the configured provider homes, like ordinary resume.
    home = tmp_path / "home"
    monkeypatch.setenv("CODEX_HOME", str(home / ".codex"))
    monkeypatch.setenv("TWICC_NO_MCP", "1")
    provider_homes.reset_cache()
    client = codex()
    agent = None
    try:
        thread = await client.thread_start_with_policy(cwd=str(tmp_path / "source"), model="gpt-5.4")
        seed = await thread.turn("SEED")
        (await model_endpoint.next_call()).reply()
        assert (await seed.run()).status.value == "completed"
        t = session_move_provider_helpers.target_for(tmp_path, Provider.CODEX, thread.id)
        root = home / ".codex/sessions"
        (path,) = root.rglob(f"*{t.session_id}.jsonl")
        project = await Project.objects.acreate(id=t.source_id, directory=t.source_directory)
        settings = AgentSettings(permission_mode="auto_review", fast_mode=True, selected_model="gpt-sol")
        await Session.objects.acreate(pk=thread.id, project=project, file_path=str(path.relative_to(root)),
                                      provider=Provider.CODEX, **settings._asdict())
        if hot:
            agent = CodexAgent(thread.id, t.source_id, t.source_directory, settings, client, thread,
                               work_dirs=[str(tmp_path / "scratch")])
        else:
            await client.close()
        before = len(model_endpoint.calls)
        assert await session_move.locate_session(t, agent) == "source"
        dispatch = AsyncMock()
        assert (await session_move.move_session(t, agent, effective_trust=False, before_dispatch=dispatch)).kind == "applied"
        dispatch.assert_awaited_once_with(t)
        async with asyncio.timeout(5):
            while await session_move.locate_session(t, agent) != "destination":
                await asyncio.sleep(0.025)
        assert await TimelineEvent.objects.acount() == 0
        assert len(model_endpoint.calls) == before
        rows = rollout(tmp_path, thread)
        native = [row["payload"]["thread_settings"] for row in rows
                  if row["payload"].get("type") == "thread_settings_applied"][-1]
        assert native["cwd"] == t.destination_directory
        assert native["model"] == "gpt-5.4"
        assert native["approval_policy"] == "on-request" and native["approvals_reviewer"] == "auto_review"
        profile = native["permission_profile"]
        assert profile["network"] == "enabled"
        writable = {entry["path"].get("path") for entry in profile["file_system"]["entries"]
                    if entry["access"] == "write"}
        if hot:
            assert str(tmp_path / "scratch") in writable
        else:
            assert native["service_tier"] == "priority"
            assert any(path and path.endswith("/scratch/" + t.session_id) for path in writable)
            assert any(path and path.endswith("/artifacts/" + t.session_id) for path in writable)
            client = codex()
            thread = await client.thread_resume(t.session_id)
        turn = await thread.turn("AFTER_MOVE")
        output = await pwd(model_endpoint, await model_endpoint.next_call(), tmp_path / "destination")
        output.reply()
        assert (await turn.run()).status.value == "completed"
        assert thread.id == t.session_id and len(model_endpoint.calls) == before + 2
        config = tomllib.loads((home / ".codex/config.toml").read_text())
        assert config["projects"][t.destination_directory]["trust_level"] == "untrusted"
    finally:
        if agent:
            agent._request_lane_close()
        await client.close()
        provider_homes.reset_cache()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
async def test_cold_trusted_destination_preserves_inherited_source_floor(tmp_path, codex, model_endpoint, monkeypatch):
    from twicc import provider_homes
    from twicc.core.enums import Provider
    from twicc.core.models import Project, Session
    from twicc.providers.codex import session_move
    from twicc.providers.codex.permission_modes import resolve_codex_policy

    home = tmp_path / "home/.codex"
    config_path = home / "config.toml"
    config = config_path.read_text().replace('= "untrusted"', '= "trusted"')
    config_path.write_text(config.replace(f'[projects."{tmp_path / "source"}"]\ntrust_level = "trusted"',
                                          f'[projects."{tmp_path / "source"}"]\ntrust_level = "untrusted"'))
    monkeypatch.setenv("CODEX_HOME", str(home))
    monkeypatch.setenv("TWICC_NO_MCP", "1")
    provider_homes.reset_cache()
    try:
        # The previous agent was clamped by its untrusted worktree parent.
        policy = resolve_codex_policy("read_only")
        async with codex() as client:
            thread = await client.thread_start_with_policy(
                cwd=str(tmp_path / "source"), sandbox=policy.sandbox_mode,
                approval_policy=policy.approval_policy, approvals_reviewer=policy.approvals_reviewer,
            )
            seed = await thread.turn("SEED")
            (await model_endpoint.next_call()).reply()
            assert (await seed.run()).status.value == "completed"
        target = session_move_provider_helpers.target_for(tmp_path, Provider.CODEX, thread.id)
        parent = await Project.objects.acreate(id="main", trust=False, trust_propagation=True)
        source = await Project.objects.acreate(id=target.source_id, directory=target.source_directory, worktree_of=parent)
        await Project.objects.acreate(id=target.destination_id, directory=target.destination_directory, trust=True)
        (path,) = (home / "sessions").rglob(f"*{thread.id}.jsonl")
        await Session.objects.acreate(pk=thread.id, project=source, file_path=str(path.relative_to(home / "sessions")),
                                      provider=Provider.CODEX, permission_mode="yolo")
        before = len(model_endpoint.calls)
        assert (await session_move.move_session(target, None, effective_trust=True)).kind == "applied"
        native = [row["payload"]["thread_settings"] for row in rollout(tmp_path, thread)
                  if row["payload"].get("type") == "thread_settings_applied"][-1]
        assert native["cwd"] == target.destination_directory
        assert native["approval_policy"] == "on-request"
        assert native["permission_profile"]["file_system"]["type"] == "restricted"
        assert all(entry["access"] != "write" for entry in native["permission_profile"]["file_system"]["entries"])
        assert (await Session.objects.aget(pk=thread.id)).permission_mode == "yolo"
        assert len(model_endpoint.calls) == before
    finally:
        provider_homes.reset_cache()


@pytest.mark.asyncio
@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("outcome", ["success", "failed", "cancelled", "cleared", "lost_applied", "lost_unapplied"])
async def test_gate_pauses_and_restores_exact_native_goal(tmp_path, codex, model_endpoint, monkeypatch, outcome):
    from twicc.agent import session_move_gate as gate
    from twicc.agent.states import AgentState
    from twicc.core.enums import Provider
    from twicc.providers.codex import session_move
    from twicc.providers.codex.agent.agent import CodexAgent
    from twicc.providers.helpers import AgentSettings

    source, destination = tmp_path / "source", tmp_path / "destination"
    async with codex() as client:
        thread = await client.thread_start_with_policy(cwd=str(source))
        target = session_move_provider_helpers.target_for(tmp_path, Provider.CODEX, thread.id)
        agent = CodexAgent(thread.id, target.source_id, str(source), AgentSettings(permission_mode="auto"),
                           client, thread, work_dirs=[])
        agent._set_state(AgentState.ASSISTANT_TURN)
        monkeypatch.setattr(gate, "_live_agent", lambda _: agent)
        try:
            original = await goal_status(client, thread, objective="Check the current directory.", origin="user",
                                         tokenBudget=50000)
            held_turn = await model_endpoint.next_call()
            request = gate.reserve(thread.id, "move", destination_project_id=target.destination_id)
            if outcome in ("lost_applied", "lost_unapplied"):
                update = thread.set_automatic_goal_status
                writes = []

                async def lose_pause_reply(status):
                    writes.append(status)
                    if status == "paused":
                        if outcome == "lost_applied":
                            await update(status)
                        raise TimeoutError
                    return await update(status)

                monkeypatch.setattr(thread, "set_automatic_goal_status", lose_pause_reply)
                with pytest.raises(TimeoutError):
                    await gate.wait_until_movable(request)
                await gate.finish(request, "failed")
                goal = await thread.goal_get()
                assert goal.status.value == "active"
                assert (goal.created_at, goal.objective, goal.token_budget) == (
                    original.created_at, original.objective, original.token_budget,
                )
                assert writes == (["paused", "active"] if outcome == "lost_applied" else ["paused"])
                assert len(model_endpoint.calls) == 1
                assert await thread.goal_clear()
                held_turn.reply()
                await wait_idle(client, thread)
                return
            waiting = asyncio.create_task(gate.wait_until_movable(request))
            async with asyncio.timeout(5):
                while not request.preparing:
                    await asyncio.sleep(.01)
                await request.preparing.wait()
            assert (await thread.goal_get()).status.value == "paused"
            current = await pwd(model_endpoint, held_turn, source)
            current.reply()
            await wait_idle(client, thread)
            if outcome == "cancelled":
                assert gate.cancel_wait(request)
                with pytest.raises(gate.GateError, match="move_cancelled"):
                    await waiting
            else:
                agent._set_state(AgentState.USER_TURN)
                gate.state_changed(thread.id)
                assert await waiting is agent
            if outcome == "success":
                moved = await session_move.move_session(target, agent, effective_trust=False)
                assert moved.kind == "applied"
            if outcome == "cleared":
                assert await thread.goal_clear()
                await gate.finish(request, "failed")
                assert await thread.goal_get() is None
                return
            await gate.finish(request, outcome)
            goal = await thread.goal_get()
            assert goal.status.value == "active"
            assert (goal.objective, goal.created_at, goal.token_budget) == (
                original.objective, original.created_at, original.token_budget,
            )
            later = await model_endpoint.next_call()
            assert await thread.goal_clear()
            result = await pwd(model_endpoint, later, destination if outcome == "success" else source)
            result.reply()
            await wait_idle(client, thread)
        finally:
            if agent._turn_task:
                agent._turn_task.cancel()
                await asyncio.gather(agent._turn_task, return_exceptions=True)
            agent._cancel_completion_timer()
            agent._request_lane_close()
