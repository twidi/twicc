"""Private sidebar protocol through the provider manager and the real Claude JSONL watcher."""
import asyncio
import os
import secrets
import shutil
import subprocess
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import orjson
import pytest
import pytest_asyncio

from tests.kept_default_executor import keep_default_executor_threads
from tests.statistics_threads import keep_writer_threads
from tests.test_session_move_socket import Browser
from tests.test_session_move_targets import project
from twicc import paths, search
from twicc.agent import registry, session_move_gate as gate
from twicc.agent.send_lanes import send_lane
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.core.models import Session, SessionItem, TimelineEvent, TimelineKind
from twicc.core.services import session_move, session_move_socket, session_rehome, trust as project_trust
from twicc.core.services.timeline_filters import author_q
from twicc.providers import db_writer, state
from twicc.providers.claude_code import session_move as adapter, sessions_watcher, trust
from twicc.providers.claude_code.agent import move_recovery
from twicc.providers.helpers import AgentSettings, get_provider_helpers

pytestmark = [pytest.mark.asyncio, pytest.mark.django_db(transaction=True)]


# The two files that link a worktree and its repository. Each holds the absolute path of the other side.
WORKTREE_LINKS = ("source/.git/worktrees/worktree/gitdir", "worktree/.git")


@pytest.fixture(scope="module")
def repository_template(tmp_path_factory):
    """``source``, a repository with one commit, and ``worktree``, its detached worktree. Never changed."""
    root = tmp_path_factory.mktemp("move-flow-repository").resolve()
    git = ["git", "-C", str(root / "source")]
    (root / "source").mkdir()
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "-c", "user.name=Test", "-c", "user.email=test@localhost",
                    "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "seed"], check=True)
    subprocess.run([*git, "worktree", "add", "-q", "--detach", str(root / "worktree")], check=True)
    # The sample hooks of ``git init`` are 14 of the 33 files that each test copies. Git runs none of them.
    shutil.rmtree(root / "source" / ".git" / "hooks")
    return root


@pytest.fixture
def projects(tmp_path, request, repository_template):
    # A private copy of the template: three git processes per test otherwise.
    shutil.copytree(repository_template, tmp_path, dirs_exist_ok=True)
    template, copy = os.fsencode(repository_template), os.fsencode(tmp_path.resolve())
    for link in WORKTREE_LINKS:
        path = tmp_path / link
        linked = path.read_bytes()
        assert linked.count(template) == 1, linked
        path.write_bytes(linked.replace(template, copy))
    src = project(tmp_path / "source", exists=False, trust=True, trust_propagation=True, trust_imported=True)
    dst = project(tmp_path / "worktree", exists=False, worktree_of=src, trust_imported=True)
    return (dst, src) if getattr(request, "param", None) == "from_worktree" else (src, dst)


@pytest.fixture
def search_index(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "get_search_dir", lambda: tmp_path / "search")
    search.init_search_index()
    try:
        yield
    finally:
        search.shutdown_search_index()


