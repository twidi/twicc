"""Opt-in benchmark of the filtered timeline feed (design ``docs/plans/2026-10-26-timeline-filters-design.md``
section 7). Run with:
TWICC_TIMELINE_BENCH=1 uv run pytest tests/test_timeline_filters_bench.py -s -q

It builds one million synthetic events (the mix of ``KIND_SHARES``, spec
``docs/plans/2026-11-21-timeline-feed-performance-spec.md`` section 4.1) and ``PEER_ROWS`` peer rows (spec
``docs/plans/2026-11-20-timeline-peer-events-spec.md``): message rows of a session, project rows (a project, no
session) and instance rows, spread over the whole time range. The sessions of ``ABSENT_PROJECTS`` get no message row: a
message kind drawn for one of them becomes ``turn.started``. This moves about 20 % of the message rows, so the real mix
is about 16 % messages and 21.5 % ``turn.started``. A few ``turn.ended`` rows carry a reason (2 % ``manual``, 0.2 % a
stopped turn with ``stop_error``), and a third of the ``workflow.ended`` rows (by row index, ``WORKFLOW_FAILED_EVERY``)
have the status ``failed``, so the problem filter parses their payload. With
``TWICC_TIMELINE_BENCH_HOSTILE=1`` it also adds ``HOSTILE_ROWS`` instance ``peer_request.received`` rows: five years of
continuous abuse at the budget rate (at most 20 rows per rolling 24 h), one row every 72 minutes, the newest at the end
of the table (``T_END``), going back in time. Most of them are older than ``T0``; the others (about 6,900) are
interleaved with the main rows. Run it with:
TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_HOSTILE=1 uv run pytest tests/test_timeline_filters_bench.py -s -q

The generation takes minutes. With ``TWICC_TIMELINE_BENCH_DB=<path>`` (its directory must exist), the generated database
and its facts are written once to that file, then reused while ``_bench_key`` matches (the generator version, its
constants, the hostile flag, the latest ``core`` migration); otherwise the file is rebuilt. The build goes through a
``<path>.building`` file, and the bench refuses to overwrite a file it did not write. Use one file per volume:
TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=~/.cache/twicc-timeline-bench/bench.sqlite3 \\
    uv run pytest tests/test_timeline_filters_bench.py -s -q
The timings run on an in-memory copy of the file. ``TWICC_TIMELINE_BENCH_DISK=1`` (which requires
``TWICC_TIMELINE_BENCH_DB``) runs them on the file itself, with the production connection options (``PROD_DB_OPTIONS``):
TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_DB=~/.cache/twicc-timeline-bench/bench.sqlite3 TWICC_TIMELINE_BENCH_DISK=1 \\
    uv run pytest tests/test_timeline_filters_bench.py -s -q

It then times ``fetch_feed`` (the whole body of ``GET /api/timeline/``) for every case below, in four scopes
(global, a workspace of 20 projects, one project, ``absent``: the 60 projects of ``ABSENT_PROJECTS``, with no message
row) and two pages (the first one, a ``before`` page whose cursor is the middle of the table): 5 runs, the median.
Every page sends ``turns_below=1``, the browser's worst case. Bounds: a single filter answers in under 100 ms, a
combination in under 500 ms. It prints a table of every timing and the query plans of the three slowest cases.

Combinations measured (a view, one value per panel group, with or without the session filter). The rarest
ones are on purpose: a combination with few or no matching rows walks the most rows before the page fills.

| # | view           | family       | author        | provider    | session | why                               |
|---|----------------|--------------|---------------|-------------|---------|-----------------------------------|
| 1 | all            | turns        | session_agent | claude_code | no      | the most common rows              |
| 2 | all            | twicc        | automatic     | codex       | no      | instance rows only (no provider)  |
| 3 | without_turns  | sessions     | you           | claude_code | no      | a small author                    |
| 4 | without_turns  | organization | agent_cli_mcp | codex       | no      | ~0.018 % of the rows              |
| 5 | waits_problems | waits        | session_agent | claude_code | no      | the waits                         |
| 6 | waits_problems | processes    | unknown       | codex       | no      | ~0.012 % of the rows              |
| 7 | waits_problems | twicc        | automatic     | claude_code | no      | no row (no unclean backend end)   |
| 8 | all            | settings     | external_mcp  | codex       | no      | no row (no external MCP)          |
| 9 | without_turns  | turns        | session_agent | claude_code | no      | can never match                   |
|10 | waits_problems | processes    | you           | claude_code | no      | ~0.02 % of the rows               |
|11 | all            | waits        | agent_cli_mcp | codex       | no      | ~0.03 % of the rows               |
|12 | without_turns  | settings     | automatic     | claude_code | no      | a mid-size combination            |
|13 | all            | sessions     | unknown       | claude_code | no      | the rows dated afterwards         |
|14 | waits_problems | waits        | external_mcp  | claude_code | no      | no row                            |
|15 | all            | turns        | session_agent | claude_code | yes     | a session's common rows           |
|16 | waits_problems | processes    | unknown       | codex       | yes     | a session, few or no rows         |
|17 | without_turns  | organization | you           | codex       | yes     | a session, few or no rows         |
|18 | waits_problems | twicc        | external_mcp  | claude_code | yes     | a session, no row                 |
|19 | all            | settings     | agent_cli_mcp | claude_code | yes     | a session, rare author            |
|20 | without_turns  | sessions     | automatic     | claude_code | yes     | a session, generated titles       |
|21 | all            | peers        | peer          | claude_code | no      | the rows a peer caused            |
|22 | all            | sessions     | peer          | codex       | no      | can match, no row: walks the most |
|23 | without_turns  | organization | peer          | claude_code | no      | no row (a peer never organizes)   |
|24 | all            | peers        | external_mcp, | codex       | no      | both external authors             |
|   |                |              | peer          |             |         |                                   |
|25 | messages       | peers        | you           | claude_code | no      | the peer messages you sent        |
|26 | all            | peers        | external_mcp  | codex       | no      | no row (no external MCP)          |
|27 | waits_problems | turns        | automatic     | claude_code | no      | the stopped turns (the new        |
|   |                |              |               |             |         | problem kind, written by system)  |

The single cases cover ``no filter``, every family and every author, ``peers`` and ``peer`` included. The
multi-family cases of ``MULTI_FAMILY_CASES`` (several families at once, one of them with a provider) run in every
scope too.
"""

