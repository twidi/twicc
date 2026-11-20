# Peer Events in the Timeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Record 18 peer event kinds in the timeline, place them on a session, a project or the instance, and show them in the browser feed, the chat and a redacted CLI/MCP listing.

**Architecture:** One recording module (`timeline_peers.py`) owns labels, origins, the place of a message, the abuse budget and the payloads. The peer services call it after each committed state change. The read side learns a third row shape (project row: a project, no session) in the feed, the CLI listing and the browser rows. Two rare filter shapes (Peers family alone, one external author alone) get dedicated query shapes so they never sort or walk a whole scope.

**Tech Stack:** Django 6 (SQLite, no ANALYZE), pytest, Vue 3, frontend tests with `node --test` (`node:test` + `node:assert/strict`, no DOM library), vue-i18n flat-key catalogs.

**Spec:** `docs/plans/2026-11-20-timeline-peer-events-spec.md` (read it first; this plan argues from it).

## Global Constraints

- Write `TimelineEvent` rows only through `record_event` / `record_event_sync` (`src/twicc/core/services/session_timeline.py`). Never insert directly.
- A timeline write never raises into the peer operation and never runs before the peer change is committed.
- `orjson`, never stdlib `json`. `NamedTuple` for immutable data.
- All UI text through i18n, in the 5 catalogs `frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json` (flat dotted keys).
- Every string from data renders as text, never HTML.
- Budget: **20** rows per rolling **24 hours** for `peer_request.received` plus `peer_request.cancelled` authored by the peer.
- A row never stores a token, the verification code, the message text, its attachments or the delivery note.
- CLI/MCP projection: never an address, never a claimed name, inbound title/id only when the message has a delivery target session at read time.
- Feed bounds (benchmark): under **100 ms** for a single filter, under **500 ms** for a combination.
- Python: `uv run pytest …`, lint `uvx ruff check .`. Frontend: `cd frontend && node --test <files>` for one file, `npm test` for the suite. Never `npx vitest` (not installed; installing packages is reserved to the user).
- Backend tests that call an async recording path run it through `tests/db_write_helpers.run_with_direct_writes(lambda: …)`: no DB writer runs in tests, and the real `run_under_db_write_lock` raises, which `record_event` turns into `None`. The peer suites' `_passthrough` fixtures patch only `peer_mutation` and `peer_messages`; the new test files wrap every async call with `run_with_direct_writes` instead.
- Do not run `migrate` (devctl applies it). Do not restart servers. Do not commit unless the user asks: the plan has no commit steps.
- Every `SKILL.md` change bumps `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` (patch: `0.119.0` → `0.119.1`).

## Review Focus

1. **A crossed or reconnect request on an existing peer**: the row uses the claimed name, never the local name (spec §6.1). Task 5 test `test_reconnect_request_row_uses_the_claimed_name`.
2. **A project row in another project's scope**: it must not show there (spec §5.2). Task 3 test `test_a_project_row_stays_out_of_another_project` and Task 7 test `test_cli_project_row_stays_in_its_project`.
3. **An undelivered inbound title reaching an agent**: redaction at read time (spec §9.3). Task 7 test `test_inbound_title_hidden_until_a_target_session_exists`.
4. **The 21st unauthenticated row in 24 h**: no row, peer state still changed (spec §10). Task 4 test `test_budget_stops_the_21st_row` and Task 5 test `test_request_beyond_budget_still_registers_the_peer`.
5. **A peer deleted right after its row** (refused or removed pending request): the row keeps its label and the click opens the manager with no selection. Task 5 test `test_refused_initial_request_keeps_its_label_after_delete`, Task 9 test `peer manager action ignores a missing peer` (in `peerFocus.test.js`).

---

## File Structure

| File | Responsibility |
|---|---|
| `src/twicc/core/models.py` | 18 new `TimelineKind` members; index change on `TimelineEvent.Meta` |
| `src/twicc/core/migrations/0175_timeline_peer_kinds.py` | kind choices |
| `src/twicc/core/migrations/0176_timeline_author_indexes.py` | replace `idx_timeline_external` with two partial indexes |
| `src/twicc/core/timeline.py` | 4 payload types, registry entries, `SCHEMA_VERSION = 7` |
| `src/twicc/request_origin.py` | `VIA_PEER` |
| `src/twicc/core/services/timeline_peers.py` (new) | labels, peer origin, message place, budget, record helpers |
| `src/twicc/core/services/timeline_filters.py` | family `peers`, author `peer`, views |
| `src/twicc/core/services/timeline_feed.py` | project rows, Peers-alone shape, author shapes |
| `src/twicc/core/services/timeline_peer_redaction.py` (new) | CLI/MCP redaction of peer rows |
| `src/twicc/core/services/timeline_listing.py` | project rows, redaction |
| `src/twicc/core/services/peer_mutation.py` | relation write sites |
| `src/twicc/core/services/peer_messages.py` | message write sites, breakage on send |
| `src/twicc/agent/plugin/twicc/skills/twicc-timeline/SKILL.md`, `plugin.json` | doc + version |
| `frontend/src/utils/timeline/filters.js` | family + author entries |
| `frontend/src/utils/timeline/authorLabel.js` | Peer author label |
| `frontend/src/utils/timeline/rows.js` | project rows, author on non-block rows |
| `frontend/src/utils/timeline/peerEvents.js` (new) | wording, icon, severity, action of the 18 kinds |
| `frontend/src/utils/timeline/describeEvent.js` | dispatch to `peerEvents.js`, `action` in the view model |
| `frontend/src/utils/timeline/peerActions.js` (new) | open the manager or the inbox from an action |
| `frontend/src/components/timeline/TimelineEventLine.vue`, `TimelineEventRow.vue` | clickable wording, project badge on project rows |
| `frontend/src/App.vue`, `frontend/src/components/peer/PeersManagerDialog.vue` | focus a peer row |
| `tests/test_timeline_peers.py` (new), `tests/test_timeline_peer_relation.py` (new), `tests/test_timeline_peer_message_events.py` (new), `tests/test_timeline_peer_redaction.py` (new) | backend tests |
| `tests/test_timeline_filters_bench.py` | peer rows, hostile mode |

---

### Task 1: Kinds, payloads and the peer origin

**Files:**
- Modify: `src/twicc/core/models.py` (`TimelineKind`, around line 2395)
- Create: `src/twicc/core/migrations/0175_timeline_peer_kinds.py`
- Modify: `src/twicc/core/timeline.py` (payload types, `PAYLOAD_TYPES`, `SCHEMA_VERSION`)
- Modify: `src/twicc/request_origin.py`
- Test: `tests/test_timeline_enums_sync.py`, `tests/test_timeline_peers.py` (new)

