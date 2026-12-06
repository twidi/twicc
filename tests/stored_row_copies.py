"""Many rows that differ from one saved row by a few columns, written in one statement.

``bulk_create`` prepares each value of each row in Python: a model with a hundred columns costs a hundred calls
per row, and thousands of rows cost more than the test that reads them. :func:`insert_copies` takes one row saved
through the ORM, reads it back as SQLite stores it, and writes the other rows from that stored row: only the
columns that change are prepared, with the conversion of their field.

Limits:

- The copies are rows of the test's own connection, as rows of ``bulk_create`` are: no signal, no ``save()``.
- The caller gets no instance: a test that needs the rows reads them.
"""

from django.db import connection
from django.db.models import AutoField


def insert_copies(saved, changes) -> None:
    """Insert one copy of the row ``saved`` for each item of ``changes``.

    An item gives the values of the fields that differ from ``saved`` (by ``attname``, as Python values). A model
    whose primary key is not automatic must give it in every item. The rows are written in the order of
    ``changes``: an automatic primary key follows it.
    """
    meta = saved._meta
    fields = [field for field in meta.concrete_fields if not isinstance(field, AutoField)]
    by_attname = {field.attname: (index, field) for index, field in enumerate(fields)}
    columns = ", ".join(f'"{field.column}"' for field in fields)
    with connection.cursor() as cursor:
        # A unary plus keeps the stored value and hides the column's declared type: the driver converts
        # nothing, so a column that does not change is written back as it was read.
        cursor.execute(
            f'SELECT {", ".join(f"""+"{field.column}" """ for field in fields)} FROM "{meta.db_table}" '
            f'WHERE "{meta.pk.column}" = %s', [saved.pk])
        stored = cursor.fetchone()
        rows = []
        for change in changes:
            row = list(stored)
            for attname, value in change.items():
                index, field = by_attname[attname]
                row[index] = field.get_db_prep_save(value, connection)
            rows.append(row)
        cursor.executemany(
            f'INSERT INTO "{meta.db_table}" ({columns}) VALUES ({", ".join(["%s"] * len(fields))})', rows)