import copy
import os
import random
import sqlite3
import statistics
import time
import urllib.parse
from collections import Counter
from contextlib import closing, contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

import orjson
import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.recorder import MigrationRecorder
from django.utils import timezone

from twicc import settings as production_settings
from twicc.core.models import Project, Session, TimelineEvent, TimelineKind, TimelinePrecision
from twicc.core.query_hints import with_index
from twicc.core.services import timeline_feed
from twicc.core.services.timeline_feed import fetch_feed, format_occurred_at, parse_request
from twicc.core.services.timeline_filters import AUTHORS, FAMILIES, PROBLEM_REASONS, VIEWS, author_of
from twicc.core.timeline import validate_data

pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.skipif(os.environ.get("TWICC_TIMELINE_BENCH") != "1", reason="set TWICC_TIMELINE_BENCH=1"),
]

SEED = 20261026
ROWS = 1_000_000
BATCH = 10_000
PROJECTS = 200
SESSIONS = 20_000  # ~50 rows per session
RUNS = 5
SINGLE_BOUND_MS = 100
COMBINATION_BOUND_MS = 500
T0 = datetime(2025, 10, 26, tzinfo=UTC)
STEP_SECONDS = 30  # one row every 30 s: about 347 days for the whole table
T_END = T0 + timedelta(seconds=ROWS * STEP_SECONDS)  # every main row is older
#: Peer rows added after the main rows, spread uniformly over ``T0`` to ``T_END``: 50 % ``peer_message.*`` rows of a
#: session, 20 % project rows (``peer_message.*``, a project, no session, no provider), 30 % instance rows
#: (``peer_request.*`` and ``peer.*``).
PEER_ROWS = 2_000
PEER_SESSION_SHARE, PEER_PROJECT_SHARE = 0.50, 0.20
PEERS = 20
#: The hostile volume (``TWICC_TIMELINE_BENCH_HOSTILE=1``): 20 requests a day (the budget) for five years, one row
#: every ``HOSTILE_STEP_SECONDS``, the newest at ``T_END``, going back in time.
HOSTILE = os.environ.get("TWICC_TIMELINE_BENCH_HOSTILE") == "1"
HOSTILE_ROWS = 20 * 365 * 5
HOSTILE_STEP_SECONDS = 24 * 3600 // 20  # 72 minutes

BIG_PROJECT = "-bench-p000"  # ~10 % of the rows
WORKSPACE = tuple(f"-bench-p{index:03d}" for index in range(1, 21))  # ~30 % of the rows together
# Share of the rows of each project: the big one, the 20 of the workspace, the 179 others.
PROJECT_SHARES = [0.10] + [0.30 / 20] * 20 + [0.60 / 179] * 179

#: Kind -> share of the main rows, in percent, before the absent remap (spec section 4.1). The big families follow
#: the order of size of the owner's database (one user's data, never a statistic of the users). The rare families
#: (compactions, workflows, backend) are set at the low end on purpose: a rare family is the worst case for a scope
#: walk. The absent remap (``ABSENT_PROJECTS``) moves about 20 % of the message rows to ``turn.started``, so the real
#: mix is about 16 % messages and 21.5 % ``turn.started``.
KIND_SHARES = {
    TimelineKind.TURN_STARTED: 17.5, TimelineKind.TURN_ENDED: 17.5,
    TimelineKind.USER_MESSAGE_SENT: 10.0, TimelineKind.ASSISTANT_MESSAGE_SENT: 10.0,
    TimelineKind.AWAITING_INPUT_STARTED: 5.0, TimelineKind.AWAITING_INPUT_ENDED: 5.0,
    TimelineKind.SESSION_CREATED: 1.5, TimelineKind.TITLE_CHANGED: 13.45,
    # Turn triggers (spec 2026-11-27-timeline-turn-triggers): a rare family, its share taken from the titles.
    TimelineKind.TURN_TRIGGER_RECEIVED: 0.05,
    TimelineKind.PROCESS_STARTED: 5.0, TimelineKind.PROCESS_ENDED: 5.0,
    TimelineKind.SETTINGS_CHANGED: 4.0,
    **{kind: 5.88 / len(FAMILIES["organization"]) for kind in FAMILIES["organization"]},
    TimelineKind.COMPACTION_REQUESTED: 0.025, TimelineKind.COMPACTION_COMPLETED: 0.025,
    TimelineKind.WORKFLOW_STARTED: 0.01, TimelineKind.WORKFLOW_ENDED: 0.01,
    TimelineKind.BACKEND_STARTED: 0.025, TimelineKind.BACKEND_ENDED: 0.025,
}
#: Author -> share of the main rows (section 7). No external MCP row at all; the peer rows add their own authors.
AUTHOR_SHARES = {"session_agent": 60, "automatic": 25, "unknown": 8, "you": 6, "agent_cli_mcp": 1}
#: Share of the ``process.ended`` rows with a problem reason: 10 % of 5 % = 0.5 % of all rows.
PROBLEM_SHARE_OF_PROCESS_ENDED = 0.10
#: The ``turn.ended`` rows with a reason: every 50th row index ``manual``, every 500th (at offset 7) a stopped turn.
#: Chosen by the row index, never by ``rng``: an extra draw would shift every later draw of the seeded generator.
TURN_ENDED_REASON_EVERY = 50
TURN_STOPPED_EVERY = 500
#: The ``workflow.ended`` rows whose row index is a multiple of this value have the problem status ``failed``; the
#: others are ``completed``. Chosen by the row index, never by ``rng``.
WORKFLOW_FAILED_EVERY = 3
#: The projects whose sessions get no message row (about 20 % of the rows, outside ``BIG_PROJECT`` and ``WORKSPACE``):
#: a common family absent from a large scope. A message kind drawn for one of their sessions becomes ``turn.started``.
ABSENT_INDEXES = range(21, 81)
ABSENT_PROJECTS = tuple(f"-bench-p{index:03d}" for index in ABSENT_INDEXES)
#: Share of the session rows without a provider. With the TwiCC rows and the project and instance peer rows (no
#: provider either), the run shows ~0.2 % of all rows without a provider.
NULL_PROVIDER_SHARE = 0.0005
#: Share of the sessions that are hidden: every page query leaves their rows out (a subquery on the hidden sessions).
HIDDEN_SESSION_SHARE = 0.01

