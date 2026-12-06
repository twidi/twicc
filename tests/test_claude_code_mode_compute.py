"""Claude Code "Code Mode" sessions through the compute pipeline (batch and live).

Fixtures: ``tests/fixtures/claude_code_mode/*.jsonl`` (trimmed real lines of
CLI 2.1.332 probes; ``_srcLine`` = line number in the original probe file).
Design: ``docs/plans/2026-11-28-claude-code-mode-display-design.md``.
"""

from __future__ import annotations

import queue
from pathlib import Path

import orjson
import pytest

from twicc.core.enums import ItemKind, Provider
from twicc.core.models import Project, Session, SessionItem, ToolResultLink
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute, get_compute

from tests.live_sync_helpers import drain_live_sync
from tests.row_snapshots import built_once

pytestmark = pytest.mark.usefixtures("metadata_rows")

FIXTURES = Path(__file__).parent / "fixtures" / "claude_code_mode"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def fixture_records(name: str) -> list[dict]:
    return [orjson.loads(line) for line in (FIXTURES / name).read_text().splitlines() if line.strip()]


def _apply_compute_results(result_queue, compute) -> None:
    while True:
        try:
            raw_msg = result_queue.get_nowait()
        except queue.Empty:
            break
        msg = orjson.loads(raw_msg)
        if msg.get("type") == "session_complete":
            compute.apply_session_complete(msg)


class Computed:
    """A session computed from fixture records, addressed by original line."""

    def __init__(self, session: Session, records: list[dict]):
        self.session = session
        self.line_of = {record.get("_srcLine"): index + 1 for index, record in enumerate(records)}

    def item(self, src_line: int) -> SessionItem:
        return SessionItem.objects.get(session=self.session, line_num=self.line_of[src_line])

    def current(self, src_line: int) -> dict:
        from tests.content_storage_helpers import read_current

        return orjson.loads(read_current(self.item(src_line)))

    def links(self, tool_use_id: str) -> list[ToolResultLink]:
        return list(
            ToolResultLink.objects.filter(session=self.session, tool_use_id=tool_use_id)
            .order_by("tool_result_line_num")
        )


def _session(session_id: str = "code-mode-session") -> Session:
    project = Project.objects.get_or_create(id="code-mode-project")[0]
    return Session.objects.create(
        id=session_id, project=project, provider=Provider.CLAUDE_CODE, file_path=f"code-mode-project/{session_id}.jsonl",
    )


def compute_batch(records: list[dict], session_id: str = "code-mode-session", *, times: int = 1) -> Computed:
    session = _session(session_id)
    SessionItem.objects.bulk_create(
        SessionItem(session=session, line_num=index + 1, content=orjson.dumps(record).decode())
        for index, record in enumerate(records)
    )
    for _ in range(times):
        compute = ClaudeCodeSessionCompute()
        result_q = queue.Queue()
        compute.compute_session_metadata(session.id, result_q, run_id=0)
        _apply_compute_results(result_q, compute)
    return Computed(session, records)


def computed_fixture(name: str, session_id: str = "code-mode-session") -> Computed:
    """``compute_batch`` of a whole fixture file, computed once per run for the tests that start from its rows.

    The first statement of a test: no row exists before it (see ``tests/row_snapshots.py``).
    """
    records = fixture_records(name)

    def build() -> None:
        compute_batch(records, session_id)

    built_once(f"claude_code_mode_compute.{name}.{session_id}", build)
    return Computed(Session.objects.get(id=session_id), records)


def compute_live(records: list[dict], tmp_path: Path, session_id: str = "code-mode-live") -> Computed:
    session = _session(session_id)
    path = tmp_path / f"{session_id}.jsonl"
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    drain_live_sync(get_compute(), session, path)
    return Computed(session, records)


# ---------------------------------------------------------------------------
# Task 2: classification and runtime fields
# ---------------------------------------------------------------------------


def test_plumbing_line_types_are_system():
    compute = ClaudeCodeSessionCompute()
    for line_type in ("repl-mode", "data-flow-records", "host-row"):
        assert compute.compute_item_kind({"type": line_type}) == ItemKind.SYSTEM


def test_poll_and_repl_error_calls_are_system():
    records = {record["_srcLine"]: record for record in fixture_records("bypass_files_shell.jsonl")}
    compute = ClaudeCodeSessionCompute()
    assert compute.compute_item_kind(records[57]) == ItemKind.SYSTEM  # Poll
    assert compute.compute_item_kind(records[184]) == ItemKind.SYSTEM  # repl-error-…
    assert compute.compute_item_kind(records[55]) == ItemKind.CONTENT_ITEMS  # REPL
    assert compute.compute_item_kind(records[60]) == ItemKind.CONTENT_ITEMS  # nested Bash


