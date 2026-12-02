from __future__ import annotations

import asyncio
import logging
import os
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

import orjson
from django.db import IntegrityError, transaction
from django.db.models import F

from twicc.core.content_storage.readers import aload_current, effective_current
from twicc.core.enums import Provider
from twicc.core.models import (
    AgentInteraction,
    AgentLink,
    AgentRunEnd,
    AgentRunEndSource,
    Session,
    SessionHistoryFact,
    SessionItem,
    Share,
    ToolResultLink,
)
from twicc.provider_homes import codex_home

from .bin import make_codex_config, resolve_codex_command
from .rollout_sources import logical_rollout_path, read_rollout_meta

logger = logging.getLogger(__name__)

MAX_ROLLOUT_LINE_BYTES = 16 * 1024 * 1024
SNAPSHOT_ANCHOR_KEY = "_codex_rollout_migration_anchor"
_PROCESS_SHUTDOWN_GRACE_SECONDS = 2.0

# ``failure_reason`` values of a ``migrate-rollouts`` outcome (Codex's
# ``RolloutMigrationFailureReason``, snake_case).
#
# ``missing_sqlite_metadata``: the thread is unknown to Codex's own state DB
# — every rollout that predates the state DB backfill on that machine. Not a
# defect of the rollout: a ``thread/resume`` registers it and the migration
# succeeds on retry (see :func:`register_thread_with_codex`).
MISSING_SQLITE_METADATA = "missing_sqlite_metadata"
# Reasons that condemn the rollout itself: Codex cannot read or convert it,
# so no later attempt will do better. The session is flagged
# ``unavailable_reason`` for the UI. Everything else (SQLite projection,
# publish, interrupted-recovery, unknown) is environmental and only fails
# this run.
ROLLOUT_UNREADABLE_REASONS = frozenset({
    "invalid_session_metadata",
    "rollout_read_failed",
    "legacy_rollout_conversion_failed",
})
# ``Session.unavailable_reason`` value when the rollout is gone from disk.
UNAVAILABLE_ROLLOUT_MISSING = "rollout_missing"
# Provider named on a registration resume when the rollout predates the
# ``model_provider`` field of ``session_meta``.
DEFAULT_MODEL_PROVIDER = "openai"


class RolloutMigrationError(RuntimeError):
    """A rollout cannot be prepared or migrated safely."""


class HistoryMode(StrEnum):
    LEGACY = "legacy"
    PAGINATED = "paginated"


class MigrationPreparation(StrEnum):
    MIGRATE_AND_REPLACE = "migrate_and_replace"
    REPLACE_ONLY = "replace_only"
    COMPUTE_ONLY = "compute_only"
    INCONSISTENT = "inconsistent"


class RolloutPreflight(NamedTuple):
    complete_lines: int
    malformed_lines: int
    blank_lines: int
    retired_lines: int
    partial_trailing_line: bool
    oversized_line: int | None
    oversized_bytes: int | None


class CodexMigrationOutcome(NamedTuple):
    status: str
    bytes_processed: int
    message: str | None
    failure_reason: str | None = None


class PreparedCodexHistory(NamedTuple):
    items: list[tuple[int, str]]
    last_offset: int
    last_line: int
    mtime: float


class CaptureSnapshotAnchorsJob(NamedTuple):
    provider: Provider
    session_id: str
    future: asyncio.Future


class ClearSnapshotAnchorsJob(NamedTuple):
    provider: Provider
    session_id: str
    future: asyncio.Future


class ReplaceCodexHistoryJob(NamedTuple):
    provider: Provider
    session_id: str
    items: list[tuple[int, str]]
    last_offset: int
    last_line: int
    mtime: float
    future: asyncio.Future


class MarkSessionUnavailableJob(NamedTuple):
    """Record why a session's history cannot be shown (``None`` clears it)."""

    provider: Provider
    session_id: str
    reason: str | None
    future: asyncio.Future


class MarkSessionRebuildJob(NamedTuple):
    """Reset ``compute_version`` so the coordinator rebuilds the session.

    Filed by the watcher when it detects that the rollout was rewritten
    outside TwiCC (a manual ``codex migrate-rollouts --apply``, or Codex's own
    background migration once it ships enabled): the stale marker makes the
    session invisible until the coordinator replaces its history from byte
    zero and recomputes it.
    """

    provider: Provider
    session_id: str
    future: asyncio.Future


