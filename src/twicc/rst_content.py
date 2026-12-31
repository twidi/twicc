"""Convert reStructuredText to HTML for its preview.

The conversion happens in a child process (see ``rst_worker``). It takes the
source text, not a path: a diff view previews a text that is on no disk.
"""

import logging
import subprocess
import sys
from pathlib import Path

import orjson

from twicc.core.ui_messages import ui_message_text

logger = logging.getLogger(__name__)

# The largest text file the file viewer reads.
MAX_SOURCE_SIZE = 5 * 1024 * 1024
TIMEOUT = 30
WORKER = Path(__file__).with_name("rst_worker.py")


def _too_large() -> dict:
    return {"error": ui_message_text("This document is too large to be displayed", 'backend.file_content.document_too_large')}


def _unreadable() -> dict:
    return {"error": ui_message_text("Cannot read this document", 'backend.file_content.document_read_failed')}


def get_rst_preview(source: str) -> dict:
    """Convert a source. Returns {"html": str} (not sanitized) or {"error": str}."""
    data = source.encode("utf-8", errors="replace")
    if len(data) > MAX_SOURCE_SIZE:
        return _too_large()

    try:
        process = subprocess.run(
            [sys.executable, "-I", str(WORKER)],
            input=data, capture_output=True, timeout=TIMEOUT, check=True,
        )
        result = orjson.loads(process.stdout)
    except subprocess.TimeoutExpired:
        return _too_large()
    except subprocess.CalledProcessError as error:
        # The child died: out of memory, in practice.
        logger.warning("RST converter died: %s", error.stderr[-500:])
        return _too_large()
    except (OSError, orjson.JSONDecodeError):
        logger.warning("Cannot convert an RST source", exc_info=True)
        return _unreadable()

    failure = result.get("failure")
    if failure == "too_large":
        return _too_large()
    if failure:
        return _unreadable()
    return result
