"""Heartbeat file written by the live server.

The CLI reads ``<data_dir>/twicc.heartbeat`` to fail-fast when no server
is running (or the server is still starting up before the heartbeat task
has launched). The file is empty; only its mtime matters.

Period: 5 seconds, on the shared ticks of :mod:`twicc.periodic_ticks` (the
first touch at start, then every multiple of 5 s of the loop clock). The
CLI's staleness threshold is 15 seconds (3x the period) to absorb GC pauses
and load spikes.
"""

from __future__ import annotations

import logging
import os

from twicc.paths import get_data_dir
from twicc.periodic_ticks import sleep_until_tick

logger = logging.getLogger(__name__)

HEARTBEAT_PERIOD_SECONDS = 5
HEARTBEAT_STALE_AFTER_SECONDS = 15  # 3x the period — absorbs GC pauses and load spikes
HEARTBEAT_FILENAME = "twicc.heartbeat"


async def heartbeat_loop() -> None:
    """Touch ``<data_dir>/twicc.heartbeat`` forever.

    Designed to be launched as an asyncio background task once the boot
    sequence (in particular ``migrate``) has completed.
    """
    path = get_data_dir() / HEARTBEAT_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    while True:
        try:
            path.touch(exist_ok=True)
            os.chmod(path, 0o600)  # idempotent
        except Exception:
            logger.exception("heartbeat: failed to update %s", path)
        await sleep_until_tick(HEARTBEAT_PERIOD_SECONDS)
