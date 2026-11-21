"""Fixed-shape queries compiled once by Django, then run with new values.

Django builds and compiles a QuerySet again on every call: on hot ingestion paths that is about
0.3 to 0.5 ms of Python for a statement SQLite runs in about 0.03 ms. A query whose shape never
changes (the same filters, columns, ordering and limit: only the compared values differ) can keep
the SQL and the result converters Django produced once, and skip both steps on later calls.

The SQL always comes from Django, so it follows the schema and the query hints
(``twicc.core.query_hints``). The shape is compiled once from sample values: each sample must
appear exactly once among the compiled parameters (a value compared twice takes two names), and
only strings and integers qualify, as Django passes them to SQLite unchanged. A query whose shape
depends on its values does not qualify: an ``IN`` list of variable length, a filter added for some
values only, or a compared ``None`` (Django compiles it ``IS NULL``), which calls refuse. For an
integer outside its field's range, Django sometimes drops or empties the comparison instead of
sending it; a prepared query sends it, which selects the same rows, as no stored value is out of
range. Samples must be in range: Django refuses to compile an impossible comparison.

The values an update writes are prepared per call exactly as Django prepares them
(``Field.get_db_prep_save``), so dates and decimals stay correct.

A compiler holds the connection of the thread that built it, and its converters belong to that
connection: each thread compiles its own copy, once.
"""

import threading
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple

from django.db import connections
from django.db.models import Model, QuerySet
from django.db.models.sql import UpdateQuery


class _Constant(NamedTuple):
    """A compiled parameter of the shape itself (an enum value, a fixed bound)."""
    value: object


class _Written(NamedTuple):
    """A value an update writes, prepared per call by its field."""
    field: Any


class _Compiled(NamedTuple):
    sql: str
    slots: tuple  # per parameter: the name of a compared value, a ``_Constant`` or a ``_Written``
    compiler: Any
    converters: dict
    alias: str
    fields: tuple  # selected attnames (models) or written fields (updates)


def _slots(params: Sequence, samples: dict) -> list:
    """Map compiled parameters to sample names; every other parameter is a constant of the shape."""
    for name, value in samples.items():
        if type(value) not in (str, int):
            raise TypeError(f'Prepared query sample {name!r} must be a str or an int')
    slots, found = [], []
    for param in params:
        names = [name for name, value in samples.items() if type(param) is type(value) and param == value]
        if len(names) > 1:
            raise ValueError(f'Prepared query samples {names} share a value')
        if names:
            slots.append(names[0])
            found.extend(names)
        else:
            slots.append(_Constant(param))
    if sorted(found) != sorted(samples):
        raise ValueError(f'Each prepared query sample must be one compiled parameter: {found} for {sorted(samples)}')
    return slots


