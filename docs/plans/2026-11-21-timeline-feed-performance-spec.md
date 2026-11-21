# Timeline feed retrieval performance — spec

Date: 2026-11-21. Status: reviewed (4 rounds), ready for the plan.

Related designs:
- `docs/plans/2026-10-15-timeline-display-design.md` (feed endpoint, section 7; "Multi-project cost", section 12).
- `docs/plans/2026-10-26-timeline-filters-design.md` (filters; speed contract, section 7).
- `docs/plans/2026-11-20-timeline-peer-events-spec.md` (scope of rows without a session, sections 5.2 and 9).

## 1. Why

The opt-in bench `tests/test_timeline_filters_bench.py` fails on 12 cases since the families `messages`,
`compactions` and `workflows` exist. A complete analysis on one million synthetic rows found that the bench is stale,
AND that the feed has real defects. Some defects also hit the speech readers, the final-message read and the CLI/MCP
listing.

All numbers below come from the analysis harness (throwaway, outside the repo):
- one million rows with the mix of section 4.1, plus the 2,000 peer rows of the bench;
- the median of 5 runs, with the variants interleaved run by run (this cancels the drift of the machine load);
- result ids, `has_more` and `turns_below` compared with the current code on every case: identical everywhere.

"Disk" means a file database with the production connection options of `src/twicc/settings.py` (WAL,
`cache_size=2000`, `mmap_size=134217728`), OS cache warm. "Hostile" means the bench's
`TWICC_TIMELINE_BENCH_HOSTILE=1` volume (36,500 instance `peer_request.received` rows). "ws100" means a scope of 100
projects (the 20 of the bench workspace and 80 small ones).

### 1.1 Defects

| # | Defect | Measured today |
|---|---|---|
| D1 | `build_turns_below` (`src/twicc/core/services/timeline_feed.py`) runs one ORM query per session of the page. | 28 ms median on a full page (50 queries): 80 % of a page with no filter (30-39 ms on disk). `limit=100`: 81 ms, 87 queries. |
| D2 | `fetch_feed` computes `turns_below` for every page of the browser. The Timeline panel only uses it when it draws the turn rail (`showsTurnRail`, `frontend/src/utils/timeline/filters.js`). The speech store and the session notices (`frontend/src/stores/data.js`) never read it. | the cost of D1 on every page that draws no rail |
| D3 | A family filter compares `kind` with a unary plus (`kind_in`, `src/twicc/core/services/timeline_filters.py`). The page walks the scope index until `limit + 1` rows match. For a rare family, or for a family absent from the scope, it reads the whole scope. | disk: family=workflows workspace 435 ms, compactions workspace 401 ms. Memory: messages in a workspace with no message 180 ms; peers 41-84 ms (18 queries); ws100 workflows 423 ms, compactions 283 ms. |
| D4 | Combinations break the 500 ms bound of the filters design section 7. | disk: #4 589 ms, #10 515 ms, #27 510 ms. Memory, ws100: #27 651 ms. |
| D5 | `resolve_final_messages` (`src/twicc/core/services/timeline_final_messages.py`) filters `pk__in` with a plain `kind=turn.ended`. Without a project filter, SQLite walks `idx_timeline_kind` over every `turn.ended` row of the history. | 37 ms per call (up to 100 ids); it grows with the history |
| D6 | The CLI/MCP listing (`src/twicc/core/services/timeline_listing.py`) with a narrowing session selection (`--spawned-by`, `--annotation`, `--state`, ...) in a project scope: the plain `project_id IN` drives and walks the whole scope. | 3 sessions in the 20-project workspace: 261 ms |
| D7 | Hostile volume: an external author with no row walks every external row. `idx_timeline_external` starts with `occurred_at`, so `via = '<path>'` filters but does not seek. | author=external_mcp 23-27 ms; #24 33-38 ms; #26 27-31 ms |
| D8 | `build_sessions_table` and the session read of `resolve_final_messages` inherit `Session.Meta.ordering` (`-mtime`): a sort that nobody reads. | 0.36 ms per chunk of 500 sessions |

### 1.2 What the analysis proved about SQLite

