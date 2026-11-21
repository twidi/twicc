"""Which ``awaiting_input.started`` rows timeline speech reads, and with which sentence key (pure, no DB).

Timeline speech waits spec (``docs/plans/2026-11-21-timeline-speech-waits-spec.md``), sections 4 and 5.2.
"""

import pytest

from twicc.tts.wait_speech import DEFAULT_WAIT_TEXTS, WAIT_SPEECH_KEYS, is_wait_speech_row, wait_speech_key


def wait(request_type="ask_user_question", tool_name="AskUserQuestion", **data):
    return {"kind": "awaiting_input.started", "data": {"request_type": request_type, "tool_name": tool_name, **data}}


@pytest.mark.parametrize(("request_type", "tool_name", "key"), [
    ("ask_user_question", "AskUserQuestion", "question"), ("ask_user_question", "toolRequestUserInput", "question"),
    ("ask_user_question", "planImplementation", "planReady"), ("ask_user_question", "elicitationForm", "form"),
    ("ask_user_question", "elicitationUrl", "link"), ("ask_user_question", None, "question"),
    ("tool_approval", "ExitPlanMode", "planApproval"), ("tool_approval", "autoReviewDenial", "autoReview"),
    ("tool_approval", "Bash", "command"), ("tool_approval", "PowerShell", "command"),
    ("tool_approval", "Monitor", "command"), ("tool_approval", "commandExecution", "command"),
    ("tool_approval", "Edit", "files"), ("tool_approval", "Write", "files"), ("tool_approval", "MultiEdit", "files"),
    ("tool_approval", "NotebookEdit", "files"), ("tool_approval", "fileChange", "files"),
    ("tool_approval", "WebFetch", "web"), ("tool_approval", "WebSearch", "web"),
    ("tool_approval", "permissions", "permissions"), ("tool_approval", "mcpToolCall", "mcpTool"),
    ("tool_approval", "mcp__github__create_issue", "mcpTool"), ("tool_approval", "Read", "approval"),
    ("tool_approval", "bash", "approval"), ("tool_approval", None, "approval"),
    (None, None, "request"), ("future_type", "Bash", "request"),
])
def test_every_line_of_the_case_table(request_type, tool_name, key):
    assert wait_speech_key(wait(request_type, tool_name)) == key


def test_armed_hybrid_and_other_kinds_are_not_read():
    assert wait_speech_key(wait("tool_approval", "Bash", auto_deny_armed=True)) is None
    assert wait_speech_key(wait("hybrid_terminal", "Bash")) is None
    assert wait_speech_key({"kind": "awaiting_input.ended", "data": {"request_type": "tool_approval"}}) is None
    assert is_wait_speech_row(wait("tool_approval", "Bash", auto_deny_armed=False))


def test_keys_follow_the_catalog_order():
    assert WAIT_SPEECH_KEYS == ("question", "form", "link", "planReady", "planApproval", "autoReview", "command",
                                "files", "web", "permissions", "mcpTool", "approval", "request")
    assert all("{" not in text for text in DEFAULT_WAIT_TEXTS.values())