@pytest_asyncio.fixture
async def flow(tmp_path, provider_home, monkeypatch, search_index, projects):
    src, dst = projects
    sid = "saved"
    # Each test starts a DB writer and a loop: their threads keep their connection and their compiled statements.
    keep_writer_threads(monkeypatch)
    keep_default_executor_threads()
    journals = tmp_path / "db"
    watcher = sessions_watcher.ClaudeCodeSessionsWatcher()
    monkeypatch.setattr(sessions_watcher, "_watcher", watcher)
    monkeypatch.setattr(state, "_states", {Provider.CLAUDE_CODE: state.ProviderState.RUNNING})
    monkeypatch.setattr(state, "read_synced_settings", lambda: {"disabledProviders": []})
    monkeypatch.setattr(registry, "_registry", registry.AgentManagerRegistry())
    manager = registry.get_agent_manager_registry().get(Provider.CLAUDE_CODE)
    monkeypatch.setattr(move_recovery, "get_db_dir", lambda: journals)
    monkeypatch.setattr(session_move_socket, "get_db_dir", lambda: journals)
    monkeypatch.setattr(session_move, "_operations", {})
    monkeypatch.setattr(gate, "_sessions", {})
    monkeypatch.setattr(gate, "_browser_acks", OrderedDict())
    monkeypatch.setattr(session_move, "OBSERVATION_SECONDS", 6)
    # A trust edit on a repository root also writes the Codex configuration,
    # through the Codex app-server binary. These tests read Claude's side only.
    monkeypatch.setattr(project_trust, "_codex_write", AsyncMock(return_value=True))
    monkeypatch.setattr(db_writer, "_db_write_lock", asyncio.Lock())
    monkeypatch.setattr(db_writer, "_db_writer_stop_event", asyncio.Event())
    source = watcher.projects_dir / src.pk / (sid + ".jsonl")
    destination = watcher.projects_dir / dst.pk / source.name
    source.parent.mkdir(parents=True)
    destination.parent.mkdir()
    source.write_bytes(orjson.dumps({"type": "user", "uuid": "first", "cwd": src.directory, "sessionId": sid,
                                    "message": {"role": "user", "content": "preserve this history"}}) + b"\n")
    db_writer.start_db_writer()
    await watcher.process_path(source)
    owner, sender = Browser(), Browser()
    await owner.ws.connect()
    await sender.ws.connect()
    settings = get_provider_helpers(Provider.CLAUDE_CODE).resolve_agent_settings(AgentSettings())
    agent = await manager._create_agent(sid, src.pk, src.directory, resume=True, settings=settings)
    manager._agents[sid] = agent
    manager._bind_completion_callbacks(agent)
    agent._set_state(AgentState.USER_TURN)
    ctx = SimpleNamespace(src=src, dst=dst, sid=sid, owner=owner, sender=sender, manager=manager, agent=agent,
                          source=source, destination=destination, watcher=watcher, turns=[], challenge=False)

    async def control(request, **kwargs):
        if request["subtype"] == "list_permission_rules":
            cwd = dst.directory if destination.exists() else src.directory
            return {"state": {"originalCwd": cwd}}
        assert request == {"subtype": "set_cwd", "path": dst.directory}
        if ctx.challenge and trust.read_trust(dst.directory) is not True:
            return {"status": "needs_trust", "directory": dst.directory, "trust_root": src.directory}
        source.rename(destination)
        return {"status": "ok", "cwd": dst.directory, "transcript_relocated": True}

    async def deliver(text, **kwargs):
        ctx.turns.append((agent.session_id, agent.cwd, text))
        return True

    ctx.control = AsyncMock(side_effect=control)
    ctx.client = SimpleNamespace(_query=SimpleNamespace(_send_control_request=ctx.control),
                                 connect=AsyncMock(), disconnect=AsyncMock())
    ctx.cold = Mock(return_value=ctx.client)
    monkeypatch.setattr(adapter, "ClaudeSDKClient", ctx.cold)
    agent._client = ctx.client
    agent.send = deliver
    try:
        yield ctx
    finally:
        await owner.ws.disconnect(1000)
        await sender.ws.disconnect(1000)
        await asyncio.gather(*(op.task for op in list(session_move._operations.values())))
        await session_rehome.wait_rehome_effects()
        watcher.stop_watcher()
        await watcher._drain_changes()
        await db_writer.stop_db_writer()


async def start(f, *, after_turn=False, operation="move", **extra):
    await f.owner.send("preview", "lookup", destination_id=f.dst.pk)
    preview = await f.owner.result("preview")
    assert preview["source_id"] == f.src.pk
    assert preview["destination_trust"] == {"source_id": f.src.pk, "state": True, "via": "worktree"}
    receipt = secrets.token_hex(32)
    await f.owner.send("start", operation, preview_id=preview["preview_id"], receipt=receipt, after_turn=after_turn, **extra)
    return receipt