#: The database file to write once and reuse (``TWICC_TIMELINE_BENCH_DB``), and the disk mode
#: (``TWICC_TIMELINE_BENCH_DISK=1``, which requires the file): the timings run on that file, with the production
#: connection options, instead of an in-memory copy.
_DB_VALUE = os.environ.get("TWICC_TIMELINE_BENCH_DB")
DB_PATH = Path(_DB_VALUE).expanduser().resolve() if _DB_VALUE else None
DISK = os.environ.get("TWICC_TIMELINE_BENCH_DISK") == "1"
#: Bump it on every change of the generator LOGIC, or of the author rules it relies on (``author_of``): a file built
#: by another logic is rebuilt. The constants, the problem reasons and the family kinds the generator reads are in the
#: key themselves (``_bench_key``).
GENERATOR_VERSION = "2026-11-21.1"
#: The production connection options (WAL, ``cache_size``, ``mmap_size``, ``timeout``): ``settings_test`` star-imports
#: ``twicc.settings`` and replaces ``DATABASES`` in its own namespace only, so that module keeps them.
PROD_DB_OPTIONS = copy.deepcopy(production_settings.DATABASES["default"]["OPTIONS"])

COMBINATIONS = [
    ("all", "turns", "session_agent", "claude_code", False),
    ("all", "twicc", "automatic", "codex", False),
    ("without_turns", "sessions", "you", "claude_code", False),
    ("without_turns", "organization", "agent_cli_mcp", "codex", False),
    ("waits_problems", "waits", "session_agent", "claude_code", False),
    ("waits_problems", "processes", "unknown", "codex", False),
    ("waits_problems", "twicc", "automatic", "claude_code", False),
    ("all", "settings", "external_mcp", "codex", False),
    ("without_turns", "turns", "session_agent", "claude_code", False),
    ("waits_problems", "processes", "you", "claude_code", False),
    ("all", "waits", "agent_cli_mcp", "codex", False),
    ("without_turns", "settings", "automatic", "claude_code", False),
    ("all", "sessions", "unknown", "claude_code", False),
    ("waits_problems", "waits", "external_mcp", "claude_code", False),
    ("all", "turns", "session_agent", "claude_code", True),
    ("waits_problems", "processes", "unknown", "codex", True),
    ("without_turns", "organization", "you", "codex", True),
    ("waits_problems", "twicc", "external_mcp", "claude_code", True),
    ("all", "settings", "agent_cli_mcp", "claude_code", True),
    ("without_turns", "sessions", "automatic", "claude_code", True),
    ("all", "peers", "peer", "claude_code", False),
    ("all", "sessions", "peer", "codex", False),
    ("without_turns", "organization", "peer", "claude_code", False),
    ("all", "peers", "external_mcp,peer", "codex", False),
    ("messages", "peers", "you", "claude_code", False),
    ("all", "peers", "external_mcp", "codex", False),
    ("waits_problems", "turns", "automatic", "claude_code", False),
]

_ALL_BUT_TWICC = ",".join(family for family in FAMILIES if family != "twicc")
#: Filters on several families at once: ``(label, params, kind)``, ``kind`` being ``single`` or ``combination``.
MULTI_FAMILY_CASES = [
    ("families=sessions,turns,messages", {"families": "sessions,turns,messages"}, "single"),
    ("families=all but twicc", {"families": _ALL_BUT_TWICC}, "single"),
    ("families=speech set", {"families": "turns,organization,compactions,peers,waits"}, "single"),
    ("families=compactions,workflows,peers", {"families": "compactions,workflows,peers"}, "single"),
    ("families=all but twicc/codex", {"families": _ALL_BUT_TWICC, "provider": "codex"}, "combination"),
]

