"""Pure helpers of Claude Code "Code Mode" (``providers/claude_code/code_mode.py``).

Fixtures are trimmed real lines of CLI 2.1.332 probe sessions; each line keeps
its original line number in ``_srcLine``.
"""

from pathlib import Path

import orjson
import pytest

from twicc.providers.claude_code.code_mode import (
    ReplEvent,
    dispatch_eval,
    guess_nested_tool_name,
    is_nested_id,
    is_synthetic_line,
    parse_repl_events,
    parse_repl_output,
    rebuild_nested_result_content,
    repl_outcome_block,
    session_uses_code_mode,
    with_code_mode_env,
)

FIXTURES = Path(__file__).parent / "fixtures" / "claude_code_mode"


def fixture_lines(name: str) -> list[dict]:
    return [orjson.loads(line) for line in (FIXTURES / name).read_text().splitlines() if line.strip()]


def fixture_line(name: str, src_line: int) -> dict:
    for parsed in fixture_lines(name):
        if parsed.get("_srcLine") == src_line:
            return parsed
    raise KeyError(f"{name}:{src_line}")


def first_result_content(parsed: dict):
    return parsed["message"]["content"][0]["content"]


# --- detection -----------------------------------------------------------------


def test_synthetic_and_nested_detection():
    synthetic = fixture_line("bypass_files_shell.jsonl", 60)
    assert is_synthetic_line(synthetic)
    assert not is_synthetic_line(fixture_line("bypass_files_shell.jsonl", 55))
    assert is_nested_id("repl_5ebd1d0e-73b9-4829-bab7-3792859c658a")
    assert is_nested_id("toolu_cc_4832e8e6cd9047bab2b413ce492804ff")
    assert not is_nested_id("toolu_01U4NYYiEbGNUC1iyWmrPW9w")
    assert not is_nested_id(None)


# --- events --------------------------------------------------------------------


def test_parse_poll_events_returns_eval_and_status_events():
    attachment = fixture_line("parallel_timeout_interrupt.jsonl", 50)["attachment"]
    events = [event for envelope in attachment["envelopes"] for event in parse_repl_events(envelope)]
    assert [event.kind for event in events] == ["repl-eval", "repl-status"]
    timeout = events[0]
    assert timeout.eval_id == 1
    assert timeout.ms == 30025
    assert timeout.result is None
    assert timeout.error.startswith("Error: REPL execution timed out")
    assert events[1].eval_id is None


def test_parse_poll_tool_result_content():
    events = parse_repl_events(first_result_content(fixture_line("bypass_files_shell.jsonl", 59)))
    assert len(events) == 1
    assert events[0].eval_id == 2
    assert events[0].result.startswith("ls:\ntotal 516")


def test_parse_events_unescapes_bodies():
    text = '<event nonce="x" kind="repl-eval" eval="3" ms="1" status="settled">\n<result>a &lt; b &amp;&amp; c &gt; d</result>\n</event>'
    assert parse_repl_events(text)[0].result == "a < b && c > d"


def test_parse_events_keeps_logs_in_order():
    text = (
        '<event nonce="x" kind="repl-eval" eval="7" ms="5" status="settled">\n'
        "<log>one</log>\n<log>two</log>\n<error>Error: boom</error>\n</event>"
    )
    event = parse_repl_events(text)[0]
    assert event.logs == ("one", "two")
    assert event.error == "Error: boom"


def test_parse_repl_output_with_tools_used_and_logs():
    content = first_result_content(fixture_line("default_sync.jsonl", 91))
    event = parse_repl_output(content)
    assert event.kind == "repl-eval"
    assert event.eval_id is None
    assert len(event.logs) == 1
    assert event.logs[0].startswith('"""Tiny calculator')
    assert event.result.startswith("{\n  plan:")


def test_parse_repl_output_skips_tools_used_line():
    event = parse_repl_output(first_result_content(fixture_line("hybrid_session.jsonl", 42)))
    assert event.result == "sam. 28 nov 2026 19:40:32 CET\n"
    assert event.logs == ()


def test_parse_garbage_returns_nothing():
    assert parse_repl_events("not xml") == []
    assert parse_repl_events(None) == []
    assert parse_repl_output("x") is None
    assert parse_repl_output(["<repl-output>"]) is None


# --- nested result content -----------------------------------------------------


