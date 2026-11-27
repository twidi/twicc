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

    ``get`` reads the value first, then waits at the barrier. The read must
    come before the wait: a read after the wait lets the first released
    thread read and write before the second one reads, which hides the race.

    Without serialization, both threads read the quiet baseline, then meet at
    the barrier. With serialization, the first caller waits alone, the
    barrier breaks on timeout, and the second caller reads the updated value.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._barrier = threading.Barrier(2, timeout=0.5)

    def get(self, key, default=None):
        value = super().get(key, default)
        try:
            self._barrier.wait()
        except threading.BrokenBarrierError:
            pass
        return value


def test_two_concurrent_evaluations_fire_the_alert_once(monkeypatch):
    provider = Provider.CLAUDE_CODE
    sentinel_ref = object()
    monkeypatch.setattr(usage_task, "_find_extra_usage_ref", lambda snapshot: sentinel_ref)
    monkeypatch.setattr(usage_task, "_extra_usage_recently_active", lambda snapshot, ref: True)
    monkeypatch.setattr(usage_task, "read_synced_settings", dict)
    monkeypatch.setattr(
        usage_task, "_extra_usage_prev_active", _InterleavingBaseline({provider.value: False})
    )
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
