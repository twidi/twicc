"""Pytest configuration for Django tests."""

import asyncio
import gc
import inspect
import itertools
import os
import re
import shutil
import socketserver
from collections import defaultdict, deque
from datetime import timedelta
from functools import partialmethod
from pathlib import Path
from typing import NamedTuple

import django
import pytest
from django.conf import settings

from twicc import provider_homes

from tests.codex_agent_run_fixtures import T0
from tests.orphan_watchdog import start_orphan_watchdog

pytest_plugins = [
    "tests.async_question_helpers",
    "tests.content_storage_helpers",
    "tests.migration_templates",
    "tests.thread_lanes_helpers",
]

# The clock of ``frozen_now``: one day after the agent-run fixture lines, so
# their sessions stay hot (the cold policy starts at 30 days).
NOW = T0 + timedelta(days=1)


# One counter per directory name prefix, for the whole run (see ``tmp_path``).
_tmp_path_numbers = defaultdict(itertools.count)
# The ``tmp_path`` directories to remove when the running test is over.
_finished_tmp_paths: list[Path] = []

# The tests marked ``real_retry_delays``, and the retry callables they get back (see ``isolated_process_state``).
_real_retry_delay_tests: set[str] = set()
_real_retry_callables: list[tuple] = []


@pytest.fixture
def tmp_path(request, tmp_path_factory) -> Path:
    """pytest's ``tmp_path``, minus its cost that grows with the run.

    pytest numbers each test's directory by listing the whole base temp dir,
    which by then holds a directory and a ``*current`` symlink for every test
    that ran before: quadratic over the suite, about ten seconds of the full
    run. Here the number comes from a counter and the directory sits in one
    folder per test module, so nothing is listed. Same name prefix (the test
    name, sanitized, cut to 30 characters, then a dash before the number) and
    same base temp dir, hence the same retention across runs. The
    ``tmp_path_retention_policy`` option is not honoured: this project keeps
    pytest's default (keep everything).

    In memory (the default, see ``twicc.settings_test``), no file outlives the
    run: the directory is removed once its test is over (see
    ``pytest_runtest_protocol``), so that the run holds the files of one test
    at a time.
    """
    from twicc.settings_test import TEMP_FILES_IN_MEMORY

    module = re.sub(r"\W", "_", request.node.path.stem)
    name = re.sub(r"\W", "_", request.node.name)[:30]
    # The dash cannot occur in the sanitized name: "test_x1" + 0 and
    # "test_x" + 10 stay distinct.
    path = tmp_path_factory.getbasetemp() / module / f"{name}-{next(_tmp_path_numbers[(module, name)])}"
    path.mkdir(mode=0o700, parents=True)
    if TEMP_FILES_IN_MEMORY:
        _finished_tmp_paths.append(path)
    return path


@pytest.fixture
def disk_tmp_path():
    """A private directory outside the temporary mount for tests that need more space or execution."""
    import tempfile

    cache = Path(__file__).resolve().parents[1] / ".pytest_cache"
    cache.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as directory:
        yield Path(directory)


@pytest.fixture
def compute_executor_started():
    """Give direct watcher and compute-adapter tests their runtime worker."""
    from twicc.providers.compute_executor import start_compute_executor, stop_compute_executor

    start_compute_executor()
    try:
        yield
    finally:
        asyncio.run(stop_compute_executor())


def _drop_unused_django_fixtures(items) -> None:
    """Take pytest-django's autouse fixtures away from the tests they do nothing for.

    Each one is set up and torn down around every test to find, most of the
    time, that the test did not ask for its feature: about a third of a
    millisecond per test, several seconds over the suite. A fixture stays
    wherever its marker, its fixture or its feature is present.
    """
    from _pytest.unittest import TestCaseFunction

    sites = "django.contrib.sites" in settings.INSTALLED_APPS
    for item in items:
        names = getattr(item, "fixturenames", None)
        if names is None:
            continue
        unused = set()
        if "live_server" not in names:
            unused.add("_live_server_helper")
        if item.get_closest_marker("urls") is None:
            unused.add("_django_set_urlconf")
        if item.get_closest_marker("django_isolate_apps") is None and "django_isolated_apps" not in names:
            unused.add("_django_isolate_apps")
        if item.get_closest_marker("ignore_template_errors") is None:
            unused.add("_template_string_if_invalid_marker")
        if not sites:
            unused.add("_django_clear_site_cache")
        if "mailoutbox" not in names:
            unused.add("_dj_autoclear_mailbox")
        if not isinstance(item, TestCaseFunction):
            unused.add("_django_setup_unittest")
        if item.get_closest_marker("django_db") is None:
            unused.add("_django_db_marker")
        names[:] = [name for name in names if name not in unused]


def pytest_collection_modifyitems(items):
    """Remove the per-test limit when a real-runtime test or benchmark is switched on."""
    _real_retry_delay_tests.update(item.nodeid for item in items if item.get_closest_marker("real_retry_delays"))
    _drop_unused_django_fixtures(items)
    if any(
        value == "1" and re.fullmatch(r"TWICC_\w*(?:INTEGRATION|BENCH|BENCHMARK)", name)
        for name, value in os.environ.items()
    ):
        for item in items:
            item.add_marker(pytest.mark.timeout(0))