- **A plain `kind IN (...)` does not sort the whole kind.** Take `ORDER BY occurred_at DESC, id DESC LIMIT n` on an
  index whose next columns give that order. SQLite then reads at most `n` rows per value of the `IN` list, and merges.
  This was measured on SQLite 3.37.2 (the minimum of Django 6), 3.46.1 and 3.53.1.
  - `EXPLAIN QUERY PLAN` still prints `USE TEMP B-TREE FOR ORDER BY`.
  - The rule "every kind comparison carries a unary plus" (commit 6271f8c70, module doc of `timeline_filters`) came
    from that plan line, not from a measure.
  - Example, global scope: `+kind IN (workflow.*)` 62-69 ms; plain `kind IN (workflow.*)` 0.04-0.1 ms.
- The same early-out makes today's multi-project page cheap for a common filter (`project_id IN (...)`, 0.12 ms on a
  20-project workspace), and costly only for a rare one (each project is walked to its end). The "Multi-project cost"
  note of the display design (section 12) is true only for rare filters.
- **The planner is not reliable for a kind-driven page.**
  - With ONE project, `kind IN (...) AND project_id = ?` picks `idx_timeline_project` to avoid a sort, and walks the
    whole project (workflows in a 100k-row project: 48-56 ms).
  - `unlikely()` changes nothing.
  - `project_id IN (?, ?)` (the same id twice) fixes the first page, but a `before` page goes back to
    `idx_timeline_project` (23 ms).
  - Only `INDEXED BY` gives a fixed plan.
- **An index `(project_id, kind, occurred_at)` changes today's plans.** `project_id IN (ws) AND +kind IN (messages)`
  switches to it, plus a sort of every row of each project (0.60 -> 30.85 ms). The order `(kind, project_id,
  occurred_at)` cannot serve a query without a kind, so no current plan changes. Measured: the bench sum is 12,648 ms
  without the index and 12,624 ms with it. The plans of the other plain-kind reads are the same with the index:
  `timeline_boot` (started and ended rows), the decision task's `_source_events`, the peer budget count, the session
  and kind reads, `without_later_row` and `_shown_boundaries` (EXPLAIN before and after).
- **A compound `UNION ALL` of sliced walks is not the way.** It re-materializes the two visibility subqueries (hidden,
  muted) in every member: 10 members add 12 ms. Django also refuses `LIMIT` in compound members on SQLite
  (`supports_slicing_ordering_in_compound = False`).
- **Every ORM statement has a fixed cost** of about 1 to 3 ms in this harness (compile, two visibility subqueries,
  instances). The kind-driven page therefore keeps the statement count of today's pages: one in the global scope, two
  in a project scope.

## 2. Goals and non-goals

Goals:
- Every case of the bench answers within its bound (a single filter under 100 ms, a combination under 500 ms). This
  holds in memory and on disk, with the mix of section 4.1, with and without the hostile volume.
- **Tolerance.** "Today's code" includes section 3.1. The kind-driven page (section 3.3) costs more than today only
  when the filter has many kinds. Its cost grows with the kinds, and in a project scope with the kind × project pairs
  (about 1 to 3 µs per pair). The measured cases slower than today (all families but TwiCC = 43 kinds):

  | Case | Today | New |
  |---|---|---|
  | global, all families but TwiCC | 4.6 ms | 5.6-5.7 ms |
  | global, speech set (5 families) | 4.5-4.6 ms | 5.1 ms |
  | global, sessions + turns + messages; global, family=turns | 4.4-4.5 ms | 4.8-5.0 ms |
  | one project, all families but TwiCC | 8.1-8.3 ms | 8.8-9.0 ms |
  | 20-project workspace (860 pairs), all families but TwiCC (two runs) | 8.3-10.6 ms | 10.5-13.1 ms (+1.8 to +2.7 per run) |
  | 20-project workspace, speech set (two runs) | 8.2-9.5 ms | 9.5-10.7 ms |
  | ws100 (4,300 pairs), all families but TwiCC (two runs) | 9.6-12.0 ms | 16.9-21.3 ms |
  | ws100, speech set (two runs) | 9.0-10.1 ms | 13.4-15.3 ms |
  | ws100, all families but TwiCC with a provider filter (two runs) | 14.1-16.3 ms | 23.1-27.2 ms |
  | #22 and #23 under the hostile volume (section 3.4) | | +0.5 to +1.5 ms |

  Every other measured case is faster, or within +1.3 ms (the noise of the harness). All stay far under the bounds.
