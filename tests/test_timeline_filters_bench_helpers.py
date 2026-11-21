"""Fast tests of the timeline bench's database file handling (``tests/test_timeline_filters_bench.py``).

The bench itself is opt-in and slow; these tests are not. No test here runs a real ``migrate``: ``fast_schema`` copies
the already-migrated in-memory test database instead, and ``tiny_generate`` writes 5 rows instead of a million.
"""

import sqlite3
import urllib.parse
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection

import tests.test_timeline_filters_bench as bench
from twicc.core.models import Project, Session, TimelineEvent, TimelineKind, TimelinePrecision

pytestmark = pytest.mark.django_db(transaction=True)

_T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _facts(**overrides):
    """A hand-made ``Generated``: the provider counter has a ``None`` key, as the real one."""
    values = {
        "rows": 5,
        "author_counts": Counter({"session_agent": 5}),
        "expected_peer_authors": Counter(),
        "provider_counts": Counter({"claude_code": 4, None: 1}),
        "session_counts": Counter({"bt0": 3, "bt1": 2}),
        "problems": 0,
        "session_project": [0, 1],
        "session_hidden": [False, False],
    }
    return bench.Generated(**{**values, **overrides})


def _meta_rows(path):
    """The rows of ``bench_meta`` in the file at ``path``, read without writing to it."""
    reader = sqlite3.connect(f"file:{urllib.parse.quote(str(path))}?mode=ro", uri=True)
    try:
        return reader.execute("SELECT key, facts FROM bench_meta").fetchall()
    finally:
        reader.close()


def _sidecars(path):
    """The files the build may leave next to ``path``: the temporary build file and the WAL files."""
    return [
        sidecar for sidecar in (path.with_name(path.name + suffix) for suffix in (".building", "-wal", "-shm"))
        if sidecar.exists()
    ]


@pytest.fixture(scope="module")
def schema_template(django_db_setup, tmp_path_factory, django_db_blocker):
    """A copy of the migrated in-memory test database, without the rows the bench generates."""
    template = tmp_path_factory.mktemp("bench-schema") / "template.sqlite3"
    with django_db_blocker.unblock():
        connection.ensure_connection()
        target = sqlite3.connect(template)
        try:
            connection.connection.backup(target)
            with target:
                for table in ("core_timelineevent", "core_session", "core_project"):
                    target.execute(f"DELETE FROM {table}")
        finally:
            target.close()
    return template


@pytest.fixture
def fast_schema(monkeypatch, schema_template):
    """``_migrate_schema`` copies the template into the current default connection, in WAL mode as a real build."""

    def migrate_from_template():
        source = sqlite3.connect(schema_template)
        try:
            source.backup(connection.connection)
        finally:
            source.close()
        with connection.cursor() as cursor:
            cursor.execute("PRAGMA journal_mode=WAL")

    monkeypatch.setattr(bench, "_migrate_schema", migrate_from_template)


@pytest.fixture
def tiny_generate(monkeypatch):
    """``_generate`` writes 2 projects, 2 sessions and 5 events, and returns their facts."""

    def generate():
        projects = [Project.objects.create(id=f"-bench-t{index}", directory=f"/tmp/bench-t{index}")
                    for index in range(2)]
        for index, project in enumerate(projects):
            Session.objects.create(id=f"bt{index}", file_path=f"bt{index}.jsonl", project=project,
                                   provider="claude_code", mtime=float(index))
        TimelineEvent.objects.bulk_create([
            TimelineEvent(session_id=f"bt{0 if index < 3 else 1}", project=projects[0 if index < 3 else 1],
                          kind=TimelineKind.TURN_STARTED, precision=TimelinePrecision.EXACT, actor="agent",
                          provider=None if index == 4 else "claude_code", occurred_at=_T0 + timedelta(minutes=index))
            for index in range(5)
        ])
        return _facts()

    monkeypatch.setattr(bench, "_generate", generate)


def test_the_facts_codec_round_trips_a_none_key():
    facts = _facts()
    assert None in facts.provider_counts
    assert bench._facts_from_json(bench._facts_to_json(facts)) == facts


