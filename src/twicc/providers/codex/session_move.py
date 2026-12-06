"""Move a loaded Codex thread in place or resume a stopped thread without a turn."""

import asyncio
import logging
from pathlib import Path

import orjson
from asgiref.sync import sync_to_async

from twicc.agent.work_dirs import resolve_and_create_work_dirs
from twicc.agent.session_move_gate import note_move_permission
from twicc.core.enums import Provider
from twicc.core.models import Session
from twicc.core.services.session_move_targets import MoveTarget
from twicc.core.services.trust import clamp_permission_mode_for_untrusted, project_is_untrusted
from twicc.provider_homes import codex_sessions_dir
from twicc.providers.codex.agent.agent import CodexAgent
from twicc.providers.codex.agent.manager import _apply_codex_work_dirs, build_codex_thread_config
from twicc.providers.codex.bin import make_codex_config
from twicc.providers.codex.compute import CodexSessionCompute
from twicc.providers.codex.permission_modes import resolve_codex_policy, resolve_codex_turn_overrides
from twicc.providers.codex.rollout_sources import prepare_rollout, source_is_current
from twicc.providers.codex.sdk_wrappers import TwiccAsyncCodex, service_tier_from_fast_mode
from twicc.providers.compute_base import CwdState
from twicc.providers.helpers import AgentSettings, get_provider_helpers
from twicc.providers.session_move import MoveLocation, ProviderMoveResult, classify_directory

logger = logging.getLogger(__name__)


def _persisted_cwd(path: Path, session_id: str) -> str | None:
    compute = CodexSessionCompute()
    state = CwdState(None, None, None)
    with prepare_rollout(path) as rollout, rollout.read_path.open("rb") as stream:
        for index, line in enumerate(stream, start=1):
            row = orjson.loads(line)
            if not isinstance(row, dict):
                return None
            if index == 1:
                if row.get("type") != "session_meta" or row.get("payload", {}).get("id") != session_id:
                    return None
                compute._latch_fork_fields(row, session_id=session_id, line_num=index)
            runtime = compute.extract_runtime_fields(row)
            if (runtime.get("settings_thread_id") not in (None, session_id)
                    or runtime.get("meta_id") not in (None, session_id)):
                continue
            state = compute.fold_cwd(state, row, runtime, session_id)
        return state.last if source_is_current(rollout.fingerprint) else None


async def _loaded_thread(target: MoveTarget, agent: CodexAgent):
    if agent.session_id != target.session_id or agent._thread is None or agent._thread.id != target.session_id:
        return None
    async with asyncio.timeout(10):
        thread = (await agent._codex._client.thread_read(target.session_id)).thread
    if thread.id == target.session_id and thread.status.root.type in ("idle", "active"):
        return thread
    return None


async def locate_saved_file(target: MoveTarget, path: Path) -> MoveLocation:
    """Verify identity and cwd on the precise rollout selected for a watcher drain."""
    cwd = await asyncio.to_thread(_persisted_cwd, path, target.session_id)
    return classify_directory(target, cwd)


async def locate_session(target: MoveTarget, agent: CodexAgent | None) -> MoveLocation:
    try:
        if agent is None:
            file_path = await Session.objects.values_list("file_path", flat=True).aget(pk=target.session_id)
            return await locate_saved_file(target, codex_sessions_dir() / file_path)
        else:
            thread = await _loaded_thread(target, agent)
            if thread is None:
                return "unknown"
            cwd = thread.cwd.root
        return classify_directory(target, cwd)
    except Exception:
        logger.warning("Cannot locate Codex thread %s", target.session_id, exc_info=True)
        return "unknown"


async def _destination_mode(mode: str | None, trusted: bool) -> str | None:
    if trusted:
        return mode
    return await sync_to_async(clamp_permission_mode_for_untrusted)(Provider.CODEX, mode)


