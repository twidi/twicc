"""The per-batch cost of the statistics consumer.

A live batch of a large tree recalculated every member and every day it touched with Django QuerySets
built again on each call: about 20 ms of CPU for the tree costs (the 266-member tree of the owner's
database) and 2 x 10 ms for the daily rows, at each cost-changing slice group.

- The golden test replays multi-batch sequences (a full first pass, live slices, a subagent spawn, a
  cost correction, a deletion, a visibility flip, a deleted queued root, the UTC midnight boundary,
  a batch with no cost change) and compares, after each batch, everything the batch published and
  notified, then the final database values. The records in ``tests/fixtures/statistics_batch_cost.json``
  were recorded with the code before this change. One consumer runs every batch, as in production:
  the live batches name their changed sessions and take their day costs from its cost cache
  (``statistics_prepare.CostPartials``), recorded before that cache existed. Recorded again with the tree
  cache (``statistics_prepare.TreeCache``): a kept tree sums again only the members a batch names, so the
  ``message_only`` step (a user message, no cost change) no longer writes the unchanged own cost of
  ``agent-c``; the next full read of its tree (``workflow_runs``) does. Every cost is the same.
- The budget test pins the statements and the QuerySet compilations of one live batch of a large tree.

Regenerate the fixture after an intended change with ``TWICC_UPDATE_FIXTURES=1``.
"""

from __future__ import annotations

import asyncio
import os
import sys
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import orjson
import pytest
from django.db import connections, transaction
from django.db.models.sql.query import Query

from twicc.core.models import (
    AgentLink, DailyActivity, Project, Session, SessionItem, StatisticsQueueEntry, WeeklyActivity, Workflow,
)
from twicc.providers.contribution_revisions import DailyKey

from tests.row_snapshots import built_once
from tests.statistics_threads import admitted, keep_reader_threads

pytestmark = pytest.mark.django_db(transaction=True)

FIXTURE = Path(__file__).parent / "fixtures" / "statistics_batch_cost.json"
DAY = date(2026, 10, 14)  # A Wednesday: its week starts on 2026-10-12.
BULK = 70  # More members than a cached prepared list length (64).


def at(days: int, hour: int, minute: int = 0, second: int = 0, micro: int = 0) -> datetime:
    return datetime.combine(DAY + timedelta(days=days), datetime.min.time(), tzinfo=UTC).replace(
        hour=hour, minute=minute, second=second, microsecond=micro)


# ---------------------------------------------------------------------------
# Source data
# ---------------------------------------------------------------------------


class Source:
    """Sessions and items written as the producers write them, with one queue entry per change."""

    def __init__(self):
        self.lines: dict[str, int] = {}
        self.mtime = 1_000.0
        self.projects = {pid: Project.objects.create(id=pid) for pid in ("proj-a", "proj-b")}
        self._bulk: dict[type, list] | None = None

    @contextmanager
    def bulk(self):
        """Write the sessions, links and items of the block at its end: the same rows, in the same order per
        table, in a few statements and one transaction instead of one statement and one commit per row."""
        self._bulk = {Session: [], AgentLink: [], SessionItem: []}
        try:
            with transaction.atomic():
                yield
                for model, rows in self._bulk.items():
                    model.objects.bulk_create(rows)
        finally:
            self._bulk = None

    def _write(self, row):
        if self._bulk is None:
            row.save(force_insert=True)
        else:
            self._bulk[type(row)].append(row)

    def session(self, sid, *, project="proj-a", provider="claude_code", parent=None, launcher=None,
                created=None, messages=0, hidden=False):
        self.mtime += 7.0 if len(self.lines) % 3 else -3.0  # Not in id order.
        self._write(Session(
            id=sid, project=self.projects[project], provider=provider, file_path=f"/test/{sid}",
            parent_session_id=parent, type="subagent" if parent else "session", storage_incarnation=f"inc-{sid}",
            created_at=created, user_message_count=messages, hidden=hidden, mtime=self.mtime,
            last_updated_at=at(0, 1),
        ))
        if launcher is not None:
            self._write(AgentLink(session_id=launcher, agent_id=sid, tool_use_line_num=1, tool_use_id=f"t-{sid}"))
        self.lines[sid] = 0

    def item(self, sid, moment, cost=None, kind="assistant_message"):
        self.lines[sid] += 1
        self._write(SessionItem(session_id=sid, line_num=self.lines[sid], content="", kind=kind,
                                cost=None if cost is None else Decimal(cost), timestamp=moment))

    def touch(self, sid, seconds):
        Session.objects.filter(pk=sid).update(last_updated_at=at(0, 2) + timedelta(seconds=seconds))

    @staticmethod
    def enqueue(*roots, keys=None, forced=()):
        from twicc.providers.statistics_queue import append_roots

        with transaction.atomic():
            append_roots(roots, force_cost_session_ids=forced, daily_keys=keys)