async def wait_with_send(f):
    f.agent._set_state(AgentState.ASSISTANT_TURN)
    await f.agent._notify_state_change()
    await f.owner.send("targets", "targets")
    targets = await f.owner.result("targets")
    assert (targets["source_id"], targets["target_ids"]) == (f.src.pk, [f.dst.pk])
    await start(f, after_turn=True)
    await f.owner.result("waiting")
    # Let the gate consume the queued-send wakeup before the provider finishes its turn.
    waiting_after_send = asyncio.Event()
    verify = f.agent.verify_move_boundary

    def observe_boundary(reservation):
        verify(reservation)
        if gate.browser_send_state(f.sid, "next") == "pending":
            waiting_after_send.set()

    with patch.object(f.agent, "verify_move_boundary", observe_boundary):
        await f.sender.ws.receive_json({"type": "send_message", "request_id": "next", "session_id": f.sid,
                                        "project_id": f.src.pk, "text": "next turn"})
        assert (await f.owner.result("waiting"))["queued_count"] == 1
        await asyncio.wait_for(waiting_after_send.wait(), 2)
    assert not f.turns
    f.control.assert_not_awaited()


async def ack(f):
    async with asyncio.timeout(3):
        while True:
            frame = await f.sender.frames.get()
            assert frame["type"] != "error", frame
            if frame["type"] == "send_ack":
                assert (frame["session_id"], frame["request_id"]) == (f.sid, "next")
                return


async def events(f):
    return await TimelineEvent.objects.filter(session_id=f.sid, kind=TimelineKind.SESSION_PROJECT_CHANGED).acount()


async def assert_move_author(f, author, via):
    rows = TimelineEvent.objects.filter(session_id=f.sid, kind=TimelineKind.SESSION_PROJECT_CHANGED)
    event = await rows.aget()
    assert (event.actor, event.via) == (author, via)
    assert await rows.filter(author_q("you")).aexists() is (author == "user")
    assert await rows.filter(author_q("automatic")).aexists() is (author == "system")


async def observe(f):
    await f.watcher.process_path(f.destination)
    await session_rehome.wait_rehome_effects()


def shorten_command_waits(monkeypatch):
    """Shorten the two waits of a move command whose test cannot play the watcher.

    A test blocked on a command never calls :func:`observe`. The move then
    waits its watcher share of the observation window for a watcher event that
    never comes: 10 ms here, as that wait always elapses. It processes the
    destination file itself within the rest: that processing takes 15 to 40 ms,
    and nearly a second is its deadline.
    """
    monkeypatch.setattr(session_move, "OBSERVATION_SECONDS", 1)
    monkeypatch.setattr(session_move, "WATCHER_SHARE", 0.01)


async def test_busy_move_releases_same_agent_after_watcher_confirmation(flow):
    f = flow
    history = [item.pk async for item in SessionItem.objects.filter(session_id=f.sid)]
    assert history
    await wait_with_send(f)
    f.agent._set_state(AgentState.USER_TURN)
    await f.agent._notify_state_change()
    await f.owner.result("awaiting_observation")
    assert (await Session.objects.aget(pk=f.sid)).project_id == f.src.pk
    assert f.destination.is_file() and not f.turns and await events(f) == 0
    await observe(f)
    await f.owner.result("succeeded")
    await ack(f)
    assert f.turns == [(f.sid, f.dst.directory, "next turn")]
    assert f.manager.get_live_agent(f.sid) is f.agent
    assert [item.pk async for item in SessionItem.objects.filter(session_id=f.sid)] == history
    await assert_move_author(f, "user", "ui")


