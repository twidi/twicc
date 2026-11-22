"""Hints for SQLite's query planner, built from Django expressions.

One helper is the exception: ``with_index`` inserts raw SQL text (an ``INDEXED BY`` clause) into the compiled query.

TwiCC runs no ``ANALYZE``: without statistics, SQLite picks an index from any
plain comparison on an indexed column, which can be the wrong one.
"""

import re

from django.db.models import CharField, F, Func, QuerySet
from django.db.models.query import RawQuerySet

# The timeline table as Django 6.1 compiles it: bare at the top level (``FROM "core_timelineevent" WHERE``), with
# a quoted alias in a same-model subquery (``FROM "core_timelineevent" "U0"``). Both count as an occurrence; other
# tables (``FROM "core_session" "U0"``) and longer names do not.
_TIMELINE_TABLE = re.compile(r'FROM "core_timelineevent"(?=[\s)]|$)')


def unindexed(column: str) -> Func:
    """``+column``: the column, kept out of the planner's index choice.

    SQLite (no ANALYZE, as in production) picks an index from any plain comparison on an indexed column,
    which can be the wrong one. The unary plus keeps a column out of that choice where another index must
    drive: the scope index of a scope-driven page, the primary key of a key read. A second scope column would
    otherwise steal the index of the first. With a unary plus the comparison still filters, but no index serves
    it. Built from Django expressions, not raw SQL: the column compiles through the alias machinery, so it names
    the right table in a join or in a same-model subquery (``U0``).
    """
    return Func(F(column), template="+%(expressions)s", output_field=CharField())


def with_index(sliced_queryset: QuerySet, index_name: str) -> RawQuerySet:
    """The sliced timeline queryset, read through the index ``index_name`` (``INDEXED BY``).

    The planner alone does not pick the right index: with one project or a ``before`` cursor, it picks
    ``idx_timeline_project`` over the kind index that a kind-driven page needs. Without ANALYZE, its choice can
    also depend on the length of an ``IN`` list. ``INDEXED BY`` fixes the choice, and a missing index is then an
    SQL error when the rows are read, never a silent slow plan.

    The queryset compiles with its parameters, and the clause goes right after its top-level
    ``FROM "core_timelineevent"``. That table must appear exactly once: a query without it has no place for the
    clause, and a same-model subquery (``FROM "core_timelineevent" "U0"``) makes the place ambiguous. Both raise
    ``ValueError``. The zero-occurrence branch is defensive: a ``TimelineEvent`` queryset always compiles its
    ``FROM``. Subqueries on other tables (the visibility subqueries on ``"core_session" "U0"``) are kept.
    The queryset must be a ``TimelineEvent`` queryset, and ``index_name`` a plain identifier (it goes into the SQL
    unbound); anything else raises ``ValueError``. An empty-result queryset (``kind__in=[]``) raises Django's
    ``EmptyResultSet`` at compile time, so callers never pass one.
    The result gives iteration and the model fields of the rows, not the queryset API.
    """
    from twicc.core.models import TimelineEvent  # timeline_filters imports this module

    if sliced_queryset.model is not TimelineEvent:
        raise ValueError(f"with_index needs a TimelineEvent queryset, got {sliced_queryset.model.__name__}")
    if not re.fullmatch(r"\w+", index_name):
        raise ValueError(f"with_index needs a plain index name, got {index_name!r}")
    sql, params = sliced_queryset.query.sql_with_params()
    occurrences = list(_TIMELINE_TABLE.finditer(sql))
    if len(occurrences) != 1:
        raise ValueError(f'with_index needs exactly one FROM "core_timelineevent", found {len(occurrences)}: {sql}')
    position = occurrences[0].end()
    sql = f'{sql[:position]} INDEXED BY "{index_name}"{sql[position:]}'
    return TimelineEvent.objects.raw(sql, params)
