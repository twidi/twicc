"""Test settings for pytest-django.

No test may touch a live instance: the data dir, the provider homes and the
instance configuration all come from a throwaway directory, whatever the
environment the suite is launched from (the main repo, a worktree, an agent
session that inherits the backend's ``TWICC_DATA_DIR``).
"""

import atexit
import fcntl
import os
import shutil
import tempfile
from pathlib import Path

from twicc import paths

# --- Temporary files in memory ------------------------------------------------
# SQLite and the search index flush each commit to the disk from native code:
# 13 to 70 ms of pure waiting per commit on a disk, nothing on a memory
# filesystem, for the same code. Every temporary file of a run therefore goes
# to memory: the throwaway root below, pytest's ``tmp_path`` directories, the
# files of the child processes. None outlives the run. Set this switch to keep
# them on the disk, where pytest keeps the directories of the last three runs.
TMP_ON_DISK_SWITCH = "TWICC_TEST_TMP_ON_DISK"
# The POSIX shared-memory mount of Linux. Absent elsewhere (macOS): the files
# stay on the disk.
_MEMORY_FILESYSTEM = Path("/dev/shm")
# A full run peaks around 33 MiB. Allow for larger fixtures and filesystem overhead.
_MEMORY_PER_RUN = 48 * 1024 * 1024
# The descriptor of the lock on this run's directory, held until the process ends.
_run_lock: int | None = None


def _remove_tree(path: Path) -> None:
    """Remove a directory tree, the directories a test left read-only included."""
    def writable_parent(function, failed, _error):
        os.chmod(os.path.dirname(failed), 0o700)
        function(failed)

    try:
        shutil.rmtree(path, onexc=writable_parent)
    except OSError:
        shutil.rmtree(path, ignore_errors=True)


def _remove_run(directory: Path, owner: int) -> None:
    # A forked child that ends through ``sys.exit`` runs the exit functions too.
    if os.getpid() == owner:
        _remove_tree(directory)
        Path(f"{directory}.lock").unlink(missing_ok=True)


def _memory_tmp_dir() -> Path | None:
    """Create this run's temporary directory in memory; ``None`` when the files stay on the disk.

    The directory name carries no product name: the hermetic calls refuse a
    working directory whose path shows it (``twicc.providers.hermetic``).
    A killed run removes nothing, and its files would hold memory until the
    next boot: each run holds a lock on its directory, and removes the
    directories whose lock is free.
    """
    global _run_lock
    if os.environ.get(TMP_ON_DISK_SWITCH) or not _MEMORY_FILESYSTEM.is_dir():
        return None
    runs = _MEMORY_FILESYSTEM / f"tw-tests-{os.getuid()}"
    inherited = Path(tempfile.gettempdir())
    if inherited.is_relative_to(runs):
        # A child of a test process: its files go with its parent's.
        return inherited
    try:
        runs.mkdir(mode=0o700, exist_ok=True)
        with open(runs / "runs.lock", "w") as creation:
            # One process at a time: no run is seen between its directory and its lock.
            fcntl.flock(creation, fcntl.LOCK_EX)
            active_runs = 0
            for stale in [entry for entry in runs.iterdir() if entry.is_dir()]:
                with open(f"{stale}.lock", "w") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        active_runs += 1
                        continue
                    _remove_tree(stale)
                    Path(lock.name).unlink(missing_ok=True)
            # Concurrent runs can still have empty directories when we check the free space.
            space = shutil.disk_usage(runs)
            if space.free < _MEMORY_PER_RUN or space.total < (active_runs + 1) * _MEMORY_PER_RUN:
                return None
            directory = Path(tempfile.mkdtemp(dir=runs))
            _run_lock = os.open(f"{directory}.lock", os.O_CREAT | os.O_WRONLY, 0o600)
            fcntl.flock(_run_lock, fcntl.LOCK_EX)
    except OSError:
        return None
    atexit.register(_remove_run, directory, os.getpid())
    return directory


_memory_tmp = _memory_tmp_dir()
TEMP_FILES_IN_MEMORY = _memory_tmp is not None
if TEMP_FILES_IN_MEMORY:
    os.environ["TMPDIR"] = tempfile.tempdir = str(_memory_tmp)

# One throwaway root per pytest process, removed when it exits — otherwise
# every run would leave one more directory behind in the temp dir.
_TEST_ROOT = Path(tempfile.mkdtemp(prefix="twicc-test-")).resolve()
atexit.register(shutil.rmtree, _TEST_ROOT, True)