def history_mode_from_record(record: object) -> HistoryMode:
    if not isinstance(record, dict) or record.get("type") != "session_meta":
        return HistoryMode.LEGACY
    payload = record.get("payload")
    if isinstance(payload, dict) and payload.get("history_mode") == HistoryMode.PAGINATED:
        return HistoryMode.PAGINATED
    return HistoryMode.LEGACY


def migration_preparation(source: HistoryMode, database: HistoryMode) -> MigrationPreparation:
    return {
        (HistoryMode.LEGACY, HistoryMode.LEGACY): MigrationPreparation.MIGRATE_AND_REPLACE,
        (HistoryMode.PAGINATED, HistoryMode.LEGACY): MigrationPreparation.REPLACE_ONLY,
        (HistoryMode.PAGINATED, HistoryMode.PAGINATED): MigrationPreparation.COMPUTE_ONLY,
        (HistoryMode.LEGACY, HistoryMode.PAGINATED): MigrationPreparation.INCONSISTENT,
    }[(source, database)]


async def get_db_history_mode(session_id: str) -> HistoryMode:
    first = await SessionItem.objects.filter(session_id=session_id).order_by("line_num").only("id", "line_num", "current_content").afirst()
    if first is None:
        raise RolloutMigrationError(f"Session {session_id} has no stored first item")
    await aload_current([first])
    try:
        parsed = orjson.loads(effective_current(first))
    except (orjson.JSONDecodeError, TypeError) as error:
        raise RolloutMigrationError(f"Session {session_id} has malformed first item") from error
    if not isinstance(parsed, dict) or parsed.get("type") != "session_meta":
        raise RolloutMigrationError(f"Session {session_id} first item is not session_meta")
    payload = parsed.get("payload")
    if not isinstance(payload, dict):
        raise RolloutMigrationError(f"Session {session_id} session_meta has no payload")
    return history_mode_from_record(parsed)


def _is_retired_record(record: object) -> bool:
    if not isinstance(record, dict):
        return False
    payload = record.get("payload")
    if not isinstance(payload, dict):
        return False
    payload_type = payload.get("type")
    if record.get("type") == "event_msg":
        return payload_type in {"guardian_assessment", "thread_name_updated", "undo_completed"}
    return record.get("type") == "response_item" and payload_type == "ghost_snapshot"


def preflight_rollout(path: Path, *, read_path: Path | None = None) -> RolloutPreflight:
    complete_lines = 0
    malformed_lines = 0
    blank_lines = 0
    retired_lines = 0
    partial_trailing_line = False
    oversized_line: int | None = None
    oversized_bytes: int | None = None
    source_line = 0

    try:
        source = (read_path if read_path is not None else path).open("rb")
    except OSError as error:
        raise RolloutMigrationError(f"Cannot read rollout {path}: {error}") from error

    with source:
        while True:
            first_chunk = source.readline(MAX_ROLLOUT_LINE_BYTES + 1)
            if not first_chunk:
                break
            source_line += 1
            byte_count = len(first_chunk)
            complete = first_chunk.endswith(b"\n")
            while not complete:
                chunk = source.readline(MAX_ROLLOUT_LINE_BYTES + 1)
                if not chunk:
                    partial_trailing_line = True
                    break
                byte_count += len(chunk)
                complete = chunk.endswith(b"\n")
            if not complete:
                break

            complete_lines += 1
            if byte_count > MAX_ROLLOUT_LINE_BYTES:
                if oversized_line is None:
                    oversized_line = source_line
                    oversized_bytes = byte_count
                continue

            if not first_chunk.strip():
                blank_lines += 1
                continue
            try:
                parsed = orjson.loads(first_chunk)
            except orjson.JSONDecodeError:
                malformed_lines += 1
                continue
            if _is_retired_record(parsed):
                retired_lines += 1

    return RolloutPreflight(
        complete_lines=complete_lines,
        malformed_lines=malformed_lines,
        blank_lines=blank_lines,
        retired_lines=retired_lines,
        partial_trailing_line=partial_trailing_line,
        oversized_line=oversized_line,
        oversized_bytes=oversized_bytes,
    )


