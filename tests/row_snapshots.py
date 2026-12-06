"""Rows that many tests start from, built once and written back.

The end of a test removes the rows it wrote (a rollback, or the flush of every model table after a
``transaction=True`` test): a fixture such tests share builds the same rows again before each of them.
:func:`built_once` runs the build for the first test, keeps the rows it wrote, and writes them back for the
next tests: one ``INSERT`` per table, whatever the rows cost to build.

Limits (the fixture that uses it must respect them):

- No other fixture or test writes a row before the build: a row the copy holds would be written twice
  (a unique constraint then fails the test). The rows that migrations wrote, which only the first
  ``transaction=True`` test of a run still sees, stay out of the copy; a build must not change them.
- The build leaves nothing a test reads outside the database (a cache, a file, a module variable), or the
  fixture restores it itself. What the build returns is given to every test: it must be immutable.
- The rows are the same at each restore, primary keys included.
- Tests of one module or class that all read the same rows and run in a rollback need none of this:
  see :mod:`tests.shared_rows`.
"""

from typing import Any, NamedTuple

from django.db import connection, transaction


class _Snapshot(NamedTuple):
    tables: tuple[tuple[str, list[tuple]], ...]  # (INSERT statement, the rows as SQLite stores them)
    value: Any


_snapshots: dict[str, _Snapshot] = {}


def _model_tables(cursor) -> list[str]:
    """The tables that the end of a ``transaction=True`` test empties."""
    cursor.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return sorted(set(connection.introspection.django_table_names()).intersection(name for name, in cursor.fetchall()))


def _row_ids(cursor, tables) -> dict[str, list[int]]:
    """The row ids of each table that holds a row."""
    cursor.execute(' UNION ALL '.join(
        f'SELECT {index} WHERE EXISTS (SELECT 1 FROM main."{table}")' for index, table in enumerate(tables)
    ))
    row_ids = {}
    for table in [tables[index] for index, in cursor.fetchall()]:
        cursor.execute(f'SELECT rowid FROM main."{table}"')
        row_ids[table] = [row_id for row_id, in cursor.fetchall()]
    return row_ids


def _copy(cursor, table, row_ids) -> tuple[str, list[tuple]]:
    cursor.execute(f'SELECT name FROM pragma_table_info("{table}") ORDER BY cid')
    columns = [name for name, in cursor.fetchall()]
    # A unary plus keeps the stored value and hides the column's declared type: the driver converts
    # nothing (a date stays the text Django wrote), so the row written back is the row read.
    cursor.execute(f'SELECT {", ".join(f"""+"{column}" """ for column in columns)} FROM main."{table}" '
                   f'WHERE rowid IN ({", ".join(map(str, row_ids))})')
    return f'INSERT INTO main."{table}" VALUES ({", ".join(["%s"] * len(columns))})', cursor.fetchall()


def built_once(name: str, build):
    """Return ``build()``, run once per test run: later calls write back the rows it wrote.

    ``name`` identifies the build among all the tests of the run (prefix it with the module's name).
    """
    snapshot = _snapshots.get(name)
    if snapshot is not None:
        with transaction.atomic(), connection.cursor() as cursor:
            for insert, rows in snapshot.tables:
                cursor.executemany(insert, rows)
        return snapshot.value
    with connection.cursor() as cursor:
        model_tables = _model_tables(cursor)
        before = _row_ids(cursor, model_tables)
    value = build()
    with connection.cursor() as cursor:
        copies = tuple(
            _copy(cursor, table, written)
            for table, row_ids in _row_ids(cursor, model_tables).items()
            if (written := sorted(set(row_ids).difference(before.get(table, ()))))
        )
    _snapshots[name] = _Snapshot(copies, value)
    return value