# --- Data dir isolation -------------------------------------------------------
# Everything below runs BEFORE the ``twicc.settings`` star-import, which creates
# the data dir tree and the secret key at import. Only ``twicc/__init__`` ran
# before this module: it loaded the ``.env`` of the data dir the suite
# inherited, and wrote nothing.
#
# 1. Forbid the real data dirs: ``get_data_dir()`` raises for them and for
#    everything below them, so a test that drops or overrides the isolation
#    fails loudly instead of writing into a live instance (on 2026-10-17 a run
#    replaced the developer's ``~/.twicc/settings.json`` with defaults). A dir
#    that contains the test root (``TWICC_DATA_DIR=/tmp``) cannot be forbidden.
paths._forbid_data_dirs(*(
    data_dir for data_dir in (paths.DEFAULT_DATA_DIR, paths.get_data_dir())
    if not _TEST_ROOT.is_relative_to(data_dir.resolve())
))
# 2. Undo the ``.env`` load: an instance's configuration must not change what
#    the tests observe. The loader stays marked as done, so it never runs again.
paths._undo_env_load()
# 3. Drop the TwiCC configuration inherited from the environment too: an agent
#    session inherits the backend's whole environment, ``.env`` values included
#    (``TWICC_PASSWORD_HASH``, ``TWICC_DEBUG``, ``TWICC_BIN`` pointing at the main
#    repo, ``TWICC_REMOTE_URL``…). Kept: the switches that opt a run into extra
#    tests; a test that needs any other variable sets it itself.
_TEST_SWITCHES = frozenset({
    "TWICC_CLAUDE_INTEGRATION", "TWICC_CODEX_INTEGRATION", "TWICC_UPDATE_FIXTURES", "TWICC_TIMELINE_BENCH",
    "TWICC_TIMELINE_BENCH_HOSTILE", "TWICC_TIMELINE_BENCH_DB", "TWICC_TIMELINE_BENCH_DISK", TMP_ON_DISK_SWITCH,
})
for _key in [key for key in os.environ if key.startswith("TWICC_") and key not in _TEST_SWITCHES]:
    del os.environ[_key]
# 4. Point the data dir at the throwaway root. ``DEFAULT_DATA_DIR`` keeps the
#    real path on purpose: a test that unsets the variable hits the guard of
#    step 1, and the tmux socket names stay suffixed (the bare ``twicc`` names
#    belong to the production instance).
TEST_DATA_DIR = _TEST_ROOT / "data"
TEST_DATA_DIR.mkdir()
os.environ[paths.TWICC_DATA_DIR_ENV] = str(TEST_DATA_DIR)

from twicc.settings import *  # noqa: E402, F401, F403

from twicc import provider_homes  # noqa: E402

# Isolate the provider homes: no test may read or write the developer's real
# ``~/.claude`` / ``~/.codex`` (nor reach the real keychain entry — hence a
# credentials dir set to a PATH, never empty). Order matters: by the time the
# star-import above returned, the provider ``constants`` modules were imported
# and ``twicc.settings`` had resolved and cached the homes. Nothing on the read
# side is evaluated at import (every path is computed from ``provider_homes`` at
# call time), so setting the variables now and resetting the resolver's cache
# is enough. ``ensure_env_loaded()`` is a no-op (see step 2 above), so it
# neither overrides nor drops these values.
os.environ["CLAUDE_CONFIG_DIR"] = str(_TEST_ROOT / "claude")
os.environ["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = str(_TEST_ROOT / "claude-credentials")
os.environ["CODEX_HOME"] = str(_TEST_ROOT / "codex")
provider_homes.reset_cache()
CLAUDE_CONFIG_DIR = provider_homes.claude_config_dir().path
CLAUDE_SECURE_STORAGE_DIR = provider_homes.claude_secure_storage_dir().path
CODEX_HOME = provider_homes.codex_home().path
PROVIDER_HOMES_DESCRIPTION = provider_homes.describe_provider_homes()

# Use in-memory SQLite for tests
DATABASES = {
    "default": {
        "ENGINE": "twicc.db.backends.runtime",
        "NAME": ":memory:",
    }
}

# Fixed key: tests must not depend on the developer's real <data_dir>/secret-key
# (twicc.settings loads or creates it at import).
SECRET_KEY = "test-secret-key"

# Disable password protection in tests. The setting is otherwise sourced from
# the developer's local ``.env`` via :mod:`twicc.settings`, which would make
# every test that hits the HTTP stack require an authenticated session.
TWICC_PASSWORD_HASH = ""
TWICC_ALLOW_INSECURE_REMOTE = False

# Same reasoning for the dev-worktree bypass: a suite run from a worktree
# inherits devctl's variable, and a test asserting a refusal would silently
# pass through instead. Tests that want it opt in explicitly.
TWICC_DEV_LOCAL_BYPASS = False

# No statistics consumer started with the DB writer: on the shared-cache memory
# DB, the consumer's concurrent queue read makes a writer's append fail at once
# ("database table is locked"). Tests that need the real consumer with the
# writer opt in through the ``settings`` fixture.
TWICC_STATISTICS_CONSUMER_AUTOSTART = False

# No thread lanes: on the shared-cache memory DB, two threads get "database
# table is locked". Lane tests turn them on with the ``lane_db`` fixture
# (tests/thread_lanes_helpers.py), on a WAL database file.
THREAD_LANES_ENABLED = False

# Never freeze the test process heap: tests that run the startup coordinator would
# keep every object of the suite out of garbage collection.
GC_FREEZE_ENABLED = False

# Disable logging during tests
LOGGING = {
    "version": 1,
    "disable_existing_loggers": True,
    "handlers": {},
    "loggers": {},
}

# Test compute version
CLAUDE_CODE_COMPUTE_VERSION = 99
