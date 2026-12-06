"""Historical resolvers select current facts or bounded stale raw history exclusively."""

import orjson
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from twicc.core.models import Project, Session, SessionItem
from twicc.providers.codex.compute import CodexSessionCompute
from twicc.providers.history_facts import HistoryFact, HistoryFactContext, HistoryFactKind, append_history_facts
from twicc.providers.helpers import get_provider_helpers
from tests.test_history_fact_extraction import call, output, replay


@pytest.fixture
def session(db):
    return Session.objects.create(id="resolution", project=Project.objects.create(id="resolution"), provider="codex")


def persist(session, records, current):
    SessionItem.objects.bulk_create(
        SessionItem(session=session, line_num=line, content=orjson.dumps(record).decode())
        for line, record in enumerate(records, 1))
    facts, _ = replay(records, session.provider)
    # A stale index deliberately retains older occurrences but misses each
    # newest reuse. Taking a partial fact hit would produce the wrong owner.
    partial = [fact for fact in facts if any(
        newer.kind == fact.kind and newer.key == fact.key and newer.line_num > fact.line_num
        for newer in facts
    )]
    append_history_facts(session.id, facts if current else partial)
    session.compute_version = get_provider_helpers(session.provider).current_compute_version - (not current)
    session.save(update_fields=["compute_version"])


def assert_sql(queries):
    for query in queries:
        sql = query["sql"].upper()
        assert " LIKE " not in sql
        if 'FROM "CORE_SESSIONITEM"' in sql:
            assert " LIMIT " in sql, sql


@pytest.mark.parametrize("current", [False, True])
def test_call_reuse_control_calls_and_strict_bounds(session, current):
    records = [call("same"), call("same", "wait_agent"), {"text": "same"}, call("same", "future")]
    persist(session, records, current)
    compute = CodexSessionCompute()
    with CaptureQueriesContext(connection) as queries:
        assert compute._lookup_tool_call(session.id, 4, "same") == (records[1]["payload"], 2)
        assert compute._lookup_tool_call(session.id, 2, "same")[1] == 1
        assert compute._lookup_tool_call(session.id, 5, "absent") is None
    assert_sql(queries)


@pytest.mark.parametrize("current", [False, True])
def test_cell_and_process_reuse_ignore_poll_outputs(session, current):
    records = [call("old"), output("old", "Process running with session ID 42"),
               call("new"), output("new", "Process running with session ID 42"),
               call("poll", "write_stdin"), output("poll", "Process running with session ID 42"),
               output("exec", "Script running with cell ID 2\nWall time 0.1 seconds\nOutput:\n", custom=True),
               output("poll", "Script running with cell ID 2\nWall time 0.1 seconds\nOutput:\n")]
    persist(session, records, current)
    compute = CodexSessionCompute()
    with CaptureQueriesContext(connection) as queries:
        assert compute._lookup_exec_command_call_id(session.id, 9, 42, "fallback") == "new"
        assert compute._lookup_code_cell_call_id(session.id, 9, "2", "fallback") == "exec"
        assert compute._lookup_code_cell_call_id(session.id, 9, "23", "fallback") == "fallback"
    assert_sql(queries)


def test_current_absence_is_final_and_next_operation_refreshes_readiness(session):
    persist(session, [call("raw-only")], True)
    session.history_facts.all().delete()
    compute = CodexSessionCompute()
    history = HistoryFactContext("codex", session_id=session.id)
    with CaptureQueriesContext(connection) as queries:
        assert compute._lookup_tool_call(session.id, 2, "raw-only") is None
        assert history.lookup_tool_call("raw-only", before_line=2) is None
    assert not any('FROM "core_sessionitem"' in q["sql"] for q in queries)
    Session.objects.filter(id=session.id).update(compute_version=0)
    assert compute._lookup_tool_call(session.id, 2, "raw-only")[1] == 1
    assert history.lookup_tool_call("raw-only", before_line=2)[1] == 1


def event(kind, **payload):
    return {"type": "event_msg", "payload": {"type": kind, **payload}}


def user(text):
    return {"type": "response_item", "payload": {
        "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}],
    }}


