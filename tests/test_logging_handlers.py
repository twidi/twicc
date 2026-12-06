"""The backend.log handler survives a log file it cannot open (sandboxed CLI)."""

import logging
import os

from twicc.logging_handlers import BackendLogFileHandler


def _record(level: int, message: str) -> logging.LogRecord:
    return logging.LogRecord("twicc.test", level, __file__, 1, message, None, None)


def test_writes_to_the_file_when_it_can(tmp_path):
    path = tmp_path / "backend.log"
    handler = BackendLogFileHandler(str(path), delay=True)
    handler.emit(_record(logging.INFO, "hello"))
    handler.close()
    assert path.read_text() == "hello\n"


def test_unopenable_file_falls_back_to_stderr_for_warnings_only(tmp_path, monkeypatch, capsys):
    read_only = tmp_path / "logs"
    read_only.mkdir()
    os.chmod(read_only, 0o500)
    handler = BackendLogFileHandler(str(read_only / "backend.log"), delay=True)
    opens = []
    original_open = handler._open
    monkeypatch.setattr(handler, "_open", lambda: opens.append(1) or original_open())
    try:
        handler.emit(_record(logging.INFO, "routine"))
        handler.emit(_record(logging.WARNING, "visible"))
        handler.emit(_record(logging.ERROR, "also visible"))
    finally:
        os.chmod(read_only, 0o700)
    assert capsys.readouterr().err == "visible\nalso visible\n"
    assert len(opens) == 1
    assert not (read_only / "backend.log").exists()
