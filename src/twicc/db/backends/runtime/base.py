"""Runtime SQLite backend: Django's, without recording every query in debug mode.

``TWICC_DEBUG=1`` turns Django's ``DEBUG`` on, and with it Django records every
query of every connection in memory (``connection.queries``, up to 9,000 per
connection): the SQL text with its parameters, which the SQLite backend quotes
by running one more ``SELECT QUOTE(?)`` statement per query, plus a timing. No
TwiCC code reads that list and the ``django`` logger only logs errors, so this
cost 6-20 % of the CPU of a live slice for nothing. Here a connection records
its queries only when something asks for it explicitly
(``force_debug_cursor``, as ``CaptureQueriesContext`` in tests does).
"""

from django.db.backends.sqlite3.base import DatabaseWrapper as SQLiteDatabaseWrapper


class DatabaseWrapper(SQLiteDatabaseWrapper):
    @property
    def queries_logged(self):
        return self.force_debug_cursor