@pytest.mark.parametrize(
    ("tool_name", "tool_use_result", "expected"),
    [
        ("Bash", {"stdout": "a", "stderr": "b", "interrupted": False}, "a\nb"),
        ("Bash", {"stdout": "", "stderr": "", "interrupted": False}, None),
        (
            "Read",
            {"type": "text", "file": {"content": "x\ny\n", "startLine": 3}},
            "3\tx\n4\ty",
        ),
        (
            "Read",
            {"type": "image", "file": {"type": "image/png", "dimensions": {"originalWidth": 16, "originalHeight": 16}}},
            "[image image/png, 16×16]",
        ),
        (
            "Read",
            {"type": "notebook", "file": {"cells": [{"cellType": "code", "source": "print(1)", "cell_id": "cell-0"}]}},
            "[code] cell-0\nprint(1)",
        ),
        ("Grep", {"mode": "files_with_matches", "filenames": ["src/util.py"], "numFiles": 1}, "Found 1 files\nsrc/util.py"),
        ("Grep", {"mode": "files_with_matches", "filenames": [], "numFiles": 0}, "No files found"),
        ("Grep", {"mode": "content", "content": "a.py:1:x", "filenames": []}, "a.py:1:x"),
        ("Glob", {"filenames": ["README.md", "docs/notes.md"]}, "README.md\ndocs/notes.md"),
        ("Glob", {"filenames": []}, "No files found"),
        ("WebFetch", {"result": "# Page", "code": 200, "codeText": "OK"}, "# Page"),
        ("Edit", {"filePath": "/p", "oldString": "a", "structuredPatch": []}, "The file /p has been updated successfully."),
        ("Write", {"type": "create", "filePath": "/p"}, "File created successfully at: /p"),
        ("Write", {"type": "update", "filePath": "/p"}, "The file /p has been updated successfully."),
        ("NotebookEdit", {"cell_id": "cell-0", "new_source": "x", "notebook_path": "/n"}, "Updated cell cell-0"),
        ("AskUserQuestion", {"questions": [], "answers": {"Continue?": "Yes"}}, 'The user answered: "Continue?"="Yes"'),
        ("ExitPlanMode", {"plan": "1. Do it.", "filePath": "/plan.md"}, "1. Do it."),
        ("EnterPlanMode", {"message": "Entered plan mode."}, "Entered plan mode."),
        ("Agent", {"isAsync": True, "agentId": "a1"}, "Async agent launched successfully.\nagentId: a1"),
        ("Agent", {"content": [{"type": "text", "text": "2"}], "agentId": "a1"}, "2"),
        ("Monitor", {"taskId": "t1", "timeoutMs": 1000}, "Monitor started (task t1)"),
        ("Skill", {"success": True, "commandName": "x:y"}, "Launching skill: x:y"),
        ("describeTool", {"name": "Monitor", "description": "Watch.", "inputSchema": {}}, "Monitor\n\nWatch."),
    ],
)
def test_rebuild_nested_result_content(tool_name, tool_use_result, expected):
    assert rebuild_nested_result_content(tool_name, tool_use_result) == expected


def test_rebuild_web_search():
    content = rebuild_nested_result_content("WebSearch", {
        "query": "q",
        "results": [{"tool_use_id": "s", "content": [{"title": "T", "url": "https://u"}]}, "Summary."],
    })
    assert content == 'Web search results for query: "q"\n\n- [T](https://u)\n\nSummary.'


def test_rebuild_unknown_tool_falls_back_to_json():
    assert rebuild_nested_result_content("mcp__x__y", {"a": 1}) == '{\n  "a": 1\n}'
    assert rebuild_nested_result_content("mcp__x__y", "plain") == "plain"
    assert rebuild_nested_result_content("mcp__x__y", {}) is None


def test_rebuild_real_synthetic_results():
    bash = fixture_line("bypass_files_shell.jsonl", 61)
    assert rebuild_nested_result_content("Bash", bash["toolUseResult"]).startswith("total 516")
    read = fixture_line("bypass_files_shell.jsonl", 79)
    assert rebuild_nested_result_content("Read", read["toolUseResult"]).startswith('1\t"""Tiny calculator')


