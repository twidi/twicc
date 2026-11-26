# Codex compaction history repair — design

Date: 2026-11-26. Status: reviewed (independent review PASS at round 8).

## 1. Problem

Since commit `606f937b9`, TwiCC stores a Codex `compacted` record without its three history copies
(`replacement_history`, `replacement_history_metadata`, `guardian_history`): see
`CodexHelpers.drop_unread_source_parts` and `CodexHelpers.source_line` (`src/twicc/providers/codex/helpers.py`).
TwiCC never reads these keys. They copy the whole kept context, with every image of the conversation, at
each compaction and in each forked subagent.

The rows stored before that commit still hold the copies. Measured on the owner's database (read-only,
through the `(session, kind, line_num)` index, 0.7 s):

| Fact | Value |
|---|---|
| Codex `compact_summary` items | 2,057 |
| … current = original (one content row) | 122 |
| … current ≠ original (two content rows, "pairs") | 383 |
| … original NULL (legacy extraction: source unknown) | 1,552 |
| … current NULL (inline legacy content) | 0 |
| Content rows referenced by more than one item | 0 |
| Distinct content rows | 2,440: 5.86 GB raw, 4.65 GB stored |
| Pairs: original rows / current rows | 383 / 383: 1.68 GB / 1.67 GB stored |

Why pairs exist: `transform_inline` (`strip_context_blocks_in_place`, `src/twicc/context_injection.py`) rewrites
every string of a record. Before `606f937b9` it also removed the `<twicc:context>` blocks inside the history
copies, so the current text differed from the native line, and the content extraction spec (2026-10-11, §3)
stores two rows: the source (original) and the result (current). For most pairs the two texts become equal
once the history keys are dropped; not for all (the strip also changes other strings, such as `<twicc:instruction>`
blocks in `payload.message`), so the repair compares them (§7.3).

Effects: disk use; the items API sends 13 to 18 MB to the browser for each old compaction divider it shows;
maintenance passes read these rows.

## 2. Goal

Bring each old Codex `compact_summary` item to what TwiCC stores today for the same line, and free the pages
of the removed parts for SQLite reuse.

Out of scope: `VACUUM` (the file does not shrink; SQLite reuses the freed pages), any other record type or
provider, general content garbage collection, the original copies of other transformed lines.

## 3. Owner decisions

