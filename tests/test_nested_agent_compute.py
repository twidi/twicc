"""Nested Claude agent evidence across live ingestion and background compute."""

from tests.live_sync_helpers import drain_live_sync
from tests.row_snapshots import built_once
from datetime import UTC, datetime
from queue import Queue

import orjson
import pytest

from twicc.core.enums import Provider
from twicc.core.models import AgentLink, Project, Session, SessionItem, SessionType, SessionHistoryFact
from twicc.providers.claude_code.compute import get_compute


pytestmark = pytest.mark.usefixtures("metadata_rows")

NOW = datetime(2026, 8, 8, 12, tzinfo=UTC)


def entry(role, content, **extra):
    return {"type": role, "timestamp": NOW.isoformat(), "message": {"role": role, "content": content}, **extra}


def spawn(tool="tool_nested", prompt="nested work"):
    return entry("assistant", [{"type": "tool_use", "id": tool, "name": "Agent", "input": {"prompt": prompt}}])


def ack(agent="ad123", tool="tool_nested"):
    return entry("user", [{"type": "tool_result", "tool_use_id": tool,
        "content": f"Async agent launched successfully.\nagentId: {agent} (internal)"}])


def queue_entry(agent="ad123", tool="tool_nested", status="completed"):
    return {"type": "queue-operation", "operation": "enqueue", "timestamp": NOW.isoformat(), "content":
        f"<task-notification><task-id>{agent}</task-id><tool-use-id>{tool}</tool-use-id>"
        f"<status>{status}</status><result>done</result></task-notification>"}


def _create_tree():
    project = Project.objects.create(id="nested-project")
    root = Session.objects.create(id="nested-root", project=project, provider=Provider.CLAUDE_CODE,
                                  file_path="nested-project/nested-root.jsonl")
    for id in ("aa123", "ad123"):
        Session.objects.create(id=id, project=project, provider=Provider.CLAUDE_CODE,
            type=SessionType.SUBAGENT, parent_session=root,
            file_path=f"nested-project/nested-root/subagents/agent-{id}.jsonl")


@pytest.fixture
def tree(db, provider_home):
    # The same four rows for every test: created once per run (see ``tests/row_snapshots.py``).
    built_once("nested_agent_compute.tree", _create_tree)
    sessions = Session.objects.in_bulk(["nested-root", "aa123", "ad123"])
    return sessions["nested-root"], sessions["aa123"], sessions["ad123"], provider_home.claude / "projects"


def meta(tree, tool="tool_nested", launcher=None):
    root, owner, child, home = tree
    path = home / child.file_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".meta.json").write_bytes(orjson.dumps({"toolUseId": tool, "parentAgentId": launcher or owner.id}))


def seed(session, *entries):
    start = session.items.count()
    SessionItem.objects.bulk_create(
        SessionItem(session=session, line_num=n, content=orjson.dumps(parsed).decode(),
                    timestamp=NOW, kind=get_compute().compute_item_kind(parsed))
        for n, parsed in enumerate(entries, start + 1)
    )


def live(session, home, *entries):
    path = home / session.file_path
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as f:
        for parsed in entries:
            f.write(orjson.dumps(parsed) + b"\n")
    return drain_live_sync(get_compute(), session, path)


def compute(session, apply=True):
    queue = Queue()
    get_compute().compute_session_metadata(session.id, queue, "nested-test")
    messages = [orjson.loads(queue.get()) for _ in range(queue.qsize())]
    msg = next(m for m in messages if m["type"] == "session_complete")
    # Direct source-evidence recomputation does not declare a completed tree.
    # Keep uncomputed descendants intact: their historical fallback is tested.
    # Real root readiness is covered by test_root_compute_completion.
    if session.parent_session_id is None:
        msg["session_fields"].pop("compute_version", None)
    if apply:
        assert get_compute().apply_session_complete(msg).outcome == "applied"
    return msg


def test_live_sidecar_then_ack_upgrades_before_stop(tree):
    root, owner, child, home = tree
    meta(tree)
    live(owner, home, spawn())
    live(child, home, entry("user", "nested work", agentId=child.id))
    assert AgentLink.objects.get(agent_id=child.id).session_id == owner.id
    result = live(owner, home, ack())
    assert AgentLink.objects.get(agent_id=child.id).is_background
    assert result.agent_stopped_updates == []