def prepare_full_history(path: Path, *, read_path: Path | None = None) -> PreparedCodexHistory:
    direct_path = read_path if read_path is not None else path
    try:
        with direct_path.open("rb") as source:
            raw = source.read()
            last_offset = source.tell()
            opened_stat = os.fstat(source.fileno())
    except OSError as error:
        raise RolloutMigrationError(f"Cannot read canonical rollout {path}: {error}") from error
    try:
        current_stat = direct_path.stat()
    except OSError as error:
        raise RolloutMigrationError(f"Canonical rollout disappeared after read: {path}") from error
    if (opened_stat.st_dev, opened_stat.st_ino) != (current_stat.st_dev, current_stat.st_ino):
        raise RolloutMigrationError(f"Canonical rollout changed identity during read: {path}")

    from twicc.providers.helpers import get_provider_helpers

    source_line = get_provider_helpers(Provider.CODEX).source_line
    items: list[tuple[int, str]] = []
    for record in raw.splitlines():
        if not record.strip():
            continue
        items.append((len(items) + 1, source_line(record.decode("utf-8", errors="replace"))))
    if not items:
        raise RolloutMigrationError(f"Canonical rollout is empty: {path}")
    try:
        first = orjson.loads(items[0][1])
    except orjson.JSONDecodeError as error:
        raise RolloutMigrationError(f"Canonical rollout has malformed session_meta: {path}") from error
    if history_mode_from_record(first) != HistoryMode.PAGINATED:
        raise RolloutMigrationError(f"Rollout is not paginated after migration: {path}")
    return PreparedCodexHistory(
        items=items,
        last_offset=last_offset,
        last_line=len(items),
        mtime=current_stat.st_mtime,
    )


def _snapshot_shares_for_update(session_id: str):
    return Share.objects.select_for_update().filter(session_id=session_id, kind="session")


@transaction.atomic
def _apply_capture_snapshot_anchors_job(job: CaptureSnapshotAnchorsJob) -> int:
    Session.objects.select_for_update().get(id=job.session_id)
    changed = 0
    for share in _snapshot_shares_for_update(job.session_id):
        options = dict(share.options or {})
        if options.get("mode") != "snapshot":
            continue
        existing = options.get(SNAPSHOT_ANCHOR_KEY)
        if isinstance(existing, dict) and isinstance(existing.get("timestamp"), str):
            continue
        frozen_at_line = options.get("frozen_at_line")
        if not isinstance(frozen_at_line, int) or isinstance(frozen_at_line, bool):
            raise RolloutMigrationError(f"Snapshot share {share.id} has no valid frozen_at_line")
        timestamp = (
            SessionItem.objects.filter(
                session_id=job.session_id,
                line_num__lte=frozen_at_line,
                timestamp__isnull=False,
            )
            .order_by("-line_num")
            .values_list("timestamp", flat=True)
            .first()
        )
        if timestamp is None:
            raise RolloutMigrationError(f"Snapshot share {share.id} has no timestamp anchor")
        options[SNAPSHOT_ANCHOR_KEY] = {"timestamp": timestamp.isoformat()}
        share.options = options
        share.save(update_fields=["options", "updated_at"])
        changed += 1
    return changed


@transaction.atomic
def _apply_clear_snapshot_anchors_job(job: ClearSnapshotAnchorsJob) -> int:
    changed = 0
    for share in _snapshot_shares_for_update(job.session_id):
        options = dict(share.options or {})
        if SNAPSHOT_ANCHOR_KEY not in options:
            continue
        options.pop(SNAPSHOT_ANCHOR_KEY)
        share.options = options
        share.save(update_fields=["options", "updated_at"])
        changed += 1
    return changed


# Rows inserted per transaction by the history replacement. Each slice is
# its own compute-worker call and transaction. The writer lease spans the
# whole rebuild, while the event loop remains available.
REPLACE_HISTORY_CHUNK_SIZE = 2000