_PEER_MESSAGE_KINDS = tuple(kind for kind in FAMILIES["peers"] if kind.startswith("peer_message."))
_PEER_RELATION_KINDS = tuple(kind for kind in FAMILIES["peers"] if not kind.startswith("peer_message."))
_GENERATED_KINDS = frozenset(KIND_SHARES) | frozenset(_PEER_MESSAGE_KINDS) | frozenset(_PEER_RELATION_KINDS)
assert all(set(kinds) & _GENERATED_KINDS for kinds in FAMILIES.values()), "a family has no generated row"
assert abs(sum(KIND_SHARES.values()) - 100) < 1e-9
#: The peer kinds the other instance causes (spec section 4): their author is ``peer``.
_PEER_AUTHORED_KINDS = frozenset({
    TimelineKind.PEER_REQUEST_RECEIVED, TimelineKind.PEER_REQUEST_VERIFIED,
    TimelineKind.PEER_MESSAGE_RECEIVED, TimelineKind.PEER_MESSAGE_RESOLVED,
})
#: The inbound message kinds (``direction = "in"``); the others are about a message we sent.
_PEER_INBOUND_KINDS = frozenset({
    TimelineKind.PEER_MESSAGE_RECEIVED, TimelineKind.PEER_MESSAGE_DELIVERED, TimelineKind.PEER_MESSAGE_DONE,
    TimelineKind.PEER_MESSAGE_REFUSED, TimelineKind.PEER_MESSAGE_SESSION_LINKED,
    TimelineKind.PEER_MESSAGE_PROJECT_CHANGED,
})

_NON_PROBLEM_REASONS = ("user_stop", "idle", "replaced")
_USER_VIAS = ("ui", "cli", "rpc", "mcp_internal")
_AGENT_TOOL_VIAS = ("cli", "mcp_internal")


def _origin(author, kind, rng):
    """``(precision, actor, via, data)`` that make a row of ``author`` (checked by ``author_of`` below)."""
    if kind in FAMILIES["twicc"]:
        return TimelinePrecision.EXACT, "system", None, {"clean": True} if kind == TimelineKind.BACKEND_ENDED else {}
    data = {}
    if author == "session_agent":
        precision, actor, via = TimelinePrecision.EXACT, "agent", None
    elif author == "automatic":
        # A creation row by ``system`` is "Unknown" whatever its precision (section 4.3): realistic, kept.
        precision, actor, via = TimelinePrecision.EXACT, "system", None
        if kind == TimelineKind.TITLE_CHANGED:
            data = {"source": "auto"}
    elif author == "unknown":
        precision, actor, via = TimelinePrecision.DERIVED, "system", None
    elif author == "you":
        precision, actor, via = TimelinePrecision.EXACT, "user", rng.choice(_USER_VIAS)
    else:  # agent_cli_mcp
        precision, actor, via = TimelinePrecision.EXACT, "agent", rng.choice(_AGENT_TOOL_VIAS)
    return precision, actor, via, data


class Generated(NamedTuple):
    """The generation facts the cases and the sanity checks need."""

    rows: int  # every row: the main ones, the peer ones, the hostile ones
    author_counts: Counter  # author -> rows, through ``author_of``
    expected_peer_authors: Counter  # author -> peer rows (normal and hostile), as generated
    provider_counts: Counter
    session_counts: Counter
    problems: int
    session_project: list[int]
    session_hidden: list[bool]


def _peer_event(kind, *, index, author, rng, session_id=None, project=None, provider=None, occurred_at):
    """One peer row of ``author`` (``peer`` or ``you``), with a minimal valid payload."""
    peer = f"peer_bench{index % PEERS:02d}"
    label = f"Bench peer {index % PEERS}"
    reason = ""
    if kind.startswith("peer_message."):
        data = {"peer_id": peer, "message_pk": index + 1, "message_id": f"bench-message-{index}",
                "direction": "in" if kind in _PEER_INBOUND_KINDS else "out", "title": f"Message {index}",
                "peer_label": label}
        if kind == TimelineKind.PEER_MESSAGE_RESOLVED:
            data["status"] = "done"
    elif kind == TimelineKind.PEER_RENAMED:
        data = {"peer_id": peer, "old": label, "new": f"{label} (renamed)"}
    elif kind.startswith("peer_request."):
        data = {"peer_id": peer, "base_url": f"https://{peer}.example.test", "label": label, "claimed": True}
        if kind == TimelineKind.PEER_REQUEST_CANCELLED:
            reason = "withdrawn" if author == "peer" else "deleted"
    else:  # peer.accepted, peer.revoked, peer.broken
        data = {"peer_id": peer, "label": label}
        if kind == TimelineKind.PEER_BROKEN:
            reason = "remote_credential_rejected"
    if author == "peer":
        actor, via, actor_ref, actor_name = "external", "peer", peer, label
    else:
        actor, via, actor_ref, actor_name = "user", rng.choice(_USER_VIAS), None, None
    return TimelineEvent(
        session_id=session_id, project=project, kind=kind, precision=TimelinePrecision.EXACT, actor=actor, via=via,
        actor_ref=actor_ref, actor_name=actor_name, provider=provider, reason=reason, data=validate_data(kind, data),
        occurred_at=occurred_at,
    )


def _peer_author(kind, rng):
    """``peer`` for the kinds the other instance causes and for half the acceptances, ``you`` otherwise."""
    if kind in _PEER_AUTHORED_KINDS or (kind == TimelineKind.PEER_ACCEPTED and rng.random() < 0.5):
        return "peer"
    return "you"


