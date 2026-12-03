"""The session rows of a live slice: each one read once, through prepared statements.

- B: the slice gets the session row ``_locked_slice`` read under the same lease, instead of a second
  full read of the same row (``compute_base._slice_session``).
- C: the point reads of session columns on the slice path run prepared statements
  (``twicc.core.prepared_models``): the same SQL, the same values, the same ``None`` for a gone row.
- O3 + D + E: a subagent's parent lookups run first inside ``_locked_slice`` (no thread hop of their
  own), as one narrow parent row, which also feeds the slice's ancestry. A deleted subagent file keeps
  its two hops. ``save_lifecycle`` walks the new ancestry over the rows it read before the save.
"""

import asyncio
import copy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import orjson
import pytest
from django.db import connection
from django.db.models.sql.query import Query
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from watchfiles import Change

from twicc import search
from twicc.core.content_storage.policy import COLD_FIELDS
from twicc.core.content_storage.state import STORAGE_STATE_FIELDS, native_metadata_row
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionItem, SessionType
from twicc.core.prepared_models import (
    prepared_first, prepared_first_only, prepared_first_values, prepared_refresh, prepared_reload,
)
from twicc.providers import compute_base, db_writer
from twicc.providers import sessions_watcher as watcher_module
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
from twicc.providers.claude_code.sessions_watcher import ClaudeCodeSessionsWatcher
from twicc.providers.codex.compute import CodexSessionCompute
from twicc.providers.sessions_watcher import PARENT_ROW_FIELDS

from tests.codex_agent_run_fixtures import AGENT_A, ROOT
from tests.test_live_sync_session_reads import CLAUDE_CHILD, CLAUDE_ROOT, budget_lines
from tests.test_watcher_one_hop_slice import Hops

NOW = timezone.now().replace(microsecond=123456)
FULL_ROW_COLUMN = '"core_session"."system_prompt_addendum"'  # selected by a full row read only


def make_session(session_id, project_id="row-project", **fields):
    project, _ = Project.objects.get_or_create(id=project_id)
    fields.setdefault("file_path", f"/tmp/{session_id}.jsonl")
    fields.setdefault("provider", Provider.CODEX)
    return Session.objects.create(id=session_id, project=project, **fields)


def varied_fields():
    return {
        "last_offset": 2 ** 40, "last_line": 1234, "mtime": 1764100000.25, "context_usage": 98765,
        "cwd": "/tmp/é work", "created_at": NOW - timedelta(days=3), "last_updated_at": NOW,
        "last_stopped_at": None, "archived": True, "hidden": False, "stale": True,
        "self_cost": Decimal("1.234567"), "annotations": {"a": [1, {"b": None}], "ü": "v"},
        "plan_paths": [{"path": "docs/p.md", "exists": True}], "goals": [{"objective": "x"}],
        "tasks": {"items": [1]}, "title": 'Title with "quotes"', "title_origin": "user",
        "storage_incarnation": "incarnation-1", "content_storage_version": 1, "content_state_epoch": 7,
        "plaintext_verified_epoch": None, "unavailable_reason": "gone", "user_message_count": 3,
    }


def statements(call):
    with CaptureQueriesContext(connection) as captured:
        result = call()
    return result, [query["sql"] for query in captured.captured_queries]


def compiles(monkeypatch):
    compiled = []
    get_compiler = Query.get_compiler

    def counted(query, *args, **kwargs):
        compiled.append(query.model.__name__ if query.model else None)
        return get_compiler(query, *args, **kwargs)

    monkeypatch.setattr(Query, "get_compiler", counted)
    return compiled


def same_values(found, expected):
    """Same values, of the same types (aware datetimes, booleans, decimals, JSON)."""
    assert found == expected
    for got, want in zip(found, expected, strict=True):
        assert type(got) is type(want), (got, want)


# ---------------------------------------------------------------------------
# C: the prepared point reads are the ORM ones
# ---------------------------------------------------------------------------

VALUE_SHAPES = [
    STORAGE_STATE_FIELDS,
    ("title", "title_origin", "provider"),
    ("title",),
    ("tasks",),
    ("plan_paths",),
    ("goals",),
    ("unavailable_reason",),
    ("user_message_count",),
    ("last_updated_at", "last_stopped_at", "archived", "hidden", "self_cost", "annotations"),
]