@transaction.atomic
def _begin_replace_codex_history(job: ReplaceCodexHistoryJob) -> None:
    """First slice: drop the old history and mark the session as mid-replacement.

    ``last_offset = 0`` is the durable marker of an unfinished replacement:
    the coordinator treats a stale session at offset 0 as "replace from the
    rollout" whatever its stored history mode says, so a crash between
    this transaction and :func:`_finish_replace_codex_history` — leaving no
    or only some of the new rows — is repaired by the next start instead of
    being computed as a complete history.
    """
    from twicc.mcp.events import rebase

    from .agent.original_files_cache import clear_session
    from .compute import get_compute

    from twicc.providers.live_aggregates import enqueue_sessions

    from twicc.core.content_storage.ingestion import initialize_ingestion_session
    from twicc.core.content_storage.references import remove_history_memberships

    session = Session.objects.select_for_update().get(id=job.session_id)
    initialize_ingestion_session(session, invalidate=True)
    remove_history_memberships(session.id)
    # Clear only after deletion commits. A rolled-back replacement keeps retry evidence.
    transaction.on_commit(lambda: clear_session(job.session_id))
    transaction.on_commit(lambda: get_compute().end_session_compute(job.session_id))
    transaction.on_commit(lambda: rebase(job.session_id))
    ToolResultLink.objects.filter(session_id=job.session_id).delete()
    AgentLink.objects.filter(session_id=job.session_id).delete()
    # Stale run rows would keep their old lines and keep closing runs (rule 4).
    AgentInteraction.objects.filter(session_id=job.session_id).delete()
    AgentRunEnd.objects.filter(session_id=job.session_id, source=AgentRunEndSource.TRANSCRIPT).delete()
    SessionHistoryFact.objects.filter(session_id=job.session_id).delete()
    SessionItem.objects.filter(session_id=job.session_id).delete()
    Session.objects.filter(id=job.session_id).update(
        last_offset=0, last_line=0, compressed_size=None, tasks={}, search_version=None, compute_version=None,
        items_cost_computed_through_at=None, user_message_count=0,
        history_epoch=F("history_epoch") + 1, content_storage_version=None, plaintext_verified_epoch=None,
    )
    from twicc.core.services.timeline_decisions import invalidate_semantic_decisions
    invalidate_semantic_decisions(session_id=session.id)
    session.refresh_from_db()
    from twicc.providers.statistics_queue import note_changed_cost_sessions

    # Every cost item left: the statistics cost cache re-reads the session (its entry names no day).
    note_changed_cost_sessions([session.id])
    enqueue_sessions([session.id])


@transaction.atomic
def _insert_replace_codex_history_chunk(session_id: str, items: list[tuple[int, str]]) -> int:
    from twicc.core.content_storage.ingestion import initialize_ingestion_session, insert_ingested_items

    session = Session.objects.select_for_update().get(pk=session_id)
    initialize_ingestion_session(session)
    line_nums = [line for line, _ in items]
    if len(set(line_nums)) != len(line_nums) or SessionItem.objects.filter(
        session=session, line_num__in=line_nums,
    ).exists():
        raise IntegrityError('Replacement history contains duplicate line numbers')
    insert_ingested_items(session, [
        (SessionItem(session=session, line_num=line_num, content=content), content)
        for line_num, content in items
    ])
    return len(items)


@transaction.atomic
def _finish_replace_codex_history(job: ReplaceCodexHistoryJob) -> int:
    """Last slice: publish the new tracking values (the replacement is complete)."""
    session = Session.objects.select_for_update().get(id=job.session_id)
    session.last_offset = job.last_offset
    session.last_line = job.last_line
    session.mtime = job.mtime
    session.stale = False
    # Keep any diagnosis until the coordinator observes successful final application.
    session.save(update_fields=["last_offset", "last_line", "mtime", "stale"])
    from twicc.providers.compute_work import notify_committed_source_changed
    transaction.on_commit(lambda: notify_committed_source_changed(Provider.CODEX, job.session_id))
    return len(job.items)


def _apply_replace_codex_history_job(job: ReplaceCodexHistoryJob) -> int:
    """Whole replacement in one call (tests and small histories); see the async form."""
    _begin_replace_codex_history(job)
    for start in range(0, len(job.items), REPLACE_HISTORY_CHUNK_SIZE):
        _insert_replace_codex_history_chunk(job.session_id, job.items[start:start + REPLACE_HISTORY_CHUNK_SIZE])
    return _finish_replace_codex_history(job)