def _param(name: str, value: object) -> str | int:
    """The value Django would pass for a compared value: a ``str`` subclass (text choices) as its
    text, an int as itself. Anything else (``None`` would compile ``IS NULL``) changes the shape."""
    if isinstance(value, str):
        return str(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    raise TypeError(f'Prepared query value {name!r} must be a str or an int, got {type(value).__name__}')


class _Prepared:
    def __init__(self, build: Callable[..., QuerySet], **samples):
        self._build = build
        self._samples = samples
        self._local = threading.local()

    def _compiled(self) -> _Compiled:
        compiled = getattr(self._local, 'compiled', None)
        if compiled is None:
            compiled = self._local.compiled = self._compile(self._build(**self._samples))
        return compiled

    def _compile(self, queryset: QuerySet) -> _Compiled:
        compiler = queryset.query.get_compiler(using=queryset.db)
        sql, params = compiler.as_sql()
        converters = compiler.get_converters([column for column, _, _ in compiler.select])
        columns = tuple(getattr(getattr(column, 'target', None), 'attname', None) for column, _, _ in compiler.select)
        return _Compiled(sql, tuple(_slots(params, self._samples)), compiler, converters, queryset.db, columns)

    def _params(self, compiled: _Compiled, values: dict) -> list:
        if values.keys() != self._samples.keys():
            raise TypeError(f'Prepared query takes {sorted(self._samples)}, got {sorted(values)}')
        return [_param(slot, values[slot]) if isinstance(slot, str) else slot.value for slot in compiled.slots]

    def _rows(self, values: dict) -> tuple[_Compiled, list]:
        compiled = self._compiled()
        params = self._params(compiled, values)
        with connections[compiled.alias].cursor() as cursor:
            cursor.execute(compiled.sql, params)
            rows = cursor.fetchall()
        if compiled.converters:
            rows = [tuple(row) for row in compiled.compiler.apply_converters(rows, compiled.converters)]
        return compiled, rows


class PreparedValues(_Prepared):
    """A ``values_list`` QuerySet of fixed shape: call it with the values, get its row tuples."""

    def __call__(self, **values) -> list[tuple]:
        return self._rows(values)[1]


class PreparedModels(_Prepared):
    """A model QuerySet of fixed shape: call it with the values, get its instances.

    It selects every concrete field, or a subset in model order (``only()``): the others are
    deferred, as with the QuerySet.
    """

    def __init__(self, model: type[Model], build: Callable[..., QuerySet], **samples):
        super().__init__(build, **samples)
        self._model = model

    def _compile(self, queryset: QuerySet) -> _Compiled:
        if queryset.model is not self._model:
            raise ValueError(f'A prepared {self._model.__name__} query must select {self._model.__name__} rows')
        compiled = super()._compile(queryset)
        concrete = [field.attname for field in self._model._meta.concrete_fields]
        if None in compiled.fields or [name for name in concrete if name in compiled.fields] != list(compiled.fields):
            raise ValueError(f'A prepared {self._model.__name__} query must select its own fields, in model order')
        return compiled

    def __call__(self, **values) -> list[Model]:
        compiled, rows = self._rows(values)
        return [self._model.from_db(compiled.alias, compiled.fields, row) for row in rows]


class PreparedUpdate(_Prepared):
    """``QuerySet.update(**fields)`` of fixed shape: call it with the written values and the
    compared values, get the number of updated rows."""

    def __init__(self, build: Callable[..., QuerySet], fields: Sequence[str], **samples):
        super().__init__(build, **samples)
        self._fields = tuple(fields)

    def _compile(self, queryset: QuerySet) -> _Compiled:
        # ``QuerySet.update``: an update query of the same filters, writing the fields.
        query = queryset.query.chain(UpdateQuery)
        query.add_update_values(dict.fromkeys(self._fields))
        if query.order_by or query.annotations:
            raise ValueError('A prepared update takes plain filters only')
        query.clear_select_clause()
        compiler = query.get_compiler(using=queryset.db)
        sql, params = compiler.as_sql()
        if query.get_related_updates():
            raise ValueError('A prepared update writes one table only')
        written = tuple(field for field, _, _ in query.values)
        if [field.name for field in written] != list(self._fields):
            raise ValueError(f'A prepared update writes {list(self._fields)}, compiled {[f.name for f in written]}')
        if any(getattr(field, 'get_placeholder_sql', None) is not None for field in written):
            raise ValueError('A prepared update writes plain placeholders only')
        # Written values come first (``SQLUpdateCompiler.as_sql``), then the compared ones.
        if list(params[:len(written)]) != [None] * len(written):
            raise ValueError('A prepared update could not locate its written values')
        slots = [_Written(field) for field in written] + _slots(params[len(written):], self._samples)
        return _Compiled(sql, tuple(slots), compiler, {}, queryset.db, written)

    def __call__(self, written: dict, **values) -> int:
        compiled = self._compiled()
        if values.keys() != self._samples.keys():
            raise TypeError(f'Prepared update takes {sorted(self._samples)}, got {sorted(values)}')
        if written.keys() != set(self._fields):
            raise TypeError(f'Prepared update writes {sorted(self._fields)}, got {sorted(written)}')
        connection = connections[compiled.alias]
        params = []
        for slot in compiled.slots:
            if isinstance(slot, str):
                params.append(_param(slot, values[slot]))
            elif isinstance(slot, _Constant):
                params.append(slot.value)
            else:
                value = written[slot.field.name]
                if hasattr(value, 'resolve_expression') or hasattr(value, 'prepare_database_save'):
                    raise TypeError(f'Prepared update value {slot.field.name!r} must be a plain value')
                params.append(slot.field.get_db_prep_save(value, connection=connection))
        with connection.cursor() as cursor:
            cursor.execute(compiled.sql, params)
            return cursor.rowcount
