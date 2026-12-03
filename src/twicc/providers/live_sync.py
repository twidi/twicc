"""Bounded complete-record selection and committed live-sync results."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from twicc.providers.compute_base import (
        AgentLinkUpdate, AgentStoppedUpdate, ToolResultUpdate, WorkflowLinkUpdate,
    )


class LiveSyncLimits(NamedTuple):
    max_lines: int = 500
    max_bytes: int = 4 * 1024 * 1024


class RawLiveSlice(NamedTuple):
    records: list[bytes]
    end_offset: int
    has_more: bool
    bytes_consumed: int


class CompletionObservation(NamedTuple):
    """Bounded native lifecycle facts; safe to import in compute workers.

    ``stop_error`` is the stop category of a ``provider_error`` observation (``""`` on every other kind).
    """

    kind: str
    ref_kind: str = ""
    native_id: str = ""
    line_num: int = 0
    stop_error: str = ""
    # ``tool_progress`` only: the tools whose pending prompts the line proves answered.
    tool_names: tuple[str, ...] = ()
    # ``provider_error`` only: a spend or billing limit that only the user may resume
    # (auto-resume design 2026-12-02 §4.4).
    resume_blocked: bool = False


class WorkflowTimelineSignal(NamedTuple):
    """One workflow lifecycle fact of a transcript line, for the timeline (``timeline_workflows``).

    ``kind`` is ``"started"`` (a ``Workflow`` launch acknowledgement: ``run_id``, ``name`` and
    ``resumed`` are set) or ``"ended"`` (a terminal ``<task-notification>``: ``status`` is set,
    ``None`` on an old payload-only completion). Only ``task_id`` ties an end to its start.
    """

    kind: str
    task_id: str
    line_num: int
    timestamp: datetime | None
    run_id: str | None = None
    name: str | None = None
    resumed: bool = False
    status: str | None = None


class SearchMessage(NamedTuple):
    """A new chat message of a slice, as full-text search indexes it."""
    line_num: int
    text: str
    from_role: str  # "user" or "assistant"
    timestamp: datetime | None


class LiveSyncUpdates(NamedTuple):
    new_line_nums: list[int]
    modified_line_nums: list[int]
    agent_link_updates: list[AgentLinkUpdate]
    workflow_link_updates: list[WorkflowLinkUpdate]
    tool_result_updates: list[ToolResultUpdate]
    agent_stopped_updates: list[AgentStoppedUpdate]
    found_compact_summary: bool
    agent_interaction_updates: list[dict]
    agent_run_state_updates: list[dict]
    agents_resumed: list[tuple[str, str]]
    title_updated_session_ids: tuple[str, ...] = ()
    unresolved_launcher_lookups: tuple = ()
    completion_observations: tuple[CompletionObservation, ...] = ()
    workflow_signals: tuple[WorkflowTimelineSignal, ...] = ()
    # A new line is a user message: the only lines that can make a title check due.
    new_user_messages: bool = False
    # The new chat messages of a main session, to index for search (taken from the slice itself).
    search_messages: tuple[SearchMessage, ...] = ()
    # The slice's new ``(item, parsed)`` records as stored, for its own timeline capture; emptied
    # before the result leaves the slice.
    message_records: tuple = ()
    # The new ``(line_num, parsed)`` records as stored that can announce a background shell's start
    # or end (:meth:`BaseSessionCompute.is_shell_signal_record`): the relay reads nothing else.
    shell_records: tuple = ()
    # The current text of each new line as stored, ``(line_num, text)``: the broadcast of the new
    # items reads only their metadata back.
    new_contents: tuple[tuple[int, str], ...] = ()
    # The top-level ancestor whose ``plan_paths`` the slice changed (a subagent's plan-doc write
    # folded into it), ``None`` when none: the parent row the slice changed, besides a title.
    folded_ancestor_id: str | None = None

    @classmethod
    def empty(cls) -> LiveSyncUpdates:
        return cls([], [], [], [], [], [], False, [], [], [])


class LiveSyncResult(NamedTuple):
    updates: LiveSyncUpdates
    has_more: bool
    lines_processed: int
    bytes_consumed: int
    elapsed_ms: float


def read_live_slice(path: Path, *, offset: int, limits: LiveSyncLimits) -> RawLiveSlice:
    """Read a bounded prefix. Probe readiness without retaining the next record."""
    if limits.max_lines < 1 or limits.max_bytes < 1:
        raise ValueError('Live slice limits must be positive')
    records = []
    consumed = nonempty = 0
    with path.open('rb') as source:
        source.seek(offset)
        while True:
            start = source.tell()
            # Establish completeness with bounded memory before allocating
            # a record. An arbitrarily large incomplete first tail must not
            # become an arbitrarily large readiness buffer.
            while fragment := source.readline(64 * 1024):
                if fragment.endswith(b'\n'):
                    break
            else:
                return RawLiveSlice(records, offset + consumed, False, consumed)
            size = source.tell() - start
            if records and (nonempty >= limits.max_lines or consumed + size > limits.max_bytes):
                return RawLiveSlice(records, offset + consumed, True, consumed)
            # The first complete record is allowed to exceed the budget.
            source.seek(start)
            record = source.read(size)
            if not record.endswith(b'\n'):
                # The source was truncated between probing and selection.
                return RawLiveSlice(records, offset + consumed, False, consumed)
            records.append(record)
            consumed += len(record)
            nonempty += bool(record.decode('utf-8', errors='replace').strip())


def merge_live_updates(left: LiveSyncUpdates, right: LiveSyncUpdates) -> LiveSyncUpdates:
    """Combine committed slice payloads for the temporary watcher drain bridge."""
    new_lines = sorted(set(left.new_line_nums) | set(right.new_line_nums))
    return LiveSyncUpdates(
        new_lines, sorted((set(left.modified_line_nums) | set(right.modified_line_nums)) - set(new_lines)),
        left.agent_link_updates + right.agent_link_updates,
        left.workflow_link_updates + right.workflow_link_updates,
        left.tool_result_updates + right.tool_result_updates,
        left.agent_stopped_updates + right.agent_stopped_updates,
        left.found_compact_summary or right.found_compact_summary,
        left.agent_interaction_updates + right.agent_interaction_updates,
        left.agent_run_state_updates + right.agent_run_state_updates,
        left.agents_resumed + right.agents_resumed,
        tuple(dict.fromkeys((*left.title_updated_session_ids, *right.title_updated_session_ids))),
        tuple(dict.fromkeys((*left.unresolved_launcher_lookups, *right.unresolved_launcher_lookups))),
        left.completion_observations + right.completion_observations,
        new_user_messages=left.new_user_messages or right.new_user_messages,
        search_messages=left.search_messages + right.search_messages,
        shell_records=left.shell_records + right.shell_records,
        new_contents=left.new_contents + right.new_contents,
        folded_ancestor_id=right.folded_ancestor_id or left.folded_ancestor_id,
    )
