#!/usr/bin/env python3
"""Offline A/B bench of thread lanes: how long interactive probes wait behind real blockers.

Real code runs on real data, with lanes off (every sync call on asgiref's
shared thread) or on (one lane per root, ``twicc.thread_lanes``). The database
is opened read-only (``file:...?mode=ro`` URI): the bench never writes to it.

Usage:
    TWICC_DATA_DIR=/tmp/lanes-bench uv run python scripts/bench_thread_lanes.py \
        --db ~/.twicc/db/data.sqlite --mode off --seconds 60 --json /tmp/lanes-bench/off-1.json
    TWICC_DATA_DIR=/tmp/lanes-bench uv run python scripts/bench_thread_lanes.py --self-check

``TWICC_DATA_DIR`` is required and must not be the real data dir (``~/.twicc``):
the settings, the secret key and the logs (``<TWICC_DATA_DIR>/logs``) go there.

Roots (``thread_lane_task`` with lanes on, plain tasks with lanes off):

- blocker ``usage``: per provider, the latest usage snapshot, then the usage
  message built from it (period costs and reference snapshots); sleep 0.5 s.
- blocker ``titles``: the title messages of one of the 20 sessions with the
  highest ``last_line`` (in turn); sleep 0.5 s.
- blocker ``content``: 500 fresh ``SessionItem`` objects of those sessions (in
  turn, by ``line_num`` pages), then ``load_current`` on them; sleep 0.5 s.
- probe ``ws``: every 20 ms, ``read_session_visibility_flags``; latency recorded.
- probe ``writer-path``: every 200 ms, under an ``asyncio.Lock``, one read of a
  ``Session`` row; lock hold recorded.

``--self-check`` migrates ``<TWICC_DATA_DIR>/selfcheck.sqlite3``, inserts a few
rows, writes ``selfcheck.ready``, and runs 5 s per mode. A later run reuses the
database only when both files exist; it refuses one without the other.
"""

import argparse
import asyncio
import os
import sys
from collections.abc import Awaitable
from datetime import timedelta
from pathlib import Path
from time import monotonic
from urllib.parse import quote

import orjson

REAL_DATA_DIR = Path.home() / ".twicc"
TOP_SESSIONS = 20
CONTENT_BATCH = 500
BLOCKER_PAUSE_S = 0.5
WS_PERIOD_S = 0.02
WRITER_PERIOD_S = 0.2
SELF_CHECK_SECONDS = 5.0
REPORT_FIGURE_MS = 20.0


def resolve_data_dir() -> Path:
    """The bench data dir from ``TWICC_DATA_DIR``; exit when unset or the real data dir."""
    value = os.environ.get("TWICC_DATA_DIR", "").strip()
    if not value:
        sys.exit("TWICC_DATA_DIR is required (a temporary directory, never the real data dir)")
    data_dir = Path(value).expanduser().resolve()
    real = REAL_DATA_DIR.resolve()
    if data_dir == real or data_dir.is_relative_to(real):
        sys.exit(f"Refusing TWICC_DATA_DIR={data_dir}: it is the real data dir or inside it")
    data_dir.mkdir(parents=True, exist_ok=True)
    # ``twicc.paths`` neither expands ``~`` nor reads this value again: Django uses the path checked here.
    os.environ["TWICC_DATA_DIR"] = str(data_dir)
    return data_dir


def read_only_uri(db: Path) -> str:
    return f"file:{quote(str(db), safe='/')}?mode=ro"


def setup_django(data_dir: Path, db_name: str, *, uri: bool) -> None:
    """Configure Django with ``twicc.settings``, then point the default database at ``db_name``."""
    os.environ["DJANGO_SETTINGS_MODULE"] = "twicc.settings"
    import django

    django.setup()
    from django.conf import settings
    from django.db import connections

    from twicc.paths import get_backend_log_path

    log_path = get_backend_log_path().resolve()
    if not log_path.is_relative_to(data_dir):
        sys.exit(f"Refusing: the backend log {log_path} is outside {data_dir}")
    # Query logging (DEBUG from an inherited TWICC_DEBUG) would grow memory and skew timings.
    settings.DEBUG = False
    default = settings.DATABASES["default"]
    default["NAME"] = db_name
    if uri:
        default["OPTIONS"]["uri"] = True
    resolved = connections["default"].settings_dict
    if resolved["NAME"] != db_name or bool(resolved["OPTIONS"].get("uri")) != uri:
        sys.exit(f"Refusing: the default connection resolved to {resolved['NAME']!r}")


