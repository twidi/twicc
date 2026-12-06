"""Fixed-shape queries compiled once by Django, then run with new values.

Django builds and compiles a QuerySet again on every call: on hot ingestion paths that is about
0.3 to 0.5 ms of Python for a statement SQLite runs in about 0.03 ms. A query whose shape never
changes (the same filters, columns, ordering and limit: only the compared values differ) can keep
the SQL and the result converters Django produced once, and skip both steps on later calls.

The SQL always comes from Django, so it follows the schema and the query hints
(``twicc.core.query_hints``). The shape is compiled once from sample values: each sample must
appear exactly once among the compiled parameters (a value compared twice takes two names), and
only strings, integers, floats and bytes qualify, as Django passes them to SQLite unchanged (bytes as
a ``memoryview``, as ``BinaryField`` does; an int given for a float sample as a float, as
``FloatField`` does). Django rounds a float compared on an integer field: that sample is not found
and refused. An aware ``datetime`` and a ``date`` qualify too: each call's value is sent as the
text Django sends for the sample (``adapt_datetimefield_value``, ``adapt_datefield_value``). A
sample that Django sends as another text (a datetime compared on a date field, truncated to its
day) is not found in the compiled parameters and refused. A ``date``
compared on a text field is sent as its ISO text, as Django sends it there. A compared value must
be the sample itself: a value derived from it in the build function (``start + timedelta(days=1)``,
``line + 1``) would compile as a constant of the shape, the sample's derived value sent at every
call. Each shape is therefore compiled twice, from two sets of samples, and refused when any
constant differs: give the derived value its own sample. The first thread that compiles a shape
makes the comparison; the result depends on the build function alone, so the other threads compile
the shape once. A query whose shape depends on its values
does not qualify: a filter added for some values only, or a compared ``None`` (Django compiles it
``IS NULL``), which calls refuse. For an integer outside its field's range, Django sometimes drops
or empties the comparison instead of sending it; a prepared query sends it, which selects the same
rows, as no stored value is out of range. Samples must be in range: Django refuses to compile an
impossible comparison.

An ``__in`` list takes a ``PreparedList`` sample: its length changes the SQL, so the query is
compiled once per length. A call gives the list as Django's ``In`` lookup uses it: ``None`` dropped,
duplicates dropped in first-seen order, and no statement at all for an empty list (no row, or no
updated row). A list longer than ``LIST_LENGTH_LIMIT`` is padded to the next multiple of it by
repeating its last value: ``x IN (a, b, b)`` selects (or updates) the rows ``x IN (a, b)`` does, and
lists of 65 to 1,024 values share fifteen cached shapes. A list longer than ``PADDED_LIST_LIMIT`` is
compiled for that call only, so the cache stays small.

The values an update writes are prepared per call exactly as Django prepares them
(``Field.get_db_prep_save``), so dates and decimals stay correct. An update can also write a fixed
expression (``Coalesce(F('epoch'), 0) + 1``): it is part of the shape, compiled once.

A compiler holds the connection of the thread that built it, and its converters belong to that
connection: each thread compiles its own copy, once.
"""

import hashlib
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any, NamedTuple

from django.core.exceptions import FullResultSet
from django.db import connections
from django.db.models import Model, QuerySet
from django.db.models.sql import UpdateQuery

# One cached shape per ``__in`` list length up to this.
LIST_LENGTH_LIMIT = 64
# Longer lists are padded to the next multiple of ``LIST_LENGTH_LIMIT`` up to this length (one cached
# shape per multiple, at most 63 repeated values), and compiled for their call only beyond it. Django
# requires SQLite 3.37+, whose default limit of bound parameters per statement is 32,766.
PADDED_LIST_LIMIT = 1024

_KINDS = (str, int, bytes)
# A single sample can also be a float (``FloatField``); a list sample cannot.
_SAMPLE_KINDS = (*_KINDS, float)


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
    runs: dict  # ``{position: (name, length)}`` of each whole list, in order: its values sent at once


def _runs(slots: Sequence) -> dict:
    """The positions where a whole list's slots follow each other in order, ``(name, 0)`` to ``(name, n - 1)``."""
    runs, position = {}, 0
    while position < len(slots):
        slot = slots[position]
        if type(slot) is tuple and slot[1] == 0:
            length = 1
            while position + length < len(slots) and slots[position + length] == (slot[0], length):
                length += 1
            runs[position] = (slot[0], length)
            position += length
        else:
            position += 1
    return runs


def _list_params(name, given: list, kind: type) -> list:
    """:func:`_param` of each value of a list, without a call for the plain ones."""
    if kind is bytes:
        return [_param(name, value, kind) for value in given]
    return [value if type(value) is kind else _param(name, value, kind) for value in given]


def _same(param, value) -> bool:
    """Whether a compiled parameter is this sample value, as Django passed it."""
    if type(value) is bytes:
        return isinstance(param, (bytes, memoryview)) and bytes(param) == value
    return type(param) is type(value) and param == value