def pytest_configure(config):
    """Configure Django settings before tests run."""
    start_orphan_watchdog()
    config.addinivalue_line(
        "markers", "real_retry_delays: keep the compute retry waits at their real length (see short_compute_retry_defaults)",
    )
    config.addinivalue_line(
        "markers", "frozen_now_at(instant): the instant ``frozen_now`` freezes instead of NOW (see frozen_now)",
    )
    # A developer's ``commit.gpgsign`` starts gpg for each commit a test makes (about half a second).
    os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="commit.gpgsign", GIT_CONFIG_VALUE_0="false")
    if not settings.configured:
        settings.configure()
    django.setup()
    # Every statement waits on a shared-cache table lock (see the module).
    from tests import dead_thread_connections, shared_cache_locks

    shared_cache_locks.install()
    # Ended threads' connections are closed after each test (see the module).
    dead_thread_connections.install()
    _skip_request_fixture_signature()
    _track_quiet_loggers()
    _remember_fixture_parents()
    _skip_empty_capture_reads()
    # A young-generation collection every 10,000 allocations instead of 2,000: the suite allocates
    # mostly short-lived objects. Fewer of them survive into the older generations, and fewer full
    # collections follow (a fifth less collection time, a second less per two minutes of tests).
    # The same garbage goes, only later; a test that needs a release collects it itself.
    gc.set_threshold(10_000, *gc.get_threshold()[1:])


# ``FDCapture.snap`` of the pytest version ``_skip_empty_capture_reads`` replaces (SHA-256 of its source).
_FD_CAPTURE_SNAP = "df52922f174ccef8d26243a5fe5b54e00a3f3d846536cc9878735b91ba51fa1a"


def _skip_empty_capture_reads():
    """Read a captured output file only when something was written to it.

    pytest reads the files that capture stdout and stderr after each of setup,
    call and teardown: six reads per test, each two seeks, a read and a
    truncation, even when the test wrote nothing (nearly always). An empty file
    gives the same result without them: nothing to read, and its position is
    already at its start (each read ends with a seek to the start and a
    truncation, and only a write moves it). Its size tells whether anything was
    written since, whatever the writer (this process or a child process).

    With another pytest version, whose code can differ, nothing is replaced.
    """
    import hashlib

    from _pytest.capture import FDCapture

    real = FDCapture.snap
    if hashlib.sha256(inspect.getsource(real).encode()).hexdigest() != _FD_CAPTURE_SNAP:
        return
    # Bound now: a test can replace ``os.fstat``, and pytest reads its output before undoing that.
    fstat = os.fstat

    def snap(self):
        self._assert_state("snap", ("started", "suspended"))
        if not fstat(self.tmpfile.fileno()).st_size:
            return self.EMPTY_BUFFER
        return real(self)

    FDCapture.snap = snap


# ``FixtureManager._matchfactories`` of the pytest version ``_remember_fixture_parents`` replaces (SHA-256 of its source).
_MATCH_FACTORIES = "27196ef72b0cfff31ddb8023a175c154e9be1203d5e71143bf21e7a421776f00"


def _remember_fixture_parents():
    """Look up a test's fixtures without listing its parents again for each fixture name.

    At collection, pytest looks up each fixture a test can use, its autouse
    ones included: some sixty names per test, about a million lookups over the
    suite. Each lookup lists the parents of the test again, in two sets. Here
    the sets of the last node are kept: the lookups of one test reuse them. The
    parents of a node never change.

    The replaced method is pytest's own code with the kept sets. With another
    pytest version, whose code can differ, nothing is replaced.
    """
    import hashlib

    from _pytest.fixtures import FixtureManager

    if hashlib.sha256(inspect.getsource(FixtureManager._matchfactories).encode()).hexdigest() != _MATCH_FACTORIES:
        return
    # ``(node, parent nodes, parent node ids)``, replaced as one value: a lookup from another thread
    # never reads the sets of another node.
    last = [None]

    def _matchfactories(self, fixturedefs, node):
        kept = last[0]
        if kept is None or kept[0] is not node:
            parent_nodes = set(node.iter_parents())
            kept = last[0] = (node, parent_nodes, {n.nodeid for n in parent_nodes})
        _, parent_nodes, parentnodeids = kept
        for fixturedef in fixturedefs:
            if fixturedef.node is not None:
                if fixturedef.node in parent_nodes:
                    yield fixturedef
            elif fixturedef.baseid in parentnodeids:
                yield fixturedef

    FixtureManager._matchfactories = _matchfactories


# ``catching_logs.__enter__`` of the pytest version ``_track_quiet_loggers`` replaces (SHA-256 of its source).
_CATCHING_LOGS_ENTER = "3b13ac3d5172e0b55903ead73bb72cd118269fa9c6196921d0c77a3ce46cb656"