**Interfaces:**
- Produces:
  - `TimelineKind` members, appended after `BACKEND_ENDED` in this order:
    `PEER_REQUEST_RECEIVED = "peer_request.received", "Peer request received"`, `PEER_REQUEST_SENT = "peer_request.sent"`, `PEER_REQUEST_VERIFIED = "peer_request.verified"`, `PEER_REQUEST_REFUSED = "peer_request.refused"`, `PEER_REQUEST_CANCELLED = "peer_request.cancelled"`, `PEER_ACCEPTED = "peer.accepted"`, `PEER_REVOKED = "peer.revoked"`, `PEER_BROKEN = "peer.broken"`, `PEER_RENAMED = "peer.renamed"`, `PEER_MESSAGE_RECEIVED = "peer_message.received"`, `PEER_MESSAGE_DELIVERED = "peer_message.delivered"`, `PEER_MESSAGE_DONE = "peer_message.done"`, `PEER_MESSAGE_REFUSED = "peer_message.refused"`, `PEER_MESSAGE_SESSION_LINKED = "peer_message.session_linked"`, `PEER_MESSAGE_PROJECT_CHANGED = "peer_message.project_changed"`, `PEER_MESSAGE_SENT = "peer_message.sent"`, `PEER_MESSAGE_FAILED = "peer_message.failed"`, `PEER_MESSAGE_RESOLVED = "peer_message.resolved"` (labels: the kind in sentence case).
  - In `src/twicc/core/timeline.py`:
    ```python
    class PeerRequestData(NamedTuple):   # peer_request.*
        peer_id: str
        base_url: str
        label: str | None = None         # local name, else claimed name, else None
        claimed: bool = False            # label is a name the other instance claims
        direction: str = "received"      # "received" | "sent": which request the row is about
        reconnect: bool = False

    class PeerData(NamedTuple):          # peer.accepted, peer.revoked, peer.broken
        peer_id: str
        label: str | None = None
        claimed: bool = False

    class PeerRenamedData(NamedTuple):   # peer.renamed
        peer_id: str
        old: str
        new: str

    class PeerMessageData(NamedTuple):   # peer_message.*
        peer_id: str
        message_pk: int
        message_id: str
        direction: str                   # "in" | "out"
        title: str = ""
        peer_label: str | None = None
        peer_claimed: bool = False
        status: str | None = None        # peer_message.resolved: "delivered" | "done" | "refused"
        redelivery: bool = False         # peer_message.delivered
        old_project_id: str | None = None  # peer_message.project_changed
        new_project_id: str | None = None
    ```
    `SCHEMA_VERSION = 7`. Registry: the 5 `peer_request.*` → `PeerRequestData`; `peer.accepted|revoked|broken` → `PeerData`; `peer.renamed` → `PeerRenamedData`; the 9 `peer_message.*` → `PeerMessageData`.
  - `request_origin.VIA_PEER = "peer"`, added to `VIA_VALUES`.
  - Row `reason` values used later: `peer.broken` → the `PeerBrokenReason` value; `peer_request.cancelled` → `"withdrawn" | "deleted" | "reconnect_cancelled" | "local_address_changed" | "local_address_disabled" | "revoked"`; `peer_request.refused` → `""` or `"revoked"`.

- [ ] **Step 1: Write the failing tests**

In `tests/test_timeline_peers.py`:

```python
PEER_KINDS = [k for k in TimelineKind.values if k.startswith(("peer_request.", "peer.", "peer_message."))]

def test_the_eighteen_peer_kinds_exist():
    assert len(PEER_KINDS) == 18
    assert "peer_request.received" in PEER_KINDS and "peer_message.resolved" in PEER_KINDS

def test_peer_payloads_fill_their_defaults():
    assert validate_data("peer_request.received", {"peer_id": "p1", "base_url": "https://a.example"}) == {
        "peer_id": "p1", "base_url": "https://a.example", "label": None, "claimed": False,
        "direction": "received", "reconnect": False}
    assert validate_data("peer_message.sent", {"peer_id": "p1", "message_pk": 3, "message_id": "m", "direction": "out"})["title"] == ""
    with pytest.raises(ValueError):
        validate_data("peer.renamed", {"peer_id": "p1", "old": "a", "new": "b", "token": "x"})

def test_peer_via_is_a_known_via():
    assert VIA_PEER == "peer" and VIA_PEER in VIA_VALUES
```

The existing `tests/test_timeline_enums_sync.py` tests (choices equal the enum, registry covers every kind, widths) must pass once the migration exists. Update the tests that pin changed values: `tests/test_request_origin.py:25` and `tests/test_timeline_origin_columns.py:35` (`VIA_VALUES` gains `"peer"`), `tests/test_timeline_question_answers.py:406` (`SCHEMA_VERSION == 7`).

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_timeline_peers.py tests/test_timeline_enums_sync.py -q`
Expected: FAIL (`AttributeError` / missing kinds).

- [ ] **Step 3: Implement** the enum members, the payload types and registry, `SCHEMA_VERSION = 7`, `VIA_PEER`, and the migration `0175_timeline_peer_kinds.py`: one `AlterField` of `timelineevent.kind` with the full choices list (copy the shape of `0174_timeline_compaction_kinds.py`, dependency `('core', '0174_timeline_compaction_kinds')`).

- [ ] **Step 4: Run them to verify they pass**

Run: `uv run pytest tests/test_timeline_peers.py tests/test_timeline_enums_sync.py tests/test_timeline_model.py -q`
Expected: PASS. Also `uv run python -m django makemigrations --check --dry-run --settings=twicc.settings_test` reports no change.

---

### Task 2: Family, author and views

**Files:**
- Modify: `src/twicc/core/services/timeline_filters.py`
- Test: `tests/test_timeline_filters.py`

**Interfaces:**
- Consumes: Task 1 kinds, `VIA_PEER`.
- Produces:
  - `FAMILIES["peers"]`: the 18 kinds in Task 1 order, inserted **before** `"twicc"`.
  - `AUTHORS = ("unknown", "automatic", "you", "agent_cli_mcp", "external_mcp", "peer", "session_agent")`.
  - `KNOWN_ORIGIN_PAIRS` gains `(ACTOR_EXTERNAL, VIA_PEER)`; `author_q("peer")` own condition `Q(actor=ACTOR_EXTERNAL, via=VIA_PEER)`; `author_of` returns `"peer"` for that pair.
  - `EXTERNAL_AUTHORS = frozenset({"external_mcp", "peer"})`.
  - `PEER_MESSAGES_VIEW_KINDS = (PEER_MESSAGE_RECEIVED, PEER_MESSAGE_SENT)`; Messages view kinds = messages + turns + those two; Activity (`without_turns`) excludes messages + turns only (so the two peer kinds stay in Activity).
  - `PEER_WAITS_VIEW_KINDS` = `peer_request.received`, `peer_request.verified`, `peer_message.received`, `peer.accepted`, `peer_request.refused`, `peer_request.cancelled`, `peer_message.delivered`, `peer_message.done`, `peer_message.refused`, `peer_message.failed`, `peer.broken`; Waits and problems = `kind_in(waits + PEER_WAITS_VIEW_KINDS) | problem_q()`. `view_kinds` mirrors each change.

- [ ] **Step 1: Write the failing tests** (edit existing tests, add new ones)

```python
def test_the_keys_and_their_order():  # updated
    assert tuple(FAMILIES)[-2:] == ("peers", "twicc")
    assert AUTHORS == ("unknown", "automatic", "you", "agent_cli_mcp", "external_mcp", "peer", "session_agent")

# AUTHOR_EXAMPLES gains:
("peer", {"kind": "peer_message.received", "actor": "external", "via": "peer"}, "peer"),
("peer via user", {"kind": "peer_message.received", "actor": "user", "via": "peer"}, "unknown"),
# VIAS gains "peer" so the partition matrix covers it.

@pytest.mark.django_db
def test_peer_kinds_in_views():
    rows = save(*[build(kind, actor="agent") for kind in TimelineKind.values])
    by_kind = {row.kind: row.id for row in rows}
    peer_msgs = {by_kind["peer_message.received"], by_kind["peer_message.sent"]}
    assert peer_msgs <= matching_ids(view_q("messages"))
    assert peer_msgs <= matching_ids(view_q("without_turns"))
    waits = matching_ids(view_q("waits_problems"))
    assert {by_kind[k] for k in PEER_WAITS_VIEW_KINDS} <= waits
    assert by_kind["peer_message.sent"] not in waits and by_kind["peer.revoked"] not in waits

def test_every_peer_kind_reaches_the_chat():
    # The chat loads its notices from the Activity view (frontend/src/stores/data.js): spec §5.3.
    assert set(FAMILIES["peers"]) <= view_kinds("without_turns")
```

Update `test_views` expectations (`tests/test_timeline_filters.py:175-177`): Messages = the 4 exchange kinds + the 2 peer message kinds; `every_id - without_turns` = the 4 exchange kinds only; `waits_problems` = waits + `PEER_WAITS_VIEW_KINDS` + the three problem rows. `test_possible_kinds_are_exactly_…` must pass unchanged in logic.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_timeline_filters.py -q`
Expected: FAIL on keys, author examples, views.