def test_authoritative_sidecar_waits_for_exact_tool(tree):
    root, owner, child, home = tree
    meta(tree)
    live(owner, home, spawn("old_tool"))
    live(child, home, entry("user", "nested work", agentId=child.id))
    assert not AgentLink.objects.filter(agent_id=child.id).exists()
    updates = live(owner, home, spawn())
    assert [request.tool_use_id for request in updates.unresolved_launcher_lookups] == ["tool_nested"]
    assert not AgentLink.objects.filter(agent_id=child.id).exists()
    compute(owner)
    assert AgentLink.objects.get(agent_id=child.id).tool_use_id == "tool_nested"


def test_recompute_prompt_root_keeps_own_link(tree):
    root, owner, child, home = tree
    seed(root, spawn())
    seed(child, entry("user", "nested work"))
    compute(root)
    original = AgentLink.objects.get(agent_id=child.id).id
    msg = compute(root)
    assert AgentLink.objects.get(agent_id=child.id).id == original
    assert not msg.get("agent_links_to_update")
    assert not msg.get("agent_links_to_create")
    assert not msg.get("agent_links_to_delete")


def test_recompute_foreign_sidecar_never_prompt_matches(tree):
    root, owner, child, home = tree
    meta(tree)
    seed(root, spawn("other_tool"))
    seed(child, entry("user", "nested work"))
    compute(root)
    assert not AgentLink.objects.exists()


def test_recompute_ack_and_backfill_interleaving(tree):
    root, owner, child, home = tree
    seed(owner, spawn(), ack())
    seed(root, queue_entry())
    owner_message = compute(owner, apply=False)
    compute(root)
    assert AgentLink.objects.get(agent_id=child.id).session_id == owner.id
    assert get_compute().apply_session_complete(owner_message).outcome == "applied"
    assert AgentLink.objects.filter(agent_id=child.id).count() == 1
    compute(owner)
    compute(root)
    assert AgentLink.objects.filter(agent_id=child.id).count() == 1


def test_queue_terminal_parser():
    from twicc.providers.claude_code.notifications import parse_queue_completion
    assert parse_queue_completion(queue_entry()).task_id == "ad123"
    assert parse_queue_completion(queue_entry(status="running")) is None


def test_live_queue_only_completion_and_missing_child_transport(tree):
    root, owner, child, home = tree
    live(owner, home, spawn())
    child.delete()
    result = live(root, home, queue_entry())
    assert result.agent_link_updates[0].parent_session_id == owner.id
    assert result.agent_stopped_updates[0].agent_session_id == "ad123"
    assert not result.agent_stopped_updates[0].stamped  # the recovered link is created already closed; no child row to stamp
    assert not Session.objects.filter(id="ad123").exists()


def test_live_queue_rejects_foreign_child_and_nonterminal(tree):
    root, owner, child, home = tree
    child.parent_session = None
    child.save(update_fields=["parent_session"])
    assert live(root, home, queue_entry()).agent_stopped_updates == []
    child.parent_session = root
    child.save(update_fields=["parent_session"])
    assert live(root, home, queue_entry(status="running")).agent_stopped_updates == []


def test_sidecar_cannot_claim_existing_foreign_child(tree):
    root, owner, child, home = tree
    meta(tree)
    child.parent_session = None
    child.save(update_fields=["parent_session"])
    live(owner, home, spawn())
    assert not AgentLink.objects.exists()
    compute(owner)
    assert not AgentLink.objects.exists()


def test_same_prompt_on_two_launchers_is_ambiguous_without_meta(tree):
    root, owner, child, home = tree
    seed(root, spawn("root_tool"))
    seed(owner, spawn())
    seed(child, entry("user", "nested work"))
    compute(root)
    compute(owner)
    assert not AgentLink.objects.exists()