def _track_quiet_loggers():
    """Find the loggers that do not propagate without a scan of every logger.

    pytest attaches its capture handlers to the root logger and to each logger
    that does not propagate. It looks for them among all the loggers of the
    process, six times per test (two handlers for each of setup, call and
    teardown): several seconds over the suite, for a handful of loggers. Here
    ``Logger.propagate`` records the loggers that turn it off, and pytest's
    attachment reads that record: the same loggers, at the same moments.

    The replaced method is pytest's own code minus the scan. With another
    pytest version, whose code can differ, nothing is replaced.
    """
    import hashlib
    import logging
    import threading
    import weakref

    from _pytest.logging import catching_logs

    if hashlib.sha256(inspect.getsource(catching_logs.__enter__).encode()).hexdigest() != _CATCHING_LOGS_ENTER:
        return
    registered = logging.root.manager.loggerDict
    lock = threading.Lock()
    quiet = weakref.WeakSet(
        logger for logger in list(registered.values()) if isinstance(logger, logging.Logger) and not logger.propagate
    )

    def propagate(self):
        return self.__dict__.get("propagate", True)

    def set_propagate(self, value):
        self.__dict__["propagate"] = value
        with lock:
            if value:
                quiet.discard(self)
            else:
                quiet.add(self)

    logging.Logger.propagate = property(propagate, set_propagate)

    def enter(self):
        root_logger = logging.getLogger()
        if self.level is not None:
            self.handler.setLevel(self.level)
        root_logger.addHandler(self.handler)
        self.attached_loggers.append(root_logger)
        with lock:
            candidates = list(quiet)
        for logger in candidates:
            # As pytest's scan: only a logger of the registry, never the root.
            if logger is not root_logger and registered.get(logger.name) is logger:
                logger.addHandler(self.handler)
                self.attached_loggers.append(logger)
        if self.level is not None:
            self.orig_level = root_logger.level
            root_logger.setLevel(min(self.orig_level, self.level))
        return self.handler

    catching_logs.__enter__ = enter


def _skip_request_fixture_signature():
    """Do not inspect the signature of the ``request`` pseudo-fixture each time a fixture asks for it.

    pytest builds a new fixture definition around ``lambda: request`` for every
    ``request`` argument (several per test: ``tmp_path``, pytest-django's
    markers...) and reads the lambda's signature each time, to learn that it
    takes no argument: about eight seconds over the run. A pytest that no
    longer has these internals keeps its own behaviour.
    """
    from _pytest import fixtures

    real = getattr(fixtures, "getfuncargnames", None)
    if real is None or not hasattr(fixtures, "RequestFixtureDef"):
        return

    def getfuncargnames(function, *args, **kwargs):
        if getattr(function, "__qualname__", None) == "RequestFixtureDef.__init__.<locals>.<lambda>":
            return ()
        return real(function, *args, **kwargs)

    fixtures.getfuncargnames = getfuncargnames


def _freeze_heap():
    """Keep every object alive now out of the later full garbage collections.

    A full collection visits every tracked object. The heap of a run holds
    every test item, module and class of the suite, then what each module
    imports and caches: a full pass took half a second, and tests and fixtures
    that check a release ask for one (66 seconds over a run). Frozen objects
    are skipped. Collect first, so no garbage is frozen. An object created by
    a later test is not frozen: its release is collected and observed as
    before, and ``gc.get_objects()`` still lists it.
    """
    gc.collect()
    gc.freeze()


def pytest_collection_finish(session):
    _freeze_heap()


# The session fixtures that stay set up until the end of the run (see ``_drop_settled_session_fixtures``).
_settled_session_fixtures: set = set()


def _settled(definition, definitions) -> bool:
    """Whether a session fixture is set up and stays so: no parameter, no failure, and the same for all it requests."""
    if definition in _settled_session_fixtures:
        return True
    result = definition.cached_result
    if definition.scope != "session" or definition.params is not None or result is None or result[2] is not None:
        return False
    for name in definition.argnames:
        if name == "request":
            continue
        requested = definitions.get(name)
        if not requested or not _settled(requested[-1], definitions):
            return False
    _settled_session_fixtures.add(definition)
    return True


def _drop_settled_session_fixtures(item) -> None:
    """Take the session fixtures that are already set up away from the test.

    pytest asks for each fixture of a test again at its setup, to find that a
    session fixture has its value: about fifteen such requests per test, a
    sixth of a millisecond, three seconds over the suite. A session fixture
    without parameter keeps its value until the end of the run, so the request
    changes nothing. A fixture the test function receives as an argument
    stays, and a fixture that requests a dropped one still gets its value.
    """
    info = getattr(item, "_fixtureinfo", None)
    if info is None:
        return
    names, definitions = info.names_closure, info.name2fixturedefs
    kept = [
        name for name in names
        if name in info.argnames or not (definitions.get(name) and _settled(definitions[name][-1], definitions))
    ]
    if len(kept) != len(names):
        names[:] = kept


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    """Freeze again after the last test of each module: what its tests imported and cached stays.

    Remove the test's ``tmp_path`` directory here, not in the fixture: at its
    teardown, the ``os`` functions a test replaced can still be in place.
    """
    _drop_settled_session_fixtures(item)
    result = yield
    while _finished_tmp_paths:
        # A directory left read-only stays until the end of the run.
        shutil.rmtree(_finished_tmp_paths.pop(), ignore_errors=True)
    if nextitem is None or nextitem.path != item.path:
        _freeze_heap()
    return result