@pytest.mark.parametrize("current", [False, True])
def test_spawn_and_turn_exact_keys_and_future_bounds(session, current):
    def spawn(id, path, kind="started"):
        return event("item_completed", item={"type": "SubAgentActivity", "id": id,
                     "agent_thread_id": id, "agent_path": path, "kind": kind})
    records = [spawn("old", "/root/a"), spawn("new", "/root/a"), spawn("prefix", "/root/ab"),
               spawn("poll", "/root/a", "interacted"), event("task_started", turn_id="t"),
               event("task_started", turn_id="t"), event("task_started", turn_id="future")]
    persist(session, records, current)
    compute = CodexSessionCompute()
    with CaptureQueriesContext(connection) as queries:
        assert compute._lookup_spawn_for_agent_path(session.id, 5, "/root/a").call_id == "new"
        assert compute._lookup_spawn_for_agent_path(session.id, 2, "/root/a").call_id == "old"
        assert compute._lookup_spawn_for_agent_path(session.id, 5, "/root") is None
        assert compute._lookup_task_started_line(session.id, 6, "t") == 5
        assert compute._lookup_task_started_line(session.id, 7, "t") == 6
        assert compute._lookup_task_started_line(session.id, 7, "future") is None
    assert_sql(queries)


@pytest.mark.parametrize("current", [False, True])
def test_plan_goal_and_token_cold_contexts(session, current):
    records = [{"type": "turn_context", "payload": {"collaboration_mode": {"mode": "plan"}}},
               {"type": "turn_context", "payload": {"collaboration_mode": {"mode": "default"}}},
               event("item_completed", item={"type": "UserMessage", "id": "plan",
                     "content": [{"type": "text", "text": "/plan", "text_elements": []}]}),
               user('<codex_internal_context source="goal"><objective>Old</objective></codex_internal_context>'),
               user('<codex_internal_context source="goal"><objective>New</objective></codex_internal_context>'),
               event("thread_goal_updated", goal={"status": "active"}),
               event("token_count", info={"total_token_usage": {"total_tokens": 40}}),
               event("token_count", info={"total_token_usage": {"total_tokens": 50}}),
               event("token_count", info=[])]
    persist(session, records, current)
    compute = CodexSessionCompute()
    with CaptureQueriesContext(connection) as queries:
        assert compute._lookup_prev_plan_context(session.id, 3) == ("default", False)
        assert compute._lookup_prev_plan_context(session.id, 10) == ("default", True)
        state = compute._lookup_prev_goal_context_state(session.id, 10)
        assert (state.seen_context, state.last_objective, state.show_next) == (True, "New", True)
        assert not compute._lookup_prev_goal_context_state(session.id, 6).show_next
        assert compute._lookup_prev_total_tokens(session.id, 8) == 40
        assert compute._lookup_prev_total_tokens(session.id, 10) == 50
    assert_sql(queries)


def exec_call(id, script):
    return call(id, "exec", type="custom_tool_call", input=script)


def patch_script(path):
    return f'await tools.apply_patch("*** Begin Patch\\n*** Add File: {path}\\n+x\\n*** End Patch");'


# Paths built at run time: the script parser cannot resolve them.
UNKNOWN_PATCH = 'const p="/repo";await tools.apply_patch(`*** Begin Patch\n*** Add File: ${p}/a.txt\n+x\n*** End Patch`);'


def orphan_owners(session, records, line, event_type, current, **match):
    """The live owner (facts or raw pages) and the batch owner of a nested end event at ``line``."""
    persist(session, records, current)
    live = CodexSessionCompute()._lookup_orphan_end_exec_call_id(
        session.id, line, "fallback", event_type=event_type, **match)
    batch = CodexSessionCompute()
    batch.begin_session_compute("batch-owner")
    for record in records[:line - 1]:
        batch.analyze_content(record, session_id="batch-owner", tool_use_map={})
    if event_type == "FileChange":
        item = {"type": "FileChange", "id": "exec-orphan", "changes": match.get("changes") or {}}
    else:
        server, tool = match["mcp_qualified"].split("__")[1:]
        item = {"type": "McpToolCall", "id": "exec-orphan", "invocation": {"server": server, "tool": tool}}
    owner = batch._remap_orphan_end_event(event("item_completed", item=item), "exec-orphan", session_id="batch-owner")
    return live, "fallback" if owner == "exec-orphan" else owner


