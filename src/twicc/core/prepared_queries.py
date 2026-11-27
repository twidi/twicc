"""Fixed-shape queries compiled once by Django, then run with new values.

Django builds and compiles a QuerySet again on every call: on hot ingestion paths that is about
0.3 to 0.5 ms of Python for a statement SQLite runs in about 0.03 ms. A query whose shape never
changes (the same filters, columns, ordering and limit: only the compared values differ) can keep
the SQL and the result converters Django produced once, and skip both steps on later calls.

The SQL always comes from Django, so it follows the schema and the query hints
(``twicc.core.query_hints``). The shape is compiled once from sample values: each sample must
appear exactly once among the compiled parameters (a value compared twice takes two names), and
only strings, integers and bytes qualify, as Django passes them to SQLite unchanged (bytes as a
``memoryview``, as ``BinaryField`` does). A query whose shape depends on its values does not
qualify: a filter added for some values only, or a compared ``None`` (Django compiles it
``IS NULL``), which calls refuse. For an integer outside its field's range, Django sometimes drops
or empties the comparison instead of sending it; a prepared query sends it, which selects the same
rows, as no stored value is out of range. Samples must be in range: Django refuses to compile an
impossible comparison.

An ``__in`` list takes a ``PreparedList`` sample: its length changes the SQL, so the query is
compiled once per length. A call gives the list as Django's ``In`` lookup uses it: ``None`` dropped,
duplicates dropped in first-seen order, and no statement at all for an empty list (no row, or no
updated row). A list longer than ``LIST_LENGTH_LIMIT`` is compiled for that call only, so the
cache stays small.

The values an update writes are prepared per call exactly as Django prepares them
(``Field.get_db_prep_save``), so dates and decimals stay correct. An update can also write a fixed
expression (``Coalesce(F('epoch'), 0) + 1``): it is part of the shape, compiled once.

A compiler holds the connection of the thread that built it, and its converters belong to that
connection: each thread compiles its own copy, once.
"""

import hashlib
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, NamedTuple

from django.core.exceptions import FullResultSet
from django.db import connections
from django.db.models import Model, QuerySet
from django.db.models.sql import UpdateQuery

# Longer ``__in`` lists are compiled for their call only: one cached shape per length up to this.
LIST_LENGTH_LIMIT = 64

_KINDS = (str, int, bytes)


class PreparedList(NamedTuple):
    """The sample of an ``__in`` list: the type of its values (``str``, ``int`` or ``bytes``)."""
    kind: type


class _Constant(NamedTuple):
    """A compiled parameter of the shape itself (an enum value, a fixed bound)."""
    value: object


class _Written(NamedTuple):
    """A value an update writes, prepared per call by its field."""
    field: Any


class _Compiled(NamedTuple):
    sql: str
    slots: tuple  # per parameter: a compared value's key (name, or (name, index) in a list), a ``_Constant`` or a ``_Written``
    compiler: Any
    converters: dict
    alias: str
    fields: tuple  # selected attnames (models) or written fields (updates)


def _same(param, value) -> bool:
    """Whether a compiled parameter is this sample value, as Django passed it."""
    if type(value) is bytes:
        return isinstance(param, (bytes, memoryview)) and bytes(param) == value
    return type(param) is type(value) and param == value


def _slots(params: Sequence, samples: Mapping) -> list:
    """Map compiled parameters to sample keys; every other parameter is a constant of the shape."""
    for key, value in samples.items():
        if type(value) not in _KINDS:
            raise TypeError(f'Prepared query sample {key!r} must be a str, an int or bytes')
    slots, found = [], []
    for param in params:
        keys = [key for key, value in samples.items() if _same(param, value)]
        if len(keys) > 1:
            raise ValueError(f'Prepared query samples {keys} share a value')
        if keys:
            slots.append(keys[0])
            found.extend(keys)
        else:
            slots.append(_Constant(param))
    if sorted(found, key=repr) != sorted(samples, key=repr):
        raise ValueError(f'Each prepared query sample must be one compiled parameter: {found} for {list(samples)}')
    return slots