- [ ] **Step 3: Implement** the definitions above. Update the module doc comment of `EXTERNAL_AUTHORS` (it names the indexes of Task 3).

- [ ] **Step 4: Run them to verify they pass**

Run: `uv run pytest tests/test_timeline_filters.py tests/test_timeline_api_filters.py -q`
Expected: PASS.

---

### Task 3: Feed — project rows and the rare shapes

**Files:**
- Modify: `src/twicc/core/services/timeline_feed.py` (`_scoped_querysets`, `_after_scope`, module doc)
- Modify: `src/twicc/core/models.py` (`TimelineEvent.Meta.indexes`)
- Create: `src/twicc/core/migrations/0176_timeline_author_indexes.py`
- Test: `tests/test_timeline_api.py`

**Interfaces:**
- Consumes: Task 2 `FAMILIES["peers"]`, `EXTERNAL_AUTHORS`, `possible_kinds`.
- Produces:
  - Indexes: remove `idx_timeline_external`; add `idx_timeline_mcp_external` = `(occurred_at, id)` with `condition=Q(actor="external", via="mcp_external")`, and `idx_timeline_peer` = `(occurred_at, id)` with `condition=Q(actor="external", via="peer")`.
  - `_sessionless_query(ordered, common, project_ids) -> QuerySet`: `session_id IS NULL` plus `+project_id IS NULL` (global scope: no project condition) or `(+project_id IS NULL OR +project_id IN project_ids)`. It replaces the instance query appended at `timeline_feed.py:272-274`.
  - `_after_scope`: the trailing `OR +session_id IS NULL` becomes `OR (+session_id IS NULL AND +project_id IS NULL)`.
  - Peers-alone shape: when `flt.families == ("peers",)` and no session filter, `_scoped_querysets` returns one query per kind of `FAMILIES["peers"] ∩ possible_kinds(flt)`: plain `kind = <kind>` (drives `idx_timeline_kind`), `common`, scope with unary plus: `(+project_id IN scope OR (+session_id IS NULL AND +project_id IS NULL))` when a project scope is set, `(+provider IN (…) OR +provider IS NULL)` when providers are set. `_fetch_page` merges them unchanged.
  - Shape order in `_scoped_querysets`: session filter, then the external-author shape, then the Peers-alone shape, then the `twicc`-alone shape, then the general shape. A filter that fits two shapes (e.g. `families=peers&authors=peer`) takes the first.
  - External-author shape: when every checked author is in `EXTERNAL_AUTHORS` and no session filter is set, `_scoped_querysets` returns **one query per checked external author**, built with `common` minus the authors part plus that author's own `author_q(author)` (its plain `actor`/`via` comparisons drive `idx_timeline_mcp_external` or `idx_timeline_peer`), and the scope inline with unary plus: `(+project_id IN scope OR (+session_id IS NULL AND +project_id IS NULL))` for a project scope, `(+provider IN (…) OR +provider IS NULL)` for providers. No separate sessionless query and no null-provider query in this shape: the inline scope already covers those rows. This replaces today's `actor_driven` branch.

- [ ] **Step 1: Write the failing tests** in `tests/test_timeline_api.py`

```python
def make_project_event(project, at=0, kind="peer_message.received", **fields):
    fields.setdefault("actor", "external"); fields.setdefault("via", "peer")
    return make_event(kind, project=project, session_id=None, at=at, provider=None,
                      data={"peer_id": "p", "message_pk": 1, "message_id": "m", "direction": "in"}, **fields)

def test_a_project_row_stays_out_of_another_project(projects):
    row = make_project_event(projects[0], at=1)
    assert row.id in ids(call(project_ids=projects[0].id).json())
    assert row.id not in ids(call(project_ids=projects[1].id).json())
    assert row.id in ids(call().json())                       # global
    assert row.id in ids(call(provider="codex").json())       # no provider: kept by a provider filter

def test_a_project_row_follows_the_after_id_scope(projects):
    before = make_event(project=projects[0], at=0)
    row = make_project_event(projects[0], at=1)
    assert ids(call(project_ids=projects[1].id, after_id=before.id).json()) == []
    assert row.id in ids(call(project_ids=projects[0].id, after_id=before.id).json())

def test_the_sessionless_query_uses_the_session_index(busy):  # replaces test_the_instance_query_uses_the_session_index
    for params in ({"project_ids": "-tl-api-a"}, {"project_ids": "-tl-api-a,-tl-api-b"}, {"provider": "codex"}):
        _, plan = plan_of(timeline_feed._page_querysets(parse_request({**params, "before": CURSOR}))[1])
        assert "idx_timeline_session" in plan and "USE TEMP B-TREE" not in plan, plan

@pytest.mark.parametrize("scope", EXTERNAL_SCOPES)
def test_the_peers_family_alone_walks_the_kind_index_per_kind(busy, scope):
    queries = timeline_feed._page_querysets(parse_request({"families": "peers", **scope, "before": CURSOR}))
    assert len(queries) == 18
    for query in queries:
        _, plan = plan_of(query)
        assert "idx_timeline_kind" in plan and "USE TEMP B-TREE" not in plan, plan

@pytest.mark.parametrize(("authors", "index_names"), [
    ("external_mcp", ["idx_timeline_mcp_external"]), ("peer", ["idx_timeline_peer"]),
    ("external_mcp,peer", ["idx_timeline_mcp_external", "idx_timeline_peer"]),
])
@pytest.mark.parametrize("scope", EXTERNAL_SCOPES)
def test_external_authors_walk_only_their_own_partial_indexes(busy, scope, authors, index_names):
    for before in ({}, {"before": CURSOR}):
        queries = timeline_feed._page_querysets(parse_request({"authors": authors, **scope, **before}))
        assert len(queries) == len(index_names)          # no sessionless or null-provider query
        for query, index_name in zip(queries, index_names):
            _, plan = plan_of(query)
            assert index_name in plan and "USE TEMP B-TREE" not in plan and "MULTI-INDEX OR" not in plan, plan

def test_an_external_author_page_still_includes_project_and_instance_rows(projects):
    # rows of the scope: a peer-authored project row of the scope and a peer instance row; not another project's row.
```

