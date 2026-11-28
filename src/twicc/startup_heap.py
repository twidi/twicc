"""Keep the startup heap out of every later full garbage collection.

A full (generation 2) collection visits every tracked object while it holds the
GIL: the whole process waits. Most of those objects (code, classes, models,
settings) exist once the startup work ends and live as long as the process.
``gc.freeze()`` moves them to the permanent generation: later collections skip
them, so they stay short and no longer read the cold startup heap back from swap
(one full collection paused the process 14.6 s that way).

Reference counting still frees a frozen object when nothing uses it any more.
The collector never frees a reference cycle that holds a frozen object: the full
collection first leaves no startup garbage to freeze, but an object alive at that
moment that dies later in a cycle (a WebSocket connection or an agent of a
restart, a lane still open) is never freed, with what it references then. That
loss happens once per such object and is bounded by what lives at the freeze.

When the search start fails, nothing is frozen: the default collector stays.
"""

import gc
import logging
import time

from django.conf import settings

logger = logging.getLogger(__name__)

_frozen = False


def freeze_startup_heap() -> bool:
    """Collect, then freeze every tracked object, once per process. True when it froze."""
    global _frozen
    if _frozen or not settings.GC_FREEZE_ENABLED:
        return False
    _frozen = True
    started = time.perf_counter()
    gc.collect()
    gc.freeze()
    logger.info(
        "Startup heap frozen: %d objects kept out of garbage collection (%.0f ms)",
        gc.get_freeze_count(), (time.perf_counter() - started) * 1000,
    )
    return True