async def apply_replace_codex_history_job_in_slices(job: ReplaceCodexHistoryJob) -> int:
    """The DB writer's form: one compute-worker call per slice."""
    from twicc.providers.compute_executor import run_compute_sync

    await run_compute_sync(_begin_replace_codex_history, job)
    for start in range(0, len(job.items), REPLACE_HISTORY_CHUNK_SIZE):
        await run_compute_sync(
            _insert_replace_codex_history_chunk,
            job.session_id, job.items[start:start + REPLACE_HISTORY_CHUNK_SIZE],
        )
    return await run_compute_sync(_finish_replace_codex_history, job)


@transaction.atomic
def _apply_mark_session_unavailable_job(job: MarkSessionUnavailableJob) -> int:
    count = Session.objects.filter(id=job.session_id).update(unavailable_reason=job.reason)
    if count and job.reason is not None:
        # Neither this session nor the root of its tree reaches the compute's final transaction:
        # the root's ``session.created`` row commits with the flag here (spec 2026-10-18, C9). A
        # clearing writes nothing: the normal compute then finds the row, or writes it itself.
        from twicc.core.services.timeline_backfill import write_unavailable_root_creation_row_sync
        write_unavailable_root_creation_row_sync(job.session_id)
    return count


@transaction.atomic
def _apply_mark_session_rebuild_job(job: MarkSessionRebuildJob) -> int:
    count = Session.objects.filter(id=job.session_id).update(compute_version=None, compressed_size=None)
    if count:
        from twicc.providers.compute_work import notify_committed_source_changed
        transaction.on_commit(lambda: notify_committed_source_changed(Provider.CODEX, job.session_id))
    return count


_KNOWN_APPLY_STATUSES = frozenset({
    "migrated",
    "already_paginated",
    "skipped_busy",
    "failed",
    "skipped_empty",
})


def parse_migration_report(
    stdout: bytes,
    session_id: str,
    rollout_path: Path,
) -> CodexMigrationOutcome:
    try:
        report = orjson.loads(stdout)
    except orjson.JSONDecodeError as error:
        raise RolloutMigrationError("Codex migration returned invalid JSON") from error
    outcomes = report.get("outcomes") if isinstance(report, dict) else None
    if not isinstance(outcomes, list) or len(outcomes) != 1 or not isinstance(outcomes[0], dict):
        raise RolloutMigrationError("Codex migration must return exactly one outcome")
    outcome = outcomes[0]
    if outcome.get("thread_id") != session_id:
        raise RolloutMigrationError("Codex migration returned a different thread id")
    returned_path = outcome.get("rollout_path")
    if (not isinstance(returned_path, str)
            or logical_rollout_path(Path(returned_path)).resolve() != logical_rollout_path(rollout_path).resolve()):
        raise RolloutMigrationError("Codex migration returned a different rollout path")
    status = outcome.get("status")
    if status not in _KNOWN_APPLY_STATUSES:
        raise RolloutMigrationError(f"Unexpected Codex migration status: {status!r}")
    bytes_processed = outcome.get("bytes_processed")
    if not isinstance(bytes_processed, int) or isinstance(bytes_processed, bool) or bytes_processed < 0:
        raise RolloutMigrationError("Codex migration returned invalid bytes_processed")
    message = outcome.get("message")
    if message is not None and not isinstance(message, str):
        raise RolloutMigrationError("Codex migration returned an invalid message")
    failure_reason = outcome.get("failure_reason")
    if failure_reason is not None and not isinstance(failure_reason, str):
        raise RolloutMigrationError("Codex migration returned an invalid failure_reason")
    return CodexMigrationOutcome(status, bytes_processed, message, failure_reason)