async def test_missing_worktree_retains_input_until_explicit_source_release(flow):
    f = flow
    await wait_with_send(f)
    # A real idle setting must apply in the known source while the user's send remains held.
    setting_applied = asyncio.Event()
    f.client.set_model = AsyncMock(side_effect=lambda model: setting_applied.set())
    await Session.objects.filter(pk=f.sid).aupdate(selected_model="haiku")
    shutil.rmtree(f.dst.directory)
    f.agent._set_state(AgentState.USER_TURN)
    await f.agent._notify_state_change()
    failure = await f.owner.result("changed")
    assert failure["code"] == "invalid_target"
    assert failure["ui_message"]["key"] and not f.turns
    f.control.assert_not_awaited()
    await f.owner.send("targets", "refresh")
    targets = await f.owner.result("targets")
    assert targets["target_ids"] == []
    held, = targets["held_sends"]
    assert held["request_id"] == "next"
    await asyncio.wait_for(setting_applied.wait(), 2)
    assert f.agent.agent_settings.selected_model == "haiku" and f.agent.cwd == f.src.directory
    assert not f.turns
    await f.owner.send("release_send", "send-here", ticket_id=held["ticket_id"], project_id=f.src.pk)
    assert (await f.owner.result("released"))["held_sends"] == []
    await ack(f)
    assert f.turns == [(f.sid, f.src.directory, "next turn")]
    assert await events(f) == 0


async def test_shutdown_skips_scheduled_idle_settings_recheck(flow):
    f = flow
    f.agent._set_state(AgentState.ASSISTANT_TURN)
    await f.agent._notify_state_change()
    await start(f, after_turn=True)
    await f.owner.result("waiting")
    await Session.objects.filter(pk=f.sid).aupdate(selected_model="haiku")
    f.client.set_model = AsyncMock()

    async with send_lane(f.sid):
        f.agent._set_state(AgentState.USER_TURN)
        await f.agent._notify_state_change()
        await f.owner.result("awaiting_observation")
        await observe(f)
        await f.owner.result("succeeded")
        # No user input owns the gate. The completed move already scheduled its idle check.
        recheck, = (task for task in f.agent._lane_tasks if task.get_name() == f"move-pending-settings-{f.sid}")
        assert not recheck.done()
        gate.shutdown()
    await asyncio.wait_for(recheck, 2)
    f.client.set_model.assert_not_awaited()


async def test_cancel_wait_sends_in_source(flow):
    f = flow
    await wait_with_send(f)
    await f.owner.send("cancel", "move")
    await f.owner.result("cancelled")
    await ack(f)
    assert f.turns == [(f.sid, f.src.directory, "next turn")]
    f.control.assert_not_awaited()


async def test_explicit_native_trust_retry_preserves_worktree_inheritance(flow):
    f = flow
    f.challenge = True
    await start(f)
    challenge = await f.owner.result("needs_trust")
    assert (challenge["directory"], challenge["trust_root"]) == (f.dst.directory, f.src.directory)
    assert trust.read_trust(f.dst.directory) is None
    await start(f, operation="retry", challenge_id=challenge["challenge_id"])
    await f.owner.result("awaiting_observation")
    await observe(f)
    await f.owner.result("succeeded")
    await f.dst.arefresh_from_db()
    assert f.dst.trust is None and trust.read_trust(f.dst.directory) is True
    assert trust.read_trust(f.src.directory) is None
    assert not f.turns and await events(f) == 1


async def test_stopped_session_releases_control_only_client(flow):
    f = flow
    del f.manager._agents[f.sid]
    await start(f)
    await f.owner.result("awaiting_observation")
    await observe(f)
    await f.owner.result("succeeded")
    assert f.cold.call_args.kwargs["options"].resume == f.sid
    f.client.connect.assert_awaited_once()
    f.client.disconnect.assert_awaited_once()
    assert f.manager.get_live_agent(f.sid) is None
    assert not f.turns and await events(f) == 1


