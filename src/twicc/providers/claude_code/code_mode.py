"""Pure helpers for Claude Code "Code Mode" sessions (CLI 2.1.323+).

In Code Mode the model has two tools: ``REPL`` (JavaScript run in a persistent
VM, every other tool is a JS global) and ``Poll`` (returns the events that
arrived). The CLI persists every tool a script called as a synthetic
``tool_use`` / ``tool_result`` pair (``isVirtual: true``, ids ``repl_<uuid>``
or ``toolu_cc_<hex>``) with an empty result ``content`` and the full native
``toolUseResult``. Script outcomes come back as ``<event kind="repl-eval">``
elements, in a ``Poll`` result or a ``poll_events`` attachment (async modes),
or as a ``<repl-output>`` REPL result (sync modes).

Everything here is pure (no Django, no I/O except :func:`session_uses_code_mode`)
and never raises on an unknown shape: callers treat ``None`` / ``[]`` as
"leave the line as is".

Design: ``docs/plans/2026-11-28-claude-code-mode-display-design.md``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import NamedTuple

import orjson

REPL_TOOL_NAME = "REPL"
POLL_TOOL_NAME = "Poll"
NESTED_ID_PREFIXES = ("repl_", "toolu_cc_")
REPL_ERROR_ID_PREFIX = "repl-error-"
SYNTHETIC_MODEL = "<synthetic>"
CODE_MODE_ENV_VAR = "CLAUDE_CODE_EXPERIMENTAL_CODE_MODE"
NOT_SAVED_PLACEHOLDER = "This call finished. Its result was not saved."
REPL_EVAL_KIND = "repl-eval"


def is_synthetic_line(parsed: dict) -> bool:
    """True for a line the CLI wrote on behalf of a script (``isVirtual: true``)."""
    return isinstance(parsed, dict) and parsed.get("isVirtual") is True


def is_nested_id(tool_use_id: object) -> bool:
    """True for the id of a tool called from a Code Mode script."""
    return isinstance(tool_use_id, str) and tool_use_id.startswith(NESTED_ID_PREFIXES)


# ---------------------------------------------------------------------------
# Nested result content
# ---------------------------------------------------------------------------


def guess_nested_tool_name(tool_use_result: object) -> str | None:
    """Guess the tool of a synthetic result from its ``toolUseResult`` shape.

    Used only when the synthetic ``tool_use`` line was not seen (process
    restart between the two lines of a pair). ``None`` when no shape matches.
    """
    if not isinstance(tool_use_result, dict):
        return None
    tur = tool_use_result
    if "stdout" in tur and "interrupted" in tur:
        return "Bash"
    if "structuredPatch" in tur and "oldString" in tur:
        return "Edit"
    if tur.get("type") in ("create", "update") and "filePath" in tur:
        return "Write"
    if isinstance(tur.get("file"), dict) and "type" in tur:
        return "Read"
    if "filenames" in tur and "mode" in tur:
        return "Grep"
    if "filenames" in tur:
        return "Glob"
    if "answers" in tur and "questions" in tur:
        return "AskUserQuestion"
    if "plan" in tur and "filePath" in tur:
        return "ExitPlanMode"
    if "taskId" in tur and "timeoutMs" in tur:
        return "Monitor"
    if "agentId" in tur:
        return "Agent"
    if "commandName" in tur:
        return "Skill"
    if "inputSchema" in tur and "name" in tur:
        return "describeTool"
    if "new_source" in tur and "notebook_path" in tur:
        return "NotebookEdit"
    if "query" in tur and "results" in tur:
        return "WebSearch"
    if "result" in tur and "code" in tur and "codeText" in tur:
        return "WebFetch"
    return None


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _read_text(file: dict) -> str | None:
    content = _str(file.get("content"))
    if content is None:
        return None
    start = file.get("startLine")
    start = start if isinstance(start, int) and start > 0 else 1
    lines = content.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return "\n".join(f"{start + index}\t{line}" for index, line in enumerate(lines))


def _read_content(tur: dict) -> str | None:
    file = tur.get("file")
    if not isinstance(file, dict):
        return None
    kind = tur.get("type")
    if kind == "text":
        return _read_text(file)
    if kind == "notebook":
        cells = file.get("cells")
        if not isinstance(cells, list):
            return None
        parts = []
        for cell in cells:
            if isinstance(cell, dict):
                parts.append(f"[{cell.get('cellType', 'cell')}] {cell.get('cell_id', '')}\n{cell.get('source', '')}")
        return "\n\n".join(parts) or None
    if kind == "image":
        dims = file.get("dimensions") if isinstance(file.get("dimensions"), dict) else {}
        width, height = dims.get("originalWidth"), dims.get("originalHeight")
        size = f", {width}×{height}" if width and height else ""
        return f"[image {file.get('type', '')}{size}]"
    return None


def _grep_content(tur: dict) -> str | None:
    if tur.get("mode") == "files_with_matches":
        names = [name for name in tur.get("filenames") or () if isinstance(name, str)]
        if not names:
            return "No files found"
        return f"Found {tur.get('numFiles', len(names))} files\n" + "\n".join(names)
    return _str(tur.get("content"))


def _web_search_content(tur: dict) -> str | None:
    query = _str(tur.get("query"))
    results = tur.get("results")
    if query is None or not isinstance(results, list):
        return None
    parts = [f'Web search results for query: "{query}"']
    for item in results:
        if isinstance(item, str):
            parts.append(item)
        elif isinstance(item, dict) and isinstance(item.get("content"), list):
            links = [
                f"- [{link.get('title', '')}]({link.get('url', '')})"
                for link in item["content"] if isinstance(link, dict)
            ]
            if links:
                parts.append("\n".join(links))
    return "\n\n".join(parts)


def _agent_content(tur: dict) -> str | None:
    if tur.get("isAsync"):
        return f"Async agent launched successfully.\nagentId: {tur.get('agentId', '')}"
    content = tur.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [block.get("text") for block in content if isinstance(block, dict) and isinstance(block.get("text"), str)]
        return "\n".join(texts) or None
    return None


def _fallback(tur: object) -> str | None:
    if isinstance(tur, str):
        return tur or None
    if isinstance(tur, (dict, list)) and tur:
        return orjson.dumps(tur, option=orjson.OPT_INDENT_2).decode()
    return None


def rebuild_nested_result_content(tool_name: str | None, tool_use_result: object) -> str | None:
    """The ``content`` a direct call of ``tool_name`` would have written.

    Built from the synthetic pair's ``toolUseResult`` (spec §5.3). ``None``
    when nothing can be built: the caller leaves the block untouched.
    """
    tur = tool_use_result
    if not isinstance(tur, dict):
        return _fallback(tur)
    try:
        if tool_name == "Bash":
            stdout = _str(tur.get("stdout")) or ""
            stderr = _str(tur.get("stderr")) or ""
            text = stdout + (("\n" if stdout else "") + stderr if stderr else "")
            return text or None
        if tool_name == "Read":
            return _read_content(tur)
        if tool_name == "Grep":
            return _grep_content(tur)
        if tool_name == "Glob":
            names = [name for name in tur.get("filenames") or () if isinstance(name, str)]
            return "\n".join(names) if names else "No files found"
        if tool_name == "WebSearch":
            return _web_search_content(tur)
        if tool_name == "WebFetch":
            return _str(tur.get("result"))
        if tool_name == "Edit":
            path = _str(tur.get("filePath"))
            return f"The file {path} has been updated successfully." if path else None
        if tool_name == "Write":
            path = _str(tur.get("filePath"))
            if not path:
                return None
            if tur.get("type") == "create":
                return f"File created successfully at: {path}"
            return f"The file {path} has been updated successfully."
        if tool_name == "NotebookEdit":
            return f"Updated cell {tur.get('cell_id', '')}"
        if tool_name == "AskUserQuestion":
            answers = tur.get("answers")
            if not isinstance(answers, dict):
                return None
            pairs = ", ".join(f'"{question}"="{answer}"' for question, answer in answers.items())
            return f"The user answered: {pairs}"
        if tool_name == "ExitPlanMode":
            return _str(tur.get("plan"))
        if tool_name == "EnterPlanMode":
            return _str(tur.get("message"))
        if tool_name == "Agent":
            return _agent_content(tur)
        if tool_name == "Monitor":
            task_id = _str(tur.get("taskId"))
            return f"Monitor started (task {task_id})" if task_id else None
        if tool_name == "Skill":
            name = _str(tur.get("commandName"))
            return f"Launching skill: {name}" if name else None
        if tool_name == "describeTool":
            name, description = _str(tur.get("name")), _str(tur.get("description"))
            return f"{name}\n\n{description}" if name and description else None
    except (TypeError, ValueError, AttributeError):
        return None
    return _fallback(tur)


# ---------------------------------------------------------------------------
# Script outcomes
# ---------------------------------------------------------------------------


class ReplEvent(NamedTuple):
    """One ``<event>`` delivered to the model, or one sync ``<repl-output>``."""

    kind: str
    eval_id: int | None
    ms: int | None
    logs: tuple[str, ...]
    result: str | None
    error: str | None


_EVENT_RE = re.compile(r"<event\b([^>]*)>(.*?)</event>", re.DOTALL)
_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')
_CHILD_RE = re.compile(r"<(log|result|error)>(.*?)</\1>", re.DOTALL)
_REPL_OUTPUT_RE = re.compile(r"\A\s*<repl-output>\n?(.*)</repl-output>\s*\Z", re.DOTALL)
_TOOLS_USED_RE = re.compile(r"<tools-used-before-summary>.*?</tools-used-before-summary>\n?", re.DOTALL)


def _unescape(text: str) -> str:
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None


def _children(body: str) -> tuple[tuple[str, ...], str | None, str | None]:
    logs: list[str] = []
    result = error = None
    for name, value in _CHILD_RE.findall(body):
        value = _unescape(value)
        if name == "log":
            logs.append(value)
        elif name == "result":
            result = value
        else:
            error = value
    return tuple(logs), result, error


def parse_repl_events(text: object) -> list[ReplEvent]:
    """Every ``<event …>`` element of a Poll content or a ``poll_events`` envelope."""
    if not isinstance(text, str) or "<event" not in text:
        return []
    events = []
    for attributes, body in _EVENT_RE.findall(text):
        attrs = dict(_ATTR_RE.findall(attributes))
        kind = attrs.get("kind")
        if not kind:
            continue
        if kind == REPL_EVAL_KIND:
            logs, result, error = _children(body)
        else:
            logs, result, error = (), _unescape(body.strip()) or None, None
        events.append(ReplEvent(kind, _int(attrs.get("eval")), _int(attrs.get("ms")), logs, result, error))
    return events


def parse_repl_output(text: object) -> ReplEvent | None:
    """The outcome carried by a sync REPL result (``<repl-output>…</repl-output>``)."""
    if not isinstance(text, str):
        return None
    match = _REPL_OUTPUT_RE.match(text)
    if match is None:
        return None
    logs, result, error = _children(_TOOLS_USED_RE.sub("", match.group(1)))
    return ReplEvent(REPL_EVAL_KIND, None, None, logs, result, error)


def repl_outcome_block(
    repl_tool_use_id: str, event: ReplEvent, tools_used: list[str], images: list[dict],
) -> dict:
    """The ``tool_result`` block that carries a script outcome on its REPL call."""
    text = event.error.split("\n", 1)[0] if event.error else (event.result or "")
    twicc_repl = {
        "logs": list(event.logs),
        "result": event.result,
        "error": event.error,
        "toolsUsed": [name for name in tools_used if isinstance(name, str)],
    }
    if event.eval_id is not None:
        twicc_repl["evalId"] = event.eval_id
    if event.ms is not None:
        twicc_repl["ms"] = event.ms
    return {
        "type": "tool_result",
        "tool_use_id": repl_tool_use_id,
        "content": [{"type": "text", "text": text}, *images] if images else text,
        "is_error": event.error is not None,
        "twiccRepl": twicc_repl,
    }


def dispatch_eval(parsed: dict) -> tuple[int, str] | None:
    """``(evalId, repl tool_use_id)`` of an async REPL dispatch result line."""
    tur = parsed.get("toolUseResult") if isinstance(parsed, dict) else None
    if not isinstance(tur, dict) or tur.get("asyncDispatched") is not True:
        return None
    eval_id = tur.get("evalId")
    if not isinstance(eval_id, int) or isinstance(eval_id, bool):
        return None
    message = parsed.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return None
    for block in content:
        if isinstance(block, dict) and block.get("type") == "tool_result":
            tool_use_id = block.get("tool_use_id")
            if isinstance(tool_use_id, str) and tool_use_id:
                return eval_id, tool_use_id
    return None


# ---------------------------------------------------------------------------
# Resume
# ---------------------------------------------------------------------------

_SCAN_BYTES = 256 * 1024


def _repl_mode_value(line: bytes) -> bool | None:
    if b'"repl-mode"' not in line:
        return None
    try:
        parsed = orjson.loads(line)
    except orjson.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or parsed.get("type") != "repl-mode":
        return None
    return parsed.get("replMode") is True


def session_uses_code_mode(jsonl_path: Path) -> bool:
    """Whether the session of ``jsonl_path`` runs in Code Mode (last ``repl-mode`` wins).

    Reads the last 256 KiB backwards for the last ``repl-mode`` line, else the
    head until the first ``user`` / ``assistant`` line (at most 256 KiB). Any
    error answers ``False``. Blocking I/O: call it with ``asyncio.to_thread``.
    """
    try:
        with open(jsonl_path, "rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - _SCAN_BYTES))
            tail = handle.read(_SCAN_BYTES)
            lines = tail.split(b"\n")
            if size > _SCAN_BYTES:
                lines = lines[1:]  # first piece is a partial line
            for line in reversed(lines):
                value = _repl_mode_value(line)
                if value is not None:
                    return value
            if size <= _SCAN_BYTES:
                return False
            handle.seek(0)
            head = handle.read(_SCAN_BYTES)
    except OSError:
        return False
    for line in head.split(b"\n"):
        value = _repl_mode_value(line)
        if value is not None:
            return value
        if b'"type":"user"' in line or b'"type":"assistant"' in line:
            return False
    return False


async def session_needs_code_mode(session_id: str) -> bool:
    """Whether resuming ``session_id`` needs Code Mode turned on (spec §5.7).

    The short DB read goes through ``sync_to_async``; the file read runs in a
    worker thread, never on asgiref's shared thread.
    """
    import asyncio

    from asgiref.sync import sync_to_async

    from twicc.core.models import Session
    from twicc.provider_homes import claude_projects_dir

    file_path = await sync_to_async(
        lambda: Session.objects.filter(id=session_id).values_list("file_path", flat=True).first()
    )()
    if not file_path:
        return False
    return await asyncio.to_thread(session_uses_code_mode, claude_projects_dir() / file_path)


async def start_needs_code_mode(session_id: str, *, resume: bool) -> bool:
    """Whether this agent start turns Code Mode on.

    A resume keeps the mode of the transcript. A new session follows the
    instance default (``TWICC_CLAUDE_CODE_MODE_DEFAULT``).
    """
    if resume:
        return await session_needs_code_mode(session_id)
    from django.conf import settings

    return settings.CLAUDE_CODE_MODE_DEFAULT


def with_code_mode_env(settings_json: str) -> str:
    """``settings_json`` (inline ``--settings`` JSON) with Code Mode turned on in its ``env`` block."""
    try:
        settings = orjson.loads(settings_json) if settings_json else {}
    except orjson.JSONDecodeError:
        settings = {}
    if not isinstance(settings, dict):
        settings = {}
    env = settings.get("env") if isinstance(settings.get("env"), dict) else {}
    settings["env"] = {**env, CODE_MODE_ENV_VAR: "1"}
    return orjson.dumps(settings).decode()