def test_root_backfill_without_ack_or_sidecar_survives_owner_recompute(tree):
    root, owner, child, home = tree
    seed(owner, spawn())
    seed(root, queue_entry())
    root_msg = compute(root, apply=False)
    compute(owner)
    assert get_compute().apply_session_complete(root_msg).outcome == "applied"
    first = AgentLink.objects.get().id
    compute(owner)
    assert AgentLink.objects.get().id == first
    assert AgentLink.objects.get().is_background


def test_structured_identity_wins_conflicting_ack(tree):
    root, owner, child, home = tree
    parsed = ack("ae456")
    parsed["toolUseResult"] = {"agentId": child.id, "isAsync": True}
    live(owner, home, spawn(), parsed)
    assert AgentLink.objects.get().agent_id == child.id
    compute(owner)
    assert AgentLink.objects.get().agent_id == child.id


def test_depth1_metadata_and_incomplete_sidecars(tree):
    from twicc.providers.claude_code.subagent_meta import read_subagent_metas, subagents_dir_for_file
    root, owner, child, home = tree
    directory = subagents_dir_for_file(child.file_path)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"agent-{child.id}.meta.json").write_bytes(orjson.dumps({"toolUseId": "root_tool"}))
    (directory / "agent-acompact-001.meta.json").write_text("{}")
    (directory / "agent-ab666.meta.json").write_text("{broken")
    assert list(read_subagent_metas(directory)) == [child.id]
    assert get_compute().get_subagent_spawn_meta(child).launcher_session_id == root.id
    live(root, home, spawn("root_tool"))
    assert AgentLink.objects.get().session_id == root.id


def test_queue_parser_historical_and_malformed_payload():
    from twicc.providers.claude_code.notifications import parse_queue_completion
    parsed = queue_entry()
    parsed["content"] = parsed["content"].replace("<status>completed</status>", "").replace("done", "raw < text")
    assert parse_queue_completion(parsed).tool_use_id == "tool_nested"
    parsed["operation"] = "remove"
    assert parse_queue_completion(parsed) is None


def test_child_live_prompt_cannot_choose_between_launchers(tree):
    root, owner, child, home = tree
    seed(root, spawn("root_tool"))
    seed(owner, spawn())
    live(child, home, entry("user", "nested work", agentId=child.id))
    assert not AgentLink.objects.exists()


def test_queue_backfill_reads_uncomputed_launcher_history(tree):
    root, owner, child, home = tree
    SessionItem.objects.create(session=owner, line_num=1, content=orjson.dumps(spawn()).decode(), timestamp=NOW)
    seed(root, queue_entry())
    compute(root)
    assert AgentLink.objects.get().session_id == owner.id


def test_root_recompute_reads_each_launcher_once_for_queue_backfill(tree, monkeypatch):
    from twicc.providers import compute_base
    from twicc.core.models import HistoryFactKind

    root, owner, _child, _home = tree
    expected = set()
    for n in range(8):
        agent_id = f"ae{n:03x}"
        tool_id = f"tool_{n}"
        Session.objects.create(
            id=agent_id, project=root.project, provider=Provider.CLAUDE_CODE,
            type=SessionType.SUBAGENT, parent_session=root,
            file_path=f"nested-project/nested-root/subagents/agent-{agent_id}.jsonl",
        )
        seed(owner, spawn(tool_id, f"work {n}"))
        seed(root, queue_entry(agent_id, tool_id))
        expected.add(agent_id)

    original = compute_base.iter_resolver_items
    launcher_reads = 0

    def counted(session_id, kind, key=None, **kwargs):
        nonlocal launcher_reads
        if session_id == owner.id and kind == HistoryFactKind.TOOL_CALL:
            launcher_reads += 1
        return original(session_id, kind, key, **kwargs)

    monkeypatch.setattr(compute_base, "iter_resolver_items", counted)
    message = compute(root, apply=False)
    assert {link["agent_id"] for link in message["agent_links_backfill"]} == expected
    assert launcher_reads == 1