@pytest.mark.django_db
@pytest.mark.parametrize("names", VALUE_SHAPES, ids=lambda names: "-".join(names))
def test_prepared_first_values_is_the_orm_values_list_first(names):
    make_session("s1", **varied_fields())
    make_session("s2")  # Defaults: NULL columns, empty JSON.
    for session_id in ("s1", "s2"):
        found, sql = statements(lambda session_id=session_id: prepared_first_values(Session, session_id, names))
        expected, expected_sql = statements(
            lambda session_id=session_id: Session.objects.filter(pk=session_id).values_list(*names).first())
        same_values(found, expected)
        assert sql == expected_sql
    assert prepared_first_values(Session, "gone", names) is None
    # A key of another type is left to Django, which converts it (or finds nothing for ``None``).
    make_session("123", title="numeric")
    assert prepared_first_values(Session, 123, names) == Session.objects.filter(pk="123").values_list(*names).first()
    assert prepared_first_values(Session, None, names) is None


ONLY_SHAPES = [
    ("provider", "compute_version"),
    ("id", "storage_incarnation", "project_id", "provider", "parent_session_id", "type", "hidden", "created_at",
     "user_message_count"),
    PARENT_ROW_FIELDS,
]


@pytest.mark.django_db
@pytest.mark.parametrize("names", ONLY_SHAPES, ids=["readiness", "contribution-parent", "slice-parent"])
def test_prepared_first_only_is_the_orm_only_first(names):
    make_session("s1", **varied_fields())
    found, sql = statements(lambda: prepared_first_only(Session, "s1", names))
    expected, expected_sql = statements(lambda: Session.objects.filter(pk="s1").only(*names).first())
    assert sql == expected_sql
    assert found.get_deferred_fields() == expected.get_deferred_fields() != set()
    loaded = [field.attname for field in Session._meta.concrete_fields
              if field.attname not in expected.get_deferred_fields()]
    same_values([getattr(found, name) for name in loaded], [getattr(expected, name) for name in loaded])
    assert (found._state.db, found._state.adding) == (expected._state.db, expected._state.adding)
    assert prepared_first_only(Session, "gone", names) is None
    make_session("123")
    assert prepared_first_only(Session, 123, names).id == "123"
    assert prepared_first_only(Session, None, names) is None


@pytest.mark.django_db
def test_prepared_first_is_the_orm_first():
    make_session("s1", **varied_fields())
    found = prepared_first(Session, "s1")
    expected = Session.objects.filter(pk="s1").first()
    for field in Session._meta.concrete_fields:
        same_values([getattr(found, field.attname)], [getattr(expected, field.attname)])
    assert found.get_deferred_fields() == set()
    assert prepared_first(Session, "gone") is None
    assert prepared_first(Session, None) is None


@pytest.mark.django_db
def test_prepared_reload_loads_every_field_of_a_narrow_row():
    make_session("s1", **varied_fields())
    narrow = prepared_first_only(Session, "s1", PARENT_ROW_FIELDS)
    Session.objects.filter(pk="s1").update(title="Changed", hidden=True, plan_paths=[{"path": "new.md"}])
    _, sql = statements(lambda: prepared_reload(narrow))
    assert len(sql) == 1
    expected = Session.objects.get(pk="s1")
    assert narrow.get_deferred_fields() == set()
    for field in Session._meta.concrete_fields:
        same_values([getattr(narrow, field.attname)], [getattr(expected, field.attname)])
    # On a whole row, the same result as ``prepared_refresh``.
    whole, other = Session.objects.get(pk="s1"), Session.objects.get(pk="s1")
    Session.objects.filter(pk="s1").update(title="Again")
    prepared_reload(whole)
    prepared_refresh(other)
    assert {f.attname: getattr(whole, f.attname) for f in Session._meta.concrete_fields} == {
        f.attname: getattr(other, f.attname) for f in Session._meta.concrete_fields}
    Session.objects.filter(pk="s1").delete()
    with pytest.raises(Session.DoesNotExist):
        prepared_reload(narrow)