def test_synthetic_model_ignored():
    records = {record["_srcLine"]: record for record in fixture_records("bypass_files_shell.jsonl")}
    compute = ClaudeCodeSessionCompute()
    assert compute.extract_runtime_fields(records[60])["model"] is None
    assert compute.extract_runtime_fields(records[55])["model"] == "claude-sonnet-5-5"


def test_session_model_not_synthetic_after_batch(db):
    computed = compute_batch(fixture_records("parallel_timeout_interrupt.jsonl"))
    computed.session.refresh_from_db()
    assert computed.session.model == "claude-sonnet-5-5"


# ---------------------------------------------------------------------------
# Task 3: nested result content
# ---------------------------------------------------------------------------


def _first_block(parsed: dict) -> dict:
    return parsed["message"]["content"][0]


def test_nested_bash_result_gets_stdout(db):
    computed = computed_fixture("bypass_files_shell.jsonl")
    current = computed.current(61)
    assert _first_block(current)["content"].startswith("total 516")
    assert current["twiccCodeModeContent"] is True
    assert _first_block({"message": {"content": current["twiccOriginalContent"]}})["content"] == ""


def test_nested_read_and_grep_results(db):
    computed = computed_fixture("bypass_files_shell.jsonl")
    assert _first_block(computed.current(79))["content"].startswith('1\t"""Tiny calculator')
    assert _first_block(computed.current(105))["content"] == "Found 1 files\nsrc/util.py"


def test_nested_error_result_untouched(db):
    computed = computed_fixture("bypass_files_shell.jsonl")
    current = computed.current(169)
    assert _first_block(current)["content"] == "Exit code 1"
    assert "twiccCodeModeContent" not in current


def test_nested_result_name_guessed_without_its_call(db):
    records = [record for record in fixture_records("bypass_files_shell.jsonl") if record["_srcLine"] != 104]
    computed = compute_batch(records)
    assert _first_block(computed.current(105))["content"] == "Found 1 files\nsrc/util.py"


def test_rewrite_is_idempotent(db):
    computed = computed_fixture("bypass_files_shell.jsonl")
    first = {line: computed.current(line) for line in (37, 59, 61, 79, 105)}
    first_links = sorted(
        (link.tool_use_id, link.tool_result_line_num, link.extra, link.error)
        for link in ToolResultLink.objects.filter(session=computed.session)
    )
    compute = ClaudeCodeSessionCompute()
    result_q = queue.Queue()
    compute.compute_session_metadata(computed.session.id, result_q, run_id=0)
    _apply_compute_results(result_q, compute)
    assert {line: computed.current(line) for line in first} == first
    assert sorted(
        (link.tool_use_id, link.tool_result_line_num, link.extra, link.error)
        for link in ToolResultLink.objects.filter(session=computed.session)
    ) == first_links


def test_non_synthetic_empty_result_untouched(db):
    records = [
        {"type": "assistant", "uuid": "a", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "id": "repl_fake", "name": "Bash", "input": {"command": "true"}}]}},
        {"type": "user", "uuid": "b", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "repl_fake", "content": ""}]},
         "toolUseResult": {"stdout": "x", "stderr": "", "interrupted": False}},
    ]
    for index, record in enumerate(records):
        record["_srcLine"] = index + 1
    computed = compute_batch(records)
    assert _first_block(computed.current(2))["content"] == ""


# ---------------------------------------------------------------------------
# Task 4: REPL outcome chaining
# ---------------------------------------------------------------------------

REPL_LS = "toolu_01U4NYYiEbGNUC1iyWmrPW9w"  # eval 2, outcome in a Poll result
REPL_LIST = "toolu_01QRkQstwPTuB9WWESb1L7GR"  # eval 1, outcome in a poll_events attachment
REPL_THROW = "toolu_01LkxzWDLxxc7EUyEGzZMA8B"  # eval 8, ShellError


def _outcome(links: list[ToolResultLink]) -> list[ToolResultLink]:
    return [link for link in links if link.extra and "is_terminated" in link.extra]


@pytest.mark.parametrize("mode", ["batch", "live"])
def test_poll_result_becomes_repl_outcome(mode, db, tmp_path):
    computed = (computed_fixture("bypass_files_shell.jsonl") if mode == "batch"
                else compute_live(fixture_records("bypass_files_shell.jsonl"), tmp_path))
    current = computed.current(59)
    assert current["twiccReplOutcome"] is True
    block = _first_block(current)
    assert block["tool_use_id"] == REPL_LS
    assert block["twiccRepl"]["evalId"] == 2
    assert block["content"].startswith("ls:\ntotal 516")
    links = computed.links(REPL_LS)
    assert len(links) == 2
    assert orjson.loads(links[-1].extra) == {"is_terminated": True}
    assert links[0].extra is None


