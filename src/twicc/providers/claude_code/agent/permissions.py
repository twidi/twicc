"""Permission-request bricks of the Claude Code SDK agent (``agent/agent.py``).

They shape the permission suggestions sent to the frontend, find the paths
of a tool approval, and do the ExitPlanMode plan-file write.

The synthesized MCP/WebFetch/WebSearch/file-rule suggestions, the injected
``setMode`` mode-picker suggestion and the drop of CLI-provided ``setMode``
entries (the picker replaces them) live in the SDK agent, not here.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from claude_agent_sdk import PermissionUpdate

logger = logging.getLogger(__name__)

# Field order matching the PermissionUpdate dataclass definition. Private
# fields (prefixed with ``_``) are preserved at the end for frontend use.
_SUGGESTION_FIELD_ORDER = ("type", "rules", "behavior", "mode", "directories", "destination")

# Tools whose input names an exact, complete target path — so an approval for
# one of them touches exactly that path and nothing else. Maps the tool name to
# the input key holding the path. (``MultiEdit`` edits a single file too.)
_EXACT_PATH_INPUT_KEYS = {
    "Read": "file_path",
    "Write": "file_path",
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "NotebookEdit": "notebook_path",
}


def extract_claude_tool_paths(
    tool_name: str, tool_input: dict, blocked_path: str | None = None,
) -> tuple[list[str], bool]:
    """Return ``(candidate_abs_paths, fully_known)`` for a Claude tool approval.

    Used by the SDK ``can_use_tool`` callback. ``fully_known=False`` means the
    request's full footprint cannot be enumerated, so the caller must NOT
    auto-approve.

    - File tools (``Read``/``Write``/``Edit``/``MultiEdit``/``NotebookEdit``)
      expose the exact, complete target via ``file_path`` / ``notebook_path``.
    - For ``Bash`` (and any other multi-effect tool), the only signal is
      ``blocked_path`` — the single path that tripped the permission prompt. When
      present we treat that lone path as the footprint (best-effort heuristic, by
      design); otherwise the footprint is unknowable → not auto-approvable.
    """
    key = _EXACT_PATH_INPUT_KEYS.get(tool_name)
    if key is not None:
        path = tool_input.get(key) if isinstance(tool_input, dict) else None
        if isinstance(path, str) and path:
            return [path], True
        return [], False
    if isinstance(blocked_path, str) and blocked_path:
        return [blocked_path], True
    return [], False


def permission_update_to_dict(update) -> dict | None:
    """The wire dict of a permission update, or ``None`` when it cannot be serialized.

    Accepts a ``PermissionUpdate`` or an already serialized dict (returned as
    is). ``PermissionUpdate.to_dict()`` raises ``ValueError`` for a type the SDK
    does not know (a newer Claude Code) or a field the type needs and lacks:
    log it and return ``None`` so one odd update cannot fail the whole request.
    """
    if not isinstance(update, PermissionUpdate):
        return update
    try:
        return update.to_dict()
    except ValueError as exc:
        logger.warning("Permission update ignored, the SDK cannot serialize it: %s", exc)
        return None


def serialize_and_filter_suggestions(suggestions, cwd: str) -> list[dict]:
    """Serialize, filter and ungroup raw permission suggestions.

    Accepts ``PermissionUpdate`` dataclass instances (SDK context) or plain
    dicts (SDK edge cases) and normalises everything
    into JSON-serialisable dicts. A suggestion the SDK cannot serialize is
    dropped (see :func:`permission_update_to_dict`):

    - ``addDirectories`` / ``removeDirectories``: the project directory
      (``cwd``) is removed from the directories list (it is always implicitly
      allowed); if the list becomes empty the suggestion is dropped entirely.
    - Suggestions bundling multiple rules are split into one suggestion per
      rule so the frontend can present them individually.
    """
    serialized = [d for s in suggestions or () if (d := permission_update_to_dict(s)) is not None]

    result: list[dict] = []
    for suggestion in serialized:
        suggestion_type = suggestion.get("type")

        if suggestion_type in ("addDirectories", "removeDirectories"):
            directories = suggestion.get("directories")
            if directories is not None:
                directories = [d for d in directories if d != cwd]
                if not directories:
                    # Nothing left to suggest after filtering
                    continue
                suggestion = {**suggestion, "directories": directories}

        rules = suggestion.get("rules")
        if rules and len(rules) > 1:
            for rule in rules:
                result.append({**suggestion, "rules": [rule]})
        else:
            result.append(suggestion)

    return result


def order_suggestion_fields(suggestions: list[dict]) -> list[dict] | None:
    """Normalize suggestion field order for transmission to the frontend.

    Returns ``None`` when there is nothing to send (the ``PendingRequest``
    field is optional and the serializer omits empty values).
    """
    result = [
        {k: s[k] for k in _SUGGESTION_FIELD_ORDER if k in s}
        | {k: v for k, v in s.items() if k.startswith("_")}
        for s in suggestions
    ]
    return result or None


async def maybe_update_plan_file(
    tool_input: dict | None,
    updated_input: dict | None,
    *,
    slug_getter: Callable[[str], Awaitable[str | None]] | None = None,
    session_id: str | None = None,
) -> None:
    """Persist a user-modified ExitPlanMode plan to Claude's plan file.

    Because of a "bug" in claude-agent-sdk / claude-code, the plan carried in
    the approval's ``updated_input`` is not taken into account by the CLI, so
    TwiCC rewrites the plan file itself. No-op unless ``updated_input``
    carries a plan that differs from the original ``tool_input`` plan.

    The target path comes from ``tool_input["planFilePath"]`` — CLI-injected
    into the ExitPlanMode tool input itself (verified in transcripts since
    ~2.1.91), present in the SDK ``can_use_tool`` input. The slug lookup
    (``slug_getter(session_id)`` → ``<claude home>/plans/{slug}.md``) is a
    fallback for older payloads; it runs only when the caller gives
    ``slug_getter``.
    """
    tool_input = tool_input or {}
    new_plan = (updated_input or {}).get("plan")
    if new_plan is None or new_plan == tool_input.get("plan"):
        return

    plan_path = tool_input.get("planFilePath")
    if plan_path:
        plan_file = Path(plan_path)
    else:
        if slug_getter is None or session_id is None:
            logger.warning("Cannot update plan: no planFilePath and no slug fallback available")
            return
        slug = await slug_getter(session_id)
        if slug is None:
            logger.warning(
                "Cannot update plan for session %s: no slug found in session items",
                session_id,
            )
            return
        from twicc.provider_homes import claude_plans_dir

        plan_file = claude_plans_dir() / f"{slug}.md"

    if not plan_file.exists():
        logger.warning("Plan file does not exist: %s", plan_file)
        return

    try:
        plan_file.write_text(new_plan, encoding="utf-8")
        logger.info("Plan file updated: %s (%d chars)", plan_file, len(new_plan))
    except OSError as e:
        logger.error("Failed to write plan file %s: %s", plan_file, e)
