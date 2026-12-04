"""Check a restored Claude move destination against its stored append checkpoint."""

import hashlib
import os
from pathlib import Path
from threading import Event

from twicc.core.models import SessionItem


def restored_prefix_matches(
    path: Path, session_id: str, last_offset: int, last_line: int, cancelled: Event | None = None,
) -> bool:
    """Prove the saved Claude history before a move recovery resumes its append checkpoint."""
    rows = SessionItem.objects.filter(session_id=session_id).order_by("line_num").values_list(
        "line_num", "original_content__sha256", "current_content__sha256", "content",
    ).iterator()
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        seen = 0
        while stream.tell() < last_offset:
            if cancelled is not None and cancelled.is_set():
                return False
            raw = stream.readline(last_offset - stream.tell())
            if not raw.endswith(b"\n"):
                return False
            text = raw.decode("utf-8", errors="replace").strip()
            if not text:
                continue
            seen += 1
            item = next(rows, None)
            if item is None or item[0] != seen:
                return False
            _, original, current, legacy = item
            expected = original or current
            if expected is not None:
                if hashlib.sha256(text.encode()).digest() != expected:
                    return False
            elif legacy != text:
                return False
        after = path.stat()
        return (seen == last_line and next(rows, None) is None
                and (before.st_dev, before.st_ino, before.st_size, before.st_ctime_ns)
                == (after.st_dev, after.st_ino, after.st_size, after.st_ctime_ns))