def _generate_peers(rng, projects, session_project, session_provider, facts):
    """Insert the normal peer rows, then the hostile ones when asked. Updates the counters of ``facts``."""
    events = []
    for index in range(PEER_ROWS):
        draw = rng.random()
        occurred_at = T0 + timedelta(seconds=rng.random() * ROWS * STEP_SECONDS)
        if draw < PEER_SESSION_SHARE:
            kind = rng.choice(_PEER_MESSAGE_KINDS)
            session = rng.randrange(SESSIONS)
            session_id = f"bs{session:05d}"
            place = {"session_id": session_id, "project": projects[session_project[session]],
                     "provider": session_provider[session]}
            facts.session_counts[session_id] += 1
        elif draw < PEER_SESSION_SHARE + PEER_PROJECT_SHARE:
            kind = rng.choice(_PEER_MESSAGE_KINDS)
            place = {"project": projects[rng.choices(range(PROJECTS), weights=PROJECT_SHARES)[0]]}
        else:
            kind = rng.choice(_PEER_RELATION_KINDS)
            place = {}
        author = _peer_author(kind, rng)
        events.append(_peer_event(kind, index=index, author=author, rng=rng, occurred_at=occurred_at, **place))
    if HOSTILE:
        events += [
            _peer_event(TimelineKind.PEER_REQUEST_RECEIVED, index=PEER_ROWS + index, author="peer", rng=rng,
                        occurred_at=T_END - timedelta(seconds=index * HOSTILE_STEP_SECONDS))
            for index in range(HOSTILE_ROWS)
        ]
    for event in events:
        generated = "peer" if event.actor == "external" else "you"
        author = author_of({"kind": event.kind, "precision": event.precision, "actor": event.actor, "via": event.via,
                            "data": event.data})
        assert author == generated, (event.kind, event.actor, event.via, author)
        facts.author_counts[author] += 1
        facts.expected_peer_authors[generated] += 1
        facts.provider_counts[event.provider] += 1
    TimelineEvent.objects.bulk_create(events, batch_size=BATCH)
    return len(events)


def _generate():
    """Insert the projects, the sessions and the events. Returns the generation facts the cases need."""
    rng = random.Random(SEED)
    project_ids = [f"-bench-p{index:03d}" for index in range(PROJECTS)]
    projects = Project.objects.bulk_create(
        [Project(id=project_id, directory=f"/tmp/bench/{project_id}") for project_id in project_ids]
    )
    # Sessions spread over the projects in proportion to their share: a uniform session draw per row
    # then gives every project its share of the rows.
    session_project = rng.choices(range(PROJECTS), weights=PROJECT_SHARES, k=SESSIONS)
    session_provider = rng.choices(["claude_code", "codex"], weights=[70, 30], k=SESSIONS)
    session_hidden = [rng.random() < HIDDEN_SESSION_SHARE for _ in range(SESSIONS)]
    now = timezone.now()
    Session.objects.bulk_create([
        Session(id=f"bs{index:05d}", file_path=f"bs{index:05d}.jsonl", project=projects[session_project[index]],
                provider=session_provider[index], title=f"Session {index}", created_at=now,
                last_updated_at=now, mtime=float(index), hidden=session_hidden[index])
        for index in range(SESSIONS)
    ], batch_size=BATCH)

    kinds, kind_weights = list(KIND_SHARES), list(KIND_SHARES.values())
    authors, author_weights = list(AUTHOR_SHARES), list(AUTHOR_SHARES.values())
    author_counts, provider_counts, session_counts = Counter(), Counter(), Counter()
    problems = 0
    for start in range(0, ROWS, BATCH):
        batch_kinds = rng.choices(kinds, weights=kind_weights, k=BATCH)
        batch_authors = rng.choices(authors, weights=author_weights, k=BATCH)
        events = []
        for offset in range(BATCH):
            index = start + offset
            kind, author = batch_kinds[offset], batch_authors[offset]
            precision, actor, via, data = _origin(author, kind, rng)
            reason = ""
            if kind == TimelineKind.PROCESS_ENDED:
                if rng.random() < PROBLEM_SHARE_OF_PROCESS_ENDED:
                    reason = rng.choice(sorted(PROBLEM_REASONS))
                    problems += 1
                else:
                    reason = rng.choice(_NON_PROBLEM_REASONS)
            elif kind == TimelineKind.TURN_ENDED:
                if index % TURN_STOPPED_EVERY == 7:
                    reason, data = "error", {"stop_error": "limit"}
                    problems += 1
                elif index % TURN_ENDED_REASON_EVERY == 0:
                    reason = "manual"
            elif kind == TimelineKind.WORKFLOW_STARTED:
                data = {"run_id": f"bench-run-{index}", "task_id": f"bench-wf-{index}"}
            elif kind == TimelineKind.WORKFLOW_ENDED:
                if index % WORKFLOW_FAILED_EVERY == 0:
                    data = {"run_id": f"bench-run-{index}", "task_id": f"bench-wf-{index}", "status": "failed"}
                    problems += 1
                else:
                    data = {"run_id": f"bench-run-{index}", "task_id": f"bench-wf-{index}", "status": "completed"}
            if kind in FAMILIES["twicc"]:
                session_id = project = provider = None
            else:
                session = rng.randrange(SESSIONS)
                if kind in FAMILIES["messages"] and session_project[session] in ABSENT_INDEXES:
                    # A common family absent from a large scope; derived from the session, no extra ``rng`` draw.
                    kind = TimelineKind.TURN_STARTED
                session_id, project = f"bs{session:05d}", projects[session_project[session]]
                provider = None if rng.random() < NULL_PROVIDER_SHARE else session_provider[session]
                session_counts[session_id] += 1
            author_counts[author_of({"kind": kind, "precision": precision, "actor": actor, "via": via,
                                     "data": data})] += 1
            provider_counts[provider] += 1
            events.append(TimelineEvent(
                session_id=session_id, project=project, kind=kind, precision=precision, actor=actor, via=via,
                actor_ref=session_id if actor == "agent" and via else None, provider=provider, reason=reason,
                data=data,
                # Strictly increasing with the id, as live writes are: the middle id is the middle time.
                occurred_at=T0 + timedelta(seconds=index * STEP_SECONDS + rng.random() * (STEP_SECONDS - 1)),
            ))
        TimelineEvent.objects.bulk_create(events, batch_size=BATCH)
    facts = Generated(ROWS, author_counts, Counter(), provider_counts, session_counts, problems, session_project,
                      session_hidden)
    peer_rows = _generate_peers(rng, projects, session_project, session_provider, facts)
    return facts._replace(rows=ROWS + peer_rows)


