"""The ``tts.json`` read-modify-writes stay whole when they run on several threads."""

import fcntl
import threading

import orjson
import pytest

from twicc.paths import get_tts_config_path
from twicc.tts import config as tts_config
from twicc.tts.config import record_last_test, write_client_tts_config, write_tts_config

# ``_last_test`` drops a record without ``chars`` and ``generation_ms``: the test needs them.
LAST_TEST = {"at": "2026-11-27T10:00:00+00:00", "generation_id": "g", "chars": 12, "generation_ms": 300}


@pytest.fixture
def tts_path():
    """The isolated test ``tts.json``, absent before and after the test, with its lock file."""
    path = get_tts_config_path()
    path.unlink(missing_ok=True)
    yield path
    path.unlink(missing_ok=True)
    path.with_name(path.name + ".lock").unlink(missing_ok=True)


def _entry(**overrides) -> dict:
    return {
        "id": "a",
        "name": "Gemini",
        "model": "google/gemini-3.8-flash-lite-tts",
        "voice": "Kore",
        "response_format": "pcm",
        "speed": None,
        "instructions": "",
        "note": "",
        "validated": None,
        "last_test": None,
        **overrides,
    }


def test_concurrent_client_write_and_last_test_lose_nothing(tts_path, monkeypatch):
    write_tts_config({"configs": [_entry()]})
    # Both threads meet after their read. Without the lock they both read the old file, and the
    # second write erases the first. With the lock the second reader waits for the first write:
    # the lock that refuses it breaks the barrier, and the second reader reads the new file.
    barrier = threading.Barrier(2, timeout=0.5)
    real_read = tts_config.read_tts_config
    real_flock = fcntl.flock

    def flock_and_tell(descriptor, operation):
        if operation == fcntl.LOCK_EX:
            try:
                real_flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                # The other thread holds the lock: it is the proof that this one cannot read yet.
                # The reader inside the lock stops waiting for it.
                barrier.abort()
        real_flock(descriptor, operation)

    monkeypatch.setattr(fcntl, "flock", flock_and_tell)

    def read_then_meet() -> dict:
        config = real_read()
        try:
            barrier.wait()
        except threading.BrokenBarrierError:
            pass
        return config

    monkeypatch.setattr(tts_config, "read_tts_config", read_then_meet)
    errors = []

    def run(function, *args) -> None:
        try:
            function(*args)
        except BaseException as error:
            errors.append(error)

    threads = [
        threading.Thread(target=run, args=(write_client_tts_config, {"configs": [_entry(name="Renamed")]})),
        threading.Thread(target=run, args=(record_last_test, "a", LAST_TEST)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not any(thread.is_alive() for thread in threads)
    assert errors == []

    entry = orjson.loads(tts_path.read_bytes())["configs"][0]
    assert entry["name"] == "Renamed"
    assert entry["last_test"]["generation_id"] == "g"


def test_corrupt_file_still_reads_as_empty_under_the_lock(tts_path):
    tts_path.write_bytes(b"not json")
    valid = {"configs": [_entry(name="Valid")]}

    written = write_client_tts_config(valid)

    assert written["configs"][0]["name"] == "Valid"
    assert orjson.loads(tts_path.read_bytes()) == written
