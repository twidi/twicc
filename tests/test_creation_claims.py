"""Creation claims: one creation id belongs to one creation, across providers.

A creation reserves its draft id (and, once the provider minted it, its
canonical id) before any asynchronous work. A second creation or a send on a
pending id is refused with ``agent_starting``; a send to a registered agent
passes. The claim is freed when the agent ends, when the start fails at any
stage, when a creation finds an existing row, and at manager shutdown (for the
manager's provider only). The WebSocket reserves before its first await, and
the ``active_processes`` snapshot is built after the state enrichment.
No test starts a provider subprocess.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from channels.testing import WebsocketCommunicator

from twicc import asgi
from twicc.agent import creation_claims
from twicc.agent.base_agent import BaseAgent
from twicc.agent.base_manager import BaseAgentManager
from twicc.agent.exceptions import SendDeliveryError
from twicc.agent.states import AgentInfo, AgentState
from twicc.asgi import WSConsumer
from twicc.core.enums import Provider
from twicc.core.models import Project
from twicc.core.services.session_creation import create_session_from_payload
from twicc.providers.helpers import AgentSettings


@pytest.fixture(autouse=True)
def clean_claims():
    creation_claims.clear()
    yield
    creation_claims.clear()


def claim(session_id, provider="codex", project_id="p"):
    """Reserve a normal creation claim."""
    return creation_claims.reserve(session_id, provider, project_id)


def assert_refused(error):
    assert error.value.code == "agent_starting"


class Agent(BaseAgent):
    provider = Provider.CLAUDE_CODE

    def get_pid(self):
        return None

    async def start(self, text, callback, **kwargs):
        self._state_change_callback = callback
        self._set_state(AgentState.ASSISTANT_TURN)
        await callback(self)

    async def interrupt_or_kill(self, reason="manual"):
        self.kill_reason = reason
        await self._transition_to_dead()


class Manager(BaseAgentManager):
    """A manager whose factory mints the canonical id ``canonical`` (as Codex does)."""

    provider = Provider.CLAUDE_CODE

    async def _create_agent(self, session_id, project_id, cwd, *, settings, **kwargs):
        return Agent("canonical", project_id, cwd, settings)


# --- the registry -------------------------------------------------------------------


def test_registry_claims_a_creation_id_until_it_settles():
    admission = claim("draft")

    # A second creation of a pending id is refused, whatever its provider.
    with pytest.raises(SendDeliveryError) as error:
        claim("draft", "claude_code")
    assert_refused(error)
    # The owner passes its own check; a send on the pending id is refused.
    creation_claims.check_claim("draft", admission)
    with pytest.raises(SendDeliveryError) as error:
        creation_claims.check_claim("draft")
    assert_refused(error)

    creation_claims.bind(admission, "canonical")
    # The canonical id is claimed too: another pending creation cannot bind it.
    other = claim("other-draft")
    with pytest.raises(SendDeliveryError) as error:
        creation_claims.bind(other, "canonical")
    assert_refused(error)
    creation_claims.release(other)

    # Settled with no registered agent: both ids are free again.
    assert creation_claims.settle(admission)
    assert creation_claims._claims == {}
    claim("draft")
    claim("canonical")


def test_settle_without_a_registered_agent_releases_the_claim():
    admission = creation_claims.reserve("x", "codex", "p")

    # Settled with no registered agent: the claim is released, the id can be reserved again.
    assert creation_claims.settle(admission)
    assert creation_claims._claims == {}
    creation_claims.reserve("x", "codex", "p")


def test_release_of_a_provisional_collision_frees_both_ids():
    admission = claim("draft")
    creation_claims.bind(admission, "canonical")

    creation_claims.release(admission)

    assert creation_claims._claims == {}
    claim("draft")
    claim("canonical")


def test_a_running_claim_blocks_creation_but_allows_followup_until_dead():
    admission = claim("normal", "claude_code")
    creation_claims.bind(admission, "canonical-normal")
    creation_claims.mark_registered("canonical-normal")
    creation_claims.settle(admission)
    for sid in ("normal", "canonical-normal"):
        creation_claims.check_claim(sid)  # A send to the registered agent passes.
        with pytest.raises(SendDeliveryError) as error:
            claim(sid)
        assert_refused(error)

    creation_claims.agent_ended("canonical-normal")

    assert creation_claims._claims == {}
    claim("normal")


def test_shutdown_clears_only_the_claims_of_its_provider():
    async def scenario():
        own = claim("shutdown", "claude_code")
        creation_claims.mark_registered("shutdown")
        creation_claims.settle(own)  # Registered: the claim outlives its admission.
        claim("other", "codex")
        manager = Manager()

        await manager.shutdown(timeout=1)

        assert set(creation_claims._claims) == {"other"}

    asyncio.run(scenario())


# --- the manager start -------------------------------------------------------------


@pytest.mark.parametrize("stage", ["factory", "bind", "start", "cancel"])
def test_a_start_failure_frees_the_claim(stage):
    async def scenario():
        manager = Manager()
        manager._ensure_timeout_monitor_running = Mock()
        manager._broadcast_info = AsyncMock()
        manager.notify_session_bound = AsyncMock()
        if stage in ("factory", "cancel"):
            manager._create_agent = AsyncMock(
                side_effect=asyncio.CancelledError() if stage == "cancel" else RuntimeError("factory")
            )
        elif stage == "bind":
            manager.notify_session_bound.side_effect = RuntimeError("bind")
        else:
            manager._register_and_start = AsyncMock(side_effect=RuntimeError("start"))
        with pytest.raises((SendDeliveryError, asyncio.CancelledError)):
            await manager._start_agent("draft", "p", "/tmp", "prompt", False, settings=AgentSettings())
        assert not manager._agents
        assert creation_claims._claims == {}
        # The draft can be sent again.
        claim("draft")

    asyncio.run(scenario())


def test_a_pending_factory_claim_blocks_a_start_on_another_provider():
    async def scenario():
        entered = asyncio.Event()
        release = asyncio.Event()
        first = Manager()
        first.notify_session_bound = AsyncMock()
        first._register_and_start = AsyncMock()
        other = Manager()
        other.provider = Provider.CODEX
        other._create_agent = AsyncMock()

        async def factory(*args, **kwargs):
            entered.set()
            await release.wait()
            return Agent("first-canonical", "p", "/tmp", AgentSettings())

        first._create_agent = AsyncMock(side_effect=factory)
        task = asyncio.create_task(
            first._start_agent("shared-draft", "p", "/tmp", "first", False, settings=AgentSettings())
        )
        await entered.wait()
        with pytest.raises(SendDeliveryError) as error:
            await other._start_agent("shared-draft", "p", "/tmp", "second", False, settings=AgentSettings())
        assert_refused(error)
        other._create_agent.assert_not_called()
        release.set()
        await task
        assert "shared-draft" not in creation_claims._claims

    asyncio.run(scenario())


@pytest.mark.parametrize("provider", ["claude_code", "codex"])
def test_a_send_on_a_pending_creation_id_is_refused_before_any_runtime_work(provider):
    if provider == "claude_code":
        from twicc.providers.claude_code.agent.manager import ClaudeCodeAgentManager as ProviderManager
    else:
        from twicc.providers.codex.agent.manager import CodexAgentManager as ProviderManager
    manager = ProviderManager()
    manager._create_agent = AsyncMock(side_effect=AssertionError("agent built"))
    manager._start_agent = AsyncMock(side_effect=AssertionError("agent started"))
    manager._commit_attachment_plan = AsyncMock(side_effect=AssertionError("attachments committed"))
    claim("draft", provider)
    plan = SimpleNamespace(entries=[object()])

    with pytest.raises(SendDeliveryError) as error:
        asyncio.run(manager.send_to_session(
            "draft", "project", "/project", "hello", AgentSettings(), attachment_plan=plan,
        ))

    assert_refused(error)
    manager._create_agent.assert_not_awaited()
    manager._start_agent.assert_not_awaited()
    manager._commit_attachment_plan.assert_not_awaited()


def test_a_codex_creation_with_a_command_forwards_its_admission(monkeypatch):
    from twicc.providers.codex.agent.manager import CodexAgentManager

    manager = CodexAgentManager()
    admission = claim("draft")
    start = AsyncMock(return_value="canonical")
    monkeypatch.setattr(manager, "_start_agent", start)

    asyncio.run(manager.create_session(
        "draft", "project", "/project", "/goal test", AgentSettings(), admission=admission,
    ))

    assert start.await_args.kwargs["admission"] is admission


# --- the creation service ----------------------------------------------------------


@pytest.mark.django_db(transaction=True)
def test_a_refused_second_creation_leaves_the_first_stash_unchanged(tmp_path):
    from twicc.pending_agent_settings import pop_pending_agent_settings
    from twicc.pending_session_attributes import get_pending_session_attributes, pop_pending_session_attributes
    from twicc.pending_titles import pop_pending_title

    Project.objects.create(id="mixed", directory=str(tmp_path))

    async def scenario():
        started = asyncio.Event()
        release = asyncio.Event()

        async def factory(*args, **kwargs):
            started.set()
            await release.wait()
            return "shared"

        first_manager = SimpleNamespace(create_session=AsyncMock(side_effect=factory))
        second_manager = SimpleNamespace(create_session=AsyncMock(return_value="unexpected"))
        registry = SimpleNamespace(
            get=lambda provider: first_manager if provider.value == "claude_code" else second_manager
        )
        first_payload = {
            "session_id": "shared",
            "project_id": "mixed",
            "provider": "claude_code",
            "text": "first",
            "layout": {},
        }
        with (
            patch("twicc.core.services.session_creation.ensure_provider_running"),
            patch("twicc.agent.registry.get_agent_manager_registry", return_value=registry),
        ):
            first = asyncio.create_task(create_session_from_payload(first_payload))
            await started.wait()
            original = get_pending_session_attributes("shared")
            second = await create_session_from_payload({**first_payload, "provider": "codex", "text": "second"})
            assert not second.success
            assert second.errors[0].code == "agent_starting"
            assert get_pending_session_attributes("shared") is original
            second_manager.create_session.assert_not_called()
            release.set()
            assert (await first).success
        assert "shared" not in creation_claims._claims
        pop_pending_title("shared")
        pop_pending_agent_settings("shared")
        pop_pending_session_attributes("shared")

    asyncio.run(scenario())


# --- the WebSocket ------------------------------------------------------------------


async def _send_and_wait(consumer: WSConsumer, content: dict) -> None:
    """Dispatch a send frame, then wait for its detached lane task to finish."""
    await consumer._handle_send_message(content)
    while asgi._DETACHED_TASKS:
        await asyncio.gather(*list(asgi._DETACHED_TASKS))


def test_ws_reserves_before_lookup_and_settles_failed_validation():
    async def scenario():
        consumer = WSConsumer()
        consumer.send_json = AsyncMock()
        seen = []

        async def lookup(sid):
            seen.append(sid in creation_claims._claims)

        with (
            patch("twicc.asgi.get_session_provider_and_project_id", side_effect=lookup),
            patch("twicc.asgi.get_project_directory", new=AsyncMock(return_value=None)),
            patch("twicc.asgi.ensure_provider_running"),
        ):
            await _send_and_wait(
                consumer, {"session_id": "draft", "project_id": "p", "provider": "claude_code", "text": "go"},
            )
        assert seen == [True]
        assert consumer.send_json.call_args.args[0]["type"] == "error"
        assert creation_claims._claims == {}
        claim("draft")

    asyncio.run(scenario())


def test_ws_send_to_an_existing_row_releases_its_claim():
    """The claim goes as soon as the row is found, before the rest of the send (not at its end)."""
    from twicc.agent.exceptions import SessionUnavailableError

    async def scenario():
        consumer = WSConsumer()
        consumer.send_json = AsyncMock()
        unavailable = SessionUnavailableError("gone", session_id="existing", reason="missing")
        claimed_at_check = []

        async def ensure_available(session_id):
            # The next step after the row lookup: the claim must already be gone here.
            claimed_at_check.append(session_id in creation_claims._claims)
            raise unavailable

        with (
            patch("twicc.asgi.get_session_provider_and_project_id", new=AsyncMock(return_value=("claude_code", "p"))),
            patch("twicc.asgi.aensure_session_id_available", new=ensure_available),
        ):
            await _send_and_wait(
                consumer, {"session_id": "existing", "project_id": "p", "provider": "claude_code", "text": "go"},
            )
        assert claimed_at_check == [False]
        assert consumer.send_json.call_args.args[0]["code"] == unavailable.code
        assert creation_claims._claims == {}

    asyncio.run(scenario())


def test_ws_followup_does_not_conflict_with_a_registered_claim():
    async def scenario():
        admission = claim("normal", "claude_code")
        creation_claims.mark_registered("normal")
        creation_claims.settle(admission)
        consumer = WSConsumer()
        consumer.send_json = AsyncMock()
        consumer._handle_send_message_admitted = AsyncMock(return_value=True)
        await _send_and_wait(
            consumer,
            {"session_id": "normal", "project_id": "p", "provider": "claude_code", "text": "followup"}
        )
        consumer._handle_send_message_admitted.assert_awaited_once()
        assert consumer._handle_send_message_admitted.call_args.kwargs["admission"] is None
        consumer.send_json.assert_not_called()
        assert creation_claims.is_active("normal")

    asyncio.run(scenario())


@pytest.mark.django_db(transaction=True)
def test_active_processes_snapshot_is_built_after_state_enrichment():
    async def scenario():
        old = AgentInfo("old", "p", Provider.CODEX, AgentState.ASSISTANT_TURN, None, 1, 1, 1)
        new = old._replace(session_id="new")
        agents = [old]
        registry = SimpleNamespace(get_active_agents=lambda: list(agents),
                                   active_session_ids=lambda: frozenset(a.session_id for a in agents),
                                   set_broadcast_callback=Mock())

        async def enrich(records):
            # An agent registered during the enrichment still reaches the snapshot.
            agents.append(new)
            return {}

        async def enrich_provider(record, sid):
            record["active_crons"] = [{"id": "cron"}]

        helper = SimpleNamespace(enrich_agent_state=AsyncMock(side_effect=enrich_provider))
        comm = WebsocketCommunicator(WSConsumer.as_asgi(), "/ws/?subscribe=active_processes")
        comm.scope["client"] = ("127.0.0.1", 43210)
        with (
            patch("twicc.asgi.get_agent_manager_registry", return_value=registry),
            patch("twicc.asgi.get_bulk_session_and_project_display", side_effect=enrich),
            patch("twicc.asgi.get_provider_helpers", return_value=helper),
        ):
            connected, _ = await comm.connect()
            assert connected
            frame = await comm.receive_json_from()
            assert frame["type"] == "active_processes"
            assert {p["session_id"] for p in frame["processes"]} == {"old", "new"}
            assert frame["processes"][0]["active_crons"] == [{"id": "cron"}]
            await comm.disconnect()

    asyncio.run(scenario())