def _latest_core_migration() -> str | None:
    """The name of the latest applied migration of the ``core`` app, on the current default connection."""
    return (
        MigrationRecorder.Migration.objects.filter(app="core").order_by("-name").values_list("name", flat=True).first()
    )


def _bench_key() -> bytes:
    """What the generated database depends on: a file holding another key is rebuilt."""
    return orjson.dumps({
        "GENERATOR_VERSION": GENERATOR_VERSION,
        "SEED": SEED,
        "ROWS": ROWS,
        "BATCH": BATCH,
        "PROJECTS": PROJECTS,
        "SESSIONS": SESSIONS,
        "T0": T0.isoformat(),
        "STEP_SECONDS": STEP_SECONDS,
        "PROJECT_SHARES": PROJECT_SHARES,
        "KIND_SHARES": [[str(kind), share] for kind, share in KIND_SHARES.items()],
        "AUTHOR_SHARES": AUTHOR_SHARES,
        "PROBLEM_SHARE_OF_PROCESS_ENDED": PROBLEM_SHARE_OF_PROCESS_ENDED,
        "TURN_ENDED_REASON_EVERY": TURN_ENDED_REASON_EVERY,
        "TURN_STOPPED_EVERY": TURN_STOPPED_EVERY,
        "WORKFLOW_FAILED_EVERY": WORKFLOW_FAILED_EVERY,
        "NULL_PROVIDER_SHARE": NULL_PROVIDER_SHARE,
        "HIDDEN_SESSION_SHARE": HIDDEN_SESSION_SHARE,
        "ABSENT_INDEXES": [ABSENT_INDEXES.start, ABSENT_INDEXES.stop],
        "PEER_ROWS": PEER_ROWS,
        "PEER_SESSION_SHARE": PEER_SESSION_SHARE,
        "PEER_PROJECT_SHARE": PEER_PROJECT_SHARE,
        "PEERS": PEERS,
        "HOSTILE": HOSTILE,
        "HOSTILE_ROWS": HOSTILE_ROWS if HOSTILE else 0,
        "HOSTILE_STEP_SECONDS": HOSTILE_STEP_SECONDS,
        "PROBLEM_REASONS": sorted(PROBLEM_REASONS),
        # Membership only for twicc and messages; the generator draws from the peer kinds, the reasons and the vias
        # in their own order (``rng.choice``), so a reorder changes the data: keep it.
        "FAMILIES": {
            "twicc": sorted(map(str, FAMILIES["twicc"])),
            "messages": sorted(map(str, FAMILIES["messages"])),
            "peers": list(map(str, FAMILIES["peers"])),
        },
        "_NON_PROBLEM_REASONS": list(_NON_PROBLEM_REASONS),
        "_USER_VIAS": list(_USER_VIAS),
        "_AGENT_TOOL_VIAS": list(_AGENT_TOOL_VIAS),
        "latest_core_migration": _latest_core_migration(),
    }, option=orjson.OPT_SORT_KEYS)


def _migrate_schema() -> None:
    """The schema step of a build: migrate the current default connection (the new file)."""
    call_command("migrate", verbosity=0, interactive=False)


#: The ``Counter`` fields of ``Generated``: stored as ``[key, count]`` pairs (the provider counter has a ``None`` key,
#: which a JSON object cannot hold).
_COUNTER_FIELDS = ("author_counts", "expected_peer_authors", "provider_counts", "session_counts")


def _facts_to_json(facts: Generated) -> bytes:
    values = facts._asdict()
    for field in _COUNTER_FIELDS:
        values[field] = [[key, count] for key, count in values[field].items()]
    return orjson.dumps(values)


def _facts_from_json(data: bytes) -> Generated:
    values = orjson.loads(data)
    for field in _COUNTER_FIELDS:
        values[field] = Counter({key: count for key, count in values[field]})
    return Generated(**values)


@contextmanager
def _on_file(path: Path, options: dict):
    """Point the default connection at the database file ``path``, then back at the in-memory test database.

    Django ignores ``close()`` on an in-memory database, so the in-memory handle is set aside (still open: the
    shared-cache database survives) and put back afterwards.
    """
    settings_dict = connection.settings_dict
    name, saved_options, memory = settings_dict["NAME"], settings_dict["OPTIONS"], connection.connection
    connection.connection = None
    settings_dict["NAME"], settings_dict["OPTIONS"] = str(path), options
    try:
        connection.ensure_connection()
        yield
    finally:
        connection.close()  # the file: closing its last connection checkpoints the WAL
        settings_dict["NAME"], settings_dict["OPTIONS"] = name, saved_options
        connection.connection = memory