@pytest.mark.django_db
def test_the_slice_path_point_reads_return_the_orm_values():
    """Each rewritten site: the values the replaced QuerySet returned, ``None`` for a gone row."""
    from twicc.core.content_storage.session_policy import _decision_rows
    from twicc.core.content_storage.state import _storage_state
    from twicc.core.session_availability import session_unavailable_reason
    from twicc.providers.claude_code.title_publication import _current_observations
    from twicc.providers.claude_code.title_sync import SourceCursor, TitleObservation
    from twicc.providers.contribution_revisions import _native_root
    from twicc.providers.history_facts import _readiness_session
    from twicc.providers.live_aggregates import session_contribution

    root = make_session("root", **varied_fields())
    child = make_session("child", type=SessionType.SUBAGENT, parent_session=root, storage_incarnation="c")
    # A subagent whose parent row is gone (never saved: the foreign key would refuse it).
    orphan = Session(id="orphan", type=SessionType.SUBAGENT, parent_session_id="gone", project_id="row-project",
                     provider=Provider.CODEX)
    many = [make_session(f"many-{index:03d}", archived=bool(index % 2)).id for index in range(70)]

    for session_id in ("root", "child", "gone"):
        assert _storage_state(session_id) == Session.objects.filter(pk=session_id).values(
            *STORAGE_STATE_FIELDS).first()
    for ids in (("root", "child", "gone"), tuple(many), (*many, "root")):
        assert sorted(_decision_rows(ids), key=lambda row: row["id"]) == sorted(
            Session.objects.filter(pk__in=ids).values("id", *COLD_FIELDS), key=lambda row: row["id"])
    for session_id in ("root", "gone"):
        found, expected = _readiness_session(session_id), Session.objects.only(
            "provider", "compute_version").filter(id=session_id).first()
        assert (found is None) == (expected is None)
        if found is not None:
            assert (found.provider, found.compute_version) == (expected.provider, expected.compute_version)
    # The contribution walk reads the parent the states do not hold.
    assert _native_root(session_contribution(child), {}) == ("root", "incarnation-1")
    assert _native_root(session_contribution(orphan), {}) is None
    # A subagent without its own reason takes its parent's; a gone parent gives none.
    assert session_unavailable_reason(child) == "gone"
    assert session_unavailable_reason(orphan) is None
    epoch = Session.objects.get(pk="root").history_epoch
    observations = tuple(TitleObservation(cursor, cursor.source_session_id, "title", "t", None, None) for cursor in (
        SourceCursor("root", "incarnation-1", epoch, 1),  # current
        SourceCursor("root", "incarnation-0", epoch, 1),  # another incarnation
        SourceCursor("gone", "x", 0, 1),  # gone
    ))
    assert _current_observations(observations) == observations[:1]
    for name in ("tasks", "plan_paths", "goals"):
        assert compute_base._session_value("root", name) == getattr(Session.objects.get(pk="root"), name)
        assert compute_base._session_value("gone", name) is None


@pytest.mark.django_db
def test_the_slice_path_point_reads_compile_no_session_query_again(monkeypatch):
    """The second call of each rewritten read builds and compiles no Session QuerySet."""
    from twicc.core.content_storage.session_policy import resolve_content_decisions
    from twicc.core.content_storage.state import _storage_state
    from twicc.core.session_availability import session_unavailable_reason
    from twicc.providers.compute_base import BaseSessionCompute
    from twicc.providers.contribution_revisions import _native_root
    from twicc.providers.history_facts import _readiness_session
    from twicc.providers.live_aggregates import session_contribution

    root = make_session("root", **varied_fields())
    child = make_session("child", type=SessionType.SUBAGENT, parent_session=root)

    def reads():
        _storage_state("root")
        resolve_content_decisions(["root", "child"], NOW, frozenset())
        _readiness_session("root")
        _native_root(session_contribution(child), {})
        session_unavailable_reason(child)
        compute_base._session_value("root", "goals")
        BaseSessionCompute._should_skip_title_echo("root", "Other")
        prepared_first(Session, "root")
        prepared_reload(prepared_first_only(Session, "root", PARENT_ROW_FIELDS))

    reads()
    compiled = compiles(monkeypatch)
    reads()
    assert [model for model in compiled if model == "Session"] == []


# ---------------------------------------------------------------------------
# B and O3 + D + E: the reads of one locked slice
# ---------------------------------------------------------------------------