def percentile(ordered: list[float], fraction: float) -> float:
    """Nearest-rank percentile of an ascending list."""
    rank = max(1, -(-len(ordered) * fraction // 1))
    return ordered[int(rank) - 1]


def probe_summary(samples: list[float]) -> dict:
    ordered = sorted(samples)
    if not ordered:
        return {"count": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None, "max_ms": None}
    return {
        "count": len(ordered),
        "p50_ms": round(percentile(ordered, 0.50), 2),
        "p95_ms": round(percentile(ordered, 0.95), 2),
        "p99_ms": round(percentile(ordered, 0.99), 2),
        "max_ms": round(ordered[-1], 2),
        f"over_{REPORT_FIGURE_MS:g}ms": sum(sample > REPORT_FIGURE_MS for sample in ordered),
    }


class Blocker:
    """The durations of one blocker's calls, and its errors (the loop goes on after one)."""

    def __init__(self) -> None:
        self.samples: list[float] = []
        self.errors = 0
        self.first_error: str | None = None
        self.extra: dict = {}

    def failed(self, exc: Exception) -> None:
        self.errors += 1
        if self.first_error is None:
            self.first_error = f"{type(exc).__name__}: {exc}"

    def summary(self) -> dict:
        samples = self.samples
        return {
            "count": len(samples),
            "mean_ms": round(sum(samples) / len(samples), 2) if samples else None,
            "max_ms": round(max(samples), 2) if samples else None,
            "total_ms": round(sum(samples), 1),
            "errors": self.errors,
            "first_error": self.first_error,
            **self.extra,
        }


async def timed(blocker: Blocker, call: Awaitable[object]) -> object:
    """Await ``call`` (a coroutine runs only when awaited, so it is timed from here)."""
    started = monotonic()
    try:
        result = await call
    except Exception as exc:
        blocker.failed(exc)
        return None
    blocker.samples.append((monotonic() - started) * 1000)
    return result


async def usage_root(stop: asyncio.Event, blocker: Blocker) -> None:
    from twicc.core.enums import Provider
    from twicc.usage_task import _build_usage_message_sync, _get_latest_usage_snapshot

    async def one(provider: Provider) -> None:
        snapshot = await _get_latest_usage_snapshot(provider)
        await _build_usage_message_sync(provider, True, "sync", snapshot)

    while not stop.is_set():
        for provider in Provider:
            await timed(blocker, one(provider))
        await asyncio.sleep(BLOCKER_PAUSE_S)


async def titles_root(stop: asyncio.Event, blocker: Blocker, sessions: list[tuple[str, str]]) -> None:
    from asgiref.sync import sync_to_async

    from twicc.providers.helpers import get_provider_helpers

    turn = 0
    messages = 0
    while not stop.is_set():
        session_id, provider = sessions[turn % len(sessions)]
        turn += 1
        found = await timed(blocker, sync_to_async(get_provider_helpers(provider).get_title_messages)(session_id))
        messages += len(found or ())
        blocker.extra["messages"] = messages
        await asyncio.sleep(BLOCKER_PAUSE_S)


def fetch_items(session_id: str, after_line: int) -> list:
    """``CONTENT_BATCH`` new ``SessionItem`` objects after ``after_line`` (``load_current`` caches on objects)."""
    from twicc.core.models import SessionItem

    return list(
        SessionItem.objects.filter(session_id=session_id, line_num__gt=after_line).order_by("line_num")[:CONTENT_BATCH]
    )


async def content_root(stop: asyncio.Event, blocker: Blocker, sessions: list[tuple[str, str]]) -> None:
    from asgiref.sync import sync_to_async

    from twicc.core.content_storage.readers import load_current

    cursors = {session_id: 0 for session_id, _provider in sessions}
    turn = 0
    loaded = 0

    async def one(session_id: str) -> int:
        items = await sync_to_async(fetch_items)(session_id, cursors[session_id])
        # The next turn on this session reads the next page; after its last (partial) page, from the start again.
        cursors[session_id] = items[-1].line_num if len(items) == CONTENT_BATCH else 0
        await sync_to_async(load_current)(items)
        return len(items)

    while not stop.is_set():
        session_id = sessions[turn % len(sessions)][0]
        turn += 1
        loaded += await timed(blocker, one(session_id)) or 0
        blocker.extra["items"] = loaded
        await asyncio.sleep(BLOCKER_PAUSE_S)


async def ws_probe(stop: asyncio.Event, samples: list[float], session_id: str) -> None:
    from asgiref.sync import sync_to_async

    from twicc.pending_session_attributes import read_session_visibility_flags

    while not stop.is_set():
        started = monotonic()
        await sync_to_async(read_session_visibility_flags)(session_id)
        samples.append((monotonic() - started) * 1000)
        await asyncio.sleep(WS_PERIOD_S)


def read_session_row(session_id: str) -> object:
    from twicc.core.models import Session

    return Session.objects.filter(pk=session_id).values_list("id").first()


async def writer_path_probe(stop: asyncio.Event, samples: list[float], session_id: str) -> None:
    from asgiref.sync import sync_to_async

    lock = asyncio.Lock()
    while not stop.is_set():
        async with lock:
            acquired = monotonic()
            await sync_to_async(read_session_row)(session_id)
            samples.append((monotonic() - acquired) * 1000)
        await asyncio.sleep(WRITER_PERIOD_S)


def top_sessions() -> list[tuple[str, str]]:
    from twicc.core.models import Session

    return list(Session.objects.order_by("-last_line").values_list("id", "provider")[:TOP_SESSIONS])


async def run_bench(mode: str, seconds: float) -> dict:
    """One run: the five roots for ``seconds``, then their figures."""
    from asgiref.sync import sync_to_async
    from django.conf import settings

    from twicc.thread_lanes import lanes_enabled, thread_lane_report, thread_lane_task, wait_closed_lanes

    settings.THREAD_LANES_ENABLED = mode == "on"
    if lanes_enabled() != (mode == "on"):
        raise RuntimeError(f"Mode {mode}: lanes_enabled() is {lanes_enabled()}")

    sessions = await sync_to_async(top_sessions)()
    if not sessions:
        raise RuntimeError("The database has no session")
    probe_session = sessions[0][0]

    stop = asyncio.Event()
    blockers = {"usage": Blocker(), "titles": Blocker(), "content": Blocker()}
    probes: dict[str, list[float]] = {"ws": [], "writer-path": []}
    roots = {
        "usage": usage_root(stop, blockers["usage"]),
        "titles": titles_root(stop, blockers["titles"], sessions),
        "content": content_root(stop, blockers["content"], sessions),
        "ws": ws_probe(stop, probes["ws"], probe_session),
        "writer-path": writer_path_probe(stop, probes["writer-path"], probe_session),
    }
    if mode == "on":
        tasks = [thread_lane_task(name, coroutine, task_name=f"bench-{name}") for name, coroutine in roots.items()]
    else:
        tasks = [asyncio.create_task(coroutine, name=f"bench-{name}") for name, coroutine in roots.items()]

    started = monotonic()
    await asyncio.sleep(seconds)
    lanes = thread_lane_report()
    stop.set()
    # A blocker ends its current call first: that tail is part of its figures, not of the probes' window.
    results = await asyncio.gather(*tasks, return_exceptions=True)
    elapsed = monotonic() - started
    failures = {
        name: f"{type(result).__name__}: {result}"
        for name, result in zip(roots, results, strict=True)
        if isinstance(result, BaseException)
    }
    await asyncio.sleep(0)  # Let the done callbacks close the lanes.
    lanes_joined = await asyncio.to_thread(wait_closed_lanes, 30.0)

    return {
        "mode": mode,
        "seconds": seconds,
        "elapsed_s": round(elapsed, 2),
        "sessions": len(sessions),
        "probes": {name: probe_summary(samples) for name, samples in probes.items()},
        "blockers": {name: blocker.summary() for name, blocker in blockers.items()},
        "root_failures": failures,
        "lanes": lanes,
        "lanes_joined": lanes_joined,
    }


def file_sizes(db: Path) -> dict:
    sizes = {"db_bytes": db.stat().st_size}
    wal = db.with_name(db.name + "-wal")
    if wal.exists():
        sizes["wal_bytes"] = wal.stat().st_size
    return sizes


def seed_self_check() -> None:
    """A few rows: one project, three sessions with user and assistant items, one usage snapshot."""
    from django.utils import timezone

    from twicc.core.enums import ItemKind, Provider
    from twicc.core.models import Project, Session, SessionItem, UsageSnapshot

    project = Project.objects.create(id="selfcheck", directory="/tmp/selfcheck")
    for number in range(3):
        session = Session.objects.create(
            id=f"selfcheck-{number}", project=project, provider=Provider.CLAUDE_CODE,
            file_path=f"/tmp/selfcheck/{number}.jsonl", last_line=600,
        )
        items = []
        for line in range(1, 601):
            if line % 2:
                kind = ItemKind.USER_MESSAGE
                content = {"type": "user", "message": {"role": "user", "content": f"Question {line}"}}
            else:
                kind = ItemKind.ASSISTANT_MESSAGE
                content = {"type": "assistant", "message": {"role": "assistant", "content": [
                    {"type": "text", "text": f"Answer {line}"},
                ]}}
            items.append(SessionItem(
                session=session, line_num=line, kind=kind, content=orjson.dumps(content).decode(),
            ))
        SessionItem.objects.bulk_create(items)
    now = timezone.now()
    UsageSnapshot.objects.create(
        provider=Provider.CLAUDE_CODE, fetched_at=now, raw_response={},
        five_hour_utilization=12.0, five_hour_resets_at=now + timedelta(hours=2),
        seven_day_utilization=30.0, seven_day_resets_at=now + timedelta(days=3),
    )


def self_check(data_dir: Path, json_path: Path | None) -> None:
    db = data_dir / "selfcheck.sqlite3"
    setup_django(data_dir, str(db), uri=False)
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections

    resolved = Path(settings.DATABASES["default"]["NAME"]).resolve()
    if not resolved.is_relative_to(data_dir):
        sys.exit(f"Refusing to migrate {resolved}: outside {data_dir}")
    # Written after the seed: a database without it is an interrupted build, never reused.
    ready = data_dir / "selfcheck.ready"
    if ready.exists() and db.exists():
        print(f"Reusing {resolved}", flush=True)
    elif ready.exists():
        sys.exit(f"{ready} exists without {db.name}: remove it, or use another TWICC_DATA_DIR")
    elif db.exists():
        sys.exit(f"{db} exists without {ready.name} (an interrupted build): remove it, or use another TWICC_DATA_DIR")
    else:
        print(f"Migrating {resolved} (several minutes)...", flush=True)
        call_command("migrate", interactive=False, verbosity=0)
        seed_self_check()
        ready.touch()
    connections.close_all()

    report = {}
    for mode in ("off", "on"):
        result = asyncio.run(run_bench(mode, SELF_CHECK_SECONDS))
        result.update(file_sizes(db))
        report[mode] = result
        if result["root_failures"] or any(b["errors"] for b in result["blockers"].values()):
            print(orjson.dumps(report, option=orjson.OPT_INDENT_2).decode())
            sys.exit(f"Self-check failed in mode {mode}")
        if not all(result["probes"][name]["count"] for name in result["probes"]):
            sys.exit(f"Self-check failed in mode {mode}: a probe recorded nothing")
    output = orjson.dumps(report, option=orjson.OPT_INDENT_2)
    if json_path:
        json_path.write_bytes(output)
    print(output.decode())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--db", type=Path, help="SQLite file, opened read-only")
    parser.add_argument("--mode", choices=("off", "on"))
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--json", type=Path, help="Write the result there")
    parser.add_argument("--self-check", action="store_true", help="Migrate a scratch DB and run 5 s per mode")
    args = parser.parse_args()

    data_dir = resolve_data_dir()
    if args.self_check:
        self_check(data_dir, args.json)
        return
    if args.db is None or args.mode is None:
        parser.error("--db and --mode are required (or --self-check)")
    db = args.db.expanduser().resolve()
    if not db.is_file():
        parser.error(f"--db {db}: no such file")

    setup_django(data_dir, read_only_uri(db), uri=True)
    result = asyncio.run(run_bench(args.mode, args.seconds))
    result.update(file_sizes(db))
    output = orjson.dumps(result, option=orjson.OPT_INDENT_2)
    if args.json:
        args.json.write_bytes(output)
    print(output.decode())


if __name__ == "__main__":
    main()