class PreparedDatabase(NamedTuple):
    facts: Generated
    path: Path | None  # the database file, ``None`` for a generation in memory only
    reused: bool  # the file held the current key: nothing was generated


def _unlink_database(path: Path) -> None:
    """Delete the database file ``path`` and its WAL files, those that exist."""
    for file in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        file.unlink(missing_ok=True)


def _read_meta(path: Path) -> tuple[bytes, bytes]:
    """The ``(key, facts)`` of a bench file. Fails, and leaves the file alone, for any other file."""
    uri = f"file:{urllib.parse.quote(str(path))}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as reader:
            row = reader.execute("SELECT key, facts FROM bench_meta").fetchone()
    except sqlite3.DatabaseError:  # no ``bench_meta`` table, or "file is not a database"
        row = None
    if row is None:
        pytest.fail(f"{path} is not a bench database; refusing to overwrite it")
    return row


def _build(path: Path, key: bytes) -> Generated:
    """Migrate and generate into ``path``, through a ``.building`` file that replaces ``path`` once complete."""
    building = path.with_name(path.name + ".building")
    _unlink_database(building)  # an interrupted build
    with _on_file(building, PROD_DB_OPTIONS):
        _migrate_schema()
        facts = _generate()
        assert _facts_from_json(_facts_to_json(facts)) == facts
        with connection.cursor() as cursor:
            cursor.execute("CREATE TABLE bench_meta (key BLOB NOT NULL, facts BLOB NOT NULL)")
            cursor.execute("INSERT INTO bench_meta (key, facts) VALUES (%s, %s)", [key, _facts_to_json(facts)])
    # A ``mode=ro`` read of a WAL file leaves its WAL files behind; a stale WAL could be replayed into the new file.
    _unlink_database(path)
    os.replace(building, path)
    return facts


def _prepare_database(path: Path | None, *, disk: bool) -> PreparedDatabase:
    """Generate the database, or reuse the file ``path`` when it holds the current key.

    Without ``disk``, the in-memory test database ends up holding the rows (a copy of the file, when there is one).
    With ``disk``, the file holds them and the in-memory database stays empty: the caller times on the file.
    """
    if path is None:
        if disk:
            pytest.fail("TWICC_TIMELINE_BENCH_DISK requires TWICC_TIMELINE_BENCH_DB")
        facts = _generate()
        assert _facts_from_json(_facts_to_json(facts)) == facts
        return PreparedDatabase(facts, None, False)
    if not path.parent.is_dir():
        pytest.fail(f"create {path.parent} first")
    key = _bench_key()  # read on the in-memory test database, before any switch
    reused = False
    if path.exists():
        stored_key, stored_facts = _read_meta(path)
        if stored_key == key:
            facts, reused = _facts_from_json(stored_facts), True
        else:
            _unlink_database(path)
    if not reused:
        facts = _build(path, key)
    if not disk:
        connection.ensure_connection()
        with closing(sqlite3.connect(path)) as source:
            # The file is built in WAL mode, and ``backup`` copies the WAL flag of the header into the shared
            # in-memory test database: later tests that back that database up to files would open their copies in
            # WAL mode. The bench owns the file; the disk mode turns WAL back on through ``PROD_DB_OPTIONS``.
            source.execute("PRAGMA journal_mode=DELETE")
            source.backup(connection.connection)
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE bench_meta")
    return PreparedDatabase(facts, path, reused)


class Timing(NamedTuple):
    kind: str  # "single" or "combination"
    label: str
    scope: str
    page: str
    median_ms: float
    events: int
    params: dict

    @property
    def bound_ms(self) -> int:
        return SINGLE_BOUND_MS if self.kind == "single" else COMBINATION_BOUND_MS

    def describe(self) -> str:
        return f"{self.kind} {self.label} [{self.scope}, {self.page}]: {self.median_ms:.2f} ms"


def _session_near_50(session_counts, session_project, session_hidden, project_indexes):
    """The visible session of one of ``project_indexes`` whose row count is the nearest to 50."""
    candidates = [
        sid for sid in session_counts
        if session_project[int(sid[2:])] in project_indexes and not session_hidden[int(sid[2:])]
    ]
    return min(candidates, key=lambda sid: (abs(session_counts[sid] - 50), sid))


def _request(params):
    """The request of a case, as the browser sends it (``turns_below=1``): timed and planned alike."""
    return parse_request({**params, "turns_below": "1"})


def _timed(params):
    request = _request(params)
    durations = []
    for _ in range(RUNS):
        started = time.perf_counter()
        body = fetch_feed(request)
        durations.append((time.perf_counter() - started) * 1000)
    return statistics.median(durations), len(body["events"])


def _plans(params):
    """The plan of each walk of the page, sliced as ``_fetch_page`` slices it, its index forced when named.

    Each line starts with the forced index, or ``-``: EXPLAIN prints ``USING INDEX``, never ``INDEXED BY``.
    """
    request = _request(params)
    lines = []
    for walk in timeline_feed._page_walks(request):
        sliced = walk.queryset[: request.limit + 1]
        if walk.index is None:
            sql, sql_params = sliced.query.sql_with_params()
        else:
            raw = with_index(sliced, walk.index)
            sql, sql_params = raw.raw_query, raw.params
        with connection.cursor() as cursor:
            cursor.execute("EXPLAIN QUERY PLAN " + sql, sql_params)
            lines.append(f"{walk.index or '-'}: " + " | ".join(str(row[-1]) for row in cursor.fetchall()))
    return lines