Delete `test_an_external_author_filter_walks_the_partial_external_index` (covered above). Update `test_other_author_filters_keep_the_scope_index`: the cases `external_mcp,you` and `unknown,external_mcp` keep the scope index and use neither `idx_timeline_mcp_external` nor `idx_timeline_peer` (every page plan also shows `idx_session_hidden`, from the hidden-session subquery: do not assert on it). Update `test_the_instance_query_uses_the_session_index` into the sessionless test above. Add a row-level test: a Peers-alone page returns peer rows newest first across kinds, and a `before` cursor continues it.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_timeline_api.py -q`
Expected: FAIL (project row leaks into the other project; no per-kind queries; index names).

- [ ] **Step 3: Implement** the model index change, the migration `0176_timeline_author_indexes.py` (`RemoveIndex` + two `AddIndex`, dependency `0175`), `_sessionless_query`, the `_after_scope` change, the two shapes, and rewrite the module doc paragraphs that describe instance rows and the external shape.

- [ ] **Step 4: Run them to verify they pass**

Run: `uv run pytest tests/test_timeline_api.py tests/test_timeline_api_filters.py tests/test_timeline_hidden_sessions.py tests/test_timeline_muted_sessions.py tests/test_native_tts_timeline.py -q`
Expected: PASS.

---

### Task 4: Recording module

**Files:**
- Create: `src/twicc/core/services/timeline_peers.py`
- Test: `tests/test_timeline_peers.py`

**Interfaces:**
- Consumes: Task 1 payloads and `VIA_PEER`; `record_event`, `record_event_sync`; `peer_message_projects_map`, `PROJECT_SOURCE_ATTACHED`, `PROJECT_SOURCE_CONVERSATION` (`peer_messages.py`); `run_under_db_write_lock`.
- Produces:
  ```python
  UNAUTHENTICATED_ROWS_PER_DAY = 20
  UNAUTHENTICATED_WINDOW = timedelta(hours=24)

  class PeerLabel(NamedTuple):
      label: str | None
      claimed: bool

  def peer_label(peer) -> PeerLabel            # name → (name, False); else remote_display_name → (it, True); else (None, False)
  def claimed_label(peer) -> PeerLabel         # (remote_display_name or None, True) — spec §6.1 rows
  def peer_origin(peer, label: PeerLabel) -> RequestOrigin   # (ACTOR_EXTERNAL, VIA_PEER, peer.id, label.label)
  def message_place_sync(message) -> tuple[str | None, str | None]   # (session_id, project_id), spec §5.1

  async def record_peer_request_event(kind: str, peer, *, label: PeerLabel, direction: str,
                                      reconnect: bool = False, reason: str = "", origin: RequestOrigin | None = None,
                                      dedupe_key: str | None = None) -> TimelineEvent | None
  async def record_unauthenticated_peer_request_event(kind: str, peer, *, label: PeerLabel, reconnect: bool,
                                                      reason: str = "") -> TimelineEvent | None
  async def record_peer_event(kind: str, peer, *, label: PeerLabel, reason: str = "",
                              origin: RequestOrigin | None = None) -> TimelineEvent | None   # peer.accepted|revoked|broken
  async def record_peer_renamed(peer, old: str, new: str) -> TimelineEvent | None
  async def record_peer_message_event(kind: str, message, *, peer, origin: RequestOrigin | None = None,
                                      session_id: str | None = None, project_id: str | None = None,
                                      use_place: bool = True, without_session: bool = False, status: str | None = None, redelivery: bool = False,
                                      old_project_id: str | None = None, new_project_id: str | None = None,
                                      ) -> TimelineEvent | None
  ```
  Rules:
  - `origin=None` means request-caused: the recording service captures the current request origin (the user, or the agent of a drop request).
  - `record_unauthenticated_peer_request_event` always uses `direction="received"`, `origin=peer_origin(peer, label)`, and runs one sync callable under `run_under_db_write_lock`: count rows with `kind IN (peer_request.received, peer_request.cancelled)`, `via = 'peer'`, `occurred_at >= now - UNAUTHENTICATED_WINDOW`; if the count is `>= 20`, write nothing and return `None`; else call `record_event_sync`. Any exception is logged and returns `None`.
  - `record_peer_message_event`: with `use_place=True`, session/project come from `message_place_sync(message)` (run with `sync_to_async`); with `use_place=True, without_session=True`, the place's project is kept and its session dropped (a delivery to a draft, spec §5.1); with `use_place=False`, the explicit `session_id`/`project_id` are used. The label comes from the `peer` argument, never from `message.peer` (a lazy load in async code raises, e.g. the `.defer("payload")` read of `apply_status_callback`). `title`, `message_id`, `pk`, `direction` come from the message's loaded columns.
  - **Never raise:** every public `async` helper wraps its whole body (place lookup, labels, keys, budget, write) in `try/except Exception`, logs with `logger.exception`, and returns `None`. Call sites never need their own `try`.
  - Peer identity is read **once, up front**: every helper takes the values it stores (`peer.id`, `peer.base_url`, `peer.state`, the label) from the instance it receives, before any `await`. Task 5 passes a snapshot taken before a delete.
  - Import `peer_messages` lazily inside the functions of `timeline_peers` (`peer_messages` already imports `peer_mutation` at module level; both import `timeline_peers`).
  - `message_place_sync`: own session = `origin_session_id` (direction out) or `delivered_to_session_id` (in) → `(that id, that session's project_id)`. Else `ctx = peer_message_projects_map(PeerMessage.objects.filter(peer_id=message.peer_id, thread_id=message.thread_id))[message.pk]` (a thread never leaves its peer and thread id, so this holds every row the walk needs): source `attached` → `(None, ctx.project_id)`; source `conversation` → `(ctx.session["id"] if ctx.session else None, ctx.project_id)`; else `(None, None)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_labels():
    named = Peer(name="Alice", remote_display_name="alice-claim")
    assert peer_label(named) == PeerLabel("Alice", False)
    assert peer_label(Peer(remote_display_name="alice-claim")) == PeerLabel("alice-claim", True)
    assert peer_label(Peer()) == PeerLabel(None, False)
    assert claimed_label(named) == PeerLabel("alice-claim", True)

@pytest.mark.django_db
def test_message_place_order(project, session, other_session):
    # own session wins; then hand-attached project; then the thread's session and project; else nothing.
    ...  # four PeerMessage rows, one per rule, asserting (session_id, project_id)

@pytest.mark.django_db(transaction=True)
def test_budget_stops_the_21st_row():
    peer = Peer.objects.create(base_url="https://x.example", state="pending_received", remote_display_name="x")
    for _ in range(20):
        assert run_with_direct_writes(lambda: record_unauthenticated_peer_request_event("peer_request.received", peer,
                           label=claimed_label(peer), reconnect=False)) is not None
    assert run_with_direct_writes(lambda: record_unauthenticated_peer_request_event("peer_request.cancelled", peer,
                       label=claimed_label(peer), reconnect=True, reason="withdrawn")) is None
    assert TimelineEvent.objects.filter(via="peer").count() == 20

@pytest.mark.django_db(transaction=True)
def test_budget_window_slides():
    # 20 rows dated 25 h ago do not count: the next row is written.

@pytest.mark.django_db(transaction=True)
def test_peer_rows_carry_the_peer_origin_and_no_session():
    row = run_with_direct_writes(lambda: record_peer_event("peer.accepted", peer, label=peer_label(peer), origin=peer_origin(peer, peer_label(peer))))
    assert (row.actor, row.via, row.actor_ref, row.actor_name) == ("external", "peer", peer.id, "Alice")
    assert row.session_id is None and row.project_id is None and row.data == {"peer_id": peer.id, "label": "Alice", "claimed": False}

@pytest.mark.django_db(transaction=True)
def test_a_failing_write_returns_none(monkeypatch):
    monkeypatch.setattr("twicc.core.services.timeline_peers.record_event_sync", boom)
    assert run_with_direct_writes(lambda: record_unauthenticated_peer_request_event(...)) is None
    monkeypatch.setattr("twicc.core.services.timeline_peers.message_place_sync", boom)
    assert run_with_direct_writes(lambda: record_peer_message_event("peer_message.sent", message, peer=peer)) is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_timeline_peers.py -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement** `timeline_peers.py` with the signatures above. The data dicts follow Task 1 payloads exactly.

- [ ] **Step 4: Run them to verify they pass**

Run: `uv run pytest tests/test_timeline_peers.py -q`
Expected: PASS.

---

### Task 5: Relation write sites

**Files:**
- Modify: `src/twicc/core/services/peer_mutation.py`
- Test: `tests/test_timeline_peer_relation.py` (new; reuse the fixtures pattern of `tests/test_peer_handshake.py`: `client`, `_passthrough`, `_reset_rate_limits`, `peer_host`, `broadcasts`, and its outbound monkeypatches)

**Interfaces:**
- Consumes: Task 4 helpers.
- Produces: rows only. Each call goes **after** the locked write and after the existing broadcast. Exception: `invalidate_peers_for_local_origin` writes its rows right after the locked write, **whatever `broadcast_changes` is** (it returns early before its broadcasts when that flag is false).
- **Delete paths** (`refuse_peer` initial request, `delete_peer`, the pending rows of `invalidate_peers_for_local_origin`): Django sets `pk` to `None` on the deleted instance (`Collector.delete`). Before the delete, take `snapshot = copy.copy(peer)` (an unsaved copy keeps `id`, `base_url`, `state`, `name`, `remote_display_name`), and pass the snapshot to the helper.

| Function | Condition | Call |
|---|---|---|
| `register_incoming_request` | `action == "peer_request_received"` | `record_unauthenticated_peer_request_event(PEER_REQUEST_RECEIVED, obj, label=claimed_label(obj), reconnect=obj.state in (BROKEN, REVOKED))` |
| `create_peer_and_request` | success (end of function) | `record_peer_request_event(PEER_REQUEST_SENT, fresh, label=peer_label(fresh), direction="sent", dedupe_key=_sent_key(fresh))` |
| `reconnect_peer` | outbound status < 400 | same with `reconnect=True` |
| `record_verification_attempt` | `verified_at` was `None` before this success (return a flag from `_apply`) | `record_peer_request_event(PEER_REQUEST_VERIFIED, peer, label=claimed_label(peer), direction="received", reconnect=<reconnect_received>, origin=peer_origin(peer, claimed_label(peer)))` |
| `accept_peer` | `_apply` returned a fresh row (not the early `ACTIVE` no-op return) | `record_peer_event(PEER_ACCEPTED, fresh, label=peer_label(fresh))` |
| `apply_handshake_accept` | `action == "peer_accepted"` | `record_peer_event(PEER_ACCEPTED, obj, label=peer_label(obj), origin=peer_origin(obj, peer_label(obj)))` |
| `submit_verification_code` | `activated` | same as above on `fresh` |
| `refuse_peer` | reconnect cleared | `record_peer_request_event(PEER_REQUEST_REFUSED, fresh, label=claimed_label(fresh), direction="received", reconnect=True)` |
| `refuse_peer` | initial request deleted | same on the pre-delete snapshot, `reconnect=False` |
| `cancel_incoming_reconnect` | success | `record_unauthenticated_peer_request_event(PEER_REQUEST_CANCELLED, peer, label=claimed_label(peer), reconnect=True, reason="withdrawn")` |
| `delete_peer` | success | `record_peer_request_event(PEER_REQUEST_CANCELLED, <pre-delete snapshot>, label=peer_label(p) if sent else claimed_label(p), direction="sent" if p.state == PENDING_SENT else "received", reason="deleted")` |
| `cancel_reconnect` | `cleared` | `record_peer_request_event(PEER_REQUEST_CANCELLED, fresh, label=peer_label(fresh), direction="sent", reconnect=True, reason="reconnect_cancelled")` |
| `revoke_peer` | previous state `ACTIVE`/`BROKEN` | `record_peer_event(PEER_REVOKED, fresh, label=peer_label(fresh))` |
| `revoke_peer` | previous `REVOKED` + previous reconnect `received` | `PEER_REQUEST_REFUSED`, claimed label, `reconnect=True`, `reason="revoked"` |
| `revoke_peer` | previous `REVOKED` + previous reconnect `sent` | `PEER_REQUEST_CANCELLED`, `peer_label`, `direction="sent"`, `reconnect=True`, `reason="revoked"` |
| `invalidate_peers_for_local_origin` | each removed pending row (snapshot before delete) | `PEER_REQUEST_CANCELLED`, direction from its state, label rule as `delete_peer`, `reason="local_address_disabled" if not current_base_url else "local_address_changed"` |
| `invalidate_peers_for_local_origin` | each cleared reconnect | `PEER_REQUEST_CANCELLED`, `reconnect=True`, direction from the previous `reconnect_direction`, label `claimed_label` when that direction is `received` else `peer_label`, same reason |
| `invalidate_peers_for_local_origin` | each active row made broken | `record_peer_event(PEER_BROKEN, row, label=peer_label(row), reason=row.broken_reason)` |
| `rename_peer` | name changed | `record_peer_renamed(peer, old, new)` |

`_sent_key(peer) -> str`: `"peer-sent:" + peer.id + ":" + sha256(token_ours).hexdigest()[:16]` (one row per attempt token, spec §4.1 retry rule).

`revoke_peer._apply` returns `(fresh, error, previous_state, previous_reconnect_direction)`. `invalidate_peers_for_local_origin._apply` returns snapshots `(peer_like, reason)` for each case instead of bare ids (the broadcast code keeps using ids).

- [ ] **Step 1: Write the failing tests** (one per row of the table; names and key assertions)

```python
def test_incoming_request_writes_a_claimed_row(...)            # kind, actor external/peer, data.claimed True, label "alice"
def test_reconnect_request_row_uses_the_claimed_name(...)      # broken peer named "Alice", request claims "mallory": label "mallory", claimed, reconnect True
def test_repeated_request_on_a_pending_request_writes_no_row(...)
def test_request_beyond_budget_still_registers_the_peer(...)   # 20 rows pre-seeded: Peer row created, broadcast sent, no new TimelineEvent
def test_sent_request_writes_once_per_attempt(...)             # create OK → 1 row; reconnect retry with same token → still 1; failed post → 0
def test_verified_once(...)                                    # two correct codes → one peer_request.verified
def test_accept_by_us_and_by_them(...)                         # actor user for accept_peer; actor external/peer for apply_handshake_accept and held activation
def test_refused_initial_request_keeps_its_label_after_delete(...)  # row.data["peer_id"] == the original id, label kept
def test_withdrawal_is_budgeted(...)
def test_delete_pending_sent_and_received(...)                 # direction + label rule; row.data["peer_id"] == the original id
def test_revoke_cases(...)                                     # active→revoked: peer.revoked; revoked+received reconnect: refused/revoked; revoked+sent: cancelled/revoked; revoked alone: no row
def test_local_address_change_writes_cancel_and_broken_rows(...)
def test_rename_writes_old_and_new(...)
def test_a_timeline_failure_never_breaks_the_mutation(monkeypatch)  # patch twicc.core.services.timeline_peers.record_event_sync to raise → mutation result unchanged, no row (proves the helper's own except)
def test_crossed_request_row_uses_the_claimed_name(...)        # our pending_sent row named "Alice" flips to received: label = claimed name
def test_excluded_events_write_no_row(...)                     # 5 wrong codes (regeneration), 15 (drop), 15 on a received reconnect (clear), a code submission that does not activate: no TimelineEvent
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_timeline_peer_relation.py -q`
Expected: FAIL (no rows).

- [ ] **Step 3: Implement** the calls of the table.

- [ ] **Step 4: Run them, then the peer suites**

Run: `uv run pytest tests/test_timeline_peer_relation.py tests/test_peer_handshake.py tests/test_peer_cli.py -q`
Expected: PASS.

---

### Task 6: Message write sites

**Files:**
- Modify: `src/twicc/core/services/peer_messages.py`
- Test: `tests/test_timeline_peer_message_events.py` (new; fixtures pattern of `tests/test_peer_messages.py`, `_active_peer`)

**Interfaces:**
- Consumes: Task 4 helpers.
- Produces: rows only, written after the locked write and the existing broadcast. Every `record_peer_message_event` call passes `peer=` (the peer the function already holds: `peer`, `message.peer` from a `select_related` read, or `broken_peer`).

| Function | Condition | Call |
|---|---|---|
| `receive_peer_message` | a new row was stored (not a replay) | `record_peer_message_event(PEER_MESSAGE_RECEIVED, message, peer=message.peer, origin=peer_origin(message.peer, peer_label(message.peer)))` (`message.peer` is the fresh peer set in `_store`) |
| `mark_delivered` | success | `record_peer_message_event(PEER_MESSAGE_DELIVERED, message, redelivery=<status was DELIVERED before>)` (target linked: §5.1 gives that session; draft target, `delivered_to_session_id` is `None`: pass `without_session=True`, so the row never takes the thread's session) |
| `_resolve_without_agent` | success | `PEER_MESSAGE_DONE` or `PEER_MESSAGE_REFUSED` by `target` |
| `link_delivered_session` | the link was filled | `record_peer_message_event(PEER_MESSAGE_SESSION_LINKED, message, use_place=False, session_id=session_id, project_id=<that session's project>)` |
| `attach_project` | project changed | `record_peer_message_event(PEER_MESSAGE_PROJECT_CHANGED, message, use_place=False, project_id=new or old, old_project_id=old, new_project_id=new)` |
| `send_peer_message_from_payload` | status 202 | `PEER_MESSAGE_SENT` |
| `send_peer_message_from_payload` | `_fail` or `_fail_broken` stored `FAILED` | `PEER_MESSAGE_FAILED` |
| `send_peer_message_from_payload` | `_fail_broken` returned a broken peer | `record_peer_event(PEER_BROKEN, broken_peer, label=peer_label(broken_peer), reason="remote_credential_rejected")` |
| `apply_status_callback` | `outcome == "updated"` | `record_peer_message_event(PEER_MESSAGE_RESOLVED, message, peer=peer, origin=peer_origin(peer, peer_label(peer)), status=status)` (`peer` is the authenticated argument; never touch `message.peer`) |

The send rows take the request origin (`origin=None`): the owner composer is the user, a drop request carries its own origin. The previous status for `redelivery` is read from the fresh message inside `mark_delivered` before `_mark_delivered`.

- [ ] **Step 1: Write the failing tests**

```python
def test_received_message_row_is_placed_by_its_thread(...)      # reply to a message sent from session S: row.session_id == S
def test_received_root_message_is_an_instance_row(...)
def test_replayed_message_writes_no_row(...)
def test_every_delivery_writes_a_row(...)                       # deliver to S1, redeliver to S2: 2 rows, second redelivery True, session S2
def test_delivery_to_a_draft_then_link(...)                     # reply in a thread of session S, delivered to a draft: delivered row has no session (S's project), never S; session_linked row on the new session
def test_broken_on_send_is_an_instance_row(...)                  # send from session S gets 403: failed row on S, peer.broken row with no session and no project
def test_done_and_refused_rows_follow_the_delivered_session(...)
def test_project_change_rows(...)                               # attach P1: project P1; change to P2: old P1 new P2; remove: project P2, new None
def test_send_success_and_failure(...)                          # 202 → sent; 500 → failed; 403 → failed + peer.broken; validation error → no row
def test_resolution_callback_row(...)                           # first callback → resolved/status; second → no row
def test_message_rows_never_store_the_text(...)                 # "text" not in any row.data
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_timeline_peer_message_events.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement** the calls of the table.

- [ ] **Step 4: Run them, then the peer suites**

Run: `uv run pytest tests/test_timeline_peer_message_events.py tests/test_peer_messages.py tests/test_peer_attachments.py tests/test_peer_external_notifications.py -q`
Expected: PASS.

---

### Task 7: CLI/MCP listing — project rows and redaction

**Files:**
- Create: `src/twicc/core/services/timeline_peer_redaction.py`
- Modify: `src/twicc/core/services/timeline_listing.py` (`fetch_timeline_page`)
- Modify: `src/twicc/agent/plugin/twicc/skills/twicc-timeline/SKILL.md` (section "Instance events and missing sessions"), `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` (`0.119.1`), `SKILLS-AND-CLI.md` (`### twicc timeline`, same content as the skill), `src/twicc/mcp/descriptions.py` (the `timeline` tool description: one sentence on project events and peer redaction, total within the 1024-character limit pinned by `tests/test_mcp_tools.py`)
- Test: `tests/test_timeline_peer_redaction.py` (new), `tests/test_timeline_listing.py`, `tests/test_cli_timeline.py`

**Interfaces:**
- Consumes: Task 1 payload keys.
- Produces:
  ```python
  CLAIMED_ROW_KINDS = frozenset({PEER_REQUEST_RECEIVED, PEER_REQUEST_VERIFIED, PEER_REQUEST_REFUSED})  # + cancelled with data.direction == "received"
  def redact_peer_items(items: list[dict]) -> list[dict]
  ```
  `redact_peer_items` takes serialized events (`serialize_event` output), batch-reads the cited peers (`state`, `name`) and inbound messages (`delivered_to_session_id`), and returns new dicts. For a peer kind:
  - drop `data.base_url`, `data.label`, `data.claimed`, `data.peer_label`, `data.peer_claimed`, `data.old`, `data.new`;
  - a claimed row (the kinds above, or `peer_request.cancelled` with `direction == "received"`): drop `data.peer_id`; set `actor_ref` and `actor_name` to `None` when `via == "peer"`;
  - other rows: when the peer is `active` or `broken` now, keep `data.peer_id` and set `data.peer_name` = its current `name` or `None`; when `via == "peer"`, `actor_ref` = peer id and `actor_name` = that current name; otherwise drop `data.peer_id` and null both columns;
  - inbound message (`data.direction == "in"`): keep `data.title` and `data.message_id` only when the message's `delivered_to_session_id` is set now; else drop both.
  Non-peer rows pass through unchanged.
  - `fetch_timeline_page`: the instance branch becomes `session_id IS NULL` plus `project_id IS NULL OR project_id IN project_ids` when `project_ids` is a tuple, no project condition when global; items go through `redact_peer_items`.
  - SKILL.md: instance events have no session and no project; project events (peer events placed on a project) follow the project scope; peer events are redacted (no address, no claimed name, inbound title and id only after delivery to a session, peer id and local name only for active or broken peers).

- [ ] **Step 1: Write the failing tests**

```python
def test_inbound_title_hidden_until_a_target_session_exists(...)   # pending → no title/message_id; delivered to S → shown; delivered to draft → hidden; later done → still shown
def test_claimed_rows_lose_every_peer_identity(...)                # peer_request.received: no peer_id, no actor_ref/actor_name, no base_url
def test_active_peer_keeps_id_and_current_local_name(...)          # renamed since: current name shown; accepted without name: peer_name None
def test_revoked_peer_loses_its_id(...)
def test_outbound_title_and_id_stay(...)
def test_renamed_old_and_new_are_dropped(...)
def test_cli_project_row_stays_in_its_project(...)                 # tests/test_timeline_listing.py
def test_cli_session_filter_drops_project_rows(...)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_timeline_peer_redaction.py tests/test_timeline_listing.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement** the module, the listing change and the doc/version change.

- [ ] **Step 4: Run them to verify they pass**

Run: `uv run pytest tests/test_timeline_peer_redaction.py tests/test_timeline_listing.py tests/test_cli_timeline.py tests/test_timeline_documentation.py tests/test_mcp_tools.py -q`
Expected: PASS.

---

### Task 8: Frontend — filters, author label, rows

**Files:**
- Modify: `frontend/src/utils/timeline/filters.js`, `authorLabel.js`, `rows.js`
- Modify: the 5 locale files
- Test: `frontend/src/utils/timeline/filters.test.js`, `authorLabel.test.js`, `rows.test.js`; `tests/test_timeline_filters_sync.py` must pass unchanged

**Interfaces:**
- Consumes: Task 2 keys.
- Produces:
  - `FAMILIES`: `{ value: 'peers', get label() { return i18n.global.t('session.timeline.filters.peers') }, get hint() { return i18n.global.t('session.timeline.filters.peersHint') } }` before `twicc` (lazy getters, like the other entries).
  - `AUTHORS`: `{ value: 'peer', get label() { return i18n.global.t('session.timeline.filters.peer') } }` after `external_mcp`.
  - `describeAuthor`: `actor === 'external' && via === 'peer'` → `{ kind: 'text', parts: [text(label)] }` with `session.timeline.author.peerNamed` (`by {name}`), `session.timeline.author.peerClaimed` (`by {name} (claimed name)`) when `data.claimed || data.peer_claimed`, `session.timeline.author.peer` (`by a peer`) without a name. The name is `actor_name` truncated to 80.
  - `buildTimelineRows`: `instance = !event.session_id && !event.project_id`; new `projectRow = !event.session_id && !!event.project_id`; new `inBlock = !!event.session_id`. Every block decision that reads the local `instance` or `row.instance` today (`rows.js:97-100` for `sameGroup`/`head`/`groupSession`, and `119,124,128,224,236`) reads block membership (`!!event.session_id` / `row.inBlock`) instead. A project row never joins or opens a block and carries `project: { projectId, showProject }` with the `groupHeadIdentity` project rule (global/workspace: shown; project page: shown only for a worktree). Instance and project rows get `authorRun = authorRunKey(event) ? 'single' : null`. Typedef updated.
  - Locale keys (en / fr): `session.timeline.filters.peers` "Peers" / "Peers"; `session.timeline.filters.peersHint` "pairing, messages" / "appairage, messages"; `session.timeline.filters.peer` "Peer" / "Peer"; `session.timeline.author.peerNamed` "by {name}" / "par {name}"; `session.timeline.author.peerClaimed` "by {name} (claimed name)" / "par {name} (nom annoncé)"; `session.timeline.author.peer` "by a peer" / "par un peer". Translate de, es, pt-BR in the same register as their existing `session.timeline.author.*` keys.

- [ ] **Step 1: Write the failing tests**

```js
// node:test + node:assert/strict, like the existing files
test('labels a peer author, claimed or not', () => {
    const label = (event) => describeAuthor({ actor: 'external', via: 'peer', precision: 'exact', ...event }, { sessions: {} }).parts[0].text
    assert.equal(label({ actor_name: 'Alice', data: {} }), 'by Alice')
    assert.equal(label({ actor_name: 'mallory', data: { claimed: true } }), 'by mallory (claimed name)')
    assert.equal(label({ actor_name: null, data: {} }), 'by a peer')
})
test('keeps a project row out of blocks and names its project by scope', () => {
    const rows = buildTimelineRows([sessionEvent('s1', 3), projectEvent('-p2', 2), sessionEvent('s1', 1)], { sessions, scope: { kind: 'global' } })
    const project = rows.find((row) => row.event?.project_id === '-p2' && !row.event.session_id)
    assert.equal(project.projectRow, true); assert.equal(project.instance, false); assert.equal(project.inBlock, false)
    assert.deepEqual(project.project, { projectId: '-p2', showProject: true })
    assert.equal(rows.filter((row) => row.head).length, 2)   // the project row splits the s1 block
})
test('shows the author once on a peer instance row', () => { /* authorRun === 'single' */ })
```

`filters.test.js:20-40` pins `FAMILIES` and `AUTHORS` with `deepEqual`: add `peers` and `peer` there.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd frontend && node --test src/utils/timeline/authorLabel.test.js src/utils/timeline/rows.test.js src/utils/timeline/filters.test.js`
Expected: FAIL.

- [ ] **Step 3: Implement** the changes and locale keys.

- [ ] **Step 4: Run them, then the sync test**

Run: `cd frontend && npm test` then `uv run pytest tests/test_timeline_filters_sync.py -q`
Expected: PASS.

---

### Task 9: Frontend — wording, severity, click, project badge

**Files:**
- Create: `frontend/src/utils/timeline/peerEvents.js`, `frontend/src/utils/timeline/peerActions.js`, `frontend/src/utils/peerFocus.js`
- Modify: `frontend/src/utils/timeline/describeEvent.js`, `frontend/src/components/timeline/TimelineEventLine.vue`, `frontend/src/components/timeline/TimelineEventRow.vue`, `frontend/src/App.vue` (`openPeersManager`), `frontend/src/components/peer/PeersManagerDialog.vue`
- Modify: the 5 locale files
- Test: `frontend/src/utils/timeline/peerEvents.test.js` (new), `peerActions.test.js` (new), `frontend/src/utils/peerFocus.test.js` (new), `describeEvent.test.js`, `frontend/src/components/timeline/TimelineEventRow.test.js`, `frontend/src/components/session/detail/SessionEventNotice.test.js`
- Component tests compile `.vue` files through `frontend/tests/helpers/scrollerComponentHarness.js`, which throws `Missing dependency <path>` for an unmapped import. The new `peerActions` import of `TimelineEventLine.vue` must be added, with its exact specifier, to the dependency maps of `TimelineEventRow.test.js` and `SessionEventNotice.test.js` (the real module, or a stub recording calls).

**Interfaces:**
- Consumes: Task 1 payload keys, Task 8 rows (`projectRow`, `project`).
- Produces:
  - `export const PEER_KINDS: Set<string>` and `export function describePeerEvent(event, data) -> { icon, severity, parts, tags, tooltip, action }` in `peerEvents.js`.
  - `action`: `{ type: 'peers-manager', peerId: string|null }` for `peer_request.*` and `peer.*`; `{ type: 'peer-message', messageId: number }` for `peer_message.*`.
  - `describeEvent` view model gains `action: Object|null` (null for every other kind).
  - `openTimelineAction(action, dispatch = (name, detail) => window.dispatchEvent(new CustomEvent(name, { detail })))` in `peerActions.js`: `peers-manager` → `twicc:open-peers-manager` with `{ peerId }`; `peer-message` → `twicc:open-peer-inbox` with `{ messageId }`.
  - A message row always targets an existing message: `PeerMessage` rows are never deleted (their `peer` FK is `PROTECT`, history survives revocation). So the spec's "missing message" case only arises from a load failure, which the review dialog already reports. A relation row may target a deleted peer (refused or removed request): the manager opens with no focus.
  - `TimelineEventLine.vue`: when `vm.action` and no `#wording` slot override, the default wording renders inside `<button type="button" class="timeline-wording timeline-wording--action">` calling `openTimelineAction(vm.action)`. The chat notice uses the same line, so the click works there too.
  - `TimelineEventRow.vue`: every `row.instance` check (`:114` `timeline-row--block`, `:117` `timeline-row--instance`, `:159-160` `indented`/`instance`) uses `!row.inBlock`, so a project row gets no card and no indent; a project row with `row.project.showProject` shows the same `RouterLink` + `ProjectBadge` the head row shows, before the event line.
  - `App.vue`: `openPeersManager(e)` stores `peersManagerFocusId = e?.detail?.peerId ?? null` and opens; passes `:focus-peer-id`. `PeersManagerDialog.vue`: prop `focusPeerId: { type: String, default: null }`; each peer row gets `:data-peer-id="peer.id"`; on `wa-after-show` (guarded with `event.target === event.currentTarget`) it calls `focusPeerRow(root, focusPeerId)`: a pure DOM helper in new `frontend/src/utils/peerFocus.js` that iterates `root.querySelectorAll('[data-peer-id]')` and picks the element whose `dataset.peerId === String(id)` (no selector built from the id), scrolls it into view, adds class `pm-row--focus` for 2 s, and returns the element or `null`. No match: returns `null`, does nothing.
  - Wording (label = `valuePart(label ?? data.base_url ?? t('session.timeline.peer.unknownPeer'))`; title appended with `session.timeline.peer.withTitle` = `{label}: {title}` when non-empty, title truncated to 80; claimed rows add tag `session.timeline.peer.claimedTag`; request rows add the `base_url` as a tag):

    | Kind / case | en key → text | icon | severity |
    |---|---|---|---|
    | `peer_request.received` | `peer.requestReceived` "Pairing request from {peer}"; reconnect `peer.reconnectReceived` "{peer} asks to reconnect" | `handshake` | neutral |
    | `peer_request.sent` | `peer.requestSent` "Pairing request sent to {peer}"; reconnect `peer.reconnectSent` "Reconnection request sent to {peer}" | `handshake` | neutral |
    | `peer_request.verified` | `peer.requestVerified` "{peer} entered the verification code" | `key` | neutral |
    | `peer_request.refused` | `peer.requestRefused` "Pairing request from {peer} refused"; reconnect `peer.reconnectRefused` "Reconnection request from {peer} refused" | `xmark` | neutral |
    | `peer_request.cancelled` reason `withdrawn` | `peer.reconnectWithdrawn` "{peer} withdrew the reconnection request" | `xmark` | neutral |
    | … `deleted` | `peer.requestRemovedSent` "Pairing request to {peer} removed" / `peer.requestRemovedReceived` "Pairing request from {peer} removed" | `trash` | neutral |
    | … `reconnect_cancelled`, `revoked` | `peer.reconnectCancelled` "Reconnection request to {peer} cancelled" | `xmark` | neutral |
    | … `local_address_changed` / `_disabled` | `peer.requestCancelledAddressChanged` "Request with {peer} cancelled: your peer address changed" / `peer.requestCancelledAddressDisabled` "…: your peer address was disabled" | `xmark` | neutral |
    | `peer.accepted` | by `external`: `peer.acceptedByPeer` "{peer} accepted the pairing"; else `peer.acceptedByYou` "Pairing with {peer} accepted" | `handshake` | neutral |
    | `peer.revoked` | `peer.revoked` "Relation with {peer} revoked" | `ban` | neutral |
    | `peer.broken` | `peer.brokenRejected` "Relation with {peer} broken: {peer} rejected our credentials"; `peer.brokenAddressChanged` "Relation with {peer} broken: your peer address changed"; `peer.brokenAddressDisabled` "…: your peer address was disabled" | `link-slash` | warning |
    | `peer.renamed` | `peer.renamed` "Peer {old} renamed {new}"; empty old `peer.named` "Peer named {new}"; empty new `peer.nameRemoved` "Name of peer {old} removed" | `pen` | neutral |
    | `peer_message.received` | `peer.messageReceived` "Message from {peer}" | `envelope` | neutral |
    | `peer_message.delivered` | `peer.messageDelivered` "Message from {peer} delivered"; tag `peer.redeliveredTag` "redelivered" | `share` | neutral |
    | `peer_message.done` | `peer.messageDone` "Message from {peer} marked done" | `check` | neutral |
    | `peer_message.refused` | `peer.messageRefused` "Message from {peer} refused" | `xmark` | neutral |
    | `peer_message.session_linked` | `peer.messageLinked` "Message from {peer} linked to its session" | `link` | neutral |
    | `peer_message.project_changed` | in: `peer.projectAttachedIn` "Project set on the message from {peer}" / `peer.projectRemovedIn` "Project removed from the message from {peer}"; out: `…Out` "…the message to {peer}" | `folder` | neutral |
    | `peer_message.sent` | `peer.messageSent` "Message sent to {peer}" | `paper-plane` | neutral |
    | `peer_message.failed` | `peer.messageFailed` "Message to {peer} could not be sent" | `triangle-exclamation` | danger |
    | `peer_message.resolved` | `peer.resolvedDelivered` "{peer} delivered your message"; `peer.resolvedDone` "{peer} marked your message done"; `peer.resolvedRefused` "{peer} refused your message" | `envelope-open` | neutral |

    All keys live under `session.timeline.`. Also `session.timeline.peer.withTitle` "{label}: {title}" (fr "{label} : {title}"), `session.timeline.peer.claimedTag` "claimed name", `session.timeline.peer.unknownPeer` "a peer". Write fr, de, es, pt-BR translations (French typography: a space before `:`).
  - Every icon used must exist in the bundled Font Awesome Free solid set (check with the existing icon usage; replace a missing one by a close existing name).

- [ ] **Step 1: Write the failing tests**

```js
// peerEvents.test.js (node:test + node:assert/strict)
for (const [kind, data, expected] of PEER_KIND_CASES) {
    test(`${kind} has a wording, a severity and an action`, () => {
        const vm = describeEvent({ id: 1, kind, data, actor: 'external', via: 'peer', precision: 'exact', occurred_at: '2026-11-20T10:00:00.000000Z' }, { sessions: {} })
        assert.equal(vm.parts.map((p) => p.text).join(''), expected.text)
        assert.equal(vm.severity, expected.severity)
        assert.deepEqual(vm.action, expected.action)
    })
}
test('falls back to the address, then to "a peer"', ...)
test('marks a claimed label with a tag', ...)
test('appends the title, truncated', ...)
test('a malformed payload still gives a row', () => { /* data {} → generic wording, action peerId null */ })
// peerActions.test.js
test('dispatches the manager and inbox events', ...)
// peerFocus.test.js: a fake root whose querySelectorAll('[data-peer-id]') returns fake elements with dataset, classList, scrollIntoView
test('focuses the row of a known peer', ...)               // returns the element, adds pm-row--focus
test('peer manager action ignores a missing peer', ...)    // unknown id: returns null, no throw, no class
// TimelineEventRow.test.js
test('renders a project badge on a project row in the global scope, without block card or indent', ...)
test('clicking a peer row wording dispatches the action', ...)
```

`describeEvent.test.js`: every non-peer kind still has `action: null`.

- [ ] **Step 2: Run them to verify they fail**

Run: `cd frontend && node --test src/utils/timeline/peerEvents.test.js src/utils/timeline/peerActions.test.js src/utils/peerFocus.test.js src/utils/timeline/describeEvent.test.js src/components/timeline/TimelineEventRow.test.js`
Expected: FAIL.

- [ ] **Step 3: Implement** the modules, components and locale keys.

- [ ] **Step 4: Run the frontend suite**

Run: `cd frontend && npm test`
Expected: PASS (the i18n drift tests included).

---

### Task 10: Benchmark with peer rows and a hostile volume

**Files:**
- Modify: `tests/test_timeline_filters_bench.py`
- Modify: `src/twicc/settings_test.py` (`_TEST_SWITCHES` gains `"TWICC_TIMELINE_BENCH_HOSTILE"`: otherwise the test settings delete the variable before the bench reads it)

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces:
  - `PEER_ROWS = 2_000` normal peer rows added after the main generation: 50 % `peer_message.*` session rows (random sessions), 20 % project rows (`session_id=None`, a random project, `provider=None`), 30 % instance `peer_request.*`/`peer.*` rows; authors: `peer` (actor `external`, via `peer`) for received/verified/accepted-by-peer/resolved kinds, `you` otherwise.
  - Normal peer rows are spread uniformly over the table's time range (`T0` to `T0 + ROWS × STEP_SECONDS`).
  - `HOSTILE_ROWS = 20 * 365 * 5` (= 36 500) instance `peer_request.received` rows (actor `external`, via `peer`), added only when `TWICC_TIMELINE_BENCH_HOSTILE=1`, all **newer** than every other row (the worst case for the walks of rows without a session).
  - New combinations: `("all", "peers", "peer", "claude_code", False)`, `("all", "sessions", "peer", "codex", False)` (can match, finds nothing: walks the most), `("without_turns", "organization", "peer", "claude_code", False)`, `("all", "peers", "external_mcp,peer", "codex", False)`, `("messages", "peers", "you", "claude_code", False)`, `("all", "peers", "external_mcp", "codex", False)`. The single cases already loop over every family and author.
  - The author-share sanity check accepts `peer` with its generated share.

- [ ] **Step 1: Implement** the generator changes and cases; update the module doc table.

- [ ] **Step 2: Run the normal benchmark**

Run: `TWICC_TIMELINE_BENCH=1 timeout -k 5 3600 uv run pytest tests/test_timeline_filters_bench.py -s -q` (run in the background; it builds one million rows)
Expected: PASS, every case within its bound.

- [ ] **Step 3: Run the hostile benchmark**

Run: `TWICC_TIMELINE_BENCH=1 TWICC_TIMELINE_BENCH_HOSTILE=1 timeout -k 5 3600 uv run pytest tests/test_timeline_filters_bench.py -s -q`
Expected: PASS. If a case fails, read its printed plan, fix the shape in Task 3's code, and rerun both benchmarks.

---

### Task 11: Final verification

- [ ] **Step 1: Lint**

Run: `uvx ruff check .`
Expected: no error.

- [ ] **Step 2: Backend suite**

Run: `uv run pytest -q` (in the background)
Expected: PASS.

- [ ] **Step 3: Frontend suite**

Run: `cd frontend && npm test`
Expected: PASS.

- [ ] **Step 4: Migration check**

Run: `uv run python -m django makemigrations --check --dry-run --settings=twicc.settings_test`
Expected: `No changes detected`.

- [ ] **Step 5: Report to the user**: the two migrations (`0175`, `0176`) need a backend restart through devctl (`cd /home/twidi/dev/twicc-poc && uv run ./devctl.py restart back`), which applies them; the plugin version moved to `0.119.1`.
