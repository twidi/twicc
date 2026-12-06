"""Move one Claude transcript through its owner's private SDK control channel."""

import asyncio
import logging
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import orjson
from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

from twicc.agent_launcher import configure_agent_launcher
from twicc.core.services.session_move_targets import MoveTarget
from twicc.provider_homes import claude_projects_dir, provider_env_overlay
from twicc.providers.claude_code.agent.agent import ClaudeCodeAgent
from twicc.providers.claude_code.bin import resolve_bundled_binary
from twicc.providers.claude_code.hermetic import HERMETIC_ENV
from twicc.providers.session_move import MoveLocation, ProviderMoveResult, classify_directory

logger = logging.getLogger(__name__)


def _transcript_location(target: MoveTarget) -> MoveLocation:
    # Search all top-level project slots. Duplicate copies cannot establish ownership.
    projects = claude_projects_dir()
    filename = target.session_id + ".jsonl"
    slots = [slot.name for slot in projects.iterdir() if (slot / filename).is_file()]
    if len(slots) != 1:
        return "unknown"
    with (projects / slots[0] / filename).open("rb") as stream:
        for line in stream:
            row = orjson.loads(line)
            if isinstance(row, dict) and row.get("sessionId") == target.session_id:
                break
        else:
            return "unknown"
    # A projectless source has its own transcript folder; an ordinary one uses its project id.
    if slots[0] == (target.source_slot or target.source_id):
        return "source"
    if slots[0] == target.destination_id:
        return "destination"
    return "other"


async def locate_session(target: MoveTarget, agent: ClaudeCodeAgent | None) -> MoveLocation:
    try:
        persisted = await asyncio.to_thread(_transcript_location, target)
        if agent is None or persisted == "unknown":
            return persisted
        if agent.session_id != target.session_id:
            return "unknown"
        # This is read on the exact running client. An external filesystem move
        # can put its transcript in the destination while its CLI still runs in the source.
        rules = await agent._client._query._send_control_request({"subtype": "list_permission_rules"}, timeout=10)
        live = classify_directory(target, rules["state"]["originalCwd"])
        return live if live == persisted else "unknown"
    except Exception:
        logger.warning("Cannot locate Claude session %s", target.session_id, exc_info=True)
        return "unknown"


async def _move(client, target: MoveTarget, agent: ClaudeCodeAgent | None, before_dispatch) -> ProviderMoveResult:
    request = getattr(getattr(client, "_query", None), "_send_control_request", None)
    if not callable(request):
        return ProviderMoveResult("failed")
    destination = target.destination_directory
    if before_dispatch:
        await before_dispatch(target)
    if agent is not None:
        agent.expect_move_notice(destination)
    try:
        reply = await request({"subtype": "set_cwd", "path": destination}, timeout=10)
    except Exception:
        # The SDK wraps transport errors and timeouts in plain exceptions.
        # Leave the notice armed. The CLI may already have applied the move.
        logger.warning("Missing Claude move reply for %s", target.session_id, exc_info=True)
        return ProviderMoveResult("uncertain")
    if not isinstance(reply, dict):
        return ProviderMoveResult("uncertain")
    status = reply.get("status")
    if agent is not None and (status in ("needs_trust", "rejected") or reply.get("changed") is False):
        agent.discard_move_notice(destination)
    if status == "needs_trust":
        if reply.get("directory") != destination:
            return ProviderMoveResult("uncertain")
        return ProviderMoveResult("needs_trust", destination, reply.get("trust_root"))
    if status == "rejected":
        return ProviderMoveResult("busy" if reply.get("reason") == "busy" else "failed")
    if status != "ok" or reply.get("cwd") != destination or reply.get("transcript_relocated") is not True:
        return ProviderMoveResult("uncertain")
    if await locate_session(target, None) != "destination":
        return ProviderMoveResult("uncertain")
    if agent is not None:
        agent.set_project(target.destination_id, destination)
        agent._untrusted = False
    return ProviderMoveResult("applied")


async def move_session(target: MoveTarget, agent: ClaudeCodeAgent | None, *, effective_trust: bool,
                       before_dispatch=None) -> ProviderMoveResult:
    if not effective_trust:
        return ProviderMoveResult("needs_trust", target.destination_directory)
    if agent is not None and agent.session_id != target.session_id:
        return ProviderMoveResult("failed")
    if await locate_session(target, None) != "source":
        return ProviderMoveResult("uncertain")
    if agent is not None:
        return await _move(agent._client, target, agent, before_dispatch)
    result = ProviderMoveResult("failed")
    try:
        with ExitStack() as stack:
            source = target.source_directory
            if not source or not await asyncio.to_thread(Path(source).is_dir):
                source = stack.enter_context(TemporaryDirectory(prefix="twicc-claude-move-"))
            env = {**provider_env_overlay(), **HERMETIC_ENV}
            launcher = configure_agent_launcher(resolve_bundled_binary, env)
            client = ClaudeSDKClient(options=ClaudeAgentOptions(
                cli_path=launcher or resolve_bundled_binary(), cwd=source, resume=target.session_id,
                setting_sources=[], settings='{"disableAllHooks":true}', tools=[],
                strict_mcp_config=True, mcp_servers={}, extra_args={"disable-slash-commands": None}, env=env,
            ))
            try:
                await client.connect()
                result = await _move(client, target, None, before_dispatch)
            finally:
                await client.disconnect()
    except Exception:
        logger.warning("Claude control-only resume failed for %s", target.session_id, exc_info=True)
        if result.kind == "applied":
            return ProviderMoveResult("uncertain")
    return result