@pytest.mark.parametrize("mode", ["batch", "live"])
def test_poll_events_attachment_becomes_repl_outcome(mode, db, tmp_path):
    computed = (computed_fixture("bypass_files_shell.jsonl") if mode == "batch"
                else compute_live(fixture_records("bypass_files_shell.jsonl"), tmp_path))
    current = computed.current(37)
    assert current["type"] == "user"
    assert _first_block(current)["tool_use_id"] == REPL_LIST
    assert len(_outcome(computed.links(REPL_LIST))) == 1


def test_poll_events_attachment_moves_media_without_copy(db):
    computed = compute_batch(fixture_records("agent_web_monitor_image.jsonl"))
    current = computed.current(147)
    block = _first_block(current)
    assert block["tool_use_id"] == "toolu_01JN4BEzoVbESgk6Ma4ugKc5"
    assert isinstance(block["content"], list)
    assert [part["type"] for part in block["content"]] == ["text", "image"]
    assert "media" not in orjson.loads(current["twiccOriginalEntry"])["attachment"]


def test_sync_repl_output_rewritten_in_place(db):
    computed = compute_batch(fixture_records("default_sync.jsonl"))
    block = _first_block(computed.current(37))
    assert block["tool_use_id"] == "toolu_01UXwxH7QkvR8R91BptRw8pD"
    assert block["twiccRepl"]["result"] == "hi"
    links = computed.links("toolu_01UXwxH7QkvR8R91BptRw8pD")
    assert len(links) == 1
    assert orjson.loads(links[0].extra) == {"is_terminated": True}


def test_repl_error_outcome_sets_link_error(db):
    computed = computed_fixture("bypass_files_shell.jsonl")
    outcome = _outcome(computed.links(REPL_THROW))
    assert len(outcome) == 1
    assert outcome[0].error == "ShellError: Command failed with exit code 2:"


def test_eval_id_reuse_after_resume_binds_newest_dispatch(db):
    records = fixture_records("bypass_files_shell.jsonl") + fixture_records("sdk_resume.jsonl")
    computed = compute_batch(records)
    assert len(_outcome(computed.links("toolu_019N3GrvGEuPhGtPMM7vv3r3"))) == 1
    assert len(_outcome(computed.links(REPL_LIST))) == 1


def test_eval_resolved_through_fact_after_map_loss(db, tmp_path):
    records = fixture_records("bypass_files_shell.jsonl")
    cut = next(index for index, record in enumerate(records) if record["_srcLine"] == 57)
    session = _session("code-mode-live-restart")
    path = tmp_path / "restart.jsonl"
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records[:cut]))
    compute = get_compute()
    drain_live_sync(compute, session, path)
    compute._repl_eval_to_tool_use_id.clear()  # process restart
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records))
    drain_live_sync(compute, session, path)
    assert len(_outcome(Computed(session, records).links(REPL_LS))) == 1


def test_subagent_lines_use_compute_session_id(db):
    records = fixture_records("subagent.jsonl")
    computed = compute_batch(records, session_id="agent-ae106c75e275e9594")
    outcome_lines = [record["_srcLine"] for record in records if (record.get("attachment") or {}).get("type") == "poll_events"]
    assert outcome_lines
    assert computed.current(outcome_lines[0])["twiccReplOutcome"] is True


def test_unresolved_eval_leaves_line_untouched(db):
    records = [record for record in fixture_records("bypass_files_shell.jsonl") if record["_srcLine"] != 56]
    computed = compute_batch(records)
    current = computed.current(59)
    assert "twiccReplOutcome" not in current
    assert _first_block(current)["tool_use_id"] == "toolu_0142iyXJBKgU167uY2wPEQVh"


# ---------------------------------------------------------------------------
# Task 5: several outcomes in one carrier
# ---------------------------------------------------------------------------

REPL_SLEEP = "toolu_019Bz18MLVk5pq39cjF59Zvj"  # a435 eval 1 (timeout)
REPL_ECHO = "toolu_01Xcpb8vorykD5aNYvK96nNA"  # a435 eval 2