@pytest.mark.parametrize("current", [False, True])
@pytest.mark.parametrize(("line", "event_type", "match", "expected"), [
    # Beyond the window of the last 50 declaring execs (both families together): recency.
    (58, "McpToolCall", {"mcp_qualified": "mcp__server__old"}, "new-54"),
    (58, "McpToolCall", {"mcp_qualified": "mcp__server__absent"}, "new-54"),
    (58, "FileChange", {"changes": {"/tmp/x.py": {}}}, "patch"),
    (57, "FileChange", {"changes": {"x.py": {}}}, "fallback"),
    (57, "McpToolCall", {"mcp_qualified": "mcp__server__new"}, "new-54"),
])
def test_orphan_owner_is_searched_in_the_batch_window(session, current, line, event_type, match, expected):
    records = [exec_call("old", "await tools.mcp__server__old({});"),
               *[exec_call(f"new-{i}", "await tools.mcp__server__new({});") for i in range(55)],
               exec_call("patch", patch_script("x.py"))]
    assert orphan_owners(session, records, line, event_type, current, **match) == (expected, expected)


@pytest.mark.parametrize("current", [False, True])
@pytest.mark.parametrize(("scripts", "expected"), [
    # Newest first, an exec of unknown paths cannot be excluded: it wins over an older match.
    (["matching", "unknown"], "unknown"),
    # An exec of other known paths is skipped on the way.
    (["matching", "unknown", "other"], "unknown"),
    (["unknown", "matching", "other"], "matching"),
    # Known paths only: the match, else the newest patch exec.
    (["matching", "other"], "matching"),
    (["other", "other-2"], "other-2"),
])
def test_an_exec_of_unknown_patch_paths_owns_the_change_when_newest(session, current, scripts, expected):
    sources = {"matching": patch_script("docs/a.txt"), "other": patch_script("docs/b.txt"),
               "other-2": patch_script("docs/c.txt"), "unknown": UNKNOWN_PATCH}
    records = [exec_call(name, sources[name]) for name in scripts]
    owners = orphan_owners(session, records, len(records) + 1, "FileChange", current,
                           changes={"/repo/docs/a.txt": {}})
    assert owners == (expected, expected)


@pytest.mark.parametrize("current", [False, True])
def test_the_orphan_window_counts_both_families(session, current):
    # 49 patch execs and one newer MCP exec fill the window: the older matching MCP exec is out.
    records = [exec_call("old-mcp", "await tools.mcp__server__old({});"),
               *[exec_call(f"patch-{i}", patch_script(f"docs/{i}.txt")) for i in range(49)],
               exec_call("new-mcp", "await tools.mcp__server__new({});")]
    owners = orphan_owners(session, records, 52, "McpToolCall", current, mcp_qualified="mcp__server__old")
    assert owners == ("new-mcp", "new-mcp")


@pytest.mark.parametrize("current", [False, True])
def test_execs_without_nested_targets_stay_out_of_the_orphan_window(session, current):
    records = [exec_call("matching", patch_script("docs/a.txt")),
               *[exec_call(f"shell-{i}", "await tools.exec_command({cmd: 'ls'});") for i in range(55)]]
    owners = orphan_owners(session, records, 57, "FileChange", current, changes={"/repo/docs/a.txt": {}})
    assert owners == ("matching", "matching")


def test_current_orphan_lookup_reads_facts_only(session):
    records = [exec_call(f"patch-{i}", patch_script(f"docs/{i}.txt")) for i in range(60)]
    records.append(exec_call("mcp", "await tools.mcp__server__tool({});"))
    persist(session, records, True)
    compute = CodexSessionCompute()
    with CaptureQueriesContext(connection) as queries:
        # The only match is past the window: every candidate of the window is examined.
        assert compute._lookup_orphan_end_exec_call_id(
            session.id, 62, "fallback", event_type="FileChange", changes={"/r/docs/0.txt": {}}) == "patch-59"
    sql = [query["sql"] for query in queries]
    assert not any('"core_sessionitem' in query for query in sql), sql
    assert len(sql) == 3, sql  # the readiness, then one read per family