class SliceCall:
    """Records the rows ``sync_session_slice`` got, as they were when it was called."""

    def __init__(self, monkeypatch, compute):
        self.calls = []
        self.own_queries = []  # this spy's own reads: not the slice's
        self.slice_session_reads = 0
        original = compute.sync_session_slice

        def recorded(session_id, *args, **kwargs):
            session = kwargs.get("session")
            start = len(connection.queries_log)
            row = Session.objects.get(pk=session_id)
            self.calls.append({
                "session": session,
                "values": None if session is None else {
                    field.attname: copy.deepcopy(getattr(session, field.attname))
                    for field in Session._meta.concrete_fields},
                "db_values": {field.attname: getattr(row, field.attname) for field in Session._meta.concrete_fields},
                "parent_metadata": kwargs.get("parent_metadata"),
                "db_parent_metadata": (native_metadata_row(Session.objects.get(pk=session.parent_session_id))
                                       if session is not None and session.parent_session_id else None),
            })
            self.own_queries.extend(list(connection.queries_log)[start:])
            return original(session_id, *args, **kwargs)

        monkeypatch.setattr(compute, "sync_session_slice", recorded)
        original_read = compute_base._slice_session

        def counted(session_id):
            self.slice_session_reads += 1
            return original_read(session_id)

        monkeypatch.setattr(compute_base, "_slice_session", counted)


def known_tree(tmp_path, provider, kind):
    """A synced root (and child) and the measured session's file with one more line to sync."""
    compute = CodexSessionCompute() if provider == Provider.CODEX else ClaudeCodeSessionCompute()
    root_id, child_id = (ROOT, AGENT_A) if provider == Provider.CODEX else (CLAUDE_ROOT, CLAUDE_CHILD)
    project, _ = Project.objects.get_or_create(id="row-project", defaults={"directory": "/tmp/row"})
    paths = {}
    for session_id, parent_id in ((root_id, None), *(((child_id, root_id),) if kind == "child" else ())):
        paths[session_id] = tmp_path / f"{session_id}.jsonl"
        paths[session_id].touch()
        Session.objects.create(
            id=session_id, project=project, provider=provider, file_path=str(paths[session_id]),
            type=SessionType.SUBAGENT if parent_id else SessionType.SESSION, parent_session_id=parent_id,
            compute_version=compute.compute_version,
        )
    measured = child_id if kind == "child" else root_id
    path = paths[measured]
    *head, last = budget_lines(provider, measured)
    path.write_text("".join(f"{line}\n" for line in head), encoding="utf-8")
    compute.sync_session_slice(measured, path, limits=watcher_module.LiveSyncLimits())
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{last}\n")
    return SimpleNamespace(compute=compute, root_id=root_id, measured=measured, path=path, project=project,
                           lines=len(head) + 1)


def locked_slice(tree, *, is_subagent, parent_session_id=None):
    hooked = []
    token = db_writer._db_write_lock_lease.set(db_writer._LockLease())
    try:
        with CaptureQueriesContext(connection) as captured:
            locked = watcher_module._locked_slice(
                tree.compute, tree.measured, tree.project.id, tree.path, 500, None, None, None, None,
                parent_session_id, is_subagent, lambda session, result: hooked.append(session),
            )
    finally:
        db_writer._db_write_lock_lease.reset(token)
    return locked, hooked, captured.captured_queries


def session_selects(sql):
    return [query for query in sql if query.startswith("SELECT") and 'FROM "core_session"' in query]


# The ``core_session`` SELECTs of one locked one-line slice (the slice and its reads after it), and its
# full-row reads. Before this change (same slices, a subagent's two parent hops counted in): Claude root
# 8 with 3 full rows, Codex root 5 with 3, Claude child 15 with 4, Codex child 11 with 4. Gone: the slice's
# second full read of its row (every slice); for a child, the root's full row (a narrow row now), the
# root's metadata page at the slice start and its second page in the lifecycle save.
SELECT_BUDGETS = {
    (Provider.CLAUDE_CODE, "root"): (7, 2),
    (Provider.CODEX, "root"): (4, 2),
    (Provider.CLAUDE_CODE, "child"): (12, 2),
    (Provider.CODEX, "child"): (8, 2),
}


