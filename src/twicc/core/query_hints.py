"""Hints for SQLite's query planner, built from Django expressions.

TwiCC runs no ``ANALYZE``: without statistics, SQLite picks an index from any
plain comparison on an indexed column, which can be the wrong one.
"""

from django.db.models import CharField, F, Func


def unindexed(column: str) -> Func:
    """``+column``: the column, kept out of the planner's index choice.

    SQLite (no ANALYZE, as in production) picks an index from any plain comparison on an indexed column,
    which can be the wrong one: a ``kind IN (...)`` drives ``idx_timeline_kind`` and sorts every matching
    row, a second scope column steals the index of the first. With a unary plus the comparison still
    filters, but no index serves it. Built from Django expressions, not raw SQL: the column compiles
    through the alias machinery, so it names the right table in a join or in a same-model subquery (``U0``).
    """
    return Func(F(column), template="+%(expressions)s", output_field=CharField())