def test_invalid_indexed_source_does_not_hide_older_valid_call(session):
    persist(session, [call("a"), {"type": "response_item", "payload": {"type": "message", "call_id": "a"}}], True)
    append_history_facts(session.id, [HistoryFact(2, HistoryFactKind.TOOL_CALL, "a", {})])
    assert CodexSessionCompute()._lookup_tool_call(session.id, 3, "a")[1] == 1


def test_stale_absence_exhausts_bounded_pages(session):
    persist(session, [call("old"), *[{"text": "noise"} for _ in range(260)]], False)
    with CaptureQueriesContext(connection) as queries:
        assert CodexSessionCompute()._lookup_tool_call(session.id, 262, "old")[1] == 1
        assert CodexSessionCompute()._lookup_tool_call(session.id, 262, "absent") is None
    assert_sql(queries)
    raw_queries = [q for q in queries if 'FROM "core_sessionitem"' in q["sql"]]
    assert len(raw_queries) == 6


@pytest.mark.parametrize("provider", ["claude_code", "codex"])
@pytest.mark.parametrize("current", [False, True])
def test_generic_tool_agent_and_spawn_recovery(session, provider, current):
    from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
    from tests.test_nested_agent_compute import ack, spawn

    session.provider = provider
    session.save(update_fields=["provider"])
    if provider == "codex":
        records = [call("spawn", "spawn_agent", arguments='{"message":"work"}'),
                   output("spawn", '{"agent_id":"child"}')]
        compute = CodexSessionCompute()
    else:
        records = [spawn("spawn", "work"), ack("ad123", "spawn")]
        compute = ClaudeCodeSessionCompute()
    persist(session, records, current)
    item = session.items.get(line_num=2)
    with CaptureQueriesContext(connection) as queries:
        tool = compute.create_tool_result_link_live(session.id, item, records[1])
        agent = compute.create_agent_link_from_tool_result(session.id, item, records[1])
        spawns = list(compute._spawn_items(session.id))
    assert tool is not None
    assert agent.tool_use_line_num == 1
    assert [(item.line_num, id, prompt) for item, id, prompt, _ in spawns] == [(1, "spawn", "work")]
    assert_sql(queries)


@pytest.mark.parametrize("current", [False, True])
def test_claude_queue_recovery_is_explicit_bounded_raw_residual(session, current):
    from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
    from tests.test_nested_agent_compute import queue_entry, spawn

    session.provider = "claude_code"
    session.save(update_fields=["provider"])
    records = [spawn("spawn"), queue_entry("child", "spawn"), *[{} for _ in range(130)]]
    persist(session, records, current)
    compute = ClaudeCodeSessionCompute()
    with CaptureQueriesContext(connection) as queries:
        completions = list(compute._tree_queue_completions(session.id))
        assert [item.line_num for item, _ in completions] == [2]
        link = compute._resolve_queue_spawn(session, completions[0][1])
    assert link.tool_use_line_num == 1
    assert_sql(queries)


def test_batch_orphan_candidates_share_latest_fifty_limit():
    compute = CodexSessionCompute()
    compute.begin_session_compute("batch-targets")
    records = [call("old-mcp", "exec", type="custom_tool_call", input='await tools.mcp__server__old({});')]
    records.extend(call(f"patch-{i}", "exec", type="custom_tool_call",
                        input='await tools.apply_patch("*** Begin Patch\\n*** Add File: x.py\\n+x\\n*** End Patch");')
                   for i in range(50))
    for record in records:
        compute.analyze_content(record, session_id="batch-targets", tool_use_map={})
    assert [id for id, _ in compute._code_exec_targets["batch-targets"]] == [f"patch-{i}" for i in range(50)]
    end = event("item_completed", item={"type": "McpToolCall", "id": "exec-orphan",
                                       "invocation": {"server": "server", "tool": "old"}})
    assert compute._remap_orphan_end_event(end, "exec-orphan", session_id="batch-targets") == "exec-orphan"