async def test_lost_start_reply_recovers_pending_confirmation_on_new_socket(flow):
    f = flow
    # Keep the lookup, drop all operation replies, then disconnect after native I/O.
    preview = await f.owner.preview(f.dst.pk)
    receipt = secrets.token_hex(32)
    f.owner.drop = True
    await f.owner.send("start", "move", preview_id=preview, receipt=receipt, after_turn=False)
    async with asyncio.timeout(2):
        while not f.destination.exists():
            await asyncio.sleep(.005)
    await f.owner.ws.disconnect(1000)
    await f.sender.send("status", "move", destination_id=f.dst.pk, receipt=receipt)
    await f.sender.result("awaiting_observation")
    await observe(f)
    await f.sender.result("succeeded")
    assert f.control.await_count == 1 and await events(f) == 1


async def test_external_move_has_no_mover_exemption(flow):
    f = flow
    async def stop(**kwargs):
        f.manager._agents.pop(f.sid)
        f.agent.state = AgentState.DEAD
    f.agent.interrupt_or_kill = AsyncMock(side_effect=stop)
    f.source.rename(f.destination)
    await observe(f)
    f.agent.interrupt_or_kill.assert_awaited_once()
    assert f.manager.get_live_agent(f.sid) is None
    assert (await Session.objects.aget(pk=f.sid)).project_id == f.dst.pk
    await assert_move_author(f, "system", None)
    f.control.assert_not_awaited()


@pytest.mark.parametrize("saved,queued", [("bypassPermissions", None), ("bypassPermissions", "bypassPermissions"),
                                          ("default", "bypassPermissions")])
async def test_busy_claude_move_preserves_live_mode_and_pending_model(flow, saved, queued):
    f = flow
    await type(f.src).objects.filter(pk=f.src.pk).aupdate(trust=False)
    await type(f.dst).objects.filter(pk=f.dst.pk).aupdate(trust=True)
    await Session.objects.filter(pk=f.sid).aupdate(permission_mode=saved, selected_model="haiku")
    f.agent.agent_settings = f.agent.agent_settings._replace(permission_mode="default")
    f.agent._untrusted = True
    f.client.set_permission_mode = AsyncMock()
    model_applied = asyncio.Event()
    f.client.set_model = AsyncMock(side_effect=lambda model: model_applied.set())
    f.agent._set_state(AgentState.ASSISTANT_TURN)
    await f.agent._notify_state_change()
    preview = await f.owner.preview(f.dst.pk)
    await f.owner.send("start", "move", preview_id=preview, receipt=secrets.token_hex(32), after_turn=True)
    await f.owner.result("waiting")
    if queued:
        await f.sender.ws.receive_json({"type": "send_message", "request_id": "next", "session_id": f.sid,
                                        "project_id": f.src.pk, "text": "next turn", "selected_model": "haiku",
                                        "permission_mode": queued})
        assert (await f.owner.result("waiting"))["queued_count"] == 1
    f.agent._set_state(AgentState.USER_TURN)
    await f.agent._notify_state_change()
    await f.owner.result("awaiting_observation")
    await observe(f)
    await f.owner.result("succeeded")
    if queued:
        await ack(f)
    await asyncio.wait_for(model_applied.wait(), 2)
    assert f.agent.agent_settings.permission_mode == "default"
    assert (await Session.objects.aget(pk=f.sid)).permission_mode == (queued or saved)
    f.client.set_permission_mode.assert_not_awaited()

    await Session.objects.filter(pk=f.sid).aupdate(permission_mode="plan")
    await f.manager._apply_pending_settings(f.agent)
    assert f.agent.agent_settings.permission_mode == "plan"