@pytest.mark.django_db
@pytest.mark.usefixtures("frozen_now")
@pytest.mark.parametrize(("provider", "kind"), list(SELECT_BUDGETS), ids=lambda value: str(value))
def test_a_locked_slice_reads_each_session_row_once(provider, kind, tmp_path, monkeypatch):
    tree = known_tree(tmp_path, provider, kind)
    calls = SliceCall(monkeypatch, tree.compute)
    is_subagent = kind == "child"
    locked, hooked, queries = locked_slice(tree, is_subagent=is_subagent,
                                           parent_session_id=tree.root_id if is_subagent else None)
    sql = [query["sql"] for query in queries if not any(query is own for own in calls.own_queries)]
    assert locked.result is not None and locked.read_error is None
    assert SessionItem.objects.filter(session_id=tree.measured).count() == tree.lines
    selects = session_selects(sql)
    full_rows = [query for query in selects if FULL_ROW_COLUMN in query]
    assert (len(selects), len(full_rows)) == SELECT_BUDGETS[(provider, kind)], "\n".join(q[:200] for q in selects)
    # The full rows: the session under the lease and its refresh after the slice. Never the parent's.
    assert all(f"'{tree.measured}'" in query for query in full_rows), full_rows
    # B: the slice got a copy of the row read under the lease, with the values a read would give.
    assert calls.slice_session_reads == 0
    call, = calls.calls
    assert call["session"] is not locked.session and call["session"] is not hooked[0]
    assert call["values"] == call["db_values"]
    # E: the parent's native metadata row, as a read would give it.
    assert call["parent_metadata"] == call["db_parent_metadata"]
    assert (call["parent_metadata"] is not None) == is_subagent
    if is_subagent:
        # D: a narrow parent row, never loaded further when the slice did not change the parent.
        assert locked.parent_root_id == tree.root_id
        assert locked.parent_session.id == tree.root_id
        loaded = {Session._meta.get_field(name).attname for name in PARENT_ROW_FIELDS}
        assert set(locked.parent_session.get_deferred_fields()) == {
            field.attname for field in Session._meta.concrete_fields} - loaded
    else:
        assert locked.parent_session is None


@pytest.mark.django_db
@pytest.mark.usefixtures("frozen_now")
@pytest.mark.parametrize("failure", ["unresolved", "missing"])
def test_a_parent_lookup_failure_returns_before_any_write(failure, tmp_path, monkeypatch):
    tree = known_tree(tmp_path, Provider.CLAUDE_CODE, "child")
    before = Session.objects.get(pk=tree.measured)
    parent_id = "gone" if failure == "unresolved" else tree.root_id
    if failure == "missing":
        # The root resolved, then its row is not found (a deletion between the two reads).
        monkeypatch.setattr(watcher_module, "resolve_flat_parent_id", lambda parent_session_id: "gone-root")
    locked, hooked, queries = locked_slice(tree, is_subagent=True, parent_session_id=parent_id)
    sql = [query["sql"] for query in queries]
    assert locked.parent_failure == failure
    assert (locked.session, locked.result, hooked) == (None, None, [])
    assert locked.parent_root_id == (None if failure == "unresolved" else "gone-root")
    assert sql and all(query.startswith("SELECT") for query in sql), sql
    assert Session.objects.get(pk=tree.measured).last_offset == before.last_offset
    assert SessionItem.objects.filter(session_id=tree.measured).count() == tree.lines - 1


@pytest.mark.django_db
@pytest.mark.usefixtures("frozen_now")
def test_the_creation_path_gets_the_whole_parent_row(tmp_path):
    tree = known_tree(tmp_path, Provider.CLAUDE_CODE, "child")
    Session.objects.filter(pk=tree.measured).delete()
    locked, hooked, queries = locked_slice(tree, is_subagent=True, parent_session_id=tree.root_id)
    sql = [query["sql"] for query in queries]
    assert (locked.session, locked.result, locked.parent_failure) == (None, None, None)
    assert locked.parent_session.get_deferred_fields() == set()
    expected = Session.objects.get(pk=tree.root_id)
    assert {f.attname: getattr(locked.parent_session, f.attname) for f in Session._meta.concrete_fields} == {
        f.attname: getattr(expected, f.attname) for f in Session._meta.concrete_fields}
    assert all(query.startswith("SELECT") for query in sql)