def test_current_absence_is_final_for_all_context_families(session):
    persist(session, [call("call")], True)
    session.history_facts.all().delete()
    compute = CodexSessionCompute()
    with CaptureQueriesContext(connection) as queries:
        assert compute._lookup_task_started_line(session.id, 2, "t") is None
        assert compute._lookup_spawn_for_agent_path(session.id, 2, "/root/a") is None
        assert compute._lookup_code_cell_call_id(session.id, 2, "2", "fallback") == "fallback"
        assert compute._lookup_exec_command_call_id(session.id, 2, 42, "fallback") == "fallback"
        assert compute._lookup_orphan_end_exec_call_id(session.id, 2, "fallback", event_type="FileChange") == "fallback"
        assert compute._lookup_prev_plan_context(session.id, 2) == ("default", False)
        assert not compute._lookup_prev_goal_context_state(session.id, 2).seen_context
        assert compute._lookup_prev_total_tokens(session.id, 2) == 0
    assert not any('FROM "core_sessionitem"' in q["sql"] for q in queries)


def test_complete_replay_lookup_remains_in_memory_after_persisted_miss(session):
    history = HistoryFactContext('codex', session_id=session.id, persisted=False)
    compute = CodexSessionCompute()
    with CaptureQueriesContext(connection) as queries:
        assert history.lookup_tool_call('wanted', before_line=3) is None
        for line, parsed in enumerate([{'text': 'noise'}, call('wanted')], 1):
            facts = compute.extract_history_facts(parsed, line_num=line, history=history)
            history.register(parsed, facts, line_num=line)
        assert history.lookup_tool_call('wanted', before_line=3)[1] == 2
        assert history.lookup_tool_call('wanted', before_line=2) is None
    assert len(queries) == 0


@pytest.mark.parametrize("provider", ["claude_code", "codex"])
def test_current_spawn_items_read_only_agent_calls(session, provider):
    # A tree walk lists the spawn calls of every launcher: with current facts it must
    # read the agent calls only, never every tool call of the session.
    from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
    from tests.test_nested_agent_compute import entry, spawn

    session.provider = provider
    session.save(update_fields=["provider"])
    if provider == "codex":
        records = [*[call(f"exec{n}") for n in range(40)],
                   call("v1", "spawn_agent", arguments='{"message":"one"}'),
                   call("v2", "spawn_agent", namespace="collaboration", arguments='{"message":"two"}')]
        compute = CodexSessionCompute()
    else:
        records = [*[entry("assistant", [{"type": "tool_use", "id": f"bash{n}", "name": "Bash",
                                          "input": {"command": "ls"}}]) for n in range(40)],
                   spawn("v1", "one"),
                   entry("assistant", [{"type": "tool_use", "id": "v2", "name": "Task", "input": {"prompt": "two"}}])]
        compute = ClaudeCodeSessionCompute()
    persist(session, records, True)
    with CaptureQueriesContext(connection) as queries:
        spawns = list(compute._spawn_items(session.id))
    assert [(item.line_num, id, prompt) for item, id, prompt, _ in spawns] == [(41, "v1", "one"), (42, "v2", "two")]
    item_reads = [query for query in queries if 'FROM "core_sessionitem"' in query["sql"]]
    assert len(item_reads) <= 2, [query["sql"] for query in item_reads]


def test_a_codex_live_spawn_runs_no_prompt_recovery(session):
    # A Codex replay keeps only direct links (``rebuild_agent_prompt_links`` is off): a live
    # prompt recovery would read the tree for links the next replay drops.
    from twicc.core.models import AgentLink, SessionType

    compute = CodexSessionCompute()
    child = Session.objects.create(id="resolution-child", project=session.project, provider="codex",
                                   type=SessionType.SUBAGENT, parent_session=session, file_path="resolution-child.jsonl")
    persist(child, [event("item_completed", thread_id="child", turn_id="t", completed_at_ms=0, item={
        "type": "UserMessage", "id": "u1", "content": [{"type": "text", "text": "work", "text_elements": []}],
    })], True)
    records = [call("spawn", "spawn_agent", namespace="collaboration", arguments='{"message":"work"}')]
    persist(session, records, True)
    assert compute.create_agent_link_from_tool_use(session.id, session.items.get(line_num=1), records[0]) == []
    assert not AgentLink.objects.exists()