- The bench measures what users have: every family present, realistic shares, a family absent from a large scope,
  and a disk option.

Non-goals:
- **The problem rows.** `waits_problems` with only rare problem rows stays the slowest combination: #27 is 70-133 ms
  in memory (ws100 included) and 152 ms on disk, against a bound of 500 ms. No problem-row index.
- **The CLI/MCP session payload builder** (`cli_session_payloads`). It takes 22-29 ms of a listing page, of which
  about 1 ms is SQL. It is not a timeline read.
- **Cold-cache disk timings.** They need root to drop the OS cache.
- **Any change of what a page returns.** For the same request, the rows, their order, `has_more`, `sessions`,
  `truncated`, `latest_id` and `turns_below` stay identical. `turns_below` is identical when it is asked for (section
  3.2).
  - One alignment: today's Peers shape (`_inline_scope`) drops a row without a session that has a provider value under
    a provider filter. The general shape keeps such a row today, and the new shape keeps it too.
  - No writer makes such rows: `resolve_provider` returns None when there is no session.

## 3. Changes

### 3.1 `turns_below` in one statement (D1)

`build_turns_below` keeps its contract (its docstring and the module doc of `timeline_feed`). It changes only how it
reads:

- **Which sessions:** the same selection as today, a session of the page whose oldest boundary on the page is not a
  `turn.started`.
- **One statement:** a `UNION ALL` with one member per session. Each member is today's per-session query:
  ```sql
  SELECT * FROM (
      SELECT session_id, kind, occurred_at FROM core_timelineevent
      WHERE session_id = %s AND +kind IN (%s, %s) AND (occurred_at, id) < (%s, %s)
      ORDER BY occurred_at DESC, id DESC LIMIT 1
  )
  ```
  It searches `idx_timeline_session` from the page edge, newest first, and stops at the first boundary. No
  visibility subquery is involved; today's query has none either.
- **Size:** a page has at most `MAX_LIMIT` (100) rows, so at most 100 members; SQLite's compound limit is 500. The
  code still splits the members into chunks of at most 400.