@pytest.mark.django_db
@pytest.mark.parametrize("refresh_parent", [False, True])
def test_the_reads_after_a_slice_load_a_narrow_parent_whole_only_when_asked(refresh_parent):
    root = make_session("root", user_message_count=1, unavailable_reason=None)
    child = make_session("child", type=SessionType.SUBAGENT, parent_session=root)
    SessionItem.objects.create(session=child, line_num=1, content="{}")
    narrow = prepared_first_only(Session, "root", PARENT_ROW_FIELDS)
    Session.objects.filter(pk="root").update(plan_paths=[{"path": "docs/plans/x.md"}], title="Folded")
    project = Project.objects.get(id="row-project")
    _, sql = statements(lambda: watcher_module._read_after_slice(
        child, project, narrow, [1], [], True, {1: "{}"}, refresh_parent=refresh_parent))
    parent_reads = [query for query in sql if 'FROM "core_session"' in query and "'root'" in query]
    # One read of every field when asked, none otherwise: never one read per deferred field.
    assert len(parent_reads) == int(refresh_parent)
    if refresh_parent:
        assert narrow.get_deferred_fields() == set()
        expected = Session.objects.get(pk="root")
        assert {f.attname: getattr(narrow, f.attname) for f in Session._meta.concrete_fields} == {
            f.attname: getattr(expected, f.attname) for f in Session._meta.concrete_fields}
    else:
        assert narrow.get_deferred_fields() != set()


# ---------------------------------------------------------------------------
# O3 through the watcher: hops, deleted files, logs
# ---------------------------------------------------------------------------

PROJECT = "-tmp-row-reads"
SUB_ROOT = "33333333-3333-4333-8333-333333333333"
AGENT = "a3333333333333333"


def claude_subagent_line(kind, second, uuid, parent, content):
    message = {"role": kind, "content": content}
    if kind == "assistant":
        message.update(id=f"msg-{uuid}", model="claude-sonnet-4-5")
    return {"type": kind, "uuid": uuid, "parentUuid": parent, "sessionId": SUB_ROOT, "isSidechain": True,
            "agentId": AGENT, "timestamp": f"2026-10-04T12:00:{second:02d}Z", "message": message, "cwd": "/tmp/r"}


@pytest.fixture
def subagent(provider_home, monkeypatch):
    monkeypatch.setattr(search, "is_initialized", lambda: False)
    watcher = ClaudeCodeSessionsWatcher()
    project = Project.objects.create(id=PROJECT, directory="/tmp/r")
    root = Session.objects.create(id=SUB_ROOT, project=project, provider=Provider.CLAUDE_CODE,
                                  file_path=f"{SUB_ROOT}.jsonl", user_message_count=1)
    Session.objects.create(id=AGENT, project=project, provider=Provider.CLAUDE_CODE, type=SessionType.SUBAGENT,
                           parent_session=root, file_path=f"{PROJECT}/{SUB_ROOT}/subagents/agent-{AGENT}.jsonl",
                           compute_version=watcher.get_compute().compute_version)
    path = provider_home.claude / "projects" / PROJECT / SUB_ROOT / "subagents" / f"agent-{AGENT}.jsonl"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"".join(orjson.dumps(line) + b"\n" for line in (
        claude_subagent_line("user", 0, "u1", None, "Look around"),
        claude_subagent_line("assistant", 1, "a1", "u1", [{"type": "text", "text": "Looking"}]),
    )))
    parsed = asyncio.run(watcher.parse_session_file(path))
    assert parsed is not None and parsed.type == SessionType.SUBAGENT
    return SimpleNamespace(watcher=watcher, path=path, parsed=parsed)


