"""Model instances that a build makes once and each test changes.

:func:`tests.row_snapshots.built_once` gives every test the value its build returned: that value must stay
as built. A fixture that hands out the built instances themselves lets a test change them for the next ones
(``refresh_from_db``, ``save``, ``delete``, an attribute set in memory). :func:`own_copies` gives a test its
own instances: the field values of the built ones, a loading state of their own, and the same links between
them (an instance that another one caches as its relation is copied once, and stays that relation).
"""

from copy import copy

from django.db.models import Model


def _own(instance: Model, copies: dict[int, Model]) -> Model:
    clone = copies.get(id(instance))
    if clone is None:
        # ``Model.__reduce__`` gives the copy its own ``_state`` and its own relation cache.
        clone = copies[id(instance)] = copy(instance)
        cache = clone._state.fields_cache
        for name, related in cache.items():
            if isinstance(related, Model):
                cache[name] = _own(related, copies)
    return clone


def own_copies[T: Model | tuple[Model, ...]](built: T) -> T:
    """Copy a built instance, or a tuple of built instances, for one test."""
    copies: dict[int, Model] = {}
    if isinstance(built, Model):
        return _own(built, copies)
    return tuple(_own(instance, copies) for instance in built)