@pytest.mark.parametrize("projects", ["from_worktree"], indirect=True)
@pytest.mark.parametrize("native_challenge", [False, True])
async def test_trusting_parent_during_move_preserves_worktree_permission_floor(flow, native_challenge):
    f = flow
    await type(f.dst).objects.filter(pk=f.dst.pk).aupdate(trust=False, trust_propagation=True)
    await Session.objects.filter(pk=f.sid).aupdate(permission_mode="bypassPermissions", selected_model="haiku")
    f.agent.agent_settings = f.agent.agent_settings._replace(permission_mode="default")
    f.agent._untrusted = True
    f.client.set_permission_mode = AsyncMock()
    model_applied = asyncio.Event()
    f.client.set_model = AsyncMock(side_effect=lambda model: model_applied.set())
    control = f.control.side_effect

    if native_challenge:
        async def challenge_once(request, **kwargs):
            if request["subtype"] == "set_cwd":
                f.control.side_effect = control
                return {"status": "needs_trust", "directory": f.dst.directory, "trust_root": f.dst.directory}
            return await control(request, **kwargs)
        f.control.side_effect = challenge_once

    f.agent._set_state(AgentState.ASSISTANT_TURN)
    await f.agent._notify_state_change()
    preview = await f.owner.preview(f.dst.pk)
    await f.owner.send("start", "move", preview_id=preview, receipt=secrets.token_hex(32), after_turn=True,
                       edit={"trusted": True, "propagation": True})
    await f.owner.result("waiting")
    f.agent._set_state(AgentState.USER_TURN)
    await f.agent._notify_state_change()
    if native_challenge:
        challenge = await f.owner.result("needs_trust")
        await asyncio.wait_for(model_applied.wait(), 2)
        f.client.set_permission_mode.assert_not_awaited()
        preview = await f.owner.preview(f.dst.pk)
        await f.owner.send("start", "retry", preview_id=preview, receipt=secrets.token_hex(32),
                           after_turn=False, challenge_id=challenge["challenge_id"])
    await f.owner.result("awaiting_observation")
    await observe(f)
    await f.owner.result("succeeded")
    await asyncio.wait_for(model_applied.wait(), 2)
    assert f.agent.agent_settings.permission_mode == "default"
    assert (await Session.objects.aget(pk=f.sid)).permission_mode == "bypassPermissions"
    f.client.set_permission_mode.assert_not_awaited()


@pytest.mark.parametrize("hot,lost_reply", [(True, False), (False, False), (True, True)])
async def test_late_watcher_releases_confirmed_location_without_receipt(flow, monkeypatch, hot, lost_reply):
    f = flow
    if not hot:
        del f.manager._agents[f.sid]
    monkeypatch.setattr(session_move, "OBSERVATION_SECONDS", .1)
    monkeypatch.setattr(session_move, "_process_verified_file", AsyncMock())
    if lost_reply:
        f.agent._untrusted = True
        control = f.control.side_effect

        async def lose_reply(request, **kwargs):
            result = await control(request, **kwargs)
            if request["subtype"] == "set_cwd":
                raise TimeoutError
            return result

        f.control.side_effect = lose_reply
    await start(f)
    await next(iter(session_move._operations.values())).task
    assert gate.unconfirmed_destination(f.sid) == f.dst.pk
    await f.owner.ws.disconnect(1000)
    await observe(f)
    assert gate.unconfirmed_destination(f.sid) is None
    if hot:
        await f.sender.ws.receive_json({"type": "send_message", "request_id": "next", "session_id": f.sid,
                                        "project_id": f.dst.pk, "text": "next turn"})
        await ack(f)
        assert f.turns == [(f.sid, f.dst.directory, "next turn")]
    assert await events(f) == 1


@pytest.mark.parametrize("hot", [True, False])
async def test_late_watcher_commits_while_observation_timeout_is_settling(flow, monkeypatch, hot):
    f = flow
    if not hot:
        del f.manager._agents[f.sid]
    monkeypatch.setattr(session_move, "OBSERVATION_SECONDS", .05)
    monkeypatch.setattr(session_move, "_process_verified_file", AsyncMock())
    saving, release = asyncio.Event(), asyncio.Event()
    persist = move_recovery.save_location_fence

    async def hold_fence(*args, uncertain):
        if uncertain:
            saving.set()
            await release.wait()
        await persist(*args, uncertain=uncertain)

    monkeypatch.setattr(move_recovery, "save_location_fence", hold_fence)
    await start(f)
    await asyncio.wait_for(saving.wait(), 2)
    try:
        await observe(f)
    finally:
        release.set()
    operation = next(iter(session_move._operations.values()))
    await operation.task
    assert operation.phase == "succeeded"
    assert gate.unconfirmed_destination(f.sid) is None