def test_the_bench_key_changes_with_each_input(monkeypatch):
    base = bench._bench_key()
    assert bench._bench_key() == base
    changes = {
        "GENERATOR_VERSION": bench.GENERATOR_VERSION + "-other",
        "SEED": bench.SEED + 1,
        "ROWS": bench.ROWS + 1,
        "HOSTILE": not bench.HOSTILE,
        "KIND_SHARES": {**bench.KIND_SHARES, TimelineKind.TURN_STARTED: 17.4, TimelineKind.TURN_ENDED: 17.6},
        "NULL_PROVIDER_SHARE": bench.NULL_PROVIDER_SHARE * 2,
        "PROBLEM_REASONS": bench.PROBLEM_REASONS | {"bench_other_reason"},
        "FAMILIES": {**bench.FAMILIES, "twicc": (*bench.FAMILIES["twicc"], TimelineKind.TURN_STARTED)},
        "_USER_VIAS": (*bench._USER_VIAS, "bench_other_via"),
        "_AGENT_TOOL_VIAS": tuple(reversed(bench._AGENT_TOOL_VIAS)),  # same values, another draw order
    }
    for name, value in changes.items():
        with monkeypatch.context() as patch:
            patch.setattr(bench, name, value)
            assert bench._bench_key() != base, name
    with monkeypatch.context() as patch:
        patch.setattr(bench, "_latest_core_migration", lambda: "9999_another_migration")
        assert bench._bench_key() != base, "_latest_core_migration"


def test_a_file_is_built_reused_and_rebuilt(tmp_path, fast_schema, tiny_generate, monkeypatch):
    path = tmp_path / "b.sqlite3"
    memory_name = connection.settings_dict["NAME"]

    built = bench._prepare_database(path, disk=True)
    assert built == bench.PreparedDatabase(_facts(), path, False)
    assert _sidecars(path) == []
    assert len(_meta_rows(path)) == 1

    reused = bench._prepare_database(path, disk=True)
    assert reused == bench.PreparedDatabase(built.facts, path, True)

    monkeypatch.setattr(bench, "SEED", bench.SEED + 1)
    rebuilt = bench._prepare_database(path, disk=True)
    assert rebuilt.reused is False
    assert [key for key, _ in _meta_rows(path)] == [bench._bench_key()]

    # The default connection is back on the in-memory test database, which the disk mode never filled.
    assert connection.settings_dict["NAME"] == memory_name
    assert connection.is_in_memory_db()
    assert TimelineEvent.objects.count() == 0


def test_a_foreign_file_is_refused(tmp_path):
    empty = tmp_path / "empty.sqlite3"
    empty.write_bytes(b"")
    plain = tmp_path / "plain.sqlite3"
    writer = sqlite3.connect(plain)
    with writer:
        writer.execute("CREATE TABLE notes (body TEXT)")
        writer.execute("INSERT INTO notes VALUES ('keep me')")
    writer.close()

    for path in (empty, plain):
        before = path.read_bytes()
        with pytest.raises(pytest.fail.Exception, match="is not a bench database"):
            bench._prepare_database(path, disk=False)
        assert path.read_bytes() == before


def test_a_stale_building_file_is_replaced(tmp_path, fast_schema, tiny_generate):
    path = tmp_path / "b.sqlite3"
    path.with_name(path.name + ".building").write_bytes(b"an interrupted build")

    prepared = bench._prepare_database(path, disk=True)

    assert prepared.reused is False
    assert len(_meta_rows(path)) == 1
    assert not path.with_name(path.name + ".building").exists()


def test_the_memory_copy_holds_the_rows_and_no_wal_flag(tmp_path, fast_schema, tiny_generate):
    path = tmp_path / "b.sqlite3"

    prepared = bench._prepare_database(path, disk=False)

    assert prepared == bench.PreparedDatabase(_facts(), path, False)
    assert TimelineEvent.objects.count() == 5
    assert "bench_meta" not in connection.introspection.table_names()
    copy_path = tmp_path / "copy.sqlite3"
    copy = sqlite3.connect(copy_path)
    connection.connection.backup(copy)
    copy.close()
    # A fresh connection reads the journal mode from the file header, as a later test's copy would.
    reader = sqlite3.connect(copy_path)
    try:
        assert reader.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    finally:
        reader.close()


def test_disk_without_a_file_fails():
    with pytest.raises(pytest.fail.Exception, match="requires TWICC_TIMELINE_BENCH_DB"):
        bench._prepare_database(None, disk=True)