def test_root_recompute_uses_exact_fact_lookup_for_current_launcher(tree, monkeypatch):
    from twicc.providers import compute_base
    from twicc.core.models import HistoryFactKind

    root, owner, child, _home = tree
    seed(owner, spawn())
    compute(owner)
    seed(root, queue_entry(child.id))
    original = compute_base.iter_resolver_items
    keys = []

    def counted(session_id, kind, key=None, **kwargs):
        if session_id == owner.id and kind == HistoryFactKind.TOOL_CALL:
            keys.append(key)
        return original(session_id, kind, key, **kwargs)

    monkeypatch.setattr(compute_base, "iter_resolver_items", counted)
    message = compute(root, apply=False)
    assert message["agent_links_backfill"][0]["agent_id"] == child.id
    assert keys == ["tool_nested"]


def test_batch_reuses_root_queue_completions_until_root_changes(tree, monkeypatch):
    from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute

    root, owner, child, _home = tree
    seed(owner, spawn())
    seed(root, queue_entry(child.id))
    root.last_line = 1
    root.save(update_fields=["last_line"])
    worker = ClaudeCodeSessionCompute()
    worker.enable_batch_queue_cache()
    original = worker._tree_queue_completions
    scans = 0

    def counted(root_id):
        nonlocal scans
        scans += 1
        return original(root_id)

    monkeypatch.setattr(worker, "_tree_queue_completions", counted)
    worker.compute_session_metadata(root.id, Queue(), 1)
    worker.compute_session_metadata(owner.id, Queue(), 1)
    assert scans == 0

    seed(root, queue_entry("ae999", "missing"))
    root.last_line = 2
    root.save(update_fields=["last_line"])
    worker.compute_session_metadata(owner.id, Queue(), 1)
    assert scans == 1


def test_batch_does_not_cache_root_evidence_added_during_its_pass(tree, monkeypatch):
    from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute

    root, owner, child, _home = tree
    seed(owner, spawn())
    seed(root, queue_entry(child.id))
    root.last_line = 1
    root.save(update_fields=["last_line"])
    worker = ClaudeCodeSessionCompute()
    worker.enable_batch_queue_cache()
    original_end = worker.end_session_compute
    original_scan = worker._tree_queue_completions
    scans = 0

    def advance_after_root(session_id):
        original_end(session_id)
        if session_id == root.id:
            seed(root, queue_entry("ae999", "missing"))
            Session.objects.filter(id=root.id).update(last_line=2)

    def counted(root_id):
        nonlocal scans
        scans += 1
        return original_scan(root_id)

    monkeypatch.setattr(worker, "end_session_compute", advance_after_root)
    monkeypatch.setattr(worker, "_tree_queue_completions", counted)
    worker.compute_session_metadata(root.id, Queue(), 1)
    worker.compute_session_metadata(owner.id, Queue(), 1)
    assert scans == 1


def test_batch_prompt_recovery_does_not_revisit_own_items(tree, monkeypatch):
    from twicc.providers import compute_base
    from twicc.core.models import HistoryFactKind

    _root, owner, child, _home = tree
    seed(owner, spawn())
    seed(child, entry("user", "nested work"))
    original = compute_base.iter_resolver_items
    own_reads = 0

    def counted(session_id, kind, key=None, **kwargs):
        nonlocal own_reads
        if session_id == owner.id and kind == HistoryFactKind.TOOL_CALL:
            own_reads += 1
        return original(session_id, kind, key, **kwargs)

    monkeypatch.setattr(compute_base, "iter_resolver_items", counted)
    message = compute(owner, apply=False)
    assert message["agent_links_to_create"][0]["agent_id"] == child.id
    assert own_reads == 0


def test_full_sidecar_sync_result_marks_child_stopped(tree):
    root, owner, child, home = tree
    meta(tree)
    seed(owner, spawn(), entry("user", [{"type": "tool_result", "tool_use_id": "tool_nested", "content": "done"}]))
    msg = compute(owner)
    assert not AgentLink.objects.get().is_background
    assert any(stop["agent_session_id"] == child.id for stop in msg["agent_stopped"])


def test_queue_upgrades_existing_matching_launch_only(tree):
    root, owner, child, home = tree
    meta(tree)
    live(owner, home, spawn())
    assert not AgentLink.objects.get().is_background
    result = live(root, home, queue_entry())
    assert AgentLink.objects.get().is_background
    assert result.agent_link_updates[0].is_background


