"""Rows that several tests of one module read, built once.

A plain ``django_db`` test runs in a transaction that Django rolls back. :func:`shared_rows` opens a transaction
around a group of such tests: each test then runs in a savepoint of it, and its rollback keeps the rows the group
shares. The end of the block rolls the shared rows back.

Limits (the fixture that uses it must respect them):

- Module or class scope only, and every test that runs while the block is open must expect the rows: pytest ends a
  module-scoped fixture when the next test belongs to another module, a class-scoped one when the class ends.
- Plain ``django_db`` tests only. A ``transaction=True`` test commits and flushes the tables, and another thread or
  connection never sees rows that are not committed.
- The tests must not rely on the rows they share being absent, and what they write is theirs alone (their
  savepoint is rolled back).
"""

from contextlib import contextmanager

from django.db import transaction


@contextmanager
def shared_rows(django_db_blocker, build):
    """Call ``build()`` in a transaction that stays open for the block; yields what it returns.

    The fixture must also request ``django_db_setup``: the test database must exist before the rows.
    """
    with django_db_blocker.unblock():
        atomic = transaction.atomic()
        atomic.__enter__()
        try:
            value = build()
        except BaseException:
            transaction.set_rollback(True)
            atomic.__exit__(None, None, None)
            raise
    try:
        yield value
    finally:
        with django_db_blocker.unblock():
            transaction.set_rollback(True)
            atomic.__exit__(None, None, None)