@pytest.mark.parametrize(("channel", "author", "ref"), [
    ("rpc", "user", "script"), ("mcp_internal", "agent", "caller"),
    ("mcp_external", "external", "connection"),
])
async def test_command_moves_to_existing_worktree_and_records_caller(flow, monkeypatch, channel, author, ref):
    from django.test import RequestFactory
    from mcp import types as mcp_types

    from twicc.mcp import server
    from twicc.mcp.identity import ExternalCaller, external_caller, mint_session_token
    from twicc.rpc.views import dispatch

    f = flow
    shorten_command_waits(monkeypatch)
    args = {"session_id": f.sid, "project": f.dst.pk if channel == "rpc" else f.dst.directory}
    if channel == "rpc":
        request = RequestFactory().post("/rpc/session/move", args, content_type="application/json")
        request.rpc_token_id = ref
        response = await dispatch(request, "session/move")
        assert response.status_code == 200
        envelope = orjson.loads(response.content)
    else:
        if channel == "mcp_external":
            from twicc.core.models import McpConnection, McpOAuthClient
            client = await McpOAuthClient.objects.acreate(id="client")
            await McpConnection.objects.acreate(id=ref, client=client, resource="https://mcp.test/mcp")
        token = external_caller.set(ExternalCaller(ref, "Client") if channel == "mcp_external" else None)
        try:
            ctx = SimpleNamespace(request=SimpleNamespace(
                headers={"authorization": "Bearer " + mint_session_token("caller")}, scope={},
            ))
            response = await server._call_tool(ctx, mcp_types.CallToolRequestParams(name="session_move", arguments=args))
        finally:
            external_caller.reset(token)
        assert not response.is_error, response.content
        envelope = response.structured_content
    assert envelope["exit_code"] == 0, envelope
    assert envelope["result"]["project_id"] == f.dst.pk
    assert await Session.objects.filter(pk=f.sid, project=f.dst).aexists()
    event = await TimelineEvent.objects.aget(session_id=f.sid, kind=TimelineKind.SESSION_PROJECT_CHANGED)
    assert (event.actor, event.via, event.actor_ref) == (author, channel, ref)
    if channel == "mcp_external":
        assert event.actor_name == "Client"


async def test_local_cli_move_via_drop_file(flow, tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from twicc.cli import app
    from twicc.cli._drop_request import discovery, drop_file
    from twicc.drop_requests_watcher import DropRequestsWatcher
    from twicc.heartbeat import HEARTBEAT_FILENAME

    f = flow
    shorten_command_waits(monkeypatch)
    directory = tmp_path / "drop-requests"
    directory.mkdir()
    (tmp_path / HEARTBEAT_FILENAME).touch()
    monkeypatch.setattr(discovery, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(drop_file, "get_drop_requests_dir", lambda: directory)
    monkeypatch.setattr("twicc.drop_requests_watcher.get_drop_requests_dir", lambda: directory)
    watcher = DropRequestsWatcher()
    command = asyncio.create_task(asyncio.to_thread(
        CliRunner().invoke, app, ["session", f.sid, "move", "--project", f.dst.pk, "--timeout", "15"]))
    async with asyncio.timeout(8):
        while not (path := next(directory.glob("*.json"), None)):
            await asyncio.sleep(.01)
    await watcher._process_file(path)
    result = await command
    assert result.exit_code == 0, result.output
    assert orjson.loads(result.stdout)["project_id"] == f.dst.pk
    await assert_move_author(f, "user", "cli")
    assert not list(directory.iterdir())