def test_live_queue_ignores_stale_stop_after_child_activity(tree):
    from datetime import timedelta
    root, owner, child, home = tree
    child.last_updated_at = NOW + timedelta(seconds=10)
    child.save(update_fields=["last_updated_at"])
    assert live(root, home, queue_entry()).agent_stopped_updates == []
    child.refresh_from_db()
    assert child.last_stopped_at is None


def test_live_queue_stale_stop_of_a_linked_child_is_returned_unstamped(tree):
    """The run closes, the guard refuses the stamp: the update still carries the stop (for the hook)."""
    from datetime import timedelta

    from twicc.providers.compute_base import AgentStoppedUpdate
    root, owner, child, home = tree
    live(owner, home, spawn(), ack())
    assert AgentLink.objects.get(agent_id=child.id).is_background
    child.last_updated_at = NOW + timedelta(seconds=10)
    child.save(update_fields=["last_updated_at"])
    assert live(root, home, queue_entry()).agent_stopped_updates == [AgentStoppedUpdate("ad123", NOW, stamped=False)]
    child.refresh_from_db()
    assert child.last_stopped_at is None


def test_queue_sendmessage_stops_without_creating_or_upgrading_launch(tree):
    """A SendMessage with no first result opens no run: its queue end closes nothing."""
    from twicc.core.models import AgentRunEnd
    root, owner, child, home = tree
    AgentLink.objects.create(session=owner, agent_id=child.id, tool_use_id="original", tool_use_line_num=1)
    data = entry("assistant", [{"type": "tool_use", "id": "continuation", "name": "SendMessage", "input": {"to": child.id}}])
    live(owner, home, data)
    result = live(root, home, queue_entry(tool="continuation"))
    assert result.agent_stopped_updates == []
    assert AgentRunEnd.objects.filter(agent_id=child.id, tool_use_id="continuation").exists()
    assert result.agent_link_updates == []
    assert AgentLink.objects.count() == 1
    assert not AgentLink.objects.get().is_background


def test_workflow_launcher_cannot_claim_sidecared_root_child(tree):
    root, owner, child, home = tree
    meta(tree, tool="root_tool", launcher=root.id)
    owner.file_path = "nested-project/nested-root/subagents/workflows/wf_test/agent-aa123.jsonl"
    owner.save(update_fields=["file_path"])
    seed(child, entry("user", "nested work"))
    live(owner, home, spawn())
    assert not AgentLink.objects.exists()


def test_child_live_prompt_rejects_same_prompt_siblings(tree):
    root, sibling, child, home = tree
    seed(root, spawn("root_tool"))
    seed(sibling, entry("user", "nested work"))
    result = live(child, home, entry("user", "nested work", agentId=child.id))
    assert result.agent_link_updates == []
    assert not AgentLink.objects.exists()
    compute(root)
    assert not AgentLink.objects.exists()


def test_launcher_live_prompt_rejects_same_prompt_tools_in_batch(tree):
    root, owner, child, home = tree
    seed(child, entry("user", "nested work"))
    result = live(root, home, spawn("first_tool"), spawn("second_tool"))
    assert result.agent_link_updates == []
    assert not AgentLink.objects.exists()
    compute(root)
    assert not AgentLink.objects.exists()


def test_child_live_authoritative_tool_wins_same_prompt_sibling(tree):
    root, sibling, child, home = tree
    meta(tree, tool="root_tool", launcher=root.id)
    seed(root, spawn("root_tool"), spawn("other_tool"))
    seed(sibling, entry("user", "nested work"))
    updates = live(child, home, entry("user", "nested work", agentId=child.id))
    assert [request.tool_use_id for request in updates.unresolved_launcher_lookups] == ["root_tool"]
    assert not AgentLink.objects.filter(agent_id=child.id).exists()
    # Stale parent history resolves outside the child slice, or on parent publication.
    compute(root)
    assert AgentLink.objects.get().agent_id == child.id
    assert AgentLink.objects.get().tool_use_id == "root_tool"
    compute(root)
    assert AgentLink.objects.get().agent_id == child.id
    assert AgentLink.objects.get().tool_use_id == "root_tool"