def test_filtered_feed_speed():
    started = time.perf_counter()
    prepared = _prepare_database(DB_PATH, disk=DISK)
    facts = prepared.facts
    print(f"\nPrepared {facts.rows} events ({ROWS} main, {facts.rows - ROWS} peer, hostile={HOSTILE}) "
          f"in {time.perf_counter() - started:.1f} s: mode {'disk' if DISK else 'memory'}, "
          f"{'reused' if prepared.reused else 'built'}, file {prepared.path or 'none'}")
    with _on_file(prepared.path, PROD_DB_OPTIONS) if DISK else nullcontext():
        _measure(facts)


def _measure(facts):
    """The sanity checks, the timings and the bounds, on the current default connection."""
    total, session_counts = facts.rows, facts.session_counts
    session_project, session_hidden = facts.session_project, facts.session_hidden

    # The mix of section 7 plus the generated peer rows, measured through the same rules as the filter (``author_of``).
    author_share = {author: 100 * facts.author_counts[author] / total for author in AUTHORS}
    print("Authors (%):", {author: round(share, 2) for author, share in author_share.items()})
    for author in AUTHORS:
        expected_rows = AUTHOR_SHARES.get(author, 0) * ROWS / 100 + facts.expected_peer_authors[author]
        assert abs(author_share[author] - 100 * expected_rows / total) <= 1, (author, author_share[author])
    assert facts.author_counts["external_mcp"] == 0
    print("Providers (%):", {key: round(100 * value / total, 3) for key, value in facts.provider_counts.items()})
    print(f"Problems: {100 * facts.problems / total:.3f} %")
    hidden_rows = sum(count for sid, count in session_counts.items() if session_hidden[int(sid[2:])])
    print(f"Hidden sessions: {sum(session_hidden)} ({100 * hidden_rows / total:.2f} % of the rows)")
    sessionless = TimelineEvent.objects.filter(session_id__isnull=True)
    print(f"Project rows: {sessionless.filter(project__isnull=False).count()}, instance peer rows: "
          f"{sessionless.filter(project__isnull=True, kind__in=FAMILIES['peers']).count()}")
    scopes = {
        "global": ({}, range(PROJECTS)),
        "workspace": ({"project_ids": ",".join(WORKSPACE)}, range(1, 21)),
        "project": ({"project_ids": BIG_PROJECT}, (0,)),
        "absent": ({"project_ids": ",".join(ABSENT_PROJECTS)}, ABSENT_INDEXES),
    }
    for name, (params, _) in scopes.items():
        ids = params.get("project_ids", "").split(",") if params else None
        rows = TimelineEvent.objects.filter(project_id__in=ids).count() if ids else total
        print(f"Scope {name}: {100 * rows / total:.1f} % of the rows")

    middle = TimelineEvent.objects.order_by("occurred_at", "id")[total // 2]
    pages = {"first": {}, "before": {"before": f"{format_occurred_at(middle.occurred_at)},{middle.id}"}}

    assert fetch_feed(parse_request({"project_ids": ",".join(ABSENT_PROJECTS), "families": "messages"}))["events"] == []
    results: list[Timing] = []
    for scope, (scope_params, project_indexes) in scopes.items():
        session_id = _session_near_50(session_counts, session_project, session_hidden, set(project_indexes))
        singles = [("no filter", {})]
        singles += [(f"view={view}", {"view": view}) for view in VIEWS]
        singles += [(f"family={family}", {"families": family}) for family in FAMILIES]
        singles += [(f"author={author}", {"authors": author}) for author in AUTHORS]
        singles += [(f"provider={provider}", {"provider": provider}) for provider in ("claude_code", "codex")]
        singles.append((f"session ({session_counts[session_id]} rows)", {"session": session_id}))
        combinations = []
        for number, (view, family, author, provider, with_session) in enumerate(COMBINATIONS, start=1):
            params = {"view": view, "families": family, "authors": author, "provider": provider}
            if with_session:
                params["session"] = session_id
            combinations.append((f"#{number} {view}/{family}/{author}/{provider}{'/session' if with_session else ''}",
                                 params))
        for label, case_params, case_kind in MULTI_FAMILY_CASES:
            (singles if case_kind == "single" else combinations).append((label, case_params))
        for kind, cases in (("single", singles), ("combination", combinations)):
            for label, case_params in cases:
                for page, page_params in pages.items():
                    params = {**scope_params, **case_params, **page_params}
                    median, count = _timed(params)
                    results.append(Timing(kind, label, scope, page, median, count, params))

    print(f"\n{'kind':<12} {'case':<62} {'scope':<10} {'page':<7} {'median ms':>10} {'events':>7}")
    for result in results:
        print(f"{result.kind:<12} {result.label:<62} {result.scope:<10} {result.page:<7} "
              f"{result.median_ms:>10.2f} {result.events:>7}")

    slowest = sorted(results, key=lambda result: result.median_ms, reverse=True)[:3]
    print("\nThe three slowest cases:")
    for result in slowest:
        print(f"\n{result.describe()}")
        for plan in _plans(result.params):
            print(f"  {plan}")

    for kind in ("single", "combination"):
        worst = max((result for result in results if result.kind == kind), key=lambda result: result.median_ms)
        print(f"Worst {worst.describe()}")
    failures = [result for result in results if result.median_ms >= result.bound_ms]
    assert not failures, "\n".join(result.describe() for result in failures)
