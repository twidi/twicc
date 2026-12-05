"""Runtime SQLite backend with opt-in query logging and transaction-local session moves.

``TWICC_DEBUG=1`` turns Django's ``DEBUG`` on, and with it Django records every
query of every connection in memory (``connection.queries``, up to 9,000 per
connection): the SQL text with its parameters, which the SQLite backend quotes
by running one more ``SELECT QUOTE(?)`` statement per query, plus a timing. No
TwiCC code reads that list and the ``django`` logger only logs errors, so this
cost 6-20 % of the CPU of a live slice for nothing. Here a connection records
its queries only when something asks for it explicitly
(``force_debug_cursor``, as ``CaptureQueriesContext`` in tests does).

Session moves must be visible to timeline writers on this connection before
commit. Only a move builds a new mapping. Savepoints keep references and
SQLite's commit and rollback operations determine which moves become visible
to other writers.
"""

from collections import ChainMap

from django.db.backends.sqlite3.base import DatabaseWrapper as SQLiteDatabaseWrapper


class DatabaseWrapper(SQLiteDatabaseWrapper):
    # A move replaces this view. A savepoint only needs to keep its reference.
    # Its first map contains this transaction's moves, its second the committed ones.
    pending_session_projects: ChainMap[str, str] | None = None
    _project_savepoints: list[tuple[str, ChainMap[str, str]]] | None = None

    @property
    def queries_logged(self):
        return self.force_debug_cursor

    def stage_session_projects(self, changes: dict[str, str], committed: dict[str, str]) -> None:
        if self.get_autocommit():
            committed.update(changes)
            return
        if self.pending_session_projects is not None:
            changes = self.pending_session_projects.maps[0] | changes
        self.pending_session_projects = ChainMap(changes, committed)

    def _savepoint(self, sid):
        super()._savepoint(sid)
        if self.pending_session_projects is not None:
            if self._project_savepoints is None:
                self._project_savepoints = []
            self._project_savepoints.append((sid, self.pending_session_projects))

    def _discard_nested_project_savepoints(self, sid):
        # SQLite also discards inner savepoints when a caller targets an outer one.
        while self._project_savepoints and self._project_savepoints[-1][0] != sid:
            self._project_savepoints.pop()

    def _savepoint_rollback(self, sid):
        super()._savepoint_rollback(sid)
        if self.pending_session_projects is not None:
            # A savepoint opened before the first move has no snapshot.
            self._discard_nested_project_savepoints(sid)
            self.pending_session_projects = self._project_savepoints[-1][1] if self._project_savepoints else None

    def _savepoint_commit(self, sid):
        super()._savepoint_commit(sid)
        if self._project_savepoints:
            self._discard_nested_project_savepoints(sid)
            if self._project_savepoints:
                self._project_savepoints.pop()

    def _commit(self):
        super()._commit()
        if self.pending_session_projects is not None:
            changes, committed = self.pending_session_projects.maps
            committed.update(changes)
            self.pending_session_projects = None
        if self._project_savepoints is not None:
            self._project_savepoints = None

    def _rollback(self):
        super()._rollback()
        self.pending_session_projects = self._project_savepoints = None

    def _close(self):
        try:
            super()._close()
        finally:
            self.pending_session_projects = self._project_savepoints = None