@pytest.mark.parametrize("per_line", [True, False])
def test_claude_history_facts_batch_live_parity(tree, per_line):
    root, owner, child, home = tree
    records = [spawn(), ack(), queue_entry()]
    if per_line:
        for record in records:
            live(owner, home, record)
    else:
        live(owner, home, *records)
    persisted = list(SessionHistoryFact.objects.filter(session=owner)
                     .order_by('line_num', 'kind', 'key').values('line_num', 'kind', 'key', 'data'))
    assert persisted
    assert compute(owner, apply=False)['history_facts'] == persisted


def _completion(agent="ad123", tool="tool_nested"):
    from twicc.providers.claude_code.notifications import parse_queue_completion
    return parse_queue_completion(queue_entry(agent, tool))


def _current(session):
    from twicc.providers.helpers import get_provider_helpers
    session.compute_version = get_provider_helpers(session.provider).current_compute_version
    session.save(update_fields=["compute_version"])


def _count_resolver_reads(monkeypatch):
    from twicc.providers import compute_base
    calls = []
    original = compute_base.iter_resolver_items

    def counted(*args, **kwargs):
        calls.append(args[0])
        return original(*args, **kwargs)

    monkeypatch.setattr(compute_base, "iter_resolver_items", counted)
    return calls


def test_a_completion_of_an_already_linked_agent_skips_the_resolution(tree, monkeypatch):
    root, owner, child, home = tree
    AgentLink.objects.create(session_id=owner.id, agent_id=child.id, tool_use_id="tool_nested",
                             tool_use_line_num=1, is_background=True, started_at=NOW)
    compute = get_compute()
    monkeypatch.setattr(type(compute), "_resolve_queue_spawn", lambda *args, **kwargs: pytest.fail("resolved"))
    assert compute.apply_queue_completion(root.id, _completion()) is None
    # A link to another call cannot be re-marked either.
    AgentLink.objects.filter(agent_id=child.id).update(is_background=False, tool_use_id="other_tool")
    assert compute.apply_queue_completion(root.id, _completion()) is None


def test_a_completion_still_marks_a_foreground_link_of_its_call_background(tree):
    root, owner, child, home = tree
    seed(owner, spawn())
    AgentLink.objects.create(session_id=owner.id, agent_id=child.id, tool_use_id="tool_nested",
                             tool_use_line_num=1, is_background=False, started_at=NOW)
    update = get_compute().apply_queue_completion(root.id, _completion())
    assert update is not None and update.is_background
    assert AgentLink.objects.get(agent_id=child.id).is_background


@pytest.mark.parametrize("launcher", ["root", "subagent"])
def test_a_background_shell_completion_reads_no_owner_calls(tree, monkeypatch, launcher):
    # A shell launched by a subagent also reports its end in the root file.
    root, owner, child, home = tree
    holder = root if launcher == "root" else owner
    _current(holder)
    shell = entry("assistant", [{"type": "tool_use", "id": "toolu_shell", "name": "Bash",
                                 "input": {"command": "sleep 1", "run_in_background": True}}])
    live(holder, home, shell)
    assert SessionHistoryFact.objects.get(session_id=holder.id, key="toolu_shell").data["is_agent"] is False
    reads = _count_resolver_reads(monkeypatch)
    assert get_compute().apply_queue_completion(root.id, _completion("bshell1", "toolu_shell")) is None
    assert reads == []
    # Without current facts in the holder the resolution runs as before, through every owner.
    Session.objects.filter(id=holder.id).update(compute_version=None)
    assert get_compute().apply_queue_completion(root.id, _completion("bshell1", "toolu_shell")) is None
    assert set(reads) == {root.id, owner.id, child.id}


def test_a_root_agent_call_still_resolves_its_completion(tree):
    root, owner, child, home = tree
    _current(root)
    live(root, home, spawn("root_tool"))
    assert SessionHistoryFact.objects.get(session_id=root.id, key="root_tool").data["is_agent"] is True
    update = get_compute().apply_queue_completion(root.id, _completion(child.id, "root_tool"))
    assert update is not None and update.parent_session_id == root.id