@pytest.mark.parametrize(
    ("src", "line", "expected"),
    [
        ("bypass_files_shell.jsonl", 61, "Bash"),
        ("bypass_files_shell.jsonl", 79, "Read"),
        ("bypass_files_shell.jsonl", 105, "Grep"),
        ("bypass_files_shell.jsonl", 107, "Glob"),
        ("bypass_files_shell.jsonl", 125, "Edit"),
        ("bypass_files_shell.jsonl", 153, "Write"),
        ("default_sync.jsonl", 59, "AskUserQuestion"),
        ("default_sync.jsonl", 97, "ExitPlanMode"),
        ("agent_web_monitor_image.jsonl", 47, "Agent"),
        ("agent_web_monitor_image.jsonl", 78, "WebSearch"),
        ("agent_web_monitor_image.jsonl", 117, "describeTool"),
        ("agent_web_monitor_image.jsonl", 119, "Monitor"),
    ],
)
def test_guess_tool_name_shapes(src, line, expected):
    assert guess_nested_tool_name(fixture_line(src, line)["toolUseResult"]) == expected


def test_guess_unknown_shape_is_none():
    assert guess_nested_tool_name({"x": 1}) is None
    assert guess_nested_tool_name("text") is None


# --- outcome blocks and dispatch -----------------------------------------------


def test_dispatch_eval():
    assert dispatch_eval(fixture_line("bypass_files_shell.jsonl", 56)) == (2, "toolu_01U4NYYiEbGNUC1iyWmrPW9w")
    assert dispatch_eval(fixture_line("default_sync.jsonl", 37)) is None
    assert dispatch_eval({}) is None


def test_repl_outcome_block_text_and_images():
    event = ReplEvent("repl-eval", 6, 73, ("log",), "{ type: 'image' }", None)
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}
    block = repl_outcome_block("toolu_x", event, ["Read"], [image])
    assert block["tool_use_id"] == "toolu_x"
    assert block["is_error"] is False
    assert block["content"] == [{"type": "text", "text": "{ type: 'image' }"}, image]
    assert block["twiccRepl"] == {
        "logs": ["log"], "result": "{ type: 'image' }", "error": None, "toolsUsed": ["Read"], "evalId": 6, "ms": 73,
    }


def test_repl_outcome_block_error_uses_first_line():
    event = ReplEvent("repl-eval", 8, 56, (), None, "ShellError: Command failed with exit code 2:\nls: …")
    block = repl_outcome_block("toolu_y", event, [], [])
    assert block["is_error"] is True
    assert block["content"] == "ShellError: Command failed with exit code 2:"


# --- resume --------------------------------------------------------------------


def _write_lines(path: Path, lines: list[dict]) -> Path:
    path.write_bytes(b"\n".join(orjson.dumps(line) for line in lines) + b"\n")
    return path


def test_detects_code_mode_from_head(tmp_path):
    path = _write_lines(tmp_path / "s.jsonl", [
        {"type": "mode", "mode": "normal"},
        {"type": "repl-mode", "replMode": True},
        {"type": "user", "message": {"content": "hi"}},
    ])
    assert session_uses_code_mode(path) is True


def test_last_repl_mode_wins(tmp_path):
    path = _write_lines(tmp_path / "s.jsonl", [
        {"type": "repl-mode", "replMode": True},
        {"type": "user", "message": {"content": "hi"}},
        {"type": "repl-mode", "replMode": False},
    ])
    assert session_uses_code_mode(path) is False


def test_no_repl_mode_is_false(tmp_path):
    path = _write_lines(tmp_path / "s.jsonl", [{"type": "user", "message": {"content": "hi"}}])
    assert session_uses_code_mode(path) is False


def test_missing_file_is_false(tmp_path):
    assert session_uses_code_mode(tmp_path / "missing.jsonl") is False


def test_large_file_reads_tail_then_head(tmp_path):
    filler = {"type": "assistant", "message": {"content": [{"type": "text", "text": "x" * 1000}]}}
    head_only = _write_lines(tmp_path / "head.jsonl", [{"type": "repl-mode", "replMode": True}] + [filler] * 600)
    assert session_uses_code_mode(head_only) is True
    tail = _write_lines(tmp_path / "tail.jsonl", [filler] * 600 + [{"type": "repl-mode", "replMode": True}])
    assert session_uses_code_mode(tail) is True


def test_with_code_mode_env_merges():
    merged = orjson.loads(with_code_mode_env('{"fastMode":false,"env":{"A":"1"}}'))
    assert merged == {"fastMode": False, "env": {"A": "1", "CLAUDE_CODE_EXPERIMENTAL_CODE_MODE": "1"}}
    assert orjson.loads(with_code_mode_env("")) == {"env": {"CLAUDE_CODE_EXPERIMENTAL_CODE_MODE": "1"}}