async def _update_loaded_policy(
    target: MoveTarget, agent: CodexAgent, trusted: bool, *, change_cwd: bool, before_dispatch=None,
) -> ProviderMoveResult:
    try:
        thread = await _loaded_thread(target, agent)
        if thread is None:
            return ProviderMoveResult("uncertain")
        if thread.status.root.type == "active":
            return ProviderMoveResult("busy")
        location = classify_directory(target, thread.cwd.root)
        if location != ("source" if change_cwd else "destination"):
            return ProviderMoveResult("uncertain")
        mode = await _destination_mode(await agent._effective_permission_mode(), trusted)
        note_move_permission(target.session_id, mode)
        overrides = resolve_codex_turn_overrides(mode, agent._work_dirs)
        params = overrides._asdict()
        if change_cwd:
            params["cwd"] = target.destination_directory
            if before_dispatch:
                await before_dispatch(target)
        async with asyncio.timeout(10):
            await agent._thread.update_settings_with_policy(**params)
    except Exception:
        logger.warning("Cannot confirm Codex settings for %s", target.session_id, exc_info=True)
        return ProviderMoveResult("uncertain")
    agent.adopt_move_policy(target.destination_id, target.destination_directory, trusted=trusted, mode=mode)
    return ProviderMoveResult("applied")


async def reconcile_live_policy(target: MoveTarget, agent: CodexAgent, *, effective_trust: bool) -> bool:
    """Recover a missing settings ACK on explicit retry, after verifying the live destination.

    thread/read confirms cwd but omits permissions. Reassert only the policy on
    that thread. The read-only locate_session never mutates the thread or the agent.
    """
    return (await _update_loaded_policy(target, agent, effective_trust, change_cwd=False)).kind == "applied"


def _saved_settings(target: MoveTarget) -> AgentSettings:
    helpers = get_provider_helpers(Provider.CODEX)
    settings = AgentSettings.from_session(Session.objects.get(pk=target.session_id))
    settings = helpers.enforce_agent_settings_consistency(helpers.resolve_agent_settings(settings))
    # A stopped session stores the configured mode, including any mode its source
    # trust floor suppressed. Reconstruct that floor before applying the destination's.
    if project_is_untrusted(target.source_id, directory=target.source_directory):
        mode = clamp_permission_mode_for_untrusted(Provider.CODEX, settings.permission_mode)
        settings = settings._replace(permission_mode=mode)
    return settings


async def move_session(target: MoveTarget, agent: CodexAgent | None, *, effective_trust: bool,
                       before_dispatch=None) -> ProviderMoveResult:
    if agent is not None:
        return await _update_loaded_policy(target, agent, effective_trust, change_cwd=True, before_dispatch=before_dispatch)
    cwd = target.destination_directory
    result = ProviderMoveResult("failed")
    try:
        if await locate_session(target, None) != "source":
            return ProviderMoveResult("uncertain")
        settings = await sync_to_async(_saved_settings)(target)
        mode = await _destination_mode(settings.permission_mode, effective_trust)
        note_move_permission(target.session_id, mode)
        policy = resolve_codex_policy(mode)
        config = await make_codex_config(cwd=cwd, disable_async_questions=True, use_agent_launcher=True)
        codex = TwiccAsyncCodex(config=config)
        try:
            thread_config = await build_codex_thread_config(
                codex, target.session_id, cwd, settings, policy.approvals_reviewer,
            )
            _apply_codex_work_dirs(thread_config, await resolve_and_create_work_dirs(target.session_id))
            if before_dispatch:
                await before_dispatch(target)
            # Once submitted, a missing reply cannot prove that the server left the cwd untouched.
            result = ProviderMoveResult("uncertain")
            async with asyncio.timeout(15):
                thread = await codex.thread_resume_with_policy(
                    target.session_id, cwd=cwd, sandbox=policy.sandbox_mode, approval_policy=policy.approval_policy,
                    approvals_reviewer=policy.approvals_reviewer, config=thread_config,
                    service_tier=service_tier_from_fast_mode(settings.fast_mode),
                )
            if thread.id != target.session_id:
                return result
        finally:
            await codex.close()
        if await locate_session(target, None) == "destination":
            result = ProviderMoveResult("applied")
    except Exception:
        logger.warning("Codex control-only resume failed for %s", target.session_id, exc_info=True)
    return result
