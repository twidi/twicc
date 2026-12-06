"""Convert word processing documents, presentations and e-books to Markdown for
their preview.

The conversion happens in a child process (see ``document_worker``). Text and
structure only: no layout, and an embedded image shows as its alternative text.
"""

import logging
import os
import subprocess
import sys
from pathlib import Path

import orjson

from twicc.core.ui_messages import ui_message_text

logger = logging.getLogger(__name__)

# Mirrored by `isDocumentFile` in FilePane.vue. No `.pot`: gettext owns it.
DOCUMENT_EXTENSIONS = (
    ".docx", ".docm", ".doc", ".odt", ".rtf",
    ".pptx", ".pptm", ".ppsx", ".ppsm", ".ppt", ".pps", ".odp",
    ".epub",
)
# Generous: pictures weigh a lot in a document and are not converted.
MAX_FILE_SIZE = 50 * 1024 * 1024
TIMEOUT = 30
WORKER = Path(__file__).with_name("document_worker.py")


def _too_large() -> dict:
    return {"error": ui_message_text("This document is too large to be displayed", 'backend.file_content.document_too_large')}


def _unreadable() -> dict:
    return {"error": ui_message_text("Cannot read this document", 'backend.file_content.document_read_failed')}


def get_document_content(file_path: str) -> dict:
    """Convert a document. Returns {"markdown": str} or {"error": str}."""
    if not file_path.lower().endswith(DOCUMENT_EXTENSIONS):
        return _unreadable()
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

    try:
        process = subprocess.run(
            [sys.executable, "-I", str(WORKER), file_path],
            capture_output=True, timeout=TIMEOUT, check=True,
        )
        result = orjson.loads(process.stdout)
    except subprocess.TimeoutExpired:
        return _too_large()
    except subprocess.CalledProcessError as error:
        # The child died: out of memory, in practice.
        logger.warning("Document reader died on %s: %s", file_path, error.stderr[-500:])
        return _too_large()
    except (OSError, orjson.JSONDecodeError):
        logger.warning("Cannot read document %s", file_path, exc_info=True)
        return _unreadable()

    failure = result.get("failure")
    if failure == "encrypted":
        return {"error": ui_message_text("This document is password protected", 'backend.file_content.document_encrypted')}
    if failure == "too_large":
        return _too_large()
    if failure:
        return _unreadable()
    return result