def run_change(monkeypatch, subagent, change_type, sent):
    hops = Hops(monkeypatch)

    async def group_send(group, envelope):
        sent.append(envelope["data"])

    async def scenario():
        hops.active = True
        try:
            return await subagent.watcher.sync_and_broadcast(
                subagent.path, subagent.parsed, change_type,
                SimpleNamespace(group_send=AsyncMock(side_effect=group_send)))
        finally:
            hops.active = False

    return asyncio.run(scenario()), hops


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("compute_executor_started")
def test_a_known_subagent_s_slice_takes_one_worker_hop_and_no_shared_thread_hop(subagent, monkeypatch):
    sent = []
    result, hops = run_change(monkeypatch, subagent, Change.modified, sent)
    assert hops.compute == ["_locked_slice"]
    assert hops.thread_sensitive == []
    assert result.disposition == "drained"
    assert subagent.parsed.parent_session_id == SUB_ROOT
    assert SessionItem.objects.filter(session_id=AGENT).count() == 2
    assert [message["type"] for message in sent] == ["session_updated", "session_items_added", "project_updated"]
    assert sent[1]["parent_session_id"] == SUB_ROOT


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("compute_executor_started")
def test_a_deleted_subagent_file_keeps_its_parent_hops(subagent, monkeypatch):
    sent = []
    result, hops = run_change(monkeypatch, subagent, Change.deleted, sent)
    assert result.disposition == "drained"
    assert hops.compute == []
    assert hops.thread_sensitive[:3] == ["resolve_flat_parent_id", "get_session_by_id", "get_session_by_id"]
    assert Session.objects.get(pk=AGENT).stale
    assert [message["type"] for message in sent] == ["session_updated", "project_updated"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("compute_executor_started")
@pytest.mark.parametrize("change_type", [Change.modified, Change.deleted], ids=["slice", "deleted"])
@pytest.mark.parametrize("failure", ["unresolved", "missing"])
def test_a_parent_failure_skips_the_subagent_with_its_log(subagent, monkeypatch, change_type, failure):
    if failure == "unresolved":
        Session.objects.filter(pk=SUB_ROOT).update(type=SessionType.SUBAGENT)  # no proven root
    else:
        monkeypatch.setattr(watcher_module, "resolve_flat_parent_id", lambda parent_session_id: "gone-root")
    sent = []
    # The logger itself, not ``caplog``: other tests can change the logging configuration.
    logged = []
    monkeypatch.setattr(watcher_module.logger, "debug", lambda message, *args: logged.append(message % args))
    result, hops = run_change(monkeypatch, subagent, change_type, sent)
    assert result.disposition == "failed"
    assert sent == []
    if failure == "unresolved":
        assert subagent.parsed.parent_session_id == SUB_ROOT
        assert logged == [f"Skipping subagent {AGENT}: unresolved root ancestry"]
    else:
        assert subagent.parsed.parent_session_id == "gone-root"
        assert logged == [f"Skipping subagent {AGENT}: parent session gone-root not found"]
    assert SessionItem.objects.filter(session_id=AGENT).count() == 0
    assert not Session.objects.get(pk=AGENT).stale
    assert hops.compute == (["_locked_slice"] if change_type == Change.modified else [])


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("frozen_now")
@pytest.mark.frozen_now_at(datetime(2026, 10, 5, 12, tzinfo=UTC))
@pytest.mark.parametrize("case", ["plan-doc", "title"])
def test_the_parent_frame_carries_the_whole_parent_row(provider_home, tmp_path, monkeypatch, case):
    from twicc.core.serializers import serialize_session
    from tests.test_watcher_parent_frame import ROOT as FRAME_ROOT
    from tests.test_watcher_parent_frame import frames, run_claude_subagent_slice

    _, sent = run_claude_subagent_slice(provider_home, tmp_path, monkeypatch, case, known=True)
    root_frame, = frames(sent, "session_updated", FRAME_ROOT)
    assert root_frame["session"] == serialize_session(Session.objects.get(id=FRAME_ROOT))


# ---------------------------------------------------------------------------
# E: ``save_lifecycle`` walks the new ancestry over the rows it read before the save
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_a_lifecycle_save_still_reads_a_new_parent():
    """A row read before the save serves an unchanged ancestor; a new parent is read."""
    from twicc.core.content_storage.lifecycle import save_lifecycle
    from twicc.core.content_storage.state import native_root_ids

    recent = {"created_at": timezone.now() - timedelta(days=1)}
    r1 = make_session("r1", storage_incarnation="r1", content_storage_version=1, content_state_epoch=4,
                      plaintext_verified_epoch=4, **recent)
    r2 = make_session("r2", storage_incarnation="r2", content_storage_version=1, content_state_epoch=4,
                      plaintext_verified_epoch=4, **recent)
    child = make_session("child", type=SessionType.SUBAGENT, parent_session=r1, storage_incarnation="c",
                         content_storage_version=1, **recent)
    child.parent_session = r2
    _, sql = statements(lambda: save_lifecycle(child, update_fields=["parent_session"]))
    assert native_root_ids(["child"]) == {"child": "r2"}
    assert any("'r2'" in query and query.startswith("SELECT") for query in sql), sql
    # Both roots were fenced; the old root's certificate was carried, the new root's was not captured.
    assert Session.objects.values_list("content_state_epoch", "plaintext_verified_epoch").get(pk="r1") == (5, 5)
    assert Session.objects.values_list("content_state_epoch", "plaintext_verified_epoch").get(pk="r2") == (5, 4)


def test_parent_row_fields_cover_what_the_slice_reads_of_its_parent():
    from twicc.core.content_storage.state import NATIVE_METADATA_FIELDS

    assert set(NATIVE_METADATA_FIELDS) | {"unavailable_reason", "hidden"} == set(PARENT_ROW_FIELDS)