def test_a_completion_reads_only_its_agent_meta_file(tree, monkeypatch):
    from twicc.providers.claude_code import compute as claude_compute
    root, owner, child, home = tree
    meta(tree)
    seed(owner, spawn())
    monkeypatch.setattr(claude_compute, "read_subagent_metas", lambda *args, **kwargs: pytest.fail("scanned"))
    read = []
    original = claude_compute.read_subagent_meta
    monkeypatch.setattr(claude_compute, "read_subagent_meta",
                        lambda directory, agent_id: read.append(agent_id) or original(directory, agent_id))
    update = get_compute().apply_queue_completion(root.id, _completion())
    assert update is not None and update.parent_session_id == owner.id
    assert read == [child.id]
    # A task id the metadata scan would not keep (not ``a…`` hex) reads no file at all.
    read.clear()
    assert get_compute().get_spawn_meta_for_tree(root, "bshell1") is None
    assert read == []


def test_a_root_call_fact_without_agent_field_never_shortcuts(tree, monkeypatch):
    from twicc.providers.history_facts import HistoryFact, HistoryFactKind, append_history_facts
    root, owner, child, home = tree
    _current(root)
    seed(root, entry("assistant", [{"type": "tool_use", "id": "toolu_unknown", "name": "Bash", "input": {}}]))
    append_history_facts(root.id, [HistoryFact(1, HistoryFactKind.TOOL_CALL, "toolu_unknown", {"tool_name": "Bash"})])
    reads = _count_resolver_reads(monkeypatch)
    assert get_compute().apply_queue_completion(root.id, _completion("bshell2", "toolu_unknown")) is None
    assert set(reads) == {root.id, owner.id, child.id}


def test_a_live_link_queues_its_root_with_the_days_of_its_items(tree):
    """A slice that links an agent invalidates the root's tree costs, not every day of the tree."""
    from twicc.core.models import StatisticsQueueEntry

    root, owner, child, home = tree
    meta(tree)
    live(owner, home, spawn())
    StatisticsQueueEntry.objects.all().delete()
    live(child, home, entry("user", "nested work", agentId=child.id))
    assert AgentLink.objects.get(agent_id=child.id).session_id == owner.id
    entries = list(StatisticsQueueEntry.objects.values_list("root_session_id", "daily_keys"))
    assert entries and all(root_id == root.id for root_id, _ in entries)
    assert all(keys is not None for _, keys in entries), entries


def test_a_live_spawn_without_candidate_child_reads_no_other_launcher(tree, monkeypatch):
    # Every subagent of the tree is already linked to another launcher: no child can
    # match the new call, so no other launcher's history may be read (a whole-tree walk
    # under the writer lock, seconds on a large tree).
    root, owner, child, home = tree
    seed(root, spawn("root_tool", "root work"))
    AgentLink.objects.create(session=root, agent_id=child.id, tool_use_id="root_tool", tool_use_line_num=1)
    calls = _count_resolver_reads(monkeypatch)
    walked = _count_spawn_walks(monkeypatch)
    result = live(owner, home, spawn("new_tool", "fresh work"))
    assert result.agent_link_updates == []
    assert root.id not in calls
    assert walked == []


def test_a_candidate_prompt_read_stops_at_the_first_user_message(tree, monkeypatch):
    from twicc.core.content_storage import readers

    root, owner, child, home = tree
    seed(child, entry("user", "nested work"), *[entry("assistant", f"step {n}") for n in range(150)])
    loaded = []
    original = readers.load_current

    def counted(items, *args, **kwargs):
        loaded.extend(item.session_id for item in items)
        return original(items, *args, **kwargs)

    monkeypatch.setattr(readers, "load_current", counted)
    result = live(owner, home, spawn())
    assert [update.agent_id for update in result.agent_link_updates] == [child.id]
    assert loaded.count(child.id) == 1