def _slots(params: Sequence, samples: Mapping) -> list:
    """Map compiled parameters to sample keys; every other parameter is a constant of the shape."""
    by_value = {}
    for key, value in samples.items():
        if type(value) not in _SAMPLE_KINDS:
            raise TypeError(f'Prepared query sample {key!r} must be a str, an int, a float or bytes')
        # Keyed as :func:`_same` compares: a long list's samples are found without a scan of them all.
        by_value.setdefault((type(value), value), []).append(key)
    slots, found = [], []
    for param in params:
        probe = (bytes, bytes(param)) if isinstance(param, memoryview) else (type(param), param)
        try:
            keys = by_value.get(probe, [])
        except TypeError:  # An unhashable constant of the shape.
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


def _param(name, value: object, kind: type | None = None) -> str | int | float | memoryview:
    """The value Django would pass for a compared value: a ``str`` subclass (text choices) as its
    text, an int as itself, bytes (for a bytes sample) as a ``memoryview``, an int or a float (for a
    float sample) as a float. Anything else (``None`` would compile ``IS NULL``) changes the shape."""
    if kind is float:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        raise TypeError(f'Prepared query value {name!r} must be a float, got {type(value).__name__}')
    if kind is bytes:
        if isinstance(value, (bytes, bytearray, memoryview)):
            return memoryview(bytes(value))
        raise TypeError(f'Prepared query value {name!r} must be bytes, got {type(value).__name__}')
    if isinstance(value, str):
        return str(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    raise TypeError(f'Prepared query value {name!r} must be a str or an int, got {type(value).__name__}')


def _value_kind(sample) -> type | None:
    """The ``kind`` :func:`_param` takes for a sample: bytes and floats are sent by kind."""
    kind = type(sample)
    return kind if kind is bytes or kind is float else None


def _temporal(name, value: object, sample: date, ops=None) -> str | None:
    """The text Django sends for a compared ``datetime`` (aware only) or ``date``, as for its sample
    (only checked without ``ops``)."""
    if isinstance(sample, datetime):
        if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
            raise TypeError(f'Prepared query value {name!r} must be an aware datetime, got {value!r}')
        return None if ops is None else ops.adapt_datetimefield_value(value)
    if not isinstance(value, date) or isinstance(value, datetime):
        raise TypeError(f'Prepared query value {name!r} must be a date, got {type(value).__name__}')
    return None if ops is None else ops.adapt_datefield_value(value)


def _list_samples(name: str, kind: type, length: int, seed: int, variant: int = 0) -> list:
    """``length`` distinct sample values of ``kind`` for the list ``name`` (another set for each ``variant``)."""
    if kind is int:
        return [900_000_000 + variant * 5_000_000 + seed * 10_000 + index for index in range(length)]
    if kind is str:
        return [f'\0prepared-{name}-{variant}-{index}' for index in range(length)]
    return [hashlib.sha256(f'\0prepared-{name}-{variant}-{index}'.encode()).digest() for index in range(length)]


def _other_sample(sample):
    """A second sample of the same kind: what a value derived from the sample would change with."""
    if isinstance(sample, datetime):
        return sample + timedelta(days=11, seconds=7, microseconds=13)
    if isinstance(sample, date):
        return sample + timedelta(days=11)
    if type(sample) is int:
        return sample - 7_919 if sample > 10_000 else sample + 7_919
    if type(sample) is float:
        return sample - 7_919.25 if sample > 10_000 else sample + 7_919.25
    if type(sample) is bytes:
        digest = hashlib.sha256(b'\0prepared-other' + sample).digest()
        return (digest * (len(sample) // len(digest) + 1))[:len(sample)] if sample else b'\0'
    return f'{sample}\x01other'


class _Prepared:
    def __init__(self, build: Callable[..., QuerySet], **samples):
        self._build = build
        self._samples = samples
        self._lists = tuple(name for name, sample in samples.items() if isinstance(sample, PreparedList))
        self._local = threading.local()
        # The cached shapes already compared between two sets of samples, by any thread.
        self._checked: set[tuple[int, ...]] = set()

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
            if max(lengths) <= PADDED_LIST_LIMIT:
                cache[lengths] = compiled
        return compiled

    def _compile_shape(self, lengths: tuple[int, ...]) -> _Compiled:
        compiled = self._compile_variant(lengths, 0)
        if lengths in self._checked:
            return compiled
        # Compiled again from other samples: a value derived from a sample is a constant that changes.
        other = self._compile_variant(lengths, 1)
        if other.sql != compiled.sql or other.slots != compiled.slots:
            changed = [slot.value for slot, again in zip(compiled.slots, other.slots)
                       if isinstance(slot, _Constant) and slot != again]
            raise ValueError(f'A prepared query compares a value derived from a sample, sent as a constant '
                             f'{changed}: give it its own sample')
        # The comparison depends on the build function alone: the other threads skip it. A shape
        # compiled for its call only is not remembered, so this set stays as small as the caches.
        if not lengths or max(lengths) <= PADDED_LIST_LIMIT:
            self._checked.add(lengths)
        return compiled

    def _compile_variant(self, lengths: tuple[int, ...], variant: int) -> _Compiled:
        # Each list becomes ``length`` distinct samples, keyed ``(name, index)``.
        built, keyed = {}, {}
        sizes = dict(zip(self._lists, lengths, strict=True))
        for seed, (name, sample) in enumerate(self._samples.items()):
            if isinstance(sample, PreparedList):
                if sample.kind not in _KINDS:
                    raise TypeError(f'Prepared list {name!r} must hold str, int or bytes values')
                values = _list_samples(name, sample.kind, sizes[name], seed, variant)
                built[name] = values
                keyed.update(((name, index), value) for index, value in enumerate(values))
            else:
                if isinstance(sample, date):
                    _temporal(name, sample, sample)  # Refused before Django sees a naive one.
                if variant and type(sample) in (*_SAMPLE_KINDS, datetime, date):
                    sample = _other_sample(sample)
                built[name] = keyed[name] = sample
        queryset = self._build(**built)
        ops = connections[queryset.db].ops
        # A temporal sample is found as the text Django compiles it to.
        keyed = {key: _temporal(key, value, value, ops) if isinstance(value, date) else value
                 for key, value in keyed.items()}
        return self._compile(queryset, keyed)

    def _compile(self, queryset: QuerySet, samples: Mapping) -> _Compiled:
        compiler = queryset.query.get_compiler(using=queryset.db)
        sql, params = compiler.as_sql()
        converters = compiler.get_converters([column for column, _, _ in compiler.select])
        columns = tuple(getattr(getattr(column, 'target', None), 'attname', None) for column, _, _ in compiler.select)
        slots = tuple(_slots(params, samples))
        return _Compiled(sql, slots, compiler, converters, queryset.db, columns, _runs(slots))

    def _values(self, values: dict) -> tuple[dict, tuple[int, ...]] | None:
        """The call's values with each list as Django's ``In`` sends it (a long list padded), and the
        list lengths; ``None`` when a list is empty (Django runs no statement)."""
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
            if LIST_LENGTH_LIMIT < len(unique) <= PADDED_LIST_LIMIT:
                # A repeated value selects no other row: the padded list shares one shape per multiple.
                unique += [unique[-1]] * (-len(unique) % LIST_LENGTH_LIMIT)
            values[name] = unique
            lengths.append(len(unique))
        return values, tuple(lengths)

    def _params(self, compiled: _Compiled, values: dict) -> list:
        params = []
        if not compiled.runs:  # No list: the plain loop of the hot single-value reads.
            for slot in compiled.slots:
                if isinstance(slot, _Constant):
                    params.append(slot.value)
                elif isinstance(slot, _Written):
                    params.append(None)  # an update's written value: prepared by its caller
                elif type(slot) is tuple or isinstance(self._samples[slot], date):
                    params.append(self._param_of(compiled, slot, values))
                else:
                    params.append(_param(slot, values[slot], _value_kind(self._samples[slot])))
            return params
        runs, slots = compiled.runs, compiled.slots
        position = 0
        while position < len(slots):
            run = runs.get(position)
            if run is not None and len(values[run[0]]) == run[1]:
                name, length = run
                params.extend(_list_params(name, values[name], self._samples[name].kind))
                position += length
                continue
            params.append(self._param_of(compiled, slots[position], values))
            position += 1
        return params

    def _param_of(self, compiled: _Compiled, slot, values: dict):
        if isinstance(slot, _Constant):
            return slot.value
        if isinstance(slot, _Written):
            return None  # an update's written value: prepared by its caller
        if type(slot) is tuple:
            name, index = slot
            return _param(name, values[name][index], self._samples[name].kind)
        sample = self._samples[slot]
        if isinstance(sample, date):
            return _temporal(slot, values[slot], sample, compiled.compiler.connection.ops)
        return _param(slot, values[slot], _value_kind(sample))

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
        return _Compiled(sql, tuple(slots), compiler, {}, queryset.db, written, _runs(slots))

    def __call__(self, written: dict, **values) -> int:
        if written.keys() != set(self._fields):
            raise TypeError(f'Prepared update writes {sorted(self._fields)}, got {sorted(written)}')
        prepared = self._values(values)
        if prepared is None:
            return 0
        values, lengths = prepared
        compiled = self._compiled(lengths)
        connection = connections[compiled.alias]
        compared = self._params(compiled, values)
        try:
            params = []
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
        except Exception as error:
            # ``transaction.mark_for_rollback_on_error``, as ``QuerySet.update`` and ``Model.save`` use
            # it: a write that fails in an atomic block marks the block for rollback, so the next query
            # in it raises instead of running in a transaction that lost the write.
            if connection.in_atomic_block:
                connection.needs_rollback = True
                connection.rollback_exc = error
            raise