def _two_evals_records() -> list[dict]:
    """a435's two parallel scripts, both outcomes delivered by one poll_events attachment."""
    by_line = {record["_srcLine"]: record for record in fixture_records("parallel_timeout_interrupt.jsonl")}
    timeout_envelope = by_line[50]["attachment"]["envelopes"][0]
    poll_content = by_line[63]["message"]["content"][0]["content"]
    echo_envelope = poll_content[poll_content.index("<event "):]
    carrier = dict(by_line[50])
    carrier["attachment"] = {**by_line[50]["attachment"], "envelopes": [timeout_envelope, echo_envelope],
                             "kinds": ["repl-eval", "repl-eval"], "toolsUsed": ["Bash", "REPL"]}
    carrier["_srcLine"] = 1000
    return [by_line[32], by_line[33], by_line[34], by_line[35], carrier]


@pytest.mark.parametrize("mode", ["batch", "live"])
def test_two_evals_in_one_carrier_link_both_repls(mode, db, tmp_path):
    records = _two_evals_records()
    computed = compute_batch(records) if mode == "batch" else compute_live(records, tmp_path)
    blocks = computed.current(1000)["message"]["content"]
    assert [block["tool_use_id"] for block in blocks] == [REPL_SLEEP, REPL_ECHO]
    sleep_outcome = _outcome(computed.links(REPL_SLEEP))
    echo_outcome = _outcome(computed.links(REPL_ECHO))
    assert len(sleep_outcome) == 1 and len(echo_outcome) == 1
    assert sleep_outcome[0].error.startswith("Error: REPL execution timed out")
    assert echo_outcome[0].error is None


def test_default_hook_keeps_single_ref():
    from twicc.providers.compute_base import BaseSessionCompute

    assert BaseSessionCompute.extra_tool_result_infos(object(), {"message": {"content": []}}) == ()
    assert ClaudeCodeSessionCompute().extra_tool_result_infos({
        "type": "user",
        "message": {"content": [
            {"type": "tool_result", "tool_use_id": "a", "content": "x"},
            {"type": "tool_result", "tool_use_id": "b", "content": "y"},
        ]},
    }) == ()


# ---------------------------------------------------------------------------
# Task 6: results that land before their call
# ---------------------------------------------------------------------------

NESTED_AGENT = "repl_3405dced-9123-494a-9ddb-a4b955b9f0c1"


def _early_agent_records() -> list[dict]:
    """4d0e with the agent's completion notification moved before the synthetic Agent call."""
    records = fixture_records("agent_web_monitor_image.jsonl")
    notification = next(record for record in records if record["_srcLine"] == 63)
    records.remove(notification)
    index = next(i for i, record in enumerate(records) if record["_srcLine"] == 46)
    records.insert(index, notification)
    return records


@pytest.mark.parametrize("mode", ["batch", "live"])
def test_early_result_linked_when_call_lands_later(mode, db, tmp_path):
    in_order = computed_fixture("agent_web_monitor_image.jsonl", session_id="code-mode-order")
    expected = len(in_order.links(NESTED_AGENT))
    assert expected == 2
    records = _early_agent_records()
    computed = compute_batch(records) if mode == "batch" else compute_live(records, tmp_path)
    assert len(computed.links(NESTED_AGENT)) == expected


def test_early_result_ignored_for_regular_ids():
    compute = ClaudeCodeSessionCompute()
    assert compute.accepts_early_result("toolu_01ABC") is False
    assert compute.accepts_early_result(NESTED_AGENT) is True


def test_live_early_results_are_bounded():
    compute = ClaudeCodeSessionCompute()
    for index in range(300):
        compute.record_early_result("s", f"repl_{index}", index)
    assert len(compute._early_results["s"]) == 256
    assert compute.pop_early_results("s", "repl_0") == []
    assert compute.pop_early_results("s", "repl_299") == [299]


# ---------------------------------------------------------------------------
# Regression: sessions without Code Mode
# ---------------------------------------------------------------------------