- **Raw SQL:** Django cannot compose sliced compounds on SQLite, so the statement is raw SQL.
  - The timestamp parameter goes through `connection.ops.adapt_datetimefield_value`, as `before_condition` does.
  - Each returned `occurred_at` is read back with
    `connection.ops.convert_datetimefield_value(value, None, connection)` (Django's SQLite converter), then formatted
    with `format_occurred_at`.

Measured: phase median 28.3 -> 1.0 ms (max 1.5 ms); `turns_below` identical on all 318 harness cases. A page with no
filter: 30-39 -> 5.6-9.8 ms on disk.

### 3.2 `turns_below` only when asked (D2)

**Server:**
- New query parameter `turns_below` on `GET /api/timeline/`: `0` (default) or `1`.
- Any other value is a 400 with the UI message `backend.timeline.turns_below` ("turns_below must be 0 or 1."), the
  same shape as `include_muted`. The key needs an entry in each catalog of `frontend/src/i18n/locales/` (en, fr, de,
  pt-BR, es), next to `backend.timeline.include_muted`. `docs/internationalization.md` says no test catches a missing
  key.
- `FeedRequest` gets a field `turns_below: bool = False`.
- `fetch_feed` adds the `turns_below` key to a page (never to an `after_id` fetch) only when `request.turns_below` is
  true.
- The `with_turns_below` keyword of `fetch_feed` goes away. `native_timeline` stops passing it; its requests never
  set the field.
- `fetch_click_boundary` is unchanged; it never computed `turns_below`.

**Timeline panel** (`frontend/src/components/timeline/TimelinePanel.vue`):
- It adds `turns_below: '1'` to the query it gives the feed when `showsTurnRail(filters)` is true.
- The rule stays in one place, the frontend, where the rail is drawn. `toQuery` does not change: the panel adds the
  key next to its result.
- The feed key (`feedKeyOf`) then changes with the rail. The rail itself changes only with the filters, which already
  reload the list.

**Backfill:** the session backfill of the feed (`frontend/src/utils/timeline/feed.js`, it queries `{...query,
session}`) removes `turns_below` from its query. It never merges `turns_below`.

**Other callers:** the speech store (`frontend/src/stores/timelineSpeech.js`) and the session notices
(`frontend/src/stores/data.js`) send nothing and get no `turns_below`. The speech store's feed merges
`body.turns_below ?? {}` (`mergeTurnsBelow`) and so receives `{}`. The notices never read it.

**Stale bundle:** a browser with an older bundle (until reload) does not send the flag. Its rail then misses the turn
starts below the page, until the page is reloaded. Accepted: the same release ships the server and the bundle.

**Docs:** the view docstring of `timeline` (`src/twicc/views.py`) and section 7 of the display design list the
parameter. The same docstring edit completes its stale lists: the families `compactions`, `workflows` and `peers`,
and the author `peer`, are missing today.

### 3.3 Family filter: a kind-driven page (D3, D4)

**Where.** Only the page fetch changes.
- A new function, for example `_page_walks(request) -> list[PageWalk]`, gives the statements of a page.
  `PageWalk(queryset, index)` is a NamedTuple; `index` is the name to force, or `None`.
- `_fetch_page` slices each walk (`[:limit + 1]`). It forces the index with `with_index` (below) when one is named,
  then merges the rows as today (merge by id, sort, cut).
- When the kind-driven shape does not apply, `_page_walks` wraps today's `_page_querysets(request)` with `index=None`.
- `_scoped_querysets` and `_page_querysets` do not change; the readers of a time range keep using them. Those readers
  are `native_timeline._read_range` (bootstrap) and `fetch_click_boundary`. Their reads are bounded by
  `occurred_at > boundary`, which the scope index already serves (measured: native bootstrap of one hour 5-6 ms, one
  day 24-100 ms with the volume of one day).
- The Peers-family shape stays in `_scoped_querysets` for these range readers. Pages no longer use it: the kind-driven
  shape serves `families=peers`.

**Eligible.** Every condition holds:
- a family filter is set (`flt.families` is not empty);
- there is no session filter;
- the authors are not external authors alone (`EXTERNAL_AUTHORS` keeps its own shape);
- the families are not instance families alone (`INSTANCE_FAMILIES` keeps its own shape);
- `can_match` is true.

**Kinds.** `kinds = possible_kinds(flt)`, the view and the families. The kind comparison of this shape is PLAIN, with
no unary plus, so it drives the index. `match_q` stays as it is: its own `+kind` terms still filter the rows.

**Common terms of every statement** (the instance statement below included):
- the cursor (`before_condition`);
- `match_q(flt)`.

**Provider term, on every statement except the instance statement:** with a provider filter, `(+provider IN (...)
OR +provider IS NULL OR +session_id IS NULL)`. Design 4.5 keeps rows without a provider, and today's sessionless
query keeps every row without a session whatever its provider. The instance statement reads only rows without a
session, which this term always keeps.

**Visibility.** The exclusion `visible_sessions_q(include_muted=..., include_hidden_received=...)` is the LAST term of
the statements that can hold session rows. The instance statement below has `session_id IS NULL`: such a row always
passes the exclusion, so that statement does not carry it.

**Global scope.** One statement, `kind IN (<kinds>)`, `INDEXED BY idx_timeline_kind`. It returns every row of these
kinds, instance and project rows included: the global scope shows every row.

**Project scope** (one project or several). Two statements, both with `INDEXED BY idx_timeline_kind_project`
(section 3.4):
- `kind IN (<kinds>) AND project_id IN (<project_ids>)`. It returns the session rows and the project rows of the scope,
  and stops each (kind, project) pair early.
- `kind IN (<kinds>) AND project_id IS NULL AND +session_id IS NULL`. It returns the instance rows of these kinds,
  whatever the kind: an `IS NULL` is a search on the index column, so each kind still stops early. No provider term
  and no visibility term.

**Pair cost.** The first statement seeks every (kind, project) pair, so its cost grows with `len(kinds) ×
len(project_ids)`, about 1 to 3 µs per pair (section 2). No other shape is safe for every scope:
- **The kind index with the scope inline** is faster for many pairs over a large scope (ws100, all families but
  TwiCC: 7.5 ms). But a kind with few or no rows in the scope makes it walk that kind in the whole table: D3 again.
  Measured: 25 empty projects, 2,849 ms; the bench's `absent` scope, 243-258 ms for the message kinds alone.
- **Today's scope walk** is slow for rare families: compactions + workflows + peers on ws100 take 116 ms.

So the pair index is the only shape whose cost does not depend on the data.

**`with_index`.** One helper in `src/twicc/core/query_hints.py`, for example `with_index(sliced_queryset,
index_name) -> RawQuerySet`:
- it compiles the sliced queryset (`query.sql_with_params()`);
- it checks that the top-level `FROM "core_timelineevent"` appears exactly once, and raises `ValueError` otherwise
  (the visibility subqueries read `"core_session" U0`);
- it inserts `INDEXED BY "<index>"` right after it;
- it returns `TimelineEvent.objects.raw(sql, params)`.

A missing index is then an SQL error, never a silent slow plan. Only this shape and the CLI/MCP listing of section
3.6 use the helper. `_fetch_page` needs
only iteration and the model fields of the rows; `RawQuerySet` gives both.

**Module docs.** The module docs of `timeline_feed` and `timeline_filters` give the reasons:
- a plain `kind IN` with `ORDER BY ... LIMIT` stops each kind early (section 1.2);
- `INDEXED BY` because the planner picks `idx_timeline_project` with one project or a `before` cursor;
- the pair cost of a project scope, and why the kind index with the scope inline is not used;
- the rule "every kind comparison carries a unary plus" is reworded: it holds for the scope-driven shapes, where the
  scope index must drive, not for this one.

**Measured** (interleaved, identical results; "today" includes section 3.1). The adopted shape is the prototype
`kd6` of the analysis.
- **Memory, hostile volume, four scopes** (global, workspace, project, ws100), every family, five multi-family filters
  and combinations #3-#6, #10-#13, #21-#27:
  - sum 17,321 -> 3,982 ms;
  - max 651 -> 133 ms;
  - singles over 100 ms: 15 -> 0.
- **Rare families:**
  - ws100: workflows 423 -> 8 ms, compactions 283 -> 8 ms;
  - peers: workspace 44-54 -> 7.2-7.8 ms, ws100 52-56 -> 9 ms;
  - compactions + workflows + peers: workspace 60-87 -> 10-12 ms, ws100 113-116 -> 9.5-9.6 ms.
- **A common family absent from the scope** (no message row in the workspace): 180 / 127 -> 2.3 / 3.0 ms.
- **Many pairs:** see the tolerance in section 2.
- **Disk, all cases of the first harness run.** Measured with the earlier prototype `kd4`. Its main statement is the
  same as `kd6`'s, with three differences: `kd4` read only the instance rows of the peer and TwiCC kinds, it used the
  old provider term (without `OR +session_id IS NULL`), and it put the visibility term on its instance statement.
  - sum 17,026 -> 3,678 ms;
  - max 589 -> 152 ms;
  - singles over 100 ms: 10 -> 0;
  - combinations over 500 ms: 3 -> 0.

  The full bench re-measures the adopted shape on disk (section 6, step 8).

### 3.4 Indexes (D3, D7)

Migration `0177` in `src/twicc/core/migrations/` (the next number after `0176`), with no import of application code.
Two operations on `TimelineEvent.Meta.indexes`:

**`AddIndex` `idx_timeline_kind_project`:** `fields=["kind", "project", "occurred_at"]`.
- The column order is part of the contract (section 1.2): never `project` first. The model comment says why, in the
  existing style: why it exists, which query uses it, what it costs.
- Cost: +0.03 ms per insert (median 0.079 -> 0.108 ms, insert plus commit, WAL, `synchronous=NORMAL`).
- Size: about 65 bytes per row, 64.5 MB per million rows; the owner's 22k rows take about 1.4 MB.
- Build time per million rows: 1.2 s in memory, 2.2 s on disk.

**`RemoveIndex` + `AddIndex` `idx_timeline_external`:** `fields=["via", "occurred_at", "id"]`.
- The autodetector has no AlterIndex. Migration 0175 already did the same.
- The name and the condition (`actor = 'external' AND via IS NOT NULL`) stay the same.
- The external-author queries already compare a plain `via`; with `via` first, they seek it.
- The same rows enter the index (only external rows), so the write count does not change.
- The model comment is rewritten: it describes `(via, occurred_at, id)`.
- Measured, hostile volume, two rounds:
  - author=external_mcp 23-27 -> 3-4 ms;
  - #26 27-31 -> 4 ms;
  - #24 33-38 -> 8-9 ms;
  - #14 16-21 -> 5 ms;
  - author=peer unchanged;
  - #22 and #23 (author=peer on a family with no peer row) +0.5 to +1.5 ms.

### 3.5 Final messages (D5, D8)

`resolve_final_messages` compares the kind with `kind_in(TimelineKind.TURN_ENDED)`, the unary plus, as the speech
facts already do (`src/twicc/tts/wait_speech_facts.py`).
- Without `project_ids`, the primary-key search of the cited ids drives. Measured: 37 -> 3.75 ms (old ids: 28.5 ms ->
  under 4).
- With `project_ids`, the plan stays a search of the project index on `(project_id=? AND rowid=?)`. That is a key
  search too, and it does not change.
- Its session read adds `.order_by()`.

### 3.6 CLI/MCP listing with a narrowing selection (D6)

**When.** In `fetch_timeline_page`, when both hold:
- `require_session_metadata` is true: the caller supplied a session filter, and the eligibility is then only
  `session_id IN (selected)`;
- no `session_id` is given: a plain `session_id = ?` already drives `idx_timeline_session`.

**Read the ids first.** `ids = list(selected_sessions.order_by().values_list("id", flat=True)[:LISTING_SESSION_IDS_MAX +
1])`, where `LISTING_SESSION_IDS_MAX = 2000` is a module constant of `timeline_listing`.

**At most `LISTING_SESSION_IDS_MAX` ids.**
- The target query compares a plain `session_id IN (<ids>)`, and the project scope carries a unary plus
  (`+project_id IN (...)`).
- It runs through `with_index(..., "idx_timeline_session")` (section 3.3): SQLite then walks `idx_timeline_session` per
  session and stops each session early. The index is forced because, without ANALYZE, the plan depends on the length
  of the `IN` list and on the schema: plan review found a schema on which 2,000 ids picked `idx_timeline_session_kind`
  (no `occurred_at` order, so a sort of every row of those sessions).
- With zero ids, there is no target query.
- 2,000 ids fit in one statement: the parameter limit is 32,766 on SQLite 3.32+, and Django 6 requires 3.37.

**Otherwise:** today's query, unchanged. A broad selection is served well by the scope index: 13,939 sessions in the
workspace take 7.2 ms today, against 547 ms session-driven.

**Rows unchanged:**
- `selected` is already filtered by project (`src/twicc/cli/timeline.py`).
- The rows of sessions with no `Session` row are not eligible when metadata is required.
- The instance query (`include_instance`) does not change.

Measured, workspace, materialized ids against today:

| Selection size | Materialized ids | Today |
|---|---|---|
| 10 | 1.6 ms | 200 ms |
| 200 | 2.9 ms | 239 ms |
| 1000 | 6.4 ms | 229 ms |
| 2000 | 10.8 ms | 197 ms |

Global scope: equal or better (2000 sessions: 5.9 against 7.2 ms).

### 3.7 Useless session sorts (D8)

`build_sessions_table` adds `.order_by()` to its `Session` read. Measured: 3.9 -> 3.54 ms per chunk of 500.

## 4. The bench (`tests/test_timeline_filters_bench.py`)

### 4.1 Data

**Shares.** `KIND_SHARES` covers every current kind (percent of the main rows):

| Family | Share | Split |
|---|---|---|
| turns | 35 | 17.5 + 17.5 |
| messages | 20 | 10 + 10 |
| waits | 10 | |
| sessions | 15 | session.created 1.5, title.changed 13.5 |
| processes | 10 | |
| settings | 4 | |
| organization | 5.88 | equal over its 10 kinds |
| compactions | 0.05 | |
| workflows | 0.02 | |
| backend | 0.05 | |

- The big families follow the order of size of the owner's database: turns 38 %, messages 24 %. These are one user's
  data, never a statistic of the users.
- The rare families are set at the low end on purpose: a rare family is the worst case for the scope walk, and the
  bench measures worst cases. The owner has compactions at 0.56 % and no workflow row.
- The owner's 21.9 % of `session.created` comes from the backfill (one row per old session). The bench keeps
  sessions at 15 % in all.

**Family check.** An assertion right after the definitions: every key of `FAMILIES` has at least one kind in
`KIND_SHARES` or among the generated peer kinds. A future family without generated rows then fails the bench at once.

**Workflow problems.** Some `workflow.ended` rows carry the problem `status` `failed`, chosen by the row index (never
by `rng`), so the workflow term of `problem_q` is exercised.

**A common family absent from a large scope.**
- `ABSENT_PROJECTS` is the 60 projects of indexes 21 to 80, about 20 % of the rows, outside the big project and the
  workspace.
- Their sessions get no message row: a message kind drawn for such a session becomes `turn.started`. The choice
  derives from the session's project, never from an extra `rng` draw.
- A fourth scope `absent` (those projects) runs the same cases.
- An assertion checks that `family=messages` returns no row there.

**Seeded draws.** Every generator change stays index-based or derived from earlier draws: an extra `rng` draw would
shift every later seeded draw.

### 4.2 Cases and runs

**Cases:**
- Add a single case `no filter` (the D1 and D2 headline).
- Add multi-family filters:
  - sessions + turns + messages;
  - all families but TwiCC;
  - the speech set (turns, organization, compactions, peers, waits);
  - compactions + workflows + peers;
  - all families but TwiCC with a provider.
- The docstring lists the four scopes, and keeps its table of combinations in sync with the new mix (for example #4
  "~0.015 %").

**Runs:**
- The bench sends `turns_below=1` on every page: the browser's worst case.
- `_plans()` prints the plan of what `_fetch_page` runs, `INDEXED BY` included (it compiles the walks of
  `_page_walks`).

**Database file** (optional, `TWICC_TIMELINE_BENCH_DB=<path>`). The generated database is written once to that file,
then reused by later runs.
- **Key:** the file is reused only when it holds a key equal to the current one: a generator version string, the
  seed, the row counts, the hostile flag, and the name of the latest applied migration of the `core` app. A file
  built before migration 0177 is rebuilt.
- **Facts:** the generation facts (`Generated`: the counters, the session-to-project and hidden lists) are stored in
  the same file, as JSON written with `orjson`, so a reused file gives the same cases.
- **Connections:** the test is marked `django_db(transaction=True)`, so no test transaction wraps it.
  - The bench points the default connection at the file (close it, set `NAME` and `OPTIONS` in its
    `settings_dict`, reconnect), migrates a new file, and generates.
  - For the in-memory timings, it copies the file into the default in-memory test connection with sqlite3's
    `backup` API.
  - It restores the original connection settings in a `finally`.

**Disk** (optional, `TWICC_TIMELINE_BENCH_DISK=1`, which requires `TWICC_TIMELINE_BENCH_DB`): the timings run on the
file with the production connection options of `src/twicc/settings.py`.

**Switches:** `TWICC_TIMELINE_BENCH_DB` and `TWICC_TIMELINE_BENCH_DISK` join `_TEST_SWITCHES` in
`src/twicc/settings_test.py`. Otherwise the test settings delete them.

**Bounds:** unchanged (100 ms for a single, 500 ms for a combination) in every mode.

### 4.3 Design text

`docs/plans/2026-10-26-timeline-filters-design.md`, section 7:
- the mix sentence matches section 4.1 and names the 2,000 peer rows;
- the speed bounds also hold on disk (production connection options);
- one line says that the kind-driven page and the two indexes serve the family filters.

`docs/plans/2026-10-15-timeline-display-design.md`, section 12, "Multi-project cost": reworded with section 1.2 (cheap
for common filters; the kind-driven page serves family filters).

## 5. Tests

The tests define the behaviour. They are not a copy of the old code.

**New tests:**
- **`build_turns_below`:**
  - same results as the per-session definition, on pages with mixed sessions: a boundary on the page, none, a
    `turn.ended` oldest, a session with no boundary below;
  - on a `before` page and at the 100-row limit;
  - one SQL statement per page (`CaptureQueriesContext`).
- **`turns_below` parameter:**
  - absent or `0`: no key; `1`: the key; another value: a 400 with the UI message; never on `after_id`;
  - frontend: the panel sends `turns_below=1` exactly when `showsTurnRail` is true; the backfill, the speech store and
    the notices do not send it.
- **Kind-driven page:**
  - cases: every family alone and mixes of families; the global scope, one project, several projects, and a scope of
    many projects in which a kind of the filter has no row; with a provider filter, with authors, with `before`, with
    `include_muted` and `include_hidden_received`;
  - for each case, the rows equal a plain Python filter of all rows, done with the pure rules (`author_of`, the
    families, the view and the scope rules);
  - instance rows and project rows of peer kinds appear in a project scope;
  - a sessionless instance row of a non-peer kind, written directly in the test, appears too;
  - a sessionless row with a provider value is kept under a provider filter;
  - hidden and muted sessions are excluded as today.
- **Plans** pinned with `EXPLAIN QUERY PLAN` (no ANALYZE, as in production):
  - the kind-driven statements use their named index;
  - today's scope-driven statements (no family filter, workspace) do not use `idx_timeline_kind_project`;
  - the external-author statements search `idx_timeline_external` on `via=?`.
- **`with_index`:** it inserts the clause once, and raises when the `FROM` is missing or repeated.
- **`resolve_final_messages`:** without `project_ids`, the plan does not use `idx_timeline_kind`; with `project_ids`,
  the plan is a key search; the results do not change.
- **Listing:** a selection of 2,000 sessions and one of 2,001 return the same items as today's query; the smaller one
  plans on `idx_timeline_session`.
- **Migration:** after `migrate`, the two indexes exist with the right columns and condition.

**Existing tests to update:**
- `tests/test_timeline_api.py`:
  - the exact bodies (around line 473) and the `turns_below` reads (around lines 831-875) now send `turns_below=1`;
  - the test of one read per session (around 878-890) becomes one statement per page;
  - the test of 18 per-kind Peers queries (around 775-780) becomes the kind-driven count;
  - the plan tests that read `timeline_feed._page_querysets` for a page (around lines 638-699)
    read `_page_walks` when the request is a family filter, because the page shape changed. `_page_querysets` keeps
    its tests for the range readers;
  - the two tests around lines 678-700 (a family filter keeps the ordered scope index and never uses the kind index)
    pin the old page rule. For pages, their assertions invert: a family filter uses its named kind index. For the
    range readers, they stay as they are.
- `tests/test_timeline_hidden_sessions.py`:
  - around line 415: exact body;
  - around lines 373-389 (every page query carries the exclusion): the check also covers the walks of `_page_walks`.
    The instance statement is the stated exception: its `session_id IS NULL` rows always pass the exclusion.
- `frontend/src/components/timeline/TimelinePanel.test.js` (around lines 133 and 439): its fake server and the
  expected query.
- `frontend/src/utils/timeline/feed.test.js`: its fake server (around line 58), and the backfill tests, because the
  backfill drops `turns_below`.
- `tests/test_timeline_filters_bench.py` `_plans()`: see section 4.2.

## 6. Order of work (for the plan)

1. Bench data, cases and runs (section 4). Every later step is then measured against the corrected bench.
2. `turns_below` in one statement (3.1).
3. `turns_below` parameter, backend, frontend and catalogs (3.2).
4. Indexes and migration (3.4).
5. `with_index`, `_page_walks` and the kind-driven page (3.3), module docs.
6. Final messages and session sorts (3.5, 3.7).
7. Listing (3.6).
8. Design text (4.3). Then the full bench in memory and on disk, with and without the hostile volume. Then the plan
   check of the range readers: native bootstrap and click boundary, unchanged shapes, EXPLAIN pinned in the tests of
   step 5.

Each step ends with its tests green. From step 2, it also gives the bench result of the affected cases.

## 7. Reminders for the owner

- Apply the migration (`migrate`, or `devctl.py start`) and restart the backend.
- Nothing is pushed.