def test_a_live_spawn_reads_no_child_already_linked_to_another_call(tree, monkeypatch):
    # A launcher with many linked children without sidecars must not read every child's
    # first prompt for each new call: none of them can take it.
    from twicc.core.content_storage import readers

    root, first, second, home = tree
    seed(first, entry("user", "first work"))
    seed(second, entry("user", "second work"))
    live(root, home, spawn("t1", "first work"), ack(first.id, "t1"), spawn("t2", "second work"), ack(second.id, "t2"))
    assert set(AgentLink.objects.values_list("agent_id", "tool_use_id")) == {(first.id, "t1"), (second.id, "t2")}
    loaded = []
    original = readers.load_current

    def counted(items, *args, **kwargs):
        loaded.extend(item.session_id for item in items)
        return original(items, *args, **kwargs)

    monkeypatch.setattr(readers, "load_current", counted)
    result = live(root, home, spawn("t3", "third work"))
    assert result.agent_link_updates == []
    assert first.id not in loaded and second.id not in loaded


def test_live_prompt_recovery_ignores_a_child_settled_on_another_call_like_a_replay(tree):
    # ``linked`` answered its own call ``t1``: its equal first prompt cannot make the new
    # call ambiguous. A full replay already decides so (it claims ``linked`` first).
    root, linked, child, home = tree
    seed(linked, entry("user", "nested work"))
    seed(child, entry("user", "nested work"))
    live(root, home, spawn("t1", "first work"), ack(linked.id, "t1"))
    assert list(AgentLink.objects.values_list("agent_id", "tool_use_id")) == [(linked.id, "t1")]
    result = live(root, home, spawn("t2", "nested work"))
    assert [(update.agent_id, update.tool_use_id) for update in result.agent_link_updates] == [(child.id, "t2")]
    compute(root)
    assert set(AgentLink.objects.values_list("agent_id", "tool_use_id")) == {(linked.id, "t1"), (child.id, "t2")}


def test_a_child_linked_to_the_same_call_stays_a_candidate_for_its_background_upgrade(tree):
    root, _other, child, home = tree
    seed(child, entry("user", "nested work"))
    AgentLink.objects.create(session=root, agent_id=child.id, tool_use_id="t1", tool_use_line_num=1)
    background = entry("assistant", [{"type": "tool_use", "id": "t1", "name": "Agent",
                                      "input": {"prompt": "nested work", "run_in_background": True}}])
    live(root, home, background)
    assert AgentLink.objects.get(agent_id=child.id).is_background is True


def _count_spawn_walks(monkeypatch):
    walked = []
    compute_class = type(get_compute())
    original = compute_class._spawn_items

    def counted(self, owner_id):
        walked.append(owner_id)
        return original(self, owner_id)

    monkeypatch.setattr(compute_class, "_spawn_items", counted)
    return walked


def test_a_child_live_prompt_links_to_the_unique_launcher_call(tree, monkeypatch):
    root, _sibling, child, home = tree
    seed(root, spawn("root_tool", "nested work"))
    walked = _count_spawn_walks(monkeypatch)
    result = live(child, home, entry("user", "nested work", agentId=child.id))
    assert [(update.agent_id, update.tool_use_id) for update in result.agent_link_updates] == [(child.id, "root_tool")]
    # The launcher's calls are read once, then reused for the prompt match.
    assert walked.count(root.id) == 1


def test_a_candidate_matching_no_call_reads_no_other_launcher(tree, monkeypatch):
    root, owner, child, home = tree
    seed(child, entry("user", "other work"))
    walked = _count_spawn_walks(monkeypatch)
    result = live(owner, home, spawn("new_tool", "fresh work"))
    assert result.agent_link_updates == []
    assert root.id not in walked and child.id not in walked


def test_a_candidate_with_launcher_metadata_needs_no_other_launcher(tree, monkeypatch):
    root, owner, child, home = tree
    path = home / child.file_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.with_suffix(".meta.json").write_bytes(orjson.dumps({"parentAgentId": owner.id}))
    seed(child, entry("user", "nested work"))
    walked = _count_spawn_walks(monkeypatch)
    result = live(owner, home, spawn())
    assert [update.agent_id for update in result.agent_link_updates] == [child.id]
    assert root.id not in walked
