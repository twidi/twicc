"""Log handlers of the ``LOGGING`` setting."""

from __future__ import annotations

import logging
import sys


class BackendLogFileHandler(logging.FileHandler):
    """``backend.log`` handler that survives a log file it cannot open.

    A CLI command loads the same settings as the server, so it logs to the same
    file. In a sandbox, an agent runs the CLI with a read-only data dir (the
    Codex ``workspace-write`` sandbox does so): the stock handler then raises
    ``OSError`` from the logging call itself, and the command fails.

    Here the first failed open turns the handler into a ``stderr`` fallback for
    ``WARNING`` and above, and drops the rest: a problem stays visible, routine
    lines do not pollute the output of the command. The handler does not retry
    the open: one failed ``open`` per process, not one per record.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._open_failed = False

    def emit(self, record: logging.LogRecord) -> None:
        if not self._open_failed:
            try:
                # Only the lazy open raises here: the stock ``emit`` already
                # routes a write error to ``handleError``.
                super().emit(record)
                return
            except OSError:
                self._open_failed = True
        if record.levelno >= logging.WARNING:
            try:
                sys.stderr.write(self.format(record) + "\n")
            except Exception:  # noqa: BLE001 - logging must never raise
                self.handleError(record)
