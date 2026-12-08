"""Which ``awaiting_input.started`` rows timeline speech reads, and with which sentence.

Timeline speech waits spec (``docs/plans/2026-11-21-timeline-speech-waits-spec.md``), sections 4 and 5.2. Pure: it
reads a serialized timeline event (``timeline_feed.serialize_event``) alone. Whether the wait is still open and
whether its session is visible are the caller's checks. No Django import.

The web reader holds a copy in ``frontend/src/utils/timeline/waitSpeech.js``;
``tests/test_timeline_wait_speech_sync.py`` runs both on one case table. The English texts are the fallback of the
native reader; the same test pins them to ``en.json``.
"""

from collections.abc import Mapping
from typing import NamedTuple

#: The only kind read: the end of a wait is never read (spec section 4).
WAIT_SPEECH_KIND = "awaiting_input.started"

#: The English catalog block ``session.timelineSpeech.wait.*``, in catalog order. No slot in any sentence.
DEFAULT_WAIT_TEXTS: dict[str, str] = {
    "question": "A question is waiting for you.",
    "form": "A form is waiting for you.",
    "link": "A link is waiting for you to open it.",
    "planReady": "The plan is ready and waits for your decision.",
    "planApproval": "A plan is waiting for your approval.",
    "autoReview": "Auto-review denied an action: your decision is needed.",
    "command": "A shell command is waiting for your approval.",
    "files": "A file change is waiting for your approval.",
    "web": "Web access is waiting for your approval.",
    "permissions": "A request for more permissions is waiting for you.",
    "mcpTool": "An MCP tool is waiting for your approval.",
    "approval": "An approval request is waiting for you.",
    "request": "A request is waiting for you.",
}

#: The 13 keys, in catalog order (``session.timelineSpeech.wait.<key>``).
WAIT_SPEECH_KEYS: tuple[str, ...] = tuple(DEFAULT_WAIT_TEXTS)

#: The request type that is never read: legacy of the removed hybrid CLI mode (a request whose GUI channel expired,
#: answered in the terminal; spec section 4). Only historical rows carry it; nothing writes it any more.
_UNREAD_REQUEST_TYPE = "hybrid_terminal"

#: The key of a request type without its own lines, or of a row without a request type (spec section 5.2, line 14).
_FALLBACK_KEY = "request"


class _RequestCases(NamedTuple):
    tools: dict[str, str]  # exact, case-sensitive tool name -> key
    prefixes: tuple[tuple[str, str], ...]  # (tool name prefix, key), tried after the exact names
    default: str  # the key of any other tool name


#: The case table of spec section 5.2, by request type. The first matching line wins.
_CASES: dict[str, _RequestCases] = {
    "ask_user_question": _RequestCases(
        tools={"planImplementation": "planReady", "elicitationForm": "form", "elicitationUrl": "link"},
        prefixes=(),
        default="question",
    ),
    "tool_approval": _RequestCases(
        tools={
            "ExitPlanMode": "planApproval",
            "autoReviewDenial": "autoReview",
            **dict.fromkeys(("Bash", "PowerShell", "Monitor", "commandExecution"), "command"),
            **dict.fromkeys(("Edit", "Write", "MultiEdit", "NotebookEdit", "fileChange"), "files"),
            **dict.fromkeys(("WebFetch", "WebSearch"), "web"),
            "permissions": "permissions",
            "mcpToolCall": "mcpTool",
        },
        prefixes=(("mcp__", "mcpTool"),),
        default="approval",
    ),
}


def _data(event: Mapping) -> Mapping:
    data = event.get("data")
    return data if isinstance(data, Mapping) else {}


def is_wait_speech_row(event: Mapping) -> bool:
    """Whether the row is read, from the row alone (spec section 4).

    A started wait, unless TwiCC will deny it by itself (``auto_deny_armed`` true) or it is a historical hybrid
    terminal wait.
    """
    if event.get("kind") != WAIT_SPEECH_KIND:
        return False
    data = _data(event)
    return data.get("auto_deny_armed") is not True and data.get("request_type") != _UNREAD_REQUEST_TYPE


def wait_speech_key(event: Mapping) -> str | None:
    """The sentence key of a wait row (spec section 5.2), or ``None`` when the row is not read.

    A ``request_type`` or ``tool_name`` that is not a string matches no named line.
    """
    if not is_wait_speech_row(event):
        return None
    data = _data(event)
    request_type = data.get("request_type")
    cases = _CASES.get(request_type) if isinstance(request_type, str) else None
    if cases is None:
        return _FALLBACK_KEY
    tool_name = data.get("tool_name")
    if not isinstance(tool_name, str):
        return cases.default
    key = cases.tools.get(tool_name)
    if key is not None:
        return key
    for prefix, prefix_key in cases.prefixes:
        if tool_name.startswith(prefix):
            return prefix_key
    return cases.default
