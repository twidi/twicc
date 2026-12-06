"""The "extra usage started" rising edge fires once, even across threads.

``_evaluate_extra_usage_start`` reads then writes the per-provider baseline
``_extra_usage_prev_active``. Once sync calls run on several threads, two
evaluations of the same provider can interleave between the read and the
write: both see the quiet baseline and both fire the alert. The read and the
write must form one atomic step.
"""

from __future__ import annotations

import threading
from types import SimpleNamespace

from twicc import usage_task
from twicc.core.enums import Provider


class _InterleavingBaseline(dict):
    """A baseline dict whose ``get`` waits for a second concurrent caller.

    ``get`` reads the value first, then waits. The read must come before the
    wait: a read after the wait lets the first released thread read and write
    before the second one reads, which hides the race.

    Without serialization, both threads read the quiet baseline, then meet in
    ``get``. With serialization, the first caller waits alone until the second
    one waits for the lock (:class:`_ObservedLock`), and the second caller
    reads the updated value. The deadline only ends the wait of a
    serialization that uses another lock.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._state = threading.Condition()
        self._readers = 0
        self._serialized = False

    def second_caller_waits_for_the_lock(self):
        with self._state:
            self._serialized = True
            self._state.notify_all()

    def get(self, key, default=None):
        value = super().get(key, default)
        with self._state:
            self._readers += 1
            self._state.notify_all()
            self._state.wait_for(lambda: self._readers == 2 or self._serialized, timeout=5)
        return value


class _ObservedLock:
    """The production lock, which reports a caller that has to wait for it."""

    def __init__(self, lock, on_wait):
        self._lock = lock
        self._on_wait = on_wait

    def acquire(self, blocking=True, timeout=-1):
        if self._lock.acquire(blocking=False):
            return True
        if not blocking:
            return False
        self._on_wait()
        return self._lock.acquire(timeout=timeout)

    def release(self):
        self._lock.release()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc_info):
        self.release()


def test_two_concurrent_evaluations_fire_the_alert_once(monkeypatch):
    provider = Provider.CLAUDE_CODE
    sentinel_ref = object()
    monkeypatch.setattr(usage_task, "_find_extra_usage_ref", lambda snapshot: sentinel_ref)
    monkeypatch.setattr(usage_task, "_extra_usage_recently_active", lambda snapshot, ref: True)
    monkeypatch.setattr(usage_task, "read_synced_settings", dict)
    baseline = _InterleavingBaseline({provider.value: False})
    monkeypatch.setattr(usage_task, "_extra_usage_prev_active", baseline)
    monkeypatch.setattr(usage_task, "_extra_usage_lock", _ObservedLock(
        usage_task._extra_usage_lock, baseline.second_caller_waits_for_the_lock))
    snapshot = SimpleNamespace(extra_usage_is_enabled=True)

    results = []
    results_lock = threading.Lock()

    def evaluate():
        result = usage_task._evaluate_extra_usage_start.func(provider, snapshot)
        with results_lock:
            results.append(result)

    threads = [threading.Thread(target=evaluate) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)

    assert len(results) == 2
    assert [result for result in results if result is not None] == [{}]
