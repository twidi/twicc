"""`twicc session move --copy-files`: the copy report reaches the final CLI JSON (spec §4.5)."""

import asyncio

import orjson
import pytest

from tests import test_session_move_service
from twicc.core.services import session_move as moves
from twicc.core.services.projectless_copy import CopyError, CopyReport
from twicc.providers.session_move import ProviderMoveResult
from twicc.request_origin import human_cli_origin

setup = test_session_move_service.setup
projectless = test_session_move_service.projectless
_write = test_session_move_service._write
_rehome_on_apply = test_session_move_service._rehome_on_apply
_read = test_session_move_service._read
pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.asyncio]


async def _run_cli(tmp_path, monkeypatch, sid, *args):
    """Run the real command through a drop file and the real watcher; return its exit code and JSON."""
    from typer.testing import CliRunner

    from twicc.cli import app
    from twicc.cli._drop_request import discovery, drop_file, origin
    from twicc.drop_requests_watcher import DropRequestsWatcher
    from twicc.heartbeat import HEARTBEAT_FILENAME

    directory = tmp_path / "drop-requests"
    directory.mkdir()
    (tmp_path / HEARTBEAT_FILENAME).touch()
    monkeypatch.setattr(discovery, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(drop_file, "get_drop_requests_dir", lambda: directory)
    monkeypatch.setattr("twicc.drop_requests_watcher.get_drop_requests_dir", lambda: directory)
    # A person at a terminal, whatever process runs the test.
    monkeypatch.setattr(origin, "_cached", human_cli_origin())
    watcher = DropRequestsWatcher()
    command = asyncio.create_task(asyncio.to_thread(
        CliRunner().invoke, app, ["session", sid, "move", *args, "--timeout", "15"]))
    async with asyncio.timeout(8):
        while not (path := next(directory.glob("*.json"), None)):
            await asyncio.sleep(.01)
    await watcher._process_file(path)
    result = await command
    return result.exit_code, orjson.loads(result.stdout)


async def test_cli_prints_copy_lists_on_success(setup, projectless, tmp_path, monkeypatch):
    s = setup
    _write(projectless.folder, "notes.md", "source")
    _write(projectless.folder, "docs/kept.md", "source")
    _write(f"{s.dst.directory}/sub", "docs/kept.md", "destination")
    s.adapter.move_session.side_effect = _rehome_on_apply(s)

    code, output = await _run_cli(tmp_path, monkeypatch, s.sid, "--project", s.dst.pk, "--copy-files",
                                  "--copy-to", "sub")

    assert code == 0, output
    assert (output["status"], output["project_id"]) == ("updated", s.dst.pk)
    assert output["copy"] == {"copied": ["notes.md"], "overwritten": [], "skipped": ["docs/kept.md"], "excluded": []}
    assert _read(s.dst.directory, "sub/notes.md") == "source"


async def test_cli_prints_copy_lists_next_to_errors_on_copy_failure(setup, projectless, tmp_path, monkeypatch):
    s = setup

    def fail(*args, **kwargs):
        raise CopyError("copy_failed", CopyReport(("a.txt",), ("b.txt",), (), (".git",), "[Errno 28] No space"))

    monkeypatch.setattr(moves, "execute_copy", fail)
    s.adapter.move_session.return_value = ProviderMoveResult("applied")

    code, output = await _run_cli(tmp_path, monkeypatch, s.sid, "--project", s.dst.pk, "--copy-files",
                                  "--overwrite")

    assert code == 3, output
    assert output["status"] == "rejected"
    assert [error["code"] for error in output["errors"]] == ["copy_failed"]
    assert output["copy"] == {"copied": ["a.txt"], "overwritten": ["b.txt"], "skipped": [], "excluded": [".git"]}
    assert "No space" not in orjson.dumps(output).decode()
    s.adapter.move_session.assert_not_awaited()
