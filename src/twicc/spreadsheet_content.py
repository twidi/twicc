"""Parse a spreadsheet (Excel, OpenDocument) for the table preview, one sheet at a time.

The reading happens in a child process (see ``spreadsheet_worker``). Values only:
no formatting, and a formula shows the result saved in the file.
"""

import logging
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import orjson

from twicc.core.ui_messages import ui_message_text

logger = logging.getLogger(__name__)

SPREADSHEET_EXTENSIONS = (".xlsx", ".xlsm", ".xlsb", ".xls", ".ods")
MAX_FILE_SIZE = 20 * 1024 * 1024
# All but .xls are zip files: bound what a small one can expand to.
MAX_EXPANDED_SIZE = 200 * 1024 * 1024
TIMEOUT = 30
WORKER = Path(__file__).with_name("spreadsheet_worker.py")


def _too_large() -> dict:
    return {"error": ui_message_text("This sheet is too large to be displayed", 'backend.file_content.spreadsheet_too_large')}


def _unreadable() -> dict:
    return {"error": ui_message_text("Cannot read this spreadsheet", 'backend.file_content.spreadsheet_read_failed')}


def _expanded_size(file_path: str) -> int:
    try:
        with zipfile.ZipFile(file_path) as archive:
            return sum(info.file_size for info in archive.infolist())
    except (OSError, zipfile.BadZipFile):
        return 0  # Not a zip: the parser says what is wrong.


def _parse_output(output: bytes | None) -> dict:
    """Merge the JSON lines of the worker. A line cut by its death is ignored."""
    result = {}
    for line in (output or b"").split(b"\n")[:-1]:
        result |= orjson.loads(line)
    return result


def get_spreadsheet_content(file_path: str, sheet: int = 0) -> dict:
    """Read a sheet of a spreadsheet.

    Returns the table (see ``table_content.parse_table``) with ``format``,
    ``sheets`` (names) and ``sheet`` (index), or {"error": str}, which keeps
    ``sheets`` when the workbook itself could be read.
    """
    try:
        size = os.path.getsize(file_path)
    except OSError:
        return {"error": ui_message_text("Cannot read file", 'backend.file_content.read_failed')}
    if size > MAX_FILE_SIZE:
        return {"error": ui_message_text(
            f"File too large ({size / 1024 / 1024:.1f} MB, max {MAX_FILE_SIZE / 1024 / 1024:.0f} MB)",
            'backend.file_content.file_too_large',
            {"size": f"{size / 1024 / 1024:.1f}", "maximum": f"{MAX_FILE_SIZE / 1024 / 1024:.0f}"},
        )}
    if _expanded_size(file_path) > MAX_EXPANDED_SIZE:
        return _too_large()

    try:
        process = subprocess.run(
            [sys.executable, "-I", str(WORKER), file_path, str(sheet)],
            capture_output=True, timeout=TIMEOUT, check=True,
        )
        result = _parse_output(process.stdout)
    except subprocess.TimeoutExpired as error:
        return _parse_output(error.stdout) | _too_large()
    except subprocess.CalledProcessError as error:
        # The child died: out of memory, in practice.
        logger.warning("Spreadsheet reader died on %s: %s", file_path, error.stderr[-500:])
        return _parse_output(error.stdout) | _too_large()
    except (OSError, orjson.JSONDecodeError):
        logger.warning("Cannot read spreadsheet %s", file_path, exc_info=True)
        return _unreadable()

    failure = result.pop("failure", None)
    if failure == "encrypted":
        return {"error": ui_message_text("This spreadsheet is password protected", 'backend.file_content.spreadsheet_encrypted')}
    if failure == "too_large":
        return result | _too_large()
    if failure:
        return _unreadable()
    return result | {"format": "spreadsheet", "unterminated_quote": False}