def _native_records() -> list[dict]:
    """A non-Code-Mode session: native calls, two results on one line, an orphan result."""
    def assistant(uuid, *blocks):
        return {"type": "assistant", "uuid": uuid, "message": {"id": f"m-{uuid}", "role": "assistant",
                "model": "claude-sonnet-5-5", "content": list(blocks)}}

    def result_line(uuid, *blocks, tur=None):
        record = {"type": "user", "uuid": uuid, "message": {"role": "user", "content": list(blocks)}}
        if tur is not None:
            record["toolUseResult"] = tur
        return record

    records = [
        {"type": "user", "uuid": "u0", "message": {"role": "user", "content": "go"}},
        assistant("a1", {"type": "tool_use", "id": "toolu_bash", "name": "Bash", "input": {"command": "ls"}},
                  {"type": "tool_use", "id": "toolu_read", "name": "Read", "input": {"file_path": "/x"}}),
        result_line("r1", {"type": "tool_result", "tool_use_id": "toolu_bash", "content": ""},
                    tur={"stdout": "", "stderr": "", "interrupted": False}),
        result_line("r2", {"type": "tool_result", "tool_use_id": "toolu_read", "content": "1\tx"},
                    {"type": "tool_result", "tool_use_id": "toolu_bash", "content": "dup"}),
        result_line("r3", {"type": "tool_result", "tool_use_id": "toolu_orphan", "content": "?"}),
        assistant("a2", {"type": "text", "text": "done"}),
        {"type": "system", "subtype": "turn_duration", "durationMs": 1},
    ]
    for index, record in enumerate(records):
        record["_srcLine"] = index + 1
    return records


@pytest.mark.parametrize("mode", ["batch", "live"])
def test_non_code_mode_session_unchanged(mode, db, tmp_path):
    records = _native_records()
    computed = compute_batch(records) if mode == "batch" else compute_live(records, tmp_path)
    kinds = [computed.item(line).kind for line in range(1, len(records) + 1)]
    assert kinds == [
        ItemKind.USER_MESSAGE, ItemKind.CONTENT_ITEMS, ItemKind.CONTENT_ITEMS, ItemKind.CONTENT_ITEMS,
        ItemKind.CONTENT_ITEMS, ItemKind.ASSISTANT_MESSAGE, ItemKind.SYSTEM,
    ]
    # One ref per line: the second block of line 4 is not linked; the empty
    # native Bash result is not rewritten; the orphan stays unlinked.
    assert [link.tool_result_line_num for link in computed.links("toolu_bash")] == [3]
    assert [link.tool_result_line_num for link in computed.links("toolu_read")] == [4]
    assert computed.links("toolu_orphan") == []
    for line in range(1, len(records) + 1):
        current = computed.current(line)
        assert not any(key.startswith("twicc") for key in current), line


def test_plain_cli_2_1_332_session_lines_are_classified(db):
    computed = compute_batch(fixture_records("plain_non_code_mode.jsonl"))
    by_line = {record["_srcLine"]: computed.item(record["_srcLine"]).kind
               for record in fixture_records("plain_non_code_mode.jsonl")}
    assert by_line[10] == ItemKind.SYSTEM and by_line[24] == ItemKind.SYSTEM  # data-flow-records
    assert by_line[25] == ItemKind.ASSISTANT_MESSAGE


# ---------------------------------------------------------------------------
# Review follow-ups: maps, Monitor, placeholders
# ---------------------------------------------------------------------------


def test_live_maps_empty_after_replay(db, tmp_path):
    compute = get_compute()
    computed = compute_live(fixture_records("bypass_files_shell.jsonl"), tmp_path, session_id="code-mode-maps")
    session_id = computed.session.id
    assert not compute._code_mode_tool_names.get(session_id)
    assert not compute._repl_eval_to_tool_use_id.get(session_id)
    assert not compute._early_results.get(session_id)


NESTED_MONITOR = "repl_efca394d-a877-47ae-bc7a-d1e80528328b"


def test_nested_monitor_result_indexes_its_task(db):
    """A tick written as a user message after the synthetic Monitor result joins the nested card.

    The ``queued_command`` attachment shape of a tick: ``test_claude_monitor_fragments.py``.
    """
    records = [record for record in fixture_records("agent_web_monitor_image.jsonl") if record["_srcLine"] in (118, 119)]
    tick = {
        "type": "user", "uuid": "tick", "sessionId": records[1]["sessionId"],
        "message": {"role": "user", "content": (
            "<task-notification>\n<task-id>b5e6msj4w</task-id>\n"
            "<summary>Monitor event: \"watch three ticks\"</summary>\n<event>tick 1</event>\n</task-notification>"
        )},
        "_srcLine": 500,
    }
    computed = compute_batch(records + [tick])
    assert [link.tool_result_line_num for link in computed.links(NESTED_MONITOR)] == [2, 3]


@pytest.mark.parametrize("placeholder", ["", [], "This call finished. Its result was not saved."])
def test_nested_placeholder_contents_are_rebuilt(placeholder, db):
    records = [record for record in fixture_records("bypass_files_shell.jsonl") if record["_srcLine"] in (60, 61)]
    records[1] = orjson.loads(orjson.dumps(records[1]))
    records[1]["message"]["content"][0]["content"] = placeholder
    computed = compute_batch(records)
    assert _first_block(computed.current(61))["content"].startswith("total 516")