def _first_record(path: Path, *, read_path: Path | None = None) -> dict | None:
    if read_path is None and path.suffix == ".zst":
        try:
            return read_rollout_meta(path)
        except OSError:
            return None
    try:
        with (read_path if read_path is not None else path).open("rb") as source:
            line = source.readline()
    except OSError:
        return None
    try:
        parsed = orjson.loads(line)
    except orjson.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def configured_mcp_server_names(config_path: Path | None = None) -> list[str]:
    """Names of the MCP servers declared in the Codex home's ``config.toml``."""

    path = config_path or (codex_home().path / "config.toml")
    try:
        with path.open("rb") as source:
            config = tomllib.load(source)
    except (OSError, tomllib.TOMLDecodeError):
        return []
    servers = config.get("mcp_servers")
    if not isinstance(servers, dict):
        return []
    return [name for name in servers if isinstance(name, str)]


def registration_thread_config(server_names: list[str]) -> dict:
    """Per-thread config overrides for a registration-only resume.

    ``mcp_servers = {}`` is merged into the user's config, not substituted
    for it, so every configured server is disabled by name instead (verified
    against the 0.153.2 app-server). A resume is the only way to make Codex
    register a thread its state DB never indexed; without this override each
    of those resumes would start the user's MCP servers for nothing.
    """

    return {"mcp_servers": {name: {"enabled": False} for name in server_names}}


async def register_thread_with_codex(session_id: str, rollout_path: Path) -> None:
    """Make Codex's state DB know a thread by resuming it once, without a turn.

    ``migrate-rollouts --apply`` refuses any thread missing from Codex's own
    SQLite (``missing_sqlite_metadata``), which is every rollout older than
    that machine's state-DB backfill. ``thread/resume`` reads the rollout,
    registers the thread with the rollout's own ``cwd`` and title, and writes
    nothing to the JSONL. No model call, no tokens. The ``cwd`` passed here
    only has to exist (Codex requires one); the recorded metadata comes from
    the rollout.
    """

    from .sdk_wrappers import TwiccAsyncCodex, resume_excluding_turns

    record = _first_record(rollout_path)
    payload = record.get("payload") if record else {}
    if not isinstance(payload, dict):
        payload = {}
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not os.path.isdir(cwd):
        cwd = str(Path.home())
    # Rollouts written before Codex 0.35 (autumn 2025) carry no
    # ``model_provider``; the app-server then fails to load the thread's
    # configuration ("Model provider `` not found"). Name the provider
    # explicitly, the rollout's own when it has one.
    model_provider = payload.get("model_provider")
    if not isinstance(model_provider, str) or not model_provider:
        model_provider = DEFAULT_MODEL_PROVIDER
    thread_config = registration_thread_config(configured_mcp_server_names())
    config = await make_codex_config(cwd=cwd)
    async with TwiccAsyncCodex(config=config) as codex:
        # Only the registration side effect counts: ask for no turns, else the
        # whole thread history is decoded in this process for nothing.
        await resume_excluding_turns(
            lambda exclude_turns: codex.thread_resume(
                session_id,
                cwd=cwd,
                config=thread_config,
                include_turns=False if exclude_turns else None,
                model_provider=model_provider,
            )
        )
    logger.info("Registered Codex thread %s in Codex's state DB via thread/resume", session_id)


class CodexMigrationRunner:
    def __init__(self) -> None:
        self.process: asyncio.subprocess.Process | None = None

    async def run(self, session_id: str, rollout_path: Path) -> CodexMigrationOutcome:
        command = await resolve_codex_command()
        process = await asyncio.create_subprocess_exec(
            str(command.binary),
            "migrate-rollouts",
            "--apply",
            "--thread",
            session_id,
            "--json",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=command.env,
        )
        self.process = process
        try:
            stdout, stderr = await process.communicate()
        except asyncio.CancelledError:
            await self.stop()
            raise
        finally:
            if self.process is process and process.returncode is not None:
                self.process = None

        outcome = parse_migration_report(stdout, session_id, rollout_path)
        if process.returncode and outcome.status != "failed":
            detail = stderr.decode("utf-8", errors="replace").strip()
            raise RolloutMigrationError(
                f"Codex migration exited with {process.returncode}: {detail or outcome.status}"
            )
        return outcome

    async def stop(self) -> None:
        process = self.process
        if process is None:
            return
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=_PROCESS_SHUTDOWN_GRACE_SECONDS)
            except TimeoutError:
                process.kill()
                await process.wait()
        else:
            await process.wait()
        if self.process is process:
            self.process = None