1. **In-place rewrite (data repair).** The rule "a content row never changes its logical text" (content
   extraction spec, 2026-10-11) is for normal operation. This repair is a justified exception: a row keeps its
   id; its text, `sha256` and `raw_size` change. A row is shared by exact text only (it can be one item's
   original and another item's current); the reduction (`source_line`) is a pure function of the text, so the
   rewritten row is right for every item that references it. Rows shared by two items are rare: zero on the
   owner's database (§1).
2. **Defence by exception, no pre-check.** The repair does not look for an existing row with a new `sha256`.
   A refused write (unique `sha256`) cancels the operation for that item only, and the repair continues; the
   item keeps its old text (accepted residue, counted in the stage's log). A refusal happens when any row
   created later already holds the same reduced text.
3. **No delete.** Deleting a content row makes SQLite scan `core_sessionitem` once per child foreign key: the
   FK columns have no index (`db_index=False`). Measured on the owner's database (read-only, 6.2 M items):
   80 to 122 s per column, so 3 to 4 minutes under the writer lock per delete. A row that the repair leaves
   unreferenced is emptied in place instead: its text becomes a short unique marker (§7.4), about 100 bytes.
4. **Writer lock per item.** The repair holds the writer lock for one item's writes at a time, never for the
   whole set.
5. **No startup data migration.** The repair runs in the background content maintenance. The only migration
   adds two nullable columns to the one-row `ContentCompressionSweep` table.

## 4. Why references need little change

Items reference contents by id (`SessionItem.current_content_id`, `SessionItem.original_content_id`), not by
`sha256`; the digest only serves exact-text reuse at insertion. An in-place rewrite keeps the id, so no FK and
no `session_ids` ownership changes, except for a merged pair (§7.4).

The maintenance already rewrites rows in place under a background lease: `publish_prepared_batch` (through
`_publish`) and `apply_promotion_batch` (`src/twicc/content_maintenance_task.py`) change `payload`, `codec`
and `dictionary_id` for the same text. The repair follows the same model and also changes the text identity.

## 5. Where it runs

A new stage of the daily content maintenance pass (`start_content_maintenance_task`):

- placed after the pass's own recording (`record_sweep_state`, inside `if done`), only when that recording
  succeeded, and before the session folder cleanup; it has its own `try/except` and log, so a repair failure
  never marks the recorded pass as failed;
- it first reads its two state columns (one query on the one-row table). When `compaction_repair_done_at` is
  set, it does nothing else;
- the preparation runs on the maintenance codec worker (`prepare(...)`), off the writer lock;
- each publication goes through `background_write(function, ..., waiting=True)`: it waits for
  `periodic_ready()`, takes a free background lease (`try_background_lease`, foreground demand wins), checks
  `compute_pending()` again, then runs `_apply(function, *args, lease=lease)`. One item per call.
  `background_write` is unchanged (its boolean "ran" result is used by `flush_certifications`). The stage
  publishes through a small wrapper that stores the published function's outcome (`committed`, `stale`,
  `refused`) in a stage-local holder before returning it to `_apply`.

`_apply` appends `active_session_ids.get()` (the active agent sessions) as the last positional argument and
opens no transaction. The published function opens `immediate_content_transaction()` itself (it must not run
inside another atomic block), and catches `IntegrityError` outside that block: it returns `refused`, so the
error never reaches `_apply` and the stage. The rollback leaves the worker connection usable for the next item.

The stage runs inside the periodic pass's `try`, so its lease waits are counted in that pass's metrics
(`observe_foreground_wait`); its own log line gives its counts.

The first pass runs at least 30 minutes after a start, and not before 24 hours after the last completed pass
(`first_pass_delay`).

## 6. State

Two nullable columns on `ContentCompressionSweep` (migration `0184`, a one-row table):

| Column | Meaning |
|---|---|
| `compaction_repair_after` (`CharField`, `max_length` of `Session.id`, null) | Restart hint: the last Codex session id of a page of the current walk whose items were all handled. NULL: the next walk starts from the first page. |
| `compaction_repair_done_at` (`DateTimeField`, null) | Set after a confirmation walk (§7.6). Never cleared by TwiCC. |

The stage reads them with its own small query (`read_sweep_state` keeps its four fields). It writes them with
`ContentCompressionSweep.objects.filter(pk=1).update(...)`: the row exists, since the stage runs only after a
successful `record_sweep_state`. `record_sweep_state` saves only its `defaults` keys (Django `update_or_create`
saves with `update_fields`), so the two writers never overwrite each other's fields.

Why a done marker is enough: since `606f937b9`, every ingestion path (live slice, initial sync, full-history
replacement) stores the reduced form. Two other paths can still store a full text: the legacy inline
extraction (`extraction.py`, items with `current_content_id IS NULL`) and a compute override of a not yet
repaired item (`compute_base.py`, `observed_current_id`), which happens only when the transform changes the
stored current text. Both run inside a compute application. The confirmation walk (§7.6) catches what they
write during the repair; what they write after the marker, and the items the index cannot find (inline items,
items whose `kind` was never computed), stay as documented residue. A database restored from an older backup
also restores a null marker: the repair then runs again, which is correct.

## 7. Algorithm

A **walk** reads every Codex session once, page by page, from the first page (hint NULL) or from a restart
hint. The stage keeps an in-memory cursor `after` (starting from `compaction_repair_after`) and the walk's
counts of `committed` and `stale` results (a walk resumed from a hint does not count as a confirmation).

1. **Page of sessions** (codec worker): `Session.objects.filter(provider='codex', id__gt=after)
   .order_by('id').values_list('id', flat=True)[:50]` (without the `id__gt` filter when `after` is NULL) (a small sort of the Codex session ids: about 1,500 on
   the owner's database). After a page is read, `after` moves to its last id, whatever happens to its items:
   the stage never reads the same page twice in a walk.
2. **Candidates** (codec worker): for each session of the page, one seek on `idx_session_kind_line`:
   `SessionItem` rows with `session_id = <id>` and `kind='compact_summary'`, with `current_content_id` and
   `original_content_id`. An item with `current_content_id IS NULL` (inline legacy content) is skipped.
3. **Preparation**, one item at a time (codec worker): decode the current row (`decode_content`, plain or
   zstd) and apply `get_provider_helpers('codex').source_line`, giving `C'`. When the item has a distinct
   original row, decode it too, giving `O'`. Record the observed `sha256` of each row the publication writes.
   - **General skip rule, applied first:** when no planned rewrite changes a row's text and no merge is
     planned, skip the item: nothing is published, and the item counts as neither `committed` nor `stale`.
   - No distinct original, and `C'` equals the current text: skip (already reduced).
   - No distinct original: plan **rewrite current** to `C'`.
   - Distinct original, `O' == C'`, and the original row's `session_ids` is exactly `[<item's session>]`: plan
     **merge**. The owner list rules out referencers in other sessions. For the item's own session, the
     preparation runs `SessionItem.objects.filter(session_id=S).filter(Q(current_content_id=X) |
     Q(original_content_id=X)).exclude(pk=<item id>).exists()` (`X` the old original id; a seek on the
     `session_id` prefix of `unique_session_line`, then a read of the session's rows, as the FK columns have no
     index; `exists()` stops at the first match; tens to about 100 ms for the longest sessions, off the lock):
     - no other item: the merge **empties** the old original;
     - another item: the merge **keeps** the old original (residue): the item is merged, the row keeps its
       full text and its `session_ids`. If the kept row already holds `C'`, the current rewrite collides with
       its digest: `refused`, residue, prepared again at each walk until the marker, then never.
     No new reference to `X` can appear between the preparation and the publication, even across a wait for
     the lease (`background_write` can wait while a whole compute application runs): a compute override
     interns a transform output, and the strip's outputs do not change when it runs again, while a pair's
     original is a text the strip changes, so no override output equals `X` (in the re-merge case of §8, where
     `X` is already reduced, a new reference would again need a duplicated native line in `S`); a legacy
     inline item with `X`'s
     exact text would need a duplicated native line in the session; a reference from another session adds an
     owner, and the emptying guard `session_ids=[S]` then fails (`stale`). The publication does not guard on
     `S`'s `content_state_epoch`: live bindings bump it (`bind_persisted_items`), so an active session would be
     `stale` at every walk and never let the marker be written.
   - Distinct original, `O' == C'`, other owners: plan **rewrite current** only (when `C'` differs from the
     current text). The shared original row
     keeps its full text: accepted residue (none on the owner's database). The same holds when the rewrite
     collides with a row that already holds the reduced text (`refused`, §7.4).
   - Distinct original and `O' != C'`: plan **rewrite current** to `C'` (when it changes) and **rewrite
     original** to `O'` (when it changes), each a row of its own.
   Each new text is encoded plain (`encode_plain`): payload, `sha256`, `raw_size`.
   - A `ContentIntegrityError` while preparing (`decode_content` on a corrupt row): result `failed`, logged
     once with the item and content ids; the item is residue. Any other preparation error ends the stage
     without a state write, like a publication error (a deterministic one re-runs each day: accepted as a
     systemic error, logged at warning level).
4. **Publication**, one item per `background_write`, in one `immediate_content_transaction()`:
   - **rewrite** a row in place, guarded by its observed digest:
     `UPDATE core_sessionitemcontent SET payload, sha256, raw_size, codec='plain', dictionary_id=NULL,
     compression_attempt_version=NULL, compression_no_gain=FALSE WHERE id = <row id> AND
     sha256 = <observed sha256>`;
   - **merge**, in this order:
     1. set the item's `original_content_id` to the current id (`WHERE id = <item id> AND current_content_id =
        <observed current id> AND original_content_id = <observed original id>`);
     2. when the preparation planned the emptying: empty the old original row in place: payload
        `{"twicc_unreferenced_content":<row id>,"repaired_at":"<ISO time>"}` (unique by row id), its `sha256` and
        `raw_size`, `codec='plain'`, `dictionary_id=NULL`, the compression fields reset, and `session_ids=[]`,
        guarded by its observed digest and by `session_ids` still equal to the observed `[<item's session>]`
        (the `JSONField` exact lookup `session_ids=[S]`);
     3. rewrite the current row to `C'` (guarded by its observed digest), always, also when its text already is
        `C'` (same `sha256`, no conflict): the row then becomes plain, which the certificate carry of step 4
        needs. Emptying first means a reduced text that the old original already holds frees its digest for
        the current row in the same transaction;
     4. fence the reference graph, as the merge changes a reference: resolve the item's native root
        (`native_root_ids`), capture the plaintext certificates of the distinct ids among the root and `S`
        (`capture_plaintext_certificate`, `state.py`), call `invalidate_roots` on them, then carry the
        certificates (`carry_plaintext_certificate`; valid: both slots now point to the plain row written in
        this transaction). The fence protects the
        reference invariants of a compute application that began before the merge
        (`validate_compute_application`, `guard_storage`, `extraction.py`); it does not cover a compute that reads
        the item in the window of §8 and begins its application after the merge (§8 "Compute");
   - any guarded statement that updates zero rows (the row or the item changed since the preparation, or was
     already repaired) raises inside the transaction: the whole item rolls back and the result is `stale`;
   - an `IntegrityError` (unique `sha256`) rolls the whole item back: result `refused`, logged once at info
     level with the item and content ids;
   - any other error ends the stage at once without a state write (logged at warning level): a systemic error
     never writes the done marker;
   - otherwise the result is `committed`.

   Items are handled one at a time: one item is prepared, then published, before the next one is prepared.
   `refused` and `failed` results never stop the walk and never count against a confirmation walk. When
   `background_write` returns `False` (the maintenance stops), the stage ends at once without writing state.
5. **Restart hint**: at the end of a page, if one of its publications committed, write
   `compaction_repair_after = after` (one small write through `background_write`). A page without any committed
   publication writes nothing. On a restart, the stage re-reads at most the pages after the last written hint;
   step 3 skips their already reduced items after one small decode each.
6. **End of a walk**, when a page is empty:
   - if the walk started from the first page and counted zero `committed` and zero `stale` results, it is a
     confirmation walk: write `compaction_repair_done_at`;
   - otherwise write `compaction_repair_after = NULL`: the next pass runs a new walk from the first page.

   So a database that needed repairs takes two walks: the repairing walk, then one confirmation walk at the
   next daily pass (one small decode per already reduced item: 2,057 on the owner's database, plus the
   re-preparation of refused items). A compute override that wrote a full text back during a walk shows up as
   a `committed` result in the next walk, which then is not a confirmation. No session state blocks the end:
   a session whose compute fails for ever, or whose rollout is gone, never stops the marker; the items the
   index cannot find stay as documented residue (§6).

The reduced rows are plain. The regular compression stage compresses them later if all their owners are cold
(the weekly full pass reads every plaintext row). An emptied row has no owner: the full pass reads its
metadata and rejects it (`_candidate_owners_cold` requires owners), a few bytes per row and per week. Owner-less
rows already exist in normal operation (`reconcile_session_memberships`, `remove_history_memberships`).

## 8. Invariants

- **Ownership (`session_ids`):** unchanged for a rewritten row (same row, same referencing items). For a
  merged pair, the kept row already lists the session; the emptied row gets an empty list, as nothing
  references it.
- **Epochs.** `content_state_epoch` fences reference and tree mutations (`src/twicc/core/content_storage/state.py`).
  An in-place rewrite changes no reference: like compression and promotion, it bumps no epoch. A merge changes
  the item's original reference: it invalidates the item's root and session and carries their plaintext
  certificates, like a binding, and also the session's own certificate, valid because both slots of the item
  now point to a plain row (§7.4). A rewrite to plain keeps every plaintext certificate true
  (`plaintext_verified_epoch`, `invalid_storage_predicate` in `src/twicc/core/content_storage/validation.py`);
  after a merge both slots of the item point to a plain row. `storage_incarnation` is unchanged. A merge's
  epoch bump makes a promotion target on the same root restart (`_snapshot_matches`, `START_CURSOR`), at most
  once per merge; `MaintenanceSessionCache` holds no epochs.
- **In-flight guards:** `publish_prepared_batch` skips a row whose `sha256` or `raw_size` changed, and
  `apply_promotion_batch` returns `START_CURSOR` for it (`src/twicc/content_maintenance_task.py`), so a
  concurrent repair makes them skip.
- **Compute:** `background_write` checks `compute_pending()` (which covers a whole compute application,
  `src/twicc/providers/db_writer.py`) before taking the lease and again after. A small window remains: a compute
  can start between that check and the commit and read the old text. It then publishes an override only when
  its transform changes the stored current text (rare: a current that was already transformed normally does
  not change again); the override interns a new full-text row and reconciles the memberships. The next walk
  sees that item unreduced, so the confirmation walk does not happen until it is handled again (§7.6). The
  merge's item `UPDATE` also guards `current_content_id`, so an override that committed before the publication
  makes the merge `stale`. A compute that read the item before a merge and began its application after it can
  publish a full-text current row next to the merged row; the next walk sees a pair again and merges it (the
  emptying comes before the current rewrite, so the reduced digest is free). For an item with no stored
  original, the same window can leave residue: the override points the current slot to a new full-text row,
  the old reduced row stays unreferenced, and the next rewrite collides with its digest (`refused`).
- **Prepared interning:** `prepare_intern_contents` looks up digests outside the lock, and `intern_contents`
  raises `ContentIntegrityError` when a digest it found has disappeared (`references.py`). The repair removes
  old digests. Only a compute application in the window above can hold such a preparation of an old full text
  (the legacy extraction, or an override of a not yet repaired item); it then fails like any compute
  application whose preparation turned stale, and the session's compute is retried (its `compute_version`
  stays stale until a run succeeds; the application ends as `failed`). The ingestion paths also prepare
  digests outside the lock, but only of reduced texts; the repair never removes a reduced digest, except the
  re-merge of §8, which moves it to the current row (a prepared ingestion of that text then fails and is
  retried). A reduced digest that the repair creates meanwhile is reused through the existing-row lookup of
  `intern_contents` (`references.py`).
- **Readers:** `decode_content` checks `raw_size` and `sha256` against the payload: each `UPDATE` writes the
  three together.
- **Caches:** none holds decoded text by content id (`cold_cache.py` holds session lifecycle metadata;
  extraction caches are per call). A browser that loaded the old text keeps it until it reloads the session;
  it renders the same divider.
- **Compute rules:** the stored text changes only in the dropped keys. The 22 one-record Codex extractors give
  the same results with and without them (replay on 329 real lines, 0 difference, commit `606f937b9`): no
  compute version change.

## 9. Cost

| | Estimate |
|---|---|
| Preparation (off the lock) | ~0.1 s per large row (decode + parse 13-18 MB), ~0.01 s per small one: ~45 s CPU in total (pairs decode two rows) |
| Lock per item | one guarded `UPDATE` per rewritten row; a merge: one item `UPDATE`, up to two content `UPDATE`s and the root fence (small `Session` updates); no delete, no table scan under the lock (the merge's reference check runs in the preparation); freeing a large row's overflow pages: a few ms to a few tens of ms |
| Duration | one pass of a few minutes |
| Confirmation walk | the next daily pass: one small decode per already reduced item; residue items (shared original, refused, failed) decode their full rows again |
| Afterwards | one query per daily pass (the state row) |

## 10. Tests

- A compacted content with the three keys, plain and zstd with a dictionary: rewritten to the reduced text;
  `decode_content` returns `source_line(old text)`; id, `session_ids` and item FKs unchanged; the row is plain
  (`idx_content_plain_id` membership).
- A pair whose reduced texts are equal: merged; both FKs point to the kept row; the old original row holds the
  marker, an empty `session_ids`, and no item references it.
- A pair whose reduced texts differ: each row rewritten to its own reduced text, no merge.
- A pair whose original row has another owner: the current row rewritten only; the original row unchanged
  (residue). On the next walk the item publishes nothing (general skip rule), and the marker is written.
- A pair whose two rows are already reduced to different texts: nothing published.
- A merge whose old original row is referenced by another item of the same session: the item is merged, the
  row is not emptied; the next walk publishes nothing and the marker is written. When only the item references
  it, the row is emptied.
- A merge whose old original already holds the reduced text: emptied first, the current rewrite succeeds.
- A merge bumps the root and session epochs and carries the plaintext certificates; a compute application
  prepared before the merge is superseded.
- A corrupt row in the middle of a walk: `failed`, the walk continues, the marker is still written after the
  confirmation walk. A non-integrity error ends the stage without a state write.
- A unique-constraint conflict: that item unchanged, the next item repaired on the same worker connection.
- A guarded statement that updates zero rows (row or item changed since the preparation): the whole item rolls
  back.
- An already reduced item: no write. An inline item (`current_content_id IS NULL`): skipped; it does not
  block the done marker.
- One item per background lease; compute pending between preparation and publication: no publication.
- A plain rewrite leaves `content_state_epoch` and `plaintext_verified_epoch` unchanged.
- Cursor: a page without candidates and a page with only refused items advance the in-memory cursor; a restart
  resumes after the last written hint; a stop in the middle of the stage.
- End: a walk with a `committed` or `stale` result resets the hint and writes no marker; the next walk from
  the first page with none writes the marker; a walk resumed from a hint never writes it; once written, a
  later pass makes only its state query. A compute override between two walks (full text back) delays the
  marker by one walk.
- The merge's item `UPDATE` with a changed `current_content_id`: `stale`, nothing of the item changes.
- `background_write` and `flush_certifications` unchanged (a certification batch that certifies 0 sessions is
  still removed); `record_sweep_state` keeps the two new columns; the stage keeps the four old ones.
- No other provider's rows and no non-`compact_summary` rows are read or written; no `DELETE` statement.
- Mutation testing on the guards (digest conditions, original FK condition, merge condition, refusal handling,
  done-marker conditions, kind and provider filters).