def day_keys(project, provider, *days, sessions=()):
    """The keys of ``days``, each with the sessions whose cost items changed (as a live slice queues them)."""
    return {DailyKey(p, provider, DAY + timedelta(days=d)): frozenset(sessions) for d in days for p in (project, None)}


def build_trees(source: Source) -> None:
    """Root ``root`` (74 members, nested launchers, unlinked members, a workflow), ``other`` in another
    project of the same provider, ``codex-root`` on another provider."""
    source.session("root", created=at(0, 8), messages=2)
    source.item("root", at(0, 8), kind="user_message")
    source.item("root", at(0, 8, 1), "0.125")
    source.item("root", at(0, 23, 30), "0.333333")  # 01:30 the next day in Paris: still the UTC day.
    source.item("root", at(0, 23, 59, 59, 999_999), "1.000001")
    source.item("root", at(1, 0), "2.5")  # Midnight UTC: the next day.
    source.item("root", at(1, 0, 0, 1), kind="user_message")
    source.session("agent-a", parent="root", launcher="root", created=at(0, 9))
    source.item("agent-a", at(0, 9), "0.75")
    source.item("agent-a", at(0, 9, 5), None)
    source.session("agent-b", parent="root", launcher="agent-a", created=at(0, 10))
    source.item("agent-b", at(0, 10), "0.000001")
    source.session("loose", parent="root", created=at(0, 11))  # No launcher link: attaches to the root.
    source.item("loose", at(0, 11), "4.2")
    source.session("silent", parent="root", launcher="agent-a")  # No cost at all.
    source.item("silent", at(0, 12))
    source.session("wf_1:worker", parent="root", launcher="agent-b", created=at(0, 13))
    source.item("wf_1:worker", at(0, 13), "0.5")
    Workflow.objects.create(session_id="root", run_id="wf_1", raw_json="{}")
    for index in range(BULK):
        sid = f"bulk-{index:02}"
        source.session(sid, parent="root", launcher="agent-a" if index % 2 else None, created=at(0, 14))
        source.item(sid, at(0, 14, index // 60, index % 60), f"0.0{index:02}1")
    source.session("other", project="proj-b", created=at(0, 15), messages=1)
    source.item("other", at(0, 15), kind="user_message")
    source.item("other", at(0, 15, 1), "3")
    source.session("codex-root", provider="codex", created=at(0, 16), messages=1)
    source.item("codex-root", at(0, 16), kind="user_message")
    source.item("codex-root", at(0, 16, 1), "1.5")


def trees_source() -> Source:
    """A source that holds the trees of :func:`build_trees`.

    The rows are built for the first test and copied back for the next ones (``built_once``): every replay
    starts from the same trees.
    """
    def build():
        source = Source()
        with source.bulk():
            build_trees(source)
        return tuple(source.lines.items()), source.mtime

    lines, mtime = built_once("statistics_batch_cost.build_trees", build)
    source = Source.__new__(Source)
    source.lines, source.mtime, source._bulk = dict(lines), mtime, None
    source.projects = {project.id: project for project in Project.objects.all()}
    return source


def full_pass(source: Source) -> None:
    """The first batch reads every tree of :func:`trees_source` in full."""
    source.enqueue("root", "other", "codex-root")


def live_slice(source: Source) -> None:
    source.item("agent-b", at(1, 10), "0.25")
    source.touch("agent-b", 1)
    source.enqueue("root", keys=day_keys("proj-a", "claude_code", 1, sessions=["agent-b"]))


def two_roots_two_projects(source: Source) -> None:
    source.item("root", at(1, 11), "0.01")
    source.touch("root", 2)
    source.item("other", at(1, 11, 30), "0.02")
    source.touch("other", 2)
    source.enqueue("root", keys=day_keys("proj-a", "claude_code", 1, sessions=["root"]))
    source.enqueue("other", keys=day_keys("proj-b", "claude_code", 1, sessions=["other"]))


def subagent_spawn(source: Source) -> None:
    source.session("agent-c", parent="root", launcher="agent-b", created=at(1, 12), messages=1)
    source.item("agent-c", at(1, 12), kind="user_message")
    source.item("agent-c", at(1, 12, 1), "0.4")
    source.touch("agent-c", 3)
    source.enqueue("root", keys=day_keys("proj-a", "claude_code", 1, sessions=["agent-c"]))


def cost_correction(source: Source) -> None:
    """A background recalculation changes an old item's cost and forces its own-cost sum."""
    SessionItem.objects.filter(session_id="agent-a", line_num=1).update(cost=Decimal("0.7"))
    source.enqueue("root", forced=["agent-a"])


def deletion(source: Source) -> None:
    Session.objects.filter(pk="loose").delete()
    source.enqueue("root")


def visibility_flip(source: Source) -> None:
    Session.objects.filter(pk="other").update(hidden=True)
    source.enqueue("other")


def deleted_queued_root(source: Source) -> None:
    source.enqueue("codex-root")
    Session.objects.filter(pk="codex-root").delete()
    source.item("bulk-03", at(1, 13), "0.003")
    source.touch("bulk-03", 4)
    source.enqueue("root", keys=day_keys("proj-a", "claude_code", 1, sessions=["bulk-03"]))


def midnight(source: Source) -> None:
    source.item("agent-c", at(1, 23, 59, 59, 999_999), "0.1")
    source.item("agent-c", at(2, 0), "0.2")
    source.touch("agent-c", 5)
    source.enqueue("root", keys=day_keys("proj-a", "claude_code", 1, 2, sessions=["agent-c"]))


def message_only(source: Source) -> None:
    source.item("agent-c", at(2, 1), kind="user_message")
    source.touch("agent-c", 6)
    source.enqueue("root", keys=day_keys("proj-a", "claude_code", 2))


def nothing_changed(source: Source) -> None:
    source.enqueue("root", keys=day_keys("proj-a", "claude_code", 2))


def workflow_runs(source: Source) -> None:
    """A second run with nested agents, phases and an agent outside the envelope; its sessions found by prefix."""
    envelope = {"workflowProgress": [
        {"type": "workflow_agent", "agentId": "lead", "phaseIndex": 1},
        {"type": "workflow_agent", "agentId": "helper", "phaseIndex": 2},
        {"type": "workflow_agent", "agentId": "lead", "phaseIndex": 3},
    ]}
    Workflow.objects.create(session_id="root", run_id="wf_2", raw_json=orjson.dumps(envelope).decode())
    source.session("wf_2:lead", parent="root", launcher="agent-a", created=at(2, 3))
    source.item("wf_2:lead", at(2, 3), "0.6")
    source.session("plain-step", parent="root", launcher="wf_2:lead", created=at(2, 3))
    source.item("plain-step", at(2, 3, 1), "0.07")
    source.session("wf_2:helper", parent="root", launcher="plain-step", created=at(2, 3))
    source.item("wf_2:helper", at(2, 3, 2), "0.008")
    source.session("wf_2:stray", parent="root", created=at(2, 3))
    source.item("wf_2:stray", at(2, 3, 3), "0.0009")
    source.touch("wf_2:helper", 7)
    source.enqueue("root", keys=day_keys("proj-a", "claude_code", 2,
                                         sessions=["wf_2:lead", "plain-step", "wf_2:helper", "wf_2:stray"]))


def capitalized_session(source: Source) -> None:
    """A session id with capitals: ``startswith`` (a LIKE, case-insensitive on SQLite) also counts it in ``wf_2``."""
    source.session("WF_2:Shadow", project="proj-b", created=at(2, 4), messages=1)
    source.item("WF_2:Shadow", at(2, 4), kind="user_message")
    source.item("WF_2:Shadow", at(2, 4, 1), "5")
    source.enqueue("WF_2:Shadow", keys=day_keys("proj-b", "claude_code", 2, sessions=["WF_2:Shadow"]))


def workflows_after_capitals(source: Source) -> None:
    source.item("wf_2:lead", at(2, 5), "0.01")
    source.touch("wf_2:lead", 8)
    source.enqueue("root", keys=day_keys("proj-a", "claude_code", 2, sessions=["wf_2:lead"]))


STEPS = (full_pass, live_slice, two_roots_two_projects, subagent_spawn, cost_correction, deletion,
         visibility_flip, deleted_queued_root, midnight, message_only, nothing_changed, workflow_runs,
         capitalized_session, workflows_after_capitals)


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------


def text(value):
    return None if value is None else str(value)


def key_record(key):
    return [key.project_id, key.provider, key.day.isoformat()]


class Recorder:
    """The real consumer, its publications and notifications recorded as short lists."""

    def __init__(self, monkeypatch, today=None):
        from twicc.providers import db_writer, statistics_publication as publication

        self.batches: list[dict] = []
        publish_tree_costs, publish_derived = publication.publish_tree_costs, publication.publish_derived

        async def tree_costs(prepared, *, dailies=()):
            self.batches[-1]["tree"] = {
                "own": [[row.session_id, text(row.observed_at), text(row.self_cost), row.storage_incarnation]
                        for row in prepared.own_updates],
                "costs": [[row.session_id, text(row.self_cost), text(row.subagents_cost), text(row.total_cost),
                           row.storage_incarnation] for row in prepared.session_costs],
                "projects": list(prepared.project_ids),
                "workflows": len(prepared.workflow_ids),
                "dailies": [[*key_record(key), values.user_message_count, values.session_count, text(values.cost)]
                            for key, values in dailies],
            }
            await publish_tree_costs(prepared, dailies=dailies)

        async def derived(*, projects=(), workflows=(), weeklies=()):
            self.batches[-1]["derived"] = {
                "projects": [[pid, text(value)] for pid, value in projects],
                "workflows": [[text(cost), phases] for _, cost, phases in workflows],
                "weeklies": [[*key_record(key), values.user_message_count, values.session_count, text(values.cost)]
                             for key, values in weeklies],
            }
            await publish_derived(projects=projects, workflows=workflows, weeklies=weeklies)

        async def notify(root_ids, project_ids, owner_ids, sessions=(), activity_project_ids=()):
            self.batches[-1]["notified"] = {
                "roots": list(root_ids), "projects": list(project_ids), "owners": list(owner_ids),
                "sessions": [dict(row) for row in sessions], "activity": list(activity_project_ids),
            }

        monkeypatch.setattr(db_writer, "publish_statistics_sync", admitted)
        monkeypatch.setattr(publication, "publish_tree_costs", tree_costs)
        monkeypatch.setattr(publication, "publish_derived", derived)
        monkeypatch.setattr(publication, "notify_statistics_published", notify)
        keep_reader_threads(monkeypatch)
        from twicc.providers.statistics_runtime import StatisticsConsumer

        self.consumer = StatisticsConsumer()
        if today is not None:
            from twicc.providers.statistics_prepare import CostPartials

            self.consumer.cost_partials = CostPartials(today=lambda: today)

    def run(self):
        from twicc.providers.statistics_queue import capture_queue

        batch = capture_queue()
        assert batch is not None
        self.batches.append({})

        async def scenario():
            await self.consumer.run_batch(batch)

        asyncio.run(scenario())
        assert not StatisticsQueueEntry.objects.exists()

    def close(self):
        async def close():
            await self.consumer.close()

        asyncio.run(close())


def database_state() -> dict:
    return {
        "sessions": [[sid, text(own), text(sub), text(total), text(marker)]
                     for sid, own, sub, total, marker in Session.objects.order_by("id").values_list(
                         "id", "self_cost", "subagents_cost", "total_cost", "items_cost_computed_through_at")],
        "daily": [[pid, provider, day.isoformat(), messages, count, text(cost)]
                  for pid, provider, day, messages, count, cost in DailyActivity.objects.order_by(
                      "provider", "date", "project_id").values_list(
                      "project_id", "provider", "date", "user_message_count", "session_count", "cost")],
        "weekly": [[pid, provider, day.isoformat(), messages, count, text(cost)]
                   for pid, provider, day, messages, count, cost in WeeklyActivity.objects.order_by(
                       "provider", "date", "project_id").values_list(
                       "project_id", "provider", "date", "user_message_count", "session_count", "cost")],
        "projects": [[pid, text(cost)] for pid, cost in Project.objects.order_by("id").values_list("id", "total_cost")],
        "workflows": [[run, text(cost), phases] for run, cost, phases in Workflow.objects.order_by("run_id").values_list(
            "run_id", "cost", "phases_cost")],
    }


# The live UTC day of the consumer: the real one (every source day is in the past), or each source day. A changed
# member's own cost is its cost outside the live day plus its items of the live day (``OwnCostBases``): the same
# values. With a source day live, a base read with a cost and dropped later sums its session again (one more own
# update, of the same value): the own updates recorded stay among the batch's ones.
@pytest.mark.parametrize("today", [None, DAY, DAY + timedelta(days=1), DAY + timedelta(days=2)])
def test_statistics_batches_match_golden_record(monkeypatch, today):
    source = trees_source()
    recorder = Recorder(monkeypatch, today)
    steps = {}
    try:
        for step in STEPS:
            step(source)
            recorder.run()
            steps[step.__name__] = recorder.batches[-1]
    finally:
        recorder.close()
    rendered = orjson.loads(orjson.dumps({"batches": steps, "final": database_state()}))
    if os.environ.get("TWICC_UPDATE_FIXTURES") == "1" and today is None:
        FIXTURE.write_bytes(orjson.dumps(rendered, option=orjson.OPT_INDENT_2 | orjson.OPT_SORT_KEYS) + b"\n")
    expected = orjson.loads(FIXTURE.read_bytes())
    assert sorted(rendered["batches"]) == sorted(expected["batches"])
    for step in STEPS:
        got, want = rendered["batches"][step.__name__], expected["batches"][step.__name__]
        name = step.__name__
        for part in sorted(want):
            if today is not None and part == "tree":
                own, wanted = got[part]["own"], want[part]["own"]
                assert [row for row in own if row in wanted] == wanted, f"{name}: own updates changed"
                assert {**got[part], "own": wanted} == want[part], f"{name}: {part} changed"
                continue
            assert got.get(part) == want[part], f"{name}: {part} changed"
    for part in sorted(expected["final"]):
        assert rendered["final"][part] == expected["final"][part], f"final {part} changed"


# ---------------------------------------------------------------------------
# One live batch of a large tree: its budget
# ---------------------------------------------------------------------------


class BatchCost:
    """QuerySet compilations and statements of every thread (the reader and the writer run apart)."""

    def __init__(self, monkeypatch):
        from django.db.backends import utils

        self.compilations = 0
        self.statements: list[str] = []
        self.sites: list[str] = []
        self.counting = False
        compiler = Query.get_compiler
        execute, executemany = utils.CursorWrapper.execute, utils.CursorWrapper.executemany

        def get_compiler(query, *args, **kwargs):
            if self.counting:
                self.compilations += 1
                frame = sys._getframe(1)
                while frame is not None and ("/twicc/" not in frame.f_code.co_filename
                                             or frame.f_code.co_filename.endswith("prepared_queries.py")):
                    frame = frame.f_back
                if frame is not None:
                    self.sites.append(f"{Path(frame.f_code.co_filename).name}:{frame.f_lineno}")
            return compiler(query, *args, **kwargs)

        def counted(original):
            def run(cursor, sql, *args, **kwargs):
                if self.counting:
                    self.statements.append(sql)
                return original(cursor, sql, *args, **kwargs)
            return run

        monkeypatch.setattr(Query, "get_compiler", get_compiler)
        monkeypatch.setattr(utils.CursorWrapper, "execute", counted(execute))
        monkeypatch.setattr(utils.CursorWrapper, "executemany", counted(executemany))


def large_tree(source: Source, members: int) -> None:
    source.session("big", created=at(0, 8), messages=1)
    source.item("big", at(0, 8), kind="user_message")
    source.item("big", at(0, 8, 1), "0.5")
    for index in range(members - 1):
        sid = f"agent-{index:03}"
        source.session(sid, parent="big", launcher="big" if index % 3 else None, created=at(0, 9))
        source.item(sid, at(0, 9, index // 60, index % 60), "0.01")


# Exact counts of one live batch of a 130-member tree, after two live batches on the same consumer (as in
# production: the reader thread and the writer thread compile each prepared shape once). Pinned with ``==``.
# Before (HEAD, same test): 50 statements and 32 compilations, then 31 and 1 before the tree cache. The one
# compilation left: the queue acknowledgement (a delete).
BATCH_BUDGET = (28, 1)


def test_live_batch_of_a_large_tree_budget(monkeypatch):
    from twicc.providers import db_writer
    from twicc.providers.statistics_queue import capture_queue
    from twicc.providers.statistics_runtime import StatisticsConsumer

    from concurrent.futures import ThreadPoolExecutor

    source = Source()
    with source.bulk():
        large_tree(source, 130)
    source.enqueue("big")
    writer = ThreadPoolExecutor(max_workers=1)  # As the writer: one thread runs every publication.

    async def admitted(function, *args):
        return await asyncio.get_running_loop().run_in_executor(writer, function, *args)

    async def notify(*args, **kwargs):
        pass

    from twicc.providers import statistics_publication as publication

    monkeypatch.setattr(db_writer, "publish_statistics_sync", admitted)
    monkeypatch.setattr(publication, "notify_statistics_published", notify)
    cost = BatchCost(monkeypatch)

    async def scenario():
        from twicc.providers.statistics_prepare import CostPartials

        consumer = StatisticsConsumer()
        consumer.cost_partials = CostPartials(today=lambda: DAY)  # The live slices' day is the live UTC day.
        try:
            await consumer.run_batch(await asyncio.to_thread(capture_queue))

            def live_slice(seconds):
                # One live slice of a subagent: a new costed item, its update time moved, its day's keys.
                source.item("agent-007", at(0, 20, seconds), "0.125")
                source.touch("agent-007", seconds)
                source.enqueue("big", keys=day_keys("proj-a", "claude_code", 0, sessions=["agent-007"]))
                return capture_queue()

            # A first live batch compiles the shapes of a live batch (the list lengths of one changed session)
            # and reads its day's costs once in full; a second one compiles the re-read of the changed session.
            # The changed session's whole life is read by the full pass: the live batches read its live day only.
            await consumer.run_batch(await asyncio.to_thread(live_slice, 1))
            await consumer.run_batch(await asyncio.to_thread(live_slice, 2))
            batch = await asyncio.to_thread(live_slice, 3)
            cost.counting = True
            try:
                await consumer.run_batch(batch)
            finally:
                cost.counting = False
        finally:
            await consumer.close()
            await asyncio.get_running_loop().run_in_executor(writer, connections.close_all)

    asyncio.run(scenario())
    writer.shutdown()
    assert Session.objects.get(pk="agent-007").total_cost == Decimal("0.385000")
    assert Session.objects.get(pk="big").total_cost == Decimal("2.165000")
    reads = [sql for sql in cost.statements if sql.startswith("SELECT")]
    assert (len(cost.statements), cost.compilations) == BATCH_BUDGET, (cost.sites, "\n".join(cost.statements))
    # The kept tree reads the changed session's row only (``statistics_prepare.TreeCache``): no member list,
    # only the launcher links created since the last batch. The day's costs only for the changed session: no
    # read of every cost item of the day (``statistics_prepare.CostPartials``), no read of the changed
    # session's whole life (``statistics_prepare.OwnCostBases``): its live day, for its own cost and for the
    # day's cost.
    links, = [sql for sql in reads if "core_agentlink" in sql]
    assert '"core_agentlink"."id" >' in links
    assert not any('"parent_session_id" IN' in sql for sql in reads)
    members, = [sql for sql in reads if '"raw_stale"' in sql]
    assert members.endswith('"core_session"."id" IN (%s)')
    assert not any('SUM("core_sessionitem"."cost")' in sql for sql in reads)
    assert sum('SUM("U0"."cost")' in sql and "timestamp" in sql for sql in reads) == 2
