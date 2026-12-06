"""``Model.refresh_from_db()``, ``Model.save(update_fields=...)`` and point reads by primary key
(``get``, ``first``, ``values_list(...).first()``, ``values_list(...).get()``, ``only(...).first()``)
through prepared statements.

All run, on hot paths, the same statement for every call: Django builds and compiles it each time
(``twicc.core.prepared_queries``). These helpers run the statement Django would run, compiled once
per model (and field set) and thread, and change the instance as Django does. Any case outside the
plain one is left to Django itself: a refresh with deferred fields or an overridden
``refresh_from_db``; a save of a relation, primary key, generated or unknown field, an expression
value, a model signal listener, or a ``save`` of the model's own.
"""

from collections.abc import Iterable

from django.db import router
from django.db.models import Model, signals
from django.db.models.query import MAX_GET_RESULTS

from twicc.core.prepared_queries import PreparedModels, PreparedUpdate, PreparedValues

_ROWS: dict[type[Model], PreparedModels] = {}
_SAVES: dict[tuple[type[Model], tuple[str, ...]], PreparedUpdate] = {}
_FIRST_VALUES: dict[tuple[type[Model], tuple[str, ...]], PreparedValues] = {}
_FIRST_ONLY: dict[tuple[type[Model], tuple[str, ...]], PreparedModels] = {}
_MODEL_SAVE_STEPS = ('save', 'save_base', '_save_table', '_do_update')


def _pk_sample(model: type[Model]) -> str | int:
    return '\0prepared-pk' if model._meta.pk.get_internal_type() in ('CharField', 'TextField', 'UUIDField') else 987654321


def prepared_get[M: Model](model: type[M], pk: str | int) -> M:
    """``model._base_manager.get(pk=pk)``, every field loaded: ``DoesNotExist`` when the row is gone.

    A key of another type than the model's (``None``, an int for a text key) is left to Django.
    """
    if not isinstance(pk, type(_pk_sample(model))):
        return model._base_manager.get(pk=pk)
    rows = _ROWS.get(model)
    if rows is None:
        # ``QuerySet.get``: the default ordering dropped, at most ``MAX_GET_RESULTS`` rows.
        rows = _ROWS.setdefault(model, PreparedModels(
            model, lambda pk: model._base_manager.filter(pk=pk).order_by()[:MAX_GET_RESULTS], pk=_pk_sample(model),
        ))
    found = rows(pk=pk)
    if not found:
        raise model.DoesNotExist(f'{model._meta.object_name} matching query does not exist.')
    if len(found) > 1:
        raise model.MultipleObjectsReturned(f'get() returned more than one {model._meta.object_name}')
    return found[0]


def prepared_first[M: Model](model: type[M], pk: str | int) -> M | None:
    """``model.objects.filter(pk=pk).first()``: every field loaded, ``None`` when the row is gone.

    The row :func:`prepared_get` loads (a primary key matches one row at most).
    """
    try:
        return prepared_get(model, pk)
    except model.DoesNotExist:
        return None


def _first(queryset):
    """The QuerySet ``QuerySet.first()`` reads: ordered by the primary key when it has no ordering, one row."""
    return (queryset if queryset.ordered else queryset.order_by('pk'))[:1]


def prepared_first_values(model: type[Model], pk: str | int, names: tuple[str, ...]) -> tuple | None:
    """``model.objects.filter(pk=pk).values_list(*names).first()``: the row's values, ``None`` when it is gone.

    The same statement and converters, compiled once per model, field names and thread. A key of
    another type than the model's (``None``, an int for a text key) is left to Django.
    """
    if not isinstance(pk, type(_pk_sample(model))):
        return model._default_manager.filter(pk=pk).values_list(*names).first()
    rows = _FIRST_VALUES.get((model, names))
    if rows is None:
        rows = _FIRST_VALUES.setdefault((model, names), PreparedValues(
            lambda pk: _first(model._default_manager.filter(pk=pk).values_list(*names)), pk=_pk_sample(model),
        ))
    found = rows(pk=pk)
    return found[0] if found else None


def prepared_get_values(model: type[Model], pk: str | int, names: tuple[str, ...]) -> tuple:
    """``model.objects.values_list(*names).get(pk=pk)``: the row's values, ``DoesNotExist`` when it is gone.

    The row :func:`prepared_first_values` reads (a primary key matches one row at most).
    """
    found = prepared_first_values(model, pk, names)
    if found is None:
        raise model.DoesNotExist(f'{model._meta.object_name} matching query does not exist.')
    return found