def _param(name, value: object, kind: type | None = None) -> str | int | memoryview:
    """The value Django would pass for a compared value: a ``str`` subclass (text choices) as its
    text, an int as itself, bytes (for a bytes sample) as a ``memoryview``. Anything else (``None``
    would compile ``IS NULL``) changes the shape."""
    if kind is bytes:
        if isinstance(value, (bytes, bytearray, memoryview)):
            return memoryview(bytes(value))
        raise TypeError(f'Prepared query value {name!r} must be bytes, got {type(value).__name__}')
    if isinstance(value, str):
        return str(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    raise TypeError(f'Prepared query value {name!r} must be a str or an int, got {type(value).__name__}')


def _list_samples(name: str, kind: type, length: int, seed: int) -> list:
    """``length`` distinct sample values of ``kind`` for the list ``name``."""
    if kind is int:
        return [900_000_000 + seed * 10_000 + index for index in range(length)]
    if kind is str:
        return [f'\0prepared-{name}-{index}' for index in range(length)]
    return [hashlib.sha256(f'\0prepared-{name}-{index}'.encode()).digest() for index in range(length)]


class _Prepared:
    def __init__(self, build: Callable[..., QuerySet], **samples):
        self._build = build
        self._samples = samples
        self._lists = tuple(name for name, sample in samples.items() if isinstance(sample, PreparedList))
        self._local = threading.local()

    def _compiled(self, lengths: tuple[int, ...] = ()) -> _Compiled:
        if not self._lists:
            compiled = getattr(self._local, 'compiled', None)
            if compiled is None:
                compiled = self._local.compiled = self._compile_shape(())
            return compiled
        if len(lengths) != len(self._lists):
            raise TypeError(f'Prepared query takes the lengths of {list(self._lists)}, got {lengths}')
        cache = getattr(self._local, 'by_lengths', None)
        if cache is None:
            cache = self._local.by_lengths = {}
        compiled = cache.get(lengths)
        if compiled is None:
            compiled = self._compile_shape(lengths)
            if max(lengths) <= LIST_LENGTH_LIMIT:
                cache[lengths] = compiled
        return compiled

    def _compile_shape(self, lengths: tuple[int, ...]) -> _Compiled:
        # Each list becomes ``length`` distinct samples, keyed ``(name, index)``.
        built, keyed = {}, {}
        sizes = dict(zip(self._lists, lengths, strict=True))
        for seed, (name, sample) in enumerate(self._samples.items()):
            if isinstance(sample, PreparedList):
                if sample.kind not in _KINDS:
                    raise TypeError(f'Prepared list {name!r} must hold str, int or bytes values')
                values = _list_samples(name, sample.kind, sizes[name], seed)
                built[name] = values
                keyed.update(((name, index), value) for index, value in enumerate(values))
            else:
                built[name] = keyed[name] = sample
        return self._compile(self._build(**built), keyed)

    def _compile(self, queryset: QuerySet, samples: Mapping) -> _Compiled:
        compiler = queryset.query.get_compiler(using=queryset.db)
        sql, params = compiler.as_sql()
        converters = compiler.get_converters([column for column, _, _ in compiler.select])
        columns = tuple(getattr(getattr(column, 'target', None), 'attname', None) for column, _, _ in compiler.select)
        return _Compiled(sql, tuple(_slots(params, samples)), compiler, converters, queryset.db, columns)

    def _values(self, values: dict) -> tuple[dict, tuple[int, ...]] | None:
        """The call's values with each list as Django's ``In`` sends it, and the list lengths;
        ``None`` when a list is empty (Django runs no statement)."""
        if values.keys() != self._samples.keys():
            raise TypeError(f'Prepared query takes {sorted(self._samples)}, got {sorted(values)}')
        if not self._lists:
            return values, ()
        values = dict(values)
        lengths = []
        for name in self._lists:
            given = values[name]
            if isinstance(given, (str, bytes, bytearray, memoryview)) or not isinstance(given, Iterable):
                raise TypeError(f'Prepared list {name!r} takes a list of values, got {type(given).__name__}')
            kind = self._samples[name].kind
            # ``In.process_rhs``: an ordered set of the values, without ``None``.
            unique = list(dict.fromkeys(bytes(value) if kind is bytes and isinstance(value, (bytearray, memoryview))
                                        else value for value in given if value is not None))
            if not unique:
                return None
            values[name] = unique
            lengths.append(len(unique))
        return values, tuple(lengths)

    def _params(self, compiled: _Compiled, values: dict) -> list:
        params = []
        for slot in compiled.slots:
            if isinstance(slot, _Constant):
                params.append(slot.value)
            elif isinstance(slot, _Written):
                params.append(None)  # an update's written value: prepared by its caller
            elif type(slot) is tuple:
                name, index = slot
                params.append(_param(name, values[name][index], self._samples[name].kind))
            else:
                sample = self._samples[slot]
                params.append(_param(slot, values[slot], bytes if type(sample) is bytes else None))
        return params

    def _rows(self, values: dict) -> tuple[_Compiled | None, list]:
        prepared = self._values(values)
        if prepared is None:
            return None, []
        values, lengths = prepared
        compiled = self._compiled(lengths)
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

    def _compile(self, queryset: QuerySet, samples: Mapping) -> _Compiled:
        if queryset.model is not self._model:
            raise ValueError(f'A prepared {self._model.__name__} query must select {self._model.__name__} rows')
        compiled = super()._compile(queryset, samples)
        concrete = [field.attname for field in self._model._meta.concrete_fields]
        if None in compiled.fields or [name for name in concrete if name in compiled.fields] != list(compiled.fields):
            raise ValueError(f'A prepared {self._model.__name__} query must select its own fields, in model order')
        return compiled

    def __call__(self, **values) -> list[Model]:
        compiled, rows = self._rows(values)
        return [self._model.from_db(compiled.alias, compiled.fields, row) for row in rows]


class PreparedUpdate(_Prepared):
    """``QuerySet.update(**fields, **expressions)`` of fixed shape: call it with the written values
    and the compared values, get the number of updated rows.

    ``expressions`` maps a field to a function that returns a fixed expression to write
    (``lambda: Coalesce(F('epoch'), 0) + 1``): it is part of the shape and takes no value per call.
    """

    def __init__(self, build: Callable[..., QuerySet], fields: Sequence[str], *,
                 expressions: Mapping[str, Callable[[], Any]] | None = None, **samples):
        super().__init__(build, **samples)
        self._fields = tuple(fields)
        self._expressions = dict(expressions or {})
        if set(self._fields) & set(self._expressions):
            raise ValueError('A prepared update writes each field once')

    def _compile(self, queryset: QuerySet, samples: Mapping) -> _Compiled:
        # ``QuerySet.update``: an update query of the same filters, writing the fields.
        query = queryset.query.chain(UpdateQuery)
        query.add_update_values({**dict.fromkeys(self._fields),
                                 **{name: build() for name, build in self._expressions.items()}})
        if query.order_by or query.annotations:
            raise ValueError('A prepared update takes plain filters only')
        query.clear_select_clause()
        compiler = query.get_compiler(using=queryset.db)
        sql, params = compiler.as_sql()
        if query.get_related_updates():
            raise ValueError('A prepared update writes one table only')
        written = tuple(field for field, _, _ in query.values)
        if [field.name for field in written] != [*self._fields, *self._expressions]:
            raise ValueError(f'A prepared update writes {[*self._fields, *self._expressions]}, '
                             f'compiled {[f.name for f in written]}')
        if any(getattr(field, 'get_placeholder_sql', None) is not None for field in written):
            raise ValueError('A prepared update writes plain placeholders only')
        # ``SQLUpdateCompiler.as_sql``: the SET parameters, field by field, then the WHERE ones.
        slots = []
        for field, _, value in query.values:
            if field.name in self._expressions:
                resolved = value.resolve_expression(query, allow_joins=False, for_save=True)
                slots.extend(_Constant(param) for param in compiler.compile(resolved)[1])
            else:
                slots.append(_Written(field))
        try:
            where_params = list(compiler.compile(query.where)[1])
        except FullResultSet:
            where_params = []
        if len(slots) + len(where_params) != len(params) or any(
                isinstance(slot, _Written) and param is not None for slot, param in zip(slots, params)):
            raise ValueError('A prepared update could not locate its written values')
        slots += _slots(params[len(slots):], samples)
        return _Compiled(sql, tuple(slots), compiler, {}, queryset.db, written)

    def __call__(self, written: dict, **values) -> int:
        if written.keys() != set(self._fields):
            raise TypeError(f'Prepared update writes {sorted(self._fields)}, got {sorted(written)}')
        prepared = self._values(values)
        if prepared is None:
            return 0
        values, lengths = prepared
        compiled = self._compiled(lengths)
        connection = connections[compiled.alias]
        params = []
        compared = self._params(compiled, values)
        for slot, param in zip(compiled.slots, compared):
            if not isinstance(slot, _Written):
                params.append(param)
                continue
            value = written[slot.field.name]
            if hasattr(value, 'resolve_expression') or hasattr(value, 'prepare_database_save'):
                raise TypeError(f'Prepared update value {slot.field.name!r} must be a plain value')
            params.append(slot.field.get_db_prep_save(value, connection=connection))
        with connection.cursor() as cursor:
            cursor.execute(compiled.sql, params)
            return cursor.rowcount