@pytest.fixture(autouse=True, scope="session")
def django_client_local_host():
    """Pair Django's default loopback client with a real local Host.

    The sync factory omits Host. The async factory prepends testserver even
    when the caller provides a Host. Keep explicit test headers intact.
    """
    from django.test import AsyncRequestFactory, RequestFactory

    base_environ = RequestFactory._base_environ
    generic = AsyncRequestFactory.generic

    def local_environ(self, **request):
        environ = base_environ(self, **request)
        environ.setdefault("HTTP_HOST", "localhost")
        return environ

    class LocalHostFactory:
        """Intercept only the request built by generic(). Raw ASGI scopes stay intact."""

        def __init__(self, factory):
            self.factory = factory
            self.defaults = factory.defaults
            # Django stores constructor headers as WSGI keys. generic()
            # merges per-request ASGI keys over them before encoding.
            if "HTTP_HOST" in self.defaults:
                self.defaults = self.defaults.copy()
                self.defaults["HOST"] = self.defaults.pop("HTTP_HOST")

        def __getattr__(self, name):
            return getattr(self.factory, name)

        def request(self, **request):
            headers = request["headers"]
            if headers and headers[0] == (b"host", b"testserver"):
                if any(name == b"host" for name, _ in headers[1:]):
                    headers.pop(0)
                else:
                    headers[0] = (b"host", b"localhost")
            return self.factory.request(**request)

    def local_generic(self, *args, **kwargs):
        return generic(LocalHostFactory(self), *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(RequestFactory, "_base_environ", local_environ)
        patch.setattr(AsyncRequestFactory, "generic", local_generic)
        yield


@pytest.fixture(autouse=True, scope="session")
def warm_compute_workers():
    """Start the compute workers from the preloaded forkserver (see :mod:`tests.warm_spawn`)."""
    from multiprocessing import forkserver

    from tests.warm_spawn import WarmSpawnProcess
    from twicc.providers import background_compute_task

    context = background_compute_task._mp_ctx
    context.Process = WarmSpawnProcess
    # The forkserver imports its preload (about 2 s) while the test database is created,
    # not inside the first test that starts a worker, whose deadlines it would eat.
    forkserver.ensure_running()
    yield
    del context.Process


@pytest.fixture(autouse=True, scope="session")
def kept_test_database():
    """Fill the test database from the file an earlier run kept (see :mod:`tests.migration_cache`).

    Django fills a new test database with its ``migrate`` command, which it looks up when it creates
    the database. The first ``migrate`` of the run on an in-memory database is that one: it copies
    the kept file, or runs and keeps its result. Every other command runs unchanged.
    """
    from django.core import management
    from django.db import connections

    from tests import migration_cache

    real = management.call_command
    name = "test-database.sqlite3"

    def call_command(command, *args, **options):
        database = connections[options["database"]] if command == "migrate" and "database" in options else None
        if database is None or not database.is_in_memory_db():
            return real(command, *args, **options)
        management.call_command = real
        database.ensure_connection()
        if migration_cache.restore_into(name, database.connection):
            return None
        result = real(command, *args, **options)
        migration_cache.keep_from(name, database.connection)
        return result

    management.call_command = call_command
    yield
    management.call_command = real


@pytest.fixture(autouse=True, scope="session")
def fast_transactional_flush():
    """End a ``transaction=True`` test by emptying only the tables that hold rows.

    Django ends such a test with the ``flush`` command: it builds an argument
    parser, lists the tables through introspection, then deletes from every
    model table, about fifty statements for the two or three tables a test
    filled. That was twelve seconds over the run. Here two reads name the
    model tables that exist and hold a row, and Django's own flush statements
    run for those tables only, in the same transaction as before. The result
    is the same: every model table is empty.

    As before this fixture, the flush sends no ``post_migrate`` signal (its
    only receiver recreates the ``contenttypes`` rows, which neither TwiCC nor
    a test reads; a real ``migrate`` still sends it), and the shared memory
    database is compacted once half its pages are free: a flush keeps the
    pages of the rows it deletes, scale tests leave tens of megabytes of them,
    and every later WAL fixture copies them.

    A test class that limits its applications or restores serialized data, and
    any database that is not SQLite, keep Django's teardown.
    """
    from unittest.mock import patch

    from django.apps import apps
    from django.core.management.color import no_style
    from django.db import connections
    from django.test import TransactionTestCase

    real = TransactionTestCase._fixture_teardown
    model_tables = {}

    def managed_tables(database):
        # ``get_models`` returns the same list until the registry changes.
        models = apps.get_models()
        entry = model_tables.get(database.alias)
        if entry is None or entry[0] is not models:
            entry = model_tables[database.alias] = (models, frozenset(database.introspection.django_table_names()))
        return entry[1]

    def flush(database):
        quote = database.ops.quote_name
        with database.cursor() as cursor:
            cursor.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            tables = sorted(managed_tables(database).intersection(name for name, in cursor.fetchall()))
            if not tables:
                return
            cursor.execute(" UNION ALL ".join(
                f"SELECT {index} WHERE EXISTS (SELECT 1 FROM {quote(table)})" for index, table in enumerate(tables)
            ))
            filled = [tables[index] for index, in cursor.fetchall()]
        if not filled:
            return
        database.ops.execute_sql_flush(database.ops.sql_flush(no_style(), filled))
        if database.creation.is_in_memory_db(database.settings_dict["NAME"]):
            with database.cursor() as cursor:
                cursor.execute("PRAGMA freelist_count")
                free = cursor.fetchone()[0]
                if free >= 256:
                    cursor.execute("PRAGMA page_count")
                    if free * 2 >= cursor.fetchone()[0]:
                        cursor.execute("VACUUM")

    def fixture_teardown(test):
        names = test._databases_names(include_mirrors=False)
        if (test.available_apps is not None or test.serialized_rollback
                or any(connections[name].vendor != "sqlite" for name in names)):
            return real(test)
        for name in names:
            flush(connections[name])

    with patch.object(TransactionTestCase, "_fixture_teardown", fixture_teardown):
        yield


@pytest.fixture(autouse=True, scope="session")
def fast_test_server_shutdown():
    """Let a test HTTP server notice ``shutdown()`` within 10 ms instead of 500 ms.

    ``serve_forever`` checks the shutdown request once per ``poll_interval``
    (0.5 s by default) and ``shutdown()`` waits for that check: each stopped
    test server cost half a second of pure waiting. A call that passes its own
    interval keeps it.
    """
    from unittest.mock import patch

    fast = partialmethod(socketserver.BaseServer.serve_forever, poll_interval=0.01)
    with patch.object(socketserver.BaseServer, "serve_forever", fast):
        yield


@pytest.fixture(autouse=True, scope="session")
def fast_command_result_polls():
    """Poll a command's result every 5 ms instead of every 100 ms.

    A CLI, RPC or MCP command submits its request, then reads the result once
    per ``POLL_INTERVAL_SECONDS``: each command of a test waited up to 100 ms
    for a result that was ready at once. The interval only bounds that wait.
    """
    from unittest.mock import patch

    from twicc.cli._drop_request import polling, transport

    with patch.object(polling, "POLL_INTERVAL_SECONDS", 0.005), patch.object(transport, "POLL_INTERVAL_SECONDS", 0.005):
        yield


@pytest.fixture(autouse=True, scope="session")
def built_cli_commands_once():
    """Build the Click command tree of a Typer application once, not at each invocation.

    ``CliRunner.invoke`` and ``app()`` rebuild the whole tree (every command,
    its signature and its type hints) before each call: about ten seconds over
    the run for the TwiCC CLI. The tree depends only on what is registered on
    the application, and an invocation keeps its state in its own Click
    context. An application that gains a command or a group is built again.
    """
    from unittest.mock import patch

    import typer.main
    import typer.testing

    real = typer.main.get_command
    built = {}

    def registrations(app):
        if app is None:
            return None
        return (len(app.registered_commands), app.registered_callback,
                tuple((group.typer_instance, registrations(group.typer_instance)) for group in app.registered_groups))

    def get_command(app):
        # The cached entry keeps the application alive, so its id is never reused.
        state = registrations(app)
        entry = built.get(id(app))
        if entry is None or entry[1] != state:
            entry = built[id(app)] = (app, state, real(app))
        return entry[2]

    with patch.object(typer.main, "get_command", get_command), patch.object(typer.testing, "_get_command", get_command):
        yield


@pytest.fixture
def monotonic_clock():
    """Advance deterministic CLI polling without waiting on wall time."""
    from types import SimpleNamespace

    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    return SimpleNamespace(monotonic=lambda: now[0], sleep=sleep)


@pytest.fixture
def small_compute_pages(monkeypatch):
    """Cross the real publication phase boundaries with small page budgets.

    Continuation tests need several pages and a nested tree, rather than
    hundreds of interchangeable rows. The dedicated lifecycle, validation,
    and history-fact tests retain the production budgets and scale fixtures.
    """
    from functools import partial
    from types import SimpleNamespace

    from twicc.core.content_storage import extraction, validation
    from twicc.providers import compute_lifecycle, history_facts

    monkeypatch.setattr(extraction, "ROW_BUDGET", 2)
    monkeypatch.setattr(compute_lifecycle, "STOP_AGENT_BUDGET", 2)
    monkeypatch.setattr(history_facts, "_FACT_PAGE_SIZE", 2)
    monkeypatch.setattr(validation, "prepare_validation_page", partial(validation.prepare_validation_page, row_budget=2))
    for name in ("prepare_fact_delete_page", "prepare_fact_insert_page"):
        monkeypatch.setattr(history_facts, name, partial(getattr(history_facts, name), row_budget=2))
    return SimpleNamespace(items=5, agents=3, facts=5, page_size=2)


@pytest.fixture
def metadata_publication(monkeypatch):
    """Publish producer metadata without running the content-storage protocol.

    Agent links, run ends, plans, groups, and catalogs need the real compute
    producer, revision guard, and final publisher. Their legacy seed rows do
    not need a complete content extraction and certification on each replay.
    Live ingestion stays real. Storage/publication integration tests do not
    request this fixture and retain the complete protocol.
    """
    from twicc.core.content_storage import extraction

    monkeypatch.setattr(extraction, "prepare_compute_result", lambda message: message)
    monkeypatch.setattr(extraction, "finish_storage_result", lambda message: None)


@pytest.fixture
def metadata_rows(monkeypatch, metadata_publication):
    """Seed normalized legacy rows for agent-run business scenarios.

    Batch scenarios already seed legacy rows. Live scenarios use the same
    representation here, while retaining real slicing, provider hooks,
    history facts, links, run ends, lifecycle fields, and revision guards.
    Content extraction, ownership, and certificates run in the dedicated
    storage, golden replay, and WebSocket integration tests.
    """
    from contextlib import nullcontext
    from importlib import import_module

    from twicc.core.content_storage import ingestion, lifecycle
    from twicc.core.content_storage.readers import effective_current
    from twicc.core.content_storage.state import ensure_storage_incarnation
    from twicc.core.models import SessionItem

    # Its lazy from-import must bind the real function before this fixture
    # replaces the source attribute. Otherwise later storage tests retain
    # the fixture's no-op after monkeypatch restores that source attribute.
    import_module('twicc.providers.compute_lifecycle')

    def initialize(session, **kwargs):
        session.storage_incarnation = ensure_storage_incarnation(session.id)
        if metadata := kwargs.get("metadata"):
            metadata[session.id]["storage_incarnation"] = session.storage_incarnation

    def insert(session, items, **kwargs):
        lines = [item.line_num for item, _ in items]
        rows = SessionItem.objects.filter(session_id=session.id, line_num__in=lines)
        existing = set(rows.values_list("line_num", flat=True))
        for item, _ in items:
            item.content = effective_current(item)
        SessionItem.objects.bulk_create([item for item, _ in items], ignore_conflicts=True)
        return set(rows.values_list("line_num", flat=True)) - existing

    monkeypatch.setattr(lifecycle, "lifecycle_change", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(ingestion, "initialize_ingestion_session", initialize)
    monkeypatch.setattr(ingestion, "ingestion_plaintext_change", lambda *args, **kwargs: nullcontext())
    monkeypatch.setattr(ingestion, "insert_ingested_items", insert)
    monkeypatch.setattr(ingestion, "promote_ingested_items", lambda *args, **kwargs: None)


@pytest.fixture
def agent_run_metadata(monkeypatch, metadata_rows):
    """Keep agent-run scenarios independent of the statistics projection.

    Provider hooks, facts, links, run ends and lifecycle fields stay real.
    Statistics, message counts and cost publication have their own integration
    tests; these scenarios assert only agent-run evidence and run states.
    """
    from twicc.providers import compute_base

    monkeypatch.setattr(compute_base, "item_contributions", lambda queryset: [])
    monkeypatch.setattr(compute_base, "apply_contribution_changes", lambda *args, **kwargs: None)


class _ProcessState(NamedTuple):
    """What ``isolated_process_state`` resets: built once, at the first test (Django is set up by then)."""
    clear_caches: object
    fresh: tuple  # (module, attribute, factory of its per-test value)


_process_state: _ProcessState | None = None


def _load_process_state() -> _ProcessState:
    import threading

    from twicc import backend_stop, pending_session_attributes, projects, synced_settings, title_auto_task
    from twicc.core.content_storage.cold_cache import reset_cold_cache
    from twicc.core.content_storage.dictionaries import reset_dictionary_cache
    from twicc.core.services import question_live_set
    from twicc.core.services import session_rehome
    from twicc.core.services.session_timeline import clear_provider_cache, clear_session_project_overrides

    def clear_caches():
        synced_settings._cache.clear()
        clear_provider_cache()
        clear_session_project_overrides()
        session_rehome.take_pending_rehomes()
        session_rehome._effect_queues.clear()
        session_rehome._effect_runners.clear()
        reset_dictionary_cache()
        reset_cold_cache()
        question_live_set.reset_live_set()

    return _ProcessState(clear_caches, (
        (title_auto_task, "_queued", deque),
        (title_auto_task, "_pending", dict),
        (title_auto_task, "_running", set),
        (title_auto_task, "_wake", lambda: None),
        (projects, "_project_directories", dict),
        (projects, "_project_git_roots", dict),
        # The watcher drops a pending entry when the row commits: never inside a
        # test's rolled-back transaction, so an entry can outlive its test.
        (pending_session_attributes, "_pending", dict),
        # The flag never clears in production: a test that sets it (a server
        # ``handle_exit``, a ``request_shutdown``) must not turn every later
        # crash into an external stop.
        (backend_stop, "_STOP_REQUESTED", threading.Event),
    ))


@pytest.fixture(autouse=True)
def isolated_process_state(request, monkeypatch):
    """Isolate the process-wide state between tests. One fixture: each one costs every test its setup.

    - Caches: session ids recur with different providers; settings,
      dictionaries and content rows change after rollbacks and database
      flushes. The process caches are reset together, before and after the
      test.
    - Title queues, project directory / git-root maps, pending session
      attributes and the "backend stop requested" flag: each test gets its own
      container (a reload rebinds the maps, so tests read them through the
      module, never a kept reference).
    - Compute retry waits stay capped at 10 ms (``short_compute_retry_defaults``)
      except in a test marked ``real_retry_delays``, which gets the original
      callables back: the real stop-aware wait, retry selection and backoff
      values are kept in both cases.
    - After the test, the test database connections of the threads that ended
      are closed. They stay open until here, so the garbage collector never
      closes one inside a SQLite function, which deadlocks the run. Here the
      close runs on the main thread, outside any SQLite function (see
      :mod:`tests.dead_thread_connections`).
    """
    global _process_state
    from tests import dead_thread_connections

    state = _process_state
    if state is None:
        state = _process_state = _load_process_state()
    state.clear_caches()
    for module, name, factory in state.fresh:
        monkeypatch.setattr(module, name, factory())
    if request.node.nodeid in _real_retry_delay_tests:
        for module, name, original in _real_retry_callables:
            monkeypatch.setattr(module, name, original)
    yield
    state.clear_caches()
    dead_thread_connections.close_dead_thread_connections()


@pytest.fixture(autouse=True, scope="session")
def cheap_password_hashes():
    """Hash new passwords with 1 000 PBKDF2 rounds instead of 600 000.

    The real count costs ~0.3 s per hash and per check, and no test is about
    the work factor. The count is written in the hash itself, so
    ``verify_password`` still runs the real check on what was stored.
    """
    from twicc.auth import hashers
    from unittest.mock import patch

    with patch.object(hashers, "_PBKDF2_ITERATIONS", 1000):
        yield


class _ShortSleepAsyncio:
    """``asyncio`` as seen by ``db_writer``, with its sleeps cut to 1 ms."""

    def __getattr__(self, name):
        return getattr(asyncio, name)

    @staticmethod
    async def sleep(delay, result=None):
        return await asyncio.sleep(min(delay, 0.001), result)


@pytest.fixture(autouse=True, scope="session")
def short_db_writer_polls():
    """Cut the DB writer's 50 ms sleeps to 1 ms.

    The writer sleeps 50 ms whenever its queues are empty (so each job waits up
    to 50 ms) and between retries on a full queue. Both are pure latency, never
    an ordering the code relies on: jobs still go through the real queues, lock
    and loop, in the same order.
    """
    from twicc.providers import db_writer
    from unittest.mock import patch

    with patch.object(db_writer, "asyncio", _ShortSleepAsyncio()):
        yield


@pytest.fixture(autouse=True, scope="session")
def short_compute_retry_defaults():
    """Cap the compute retry waits at 10 ms: install stateless wrappers once, retaining the original callables.

    A test marked ``real_retry_delays`` gets the originals back (see ``isolated_process_state``).
    """
    from contextlib import ExitStack
    from unittest.mock import patch

    from twicc.providers import background_compute_task, compute_selection
    from twicc.providers.codex import background_compute

    real_wait = background_compute_task._wait_for_retry_delay
    real_deadline = compute_selection.compute_retry_deadline
    real_read = background_compute_task.read_compute_state

    async def short_wait(stop_event, delay):
        return await real_wait(stop_event, min(delay, 0.01))

    def short_deadline(delay):
        return real_deadline(min(delay, 0.01))

    async def short_read(read, session_ids, stop_event, wait_for_delay=None, stopped=None):
        # The function's default captured the original wait at import time.
        # Explicit test waiters still observe the actual backoff sequence.
        return await real_read(read, session_ids, stop_event,
                               short_wait if wait_for_delay is None else wait_for_delay, stopped)

    with ExitStack() as stack:
        for module in (background_compute_task, background_compute):
            for name, value in (("_wait_for_retry_delay", short_wait), ("compute_retry_deadline", short_deadline),
                                ("read_compute_state", short_read)):
                _real_retry_callables.append((module, name, getattr(module, name)))
                stack.enter_context(patch.object(module, name, value))
        yield
        _real_retry_callables.clear()


@pytest.fixture(autouse=True, scope="session")
def no_fsync():
    """Skip the disk flush of ``os.fsync``: tests never survive a power cut anyway.

    The attachment and upload stores fsync every file and directory they
    write, a few milliseconds each. Nothing a test observes depends on the
    data reaching the disk. The descriptor is still checked, so fsyncing a
    closed or invalid one keeps raising, as the real call does. A test that is
    about fsync (that it is called, or that its failure is handled) patches it
    again on top of this one.
    """
    def checked_fsync(fd):
        os.fstat(fd)

    from unittest.mock import patch

    with patch.object(os, "fsync", checked_fsync):
        yield


@pytest.fixture(autouse=True, scope="session")
def no_real_notification_delivery():
    """Cut the wire at Apprise: no test may reach a real notification service.

    ``settings_test`` now isolates the data dir too, so no test reads the
    developer's live targets any more. This stays as a second line: a test
    that writes a real target into the isolated ``settings.json`` must still
    not reach the service. On 2026-09-09, before that isolation, a full-suite
    run pushed several "Message from alice" events from
    ``test_peer_messages.py`` to the developer's ntfy phone.

    ``async_notify`` is the single network boundary — the only Apprise call
    either send path makes. Stubbing it there leaves every layer above it
    real: the target filters, the presence deferral, ``_spawn``/``_send``, URL
    validation and privacy masking all still run, so tests keep asserting that
    a notification *is* dispatched, and what it contains. Only the delivery is
    dropped, which is exactly what a real success returns (``True``).
    """
    import apprise
    from unittest.mock import patch

    async def _swallow(self, *args, **kwargs):
        return True

    with patch.object(apprise.Apprise, "async_notify", _swallow):
        yield


@pytest.fixture
def fresh_data_dir(tmp_path, monkeypatch) -> Path:
    """An empty data dir of the test's own, in a process pinned to UTC.

    For the code that lists or watches the data dir root (the data dir
    backups): the suite-wide isolated data dir is shared by every test. UTC
    makes "local calendar day" equal to the UTC day; a test that needs another
    zone sets ``TZ`` through ``monkeypatch`` and calls ``time.tzset()``, and
    this fixture's ``undo()`` restores both.
    """
    import time

    path = tmp_path / "data"
    path.mkdir()
    monkeypatch.setenv("TWICC_DATA_DIR", str(path))
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield path
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def db_setup(db):
    """Fixture that provides database access and creates test data helpers."""
    return db


class ProviderHomeDirs(NamedTuple):
    """The two provider homes a test owns (see :func:`provider_home`)."""
    claude: Path
    codex: Path


@pytest.fixture
def provider_home(tmp_path, monkeypatch) -> ProviderHomeDirs:
    """Point both provider homes at fresh directories under ``tmp_path``.

    Sets ``CLAUDE_CONFIG_DIR`` / ``CODEX_HOME`` (``settings_test`` already
    isolates them under a per-process temp root; this narrows them to the
    test) and resets the resolver's cache so every accessor of
    ``twicc.provider_homes`` — ``claude_projects_dir()``, ``codex_sessions_dir()``,
    ``claude_plans_dir()``… — reads the new values. The test creates the
    subfolder it needs (``projects/``, ``sessions/``, ``plans/``).
    """
    dirs = ProviderHomeDirs(claude=tmp_path / "claude-home", codex=tmp_path / "codex-home")
    dirs.claude.mkdir()
    dirs.codex.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(dirs.claude))
    monkeypatch.setenv("CODEX_HOME", str(dirs.codex))
    provider_homes.reset_cache()
    yield dirs
    # Runs before monkeypatch restores the environment: the next resolution
    # (empty cache) reads the restored settings_test values.
    provider_homes.reset_cache()


@pytest.fixture
def frozen_now(request, monkeypatch):
    """Freeze ``django.utils.timezone.now`` at :data:`NOW`.

    The content-storage modules call ``timezone.now()`` through the module, so
    this one patch covers them. Without it, sessions dated around ``T0`` turn
    cold 30 days later and both the cold/hot decisions and the query counts of
    a live slice change. A module whose lines use another fixed date sets the
    ``frozen_now_at(instant)`` marker, one day after its own dates. A test that
    needs another clock patches ``timezone.now`` again after this fixture.
    """
    from django.utils import timezone

    marker = request.node.get_closest_marker("frozen_now_at")
    now = marker.args[0] if marker else NOW
    monkeypatch.setattr(timezone, "now", lambda: now)
    return now


class ContentStorageEffects(NamedTuple):
    """What the content storage scheduled: promotion wakeups and cold-cache invalidations, in call order."""
    wakeups: list
    cold: list


@pytest.fixture
def effects(monkeypatch) -> ContentStorageEffects:
    """Record every promotion wakeup and cold-cache invalidation, then run the real one.

    Both functions are imported lazily by their callers, so patching the module
    attribute catches every call. Invalidations are recorded when scheduled
    (inside the transaction), wakeups when they run (after commit).
    """
    from twicc.core.content_storage import cold_cache, lifecycle

    recorded = ContentStorageEffects([], [])
    request_root_promotion = lifecycle.request_root_promotion
    schedule_cold_invalidation = cold_cache.schedule_cold_invalidation

    def recording_request_root_promotion(session_id, *args, **kwargs):
        recorded.wakeups.append(session_id)
        return request_root_promotion(session_id, *args, **kwargs)

    signature = inspect.signature(schedule_cold_invalidation)

    def recording_schedule_cold_invalidation(*args, **kwargs):
        # Callers pass collections (never one-shot iterators): recording them leaves the call unchanged.
        call = signature.bind(*args, **kwargs)
        call.apply_defaults()
        lifecycle_session_ids = call.arguments["lifecycle_session_ids"]
        recorded.cold.append((
            sorted(call.arguments["session_ids"]), call.arguments["mappings"],
            sorted(lifecycle_session_ids) if lifecycle_session_ids is not None else None,
        ))
        return schedule_cold_invalidation(*args, **kwargs)

    monkeypatch.setattr(lifecycle, "request_root_promotion", recording_request_root_promotion)
    monkeypatch.setattr(cold_cache, "schedule_cold_invalidation", recording_schedule_cold_invalidation)
    return recorded
