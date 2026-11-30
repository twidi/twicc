"""Helpers to check which thread pool runs a job (see ``twicc.blocking_waits``)."""

from __future__ import annotations

import contextvars
import functools
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any


WAIT_TIMEOUT = 10.0


class RecordingDefaultExecutor(ThreadPoolExecutor):
    """A small default executor (install it with ``loop.set_default_executor``) that records every job."""

    def __init__(self, max_workers: int = 2) -> None:
        super().__init__(max_workers=max_workers, thread_name_prefix="test-default")
        self.jobs: list[str] = []

    def submit(self, fn, /, *args, **kwargs):
        self.jobs.append(job_name(fn))
        return super().submit(fn, *args, **kwargs)


def job_name(fn: Callable[..., Any]) -> str:
    """``module.qualname`` of a job, through the ``partial(context.run, func, ...)`` of ``to_thread``."""
    while isinstance(fn, functools.partial):
        if isinstance(getattr(fn.func, "__self__", None), contextvars.Context):
            fn = fn.args[0]
        else:
            fn = fn.func
    target = getattr(fn, "__func__", fn)
    return f"{getattr(target, '__module__', '?')}.{getattr(target, '__qualname__', repr(target))}"


def threads_parked_in(*functions: Callable[..., Any]) -> list[str]:
    """Names of the threads whose stack is inside one of ``functions`` right now."""
    codes = {getattr(function, "__func__", function).__code__ for function in functions}
    names = {thread.ident: thread.name for thread in threading.enumerate()}
    parked = []
    for ident, frame in sys._current_frames().items():
        while frame is not None:
            if frame.f_code in codes:
                parked.append(names.get(ident, str(ident)))
                break
            frame = frame.f_back
    return parked