def prepared_first_only[M: Model](model: type[M], pk: str | int, names: tuple[str, ...]) -> M | None:
    """``model.objects.filter(pk=pk).only(*names).first()``: the other fields deferred, ``None`` when gone.

    The same statement and converters, compiled once per model, field names and thread. A key of
    another type than the model's is left to Django.
    """
    if not isinstance(pk, type(_pk_sample(model))):
        return model._default_manager.filter(pk=pk).only(*names).first()
    rows = _FIRST_ONLY.get((model, names))
    if rows is None:
        rows = _FIRST_ONLY.setdefault((model, names), PreparedModels(
            model, lambda pk: _first(model._default_manager.filter(pk=pk).only(*names)), pk=_pk_sample(model),
        ))
    found = rows(pk=pk)
    return found[0] if found else None


def prepared_refresh(instance: Model) -> None:
    """``instance.refresh_from_db()``: every field reloaded, relation caches cleared, ``DoesNotExist`` if gone."""
    model = type(instance)
    if (model.refresh_from_db is not Model.refresh_from_db or instance.pk is None
            or instance.get_deferred_fields() or not isinstance(instance.pk, type(_pk_sample(model)))):
        instance.refresh_from_db()
        return
    _load_every_field(instance)


def prepared_reload(instance: Model) -> None:
    """``instance.refresh_from_db(fields=<every concrete field>)``: every field reloaded, the deferred
    ones included (a plain refresh reloads only the loaded fields of an instance with deferred ones).
    Relation caches cleared, ``DoesNotExist`` if gone. Same result as :func:`prepared_refresh` for an
    instance without deferred fields."""
    model = type(instance)
    if (model.refresh_from_db is not Model.refresh_from_db or instance.pk is None
            or not isinstance(instance.pk, type(_pk_sample(model)))):
        instance.refresh_from_db(fields=[field.attname for field in model._meta.concrete_fields])
        return
    _load_every_field(instance)


def _load_every_field(instance: Model) -> None:
    """Load the row of ``instance`` into it as ``refresh_from_db()`` does, every concrete field."""
    model = type(instance)
    loaded = prepared_get(model, instance.pk)
    instance._prefetched_objects_cache = {}
    for field in model._meta.fields:
        if field.concrete:
            setattr(instance, field.attname, getattr(loaded, field.attname))
        # A freshly loaded row caches no relation: Django clears the instance's own.
        if field.is_relation and field.is_cached(instance):
            field.delete_cached_value(instance)
    for related in model._meta.related_objects:
        if related.is_cached(instance):
            related.delete_cached_value(instance)
    for field in model._meta.private_fields:
        if field.is_relation and field.is_cached(instance):
            field.delete_cached_value(instance)
    instance._state.db = loaded._state.db


def prepared_save(instance: Model, update_fields: Iterable[str] | None) -> bool:
    """Write ``update_fields`` as ``instance.save(update_fields=...)`` does, or return False.

    Same statement (the model's columns in model order, each value from ``Field.pre_save``), same
    ``NotUpdated`` error when no row matches. False leaves the save to the caller's ``save()``.
    """
    model = type(instance)
    if not update_fields or instance.pk is None:
        return False
    # A ``save`` of its own (an override, a wrapper) must run: the statement stands for Django's only.
    if any(getattr(model, name) is not getattr(Model, name) for name in _MODEL_SAVE_STEPS):
        return False
    if any(signal.has_listeners(model) for signal in (signals.pre_save, signals.post_save)):
        return False
    requested = set(update_fields)
    fields = [field for field in model._meta.local_concrete_fields if field.name in requested]
    if (len(fields) != len(requested) or model._meta.parents
            or any(field.primary_key or field.is_relation or field.generated for field in fields)
            or any(field.generated for field in model._meta.local_concrete_fields)):
        return False
    values = {field.name: field.pre_save(instance, False) for field in fields}
    if any(hasattr(value, 'resolve_expression') for value in values.values()):
        return False
    names = tuple(values)
    update = _SAVES.get((model, names))
    if update is None:
        update = _SAVES.setdefault((model, names), PreparedUpdate(
            lambda pk: model._base_manager.filter(pk=pk), names, pk=_pk_sample(model),
        ))
    if not update(values, pk=instance.pk):
        raise model.NotUpdated('Save with update_fields did not affect any rows.')
    instance._state.db = router.db_for_write(model, instance=instance)
    instance._state.adding = False
    return True
