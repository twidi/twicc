"""CLI implementation for the ``twicc session`` subcommand."""


from datetime import UTC, datetime
from typing import TYPE_CHECKING, NamedTuple, NoReturn

import orjson

import typer

from twicc.cli._output import emit_error, emit_json, emit_list, resolve_limit


if TYPE_CHECKING:
    from twicc.core.models import Session


def _get_session(session_id: str):
    """Fetch a valid session (created_at set, at least one user message) or exit.

    For the transcript readers only: a session whose history is unavailable is
    refused (exit 3, ``session_unavailable``).
    """
    from twicc.core.models import Session

    try:
        session = Session.objects.get(
            id=session_id,
            created_at__isnull=False,
            user_message_count__gt=0,
        )
    except Session.DoesNotExist:
        emit_error(f"Error: session '{session_id}' not found.", code=1)

    _refuse_unavailable(session)
    return session


def _refuse_unavailable(session) -> None:
    """Exit 3 when the session's history is unavailable: nothing may read it."""
    from twicc.core.session_availability import CLI_EXIT_CODE, session_unavailable_reason, unavailable_message

    reason = session_unavailable_reason(session)
    if reason is not None:
        emit_error(f"Error: {unavailable_message(session.id, reason)}", code=CLI_EXIT_CODE)


def _parse_range_filter(range_str: str) -> dict:
    """Parse ``"N"`` or ``"N-M"`` into Django ORM filter kwargs for ``line_num``.

    Exits with status 1 on malformed input.
    """
    if "-" in range_str:
        parts = range_str.split("-", 1)
        try:
            start, end = int(parts[0]), int(parts[1])
        except ValueError:
            emit_error(f"Error: invalid range '{range_str}'. Use a number or start-end (e.g. '5' or '10-20').", code=1)
        if start > end:
            emit_error(f"Error: invalid range '{range_str}'. Start must be <= end.", code=1)
        return {"line_num__gte": start, "line_num__lte": end}

    try:
        line_num = int(range_str)
    except ValueError:
        emit_error(f"Error: invalid line number '{range_str}'. Use a number or start-end (e.g. '5' or '10-20').", code=1)
    return {"line_num": line_num}


def _slice_window(seq, total: int, *, limit: int | None, offset: int, tail: int | None):
    """Apply ``tail``/``limit``/``offset`` windowing to a sliceable sequence.

    Works on both a lazy queryset (slicing stays at the DB level) and a plain
    list. ``total`` is only consulted for ``tail`` — callers pass ``qs.count()``
    for a queryset (cheap, avoids materialising it) or ``len(...)`` for a list.
    ``tail`` is assumed already validated as mutually exclusive with
    ``limit``/``offset``.
    """
    if tail is not None:
        return seq[max(0, total - tail):]
    if limit is not None:
        return seq[offset : offset + limit]
    return seq[offset:]


def build_session_payload(session, *, slim: bool) -> dict:
    """The row `session <id>` emits: enriched, projected, then its process block.

    Shared with `whoami`, which already holds the row.
    """
    from twicc.cli._process_state import (
        attach_process_blocks,
        load_process_rows,
        resolve_listing_twicc_pid,
    )
    from twicc.cli._session_payload import cli_session_payloads
    from twicc.core.serializers import slim_session

    data = cli_session_payloads([session])[0]
    if slim:
        data = slim_session(data)
    # A subagent runs inside its parent's process: nothing to read for one,
    # not even the pid.
    rows = (
        {} if session.parent_session_id is not None
        else load_process_rows([session.id], resolve_listing_twicc_pid())
    )
    attach_process_blocks([data], rows, slim=slim)
    return data


def main(session_id: str, *, full: bool = False) -> None:
    """Print one session row: any ``Session`` row with that id, as ``sessions get``.

    Carries the same ``process`` block ``sessions`` puts on every row, built by
    the same helper: the two commands take the same argument and name the same
    thing, so answering the live state on one and omitting it on the other
    sent a caller after a single session through the listing to get it.

    Reduced by default; ``--full`` returns every field. The transcript readers (content, messages,
    agents, plan, workflows, workflow) keep ``_get_session``; this reads
    metadata, which exists as soon as the row does.
    """
    import django

    django.setup()

    from twicc.core.models import Session

    session = Session.objects.filter(id=session_id).first()
    if session is None:
        emit_error(f"Error: session '{session_id}' not found.", code=1)
    emit_json(build_session_payload(session, slim=not full))


def _require_plaintext_search(session_id: str) -> None:
    """Keep storage gate failures on the shared CLI/RPC/MCP error path."""
    from twicc.core.content_storage.state import PlaintextSearchUnavailable, require_plaintext_search

    try:
        require_plaintext_search(session_id)
    except PlaintextSearchUnavailable as error:
        emit_error(f"Error: {error}", code=1)


def content(
    session_id: str,
    *,
    range_str: str | None = None,
    contains: list[str] | None = None,
    limit: int | None = None,
    offset: int = 0,
    tail: int | None = None,
) -> None:
    """Fetch session item(s) by line/range and/or content substring(s), print as JSON to stdout.

    Every selector is optional: a bare call returns the first page, since raw
    items are the heaviest payload the CLI can produce. Combined, they apply in
    this order:
    ``range_str`` scopes the lines, ``contains`` filters within that scope, then
    ``limit``/``offset`` (or ``tail``) window the matches. ``contains`` is a list
    of case-insensitive substrings AND-combined (an item must contain every term)
    matched against the effective current raw JSONL string (so it
    also matches JSON keys and sees escaped sequences like ``\\n``).

    ``range_str`` and ``limit``/``offset`` answer different questions and are
    meant to be combined: the range is an absolute address in the JSONL (a
    ``line_num`` span), the window is a rank in the filtered result. They only
    coincide when nothing else filters, since items map one-to-one onto lines.

    ``tail`` is the last N matches, mutually exclusive with ``limit``/``offset``.
    It exists because the end of a filtered result has no address: without it,
    reaching the last N takes a first call to learn ``last_line`` or ``total``,
    and the session may grow between the two.

    Substring search requires complete plaintext for the requested session and
    a hot native root. Root readiness covers only its own contents. Children
    and uncertified roots validate their own plaintext metadata. Cold, warming, and unresolved
    ancestry fail explicitly. Search does not schedule promotion. Global
    full-text search and ordinary line/range reads remain available.

    No match is an empty result, not an error: with a window, running past the
    end is ordinary paging rather than a failure.
    """
    import django

    django.setup()

    from twicc.core.models import SessionItem
    from django.db import transaction
    from twicc.core.content_storage.readers import effective_current, effective_plaintext_expression, load_current

    contains = contains or []

    if tail is not None:
        if limit is not None or offset:
            emit_error("Error: --tail is mutually exclusive with --limit and --offset.", code=1)
        if tail <= 0:
            emit_error(f"Error: --tail must be a positive integer (got {tail}).", code=1)
    else:
        limit = resolve_limit(limit)

    # Guard, SQL matching, count, page and payload reads share one SQLite snapshot.
    # A concurrent reference commit either precedes this snapshot (warming) or
    # follows it; selection cannot combine its new rows with an old ready epoch.
    with transaction.atomic():
        _get_session(session_id)
        if contains:
            _require_plaintext_search(session_id)
        items = SessionItem.objects.filter(session_id=session_id)
        if range_str is not None:
            items = items.filter(**_parse_range_filter(range_str))
        items = items.order_by("line_num")
        if contains:
            items = items.alias(_plaintext=effective_plaintext_expression())
            for term in contains:
                items = items.filter(_plaintext__icontains=term)
        total = items.count()
        selected = list(_slice_window(items.defer("content"), total, limit=limit, offset=offset, tail=tail))
        load_current(selected)
        data = [{"line_num": item.line_num, "content": orjson.loads(effective_current(item))} for item in selected]

    if tail is not None:
        # Same reading as ``messages``: report the range the window really covers,
        # and let ``has_more`` mean "there are matches before it".
        window_offset = max(0, total - tail)
        emit_list(
            data, limit=tail, offset=window_offset,
            total=total, has_more=window_offset > 0,
        )
        return

    emit_list(data, limit=limit, offset=offset, total=total)


TRI_STATE_TOKENS = {"true": True, "false": False, "null": None}
"""Wire vocabulary of ``--is-final``: the three JSON literals the field emits."""


def messages(
    session_id: str,
    *,
    range_str: str | None = None,
    role: str | None = None,
    contains: list[str] | None = None,
    is_final: list[str] | None = None,
    limit: int | None = None,
    offset: int = 0,
    tail: int | None = None,
) -> None:
    """Fetch user/assistant messages of a session and print as JSON to stdout.

    Output is uniform across providers: a list of
    ``{line_num, text, role, timestamp, is_final}`` produced by the same
    ``get_indexable_messages`` helper used by the full-text search
    indexer (the helper's ``from_role`` field is exposed as ``role``
    on the wire — the wider name was an indexing-side concern). Items
    whose provider-specific text extraction yields an empty string are
    silently dropped (same behaviour as the search indexer), so the
    result may contain fewer entries than ``--limit`` or ``--tail``.

    ``is_final`` tells an assistant message that closes its turn from one
    of the intermediate ones the model emits between tool calls. ``null``
    means unknown (always so on a user message); see
    ``BaseProviderHelpers.is_final_assistant_message``.

    ``contains`` is a list of case-insensitive substrings AND-combined (a
    message must contain every term). Unlike ``content``'s raw-JSONL filter, it
    matches against the extracted ``text`` — what this sub-command emits — so it
    never matches JSON keys or tool noise. Because that text is produced in
    Python, the filter (and, with it, the ``tail``/``limit``/``offset`` window)
    is applied after extraction, on the matching messages.

    Substring search requires complete plaintext for the requested session and
    a hot native root. Root readiness covers only its own contents. Children
    and uncertified roots validate their own plaintext metadata. Cold, warming, and unresolved
    ancestry fail explicitly. Search does not schedule promotion. Global
    full-text search and ordinary line/range reads remain available.

    The ``is_final`` argument is the matching filter on that field: a list of
    ``"true"`` / ``"false"`` / ``"null"`` tokens, **OR-combined** (a message
    matches when its own value is any of them). OR, where ``contains`` is AND,
    because a message carries a single value — an AND would always be empty.
    Omitting it filters nothing, so ``null`` is only ever dropped when the
    caller asks for a set that excludes it. Asking for all three values is the
    identity: byte-for-byte the no-flag answer, not merely the same entries.

    ``total`` counts what the window was
    applied to, which differs per branch: when something actually filters after
    extraction — ``contains``, or an ``is_final`` set that leaves a value out —
    the window sits on the extracted messages, so the count is exact. Otherwise
    it sits on the raw items, so the count includes the few that extract to an
    empty string and are dropped; ``has_more`` can then be a (rare) false
    positive — never a false negative, so no message is ever hidden behind a
    ``has_more: false``. A vacuous ``is_final`` (all three values) stays on that
    second branch on purpose, being the identity of the no-flag call. Under
    ``--tail`` the window is reported as the range it actually covers
    (``offset = total - tail``) and ``has_more`` says whether messages remain
    *before* it — the only direction that means anything there.
    """
    import django

    django.setup()

    from twicc.core.enums import ItemKind
    from twicc.core.models import SessionItem
    from twicc.providers.helpers import get_provider_helpers

    session = _get_session(session_id)

    contains = contains or []

    if role is not None and role not in {"user", "assistant"}:
        emit_error(f"Error: invalid --role '{role}'. Use 'user' or 'assistant'.", code=1)

    # ``None`` means "keep everything", and asking for all three values
    # collapses to it: that is what makes ``--is-final true --is-final false
    # --is-final null`` return exactly what no flag at all returns — same
    # entries, same ``total``, same ``has_more``. Routing it through the
    # filtering branch instead would give a *different* (and, on the ``total``,
    # more exact) answer than the no-flag call, which is the one thing an
    # identity must not do. The price is that a vacuous filter keeps the raw
    # ``total`` of the cheap branch; see this function's docstring.
    wanted_is_final = None
    if is_final:
        for token in is_final:
            if token not in TRI_STATE_TOKENS:
                emit_error(
                    f"Error: invalid --is-final '{token}'. "
                    "Use 'true', 'false' or 'null'.",
                    code=1,
                )
        wanted = {TRI_STATE_TOKENS[token] for token in is_final}
        # Compared against the values, not the token count: an alias token
        # added to the mapping must not silently break the identity case.
        if wanted != set(TRI_STATE_TOKENS.values()):
            wanted_is_final = wanted

    if tail is not None:
        if limit is not None or offset:
            emit_error("Error: --tail is mutually exclusive with --limit and --offset.", code=1)
        if tail <= 0:
            emit_error(f"Error: --tail must be a positive integer (got {tail}).", code=1)
    else:
        # After the exclusivity check, so an explicit --limit alongside --tail is
        # still rejected rather than silently replaced by the default page size.
        limit = resolve_limit(limit)

    if role == "user":
        kinds = [ItemKind.USER_MESSAGE]
    elif role == "assistant":
        kinds = [ItemKind.ASSISTANT_MESSAGE]
    else:
        kinds = [ItemKind.USER_MESSAGE, ItemKind.ASSISTANT_MESSAGE]

    filter_kwargs: dict = {"session_id": session_id, "kind__in": kinds}
    if range_str is not None:
        filter_kwargs |= _parse_range_filter(range_str)

    from django.db import transaction

    with transaction.atomic():
        if contains:
            _require_plaintext_search(session_id)
        qs = SessionItem.objects.filter(**filter_kwargs).order_by("line_num")
        helpers = get_provider_helpers(session.provider)

        if contains or wanted_is_final is not None:
            # Both filters read what extraction produces — the text for ``contains``,
            # the ``is_final`` field for the other — so we materialise and extract
            # everything in range first, filter, then window on the matches.
            terms = [term.lower() for term in contains]
            matched = [
                msg
                for msg in helpers.get_indexable_messages(list(qs))
                if all(term in msg.text.lower() for term in terms)
                and (wanted_is_final is None or msg.is_final in wanted_is_final)
            ]
            # The window sits on the extracted messages, already in memory: the total
            # is exact and free, no query and no over-fetch.
            total = len(matched)
            selected = _slice_window(matched, total, limit=limit, offset=offset, tail=tail)
        else:
            # No post-extraction filter: window at the DB level, then extract (existing
            # behaviour — the window counts raw items, so dropped-empty extractions may
            # shrink the result).
            total = qs.count()
            items = list(_slice_window(qs, total, limit=limit, offset=offset, tail=tail))
            selected = list(helpers.get_indexable_messages(items))

        data = [
            {
                "line_num": msg.line_num,
                "text": msg.text,
                "role": msg.from_role,
                "timestamp": msg.timestamp,
                "is_final": msg.is_final,
            }
            for msg in selected
        ]

    if tail is not None:
        # ``--tail`` is a window pinned to the end: report the range it really
        # covers, and let ``has_more`` mean "there are messages before it".
        window_offset = max(0, total - tail)
        emit_list(
            data, limit=tail, offset=window_offset,
            total=total, has_more=window_offset > 0,
        )
        return

    emit_list(data, limit=limit, offset=offset, total=total)


def agents(session_id: str, *, limit: int | None = None, offset: int = 0, full: bool = False) -> None:
    """List subagents of a session as JSON to stdout."""
    import django

    django.setup()

    from twicc.cli._session_payload import cli_session_payloads
    from twicc.core.models import Session
    from twicc.core.serializers import slim_session

    session = _get_session(session_id)

    if session.parent_session_id is not None:
        emit_error(f"Error: session '{session_id}' is a subagent, not a parent session.", code=1)

    qs = Session.objects.filter(parent_session_id=session_id).order_by("-mtime")
    limit = resolve_limit(limit)
    total = qs.count()
    data = cli_session_payloads(qs[offset : offset + limit])
    if not full:
        data = [slim_session(row) for row in data]

    # Every row here is a subagent, which runs inside its parent's process and
    # never owns a ProcessRun row. The answer is known without asking, so the
    # `process` block resolves no pid and runs no query — but it still emits the
    # key, so the three listing commands keep one projection.
    for row in data:
        row["process"] = None

    emit_list(data, limit=limit, offset=offset, total=total)


def plan(session_id: str, *, list_docs: bool = False, doc_path: str | None = None) -> None:
    """Read the session's tracked plan documents (``Session.plan_paths``); print JSON to stdout.

    Three modes:

    - default (no argument): the content of the most recently updated tracked
      document — not necessarily the native Claude plan.
    - a positional path: the content of that document, matched against the
      stored ``path`` (project-relative when the doc lives under the project)
      or its resolved absolute path — never an arbitrary filesystem path.
    - ``--list``: every tracked document, newest first, each entry enriched
      with its resolved ``abs_path`` and fresh ``exists`` (the same entries
      as the ``plan_paths`` field of ``session <ID> --full``, minus
      ``abs_path``).
    """
    import os

    import django

    django.setup()

    if list_docs and doc_path:
        emit_error("Error: --list and a positional path are mutually exclusive.", code=1)

    from twicc.providers.plan_docs import resolve_stored_path

    session = _get_session(session_id)

    # Same roots as the compute pipeline's relativization: the session's
    # project directory, then the worktree_of parent's.
    project = session.project
    parent = project.worktree_of if project else None
    roots = [project.directory if project else None, parent.directory if parent else None]

    entries = sorted(
        session.plan_paths or [],
        key=lambda e: e.get("updated_at") or "",
        reverse=True,
    )
    enriched = []
    for entry in entries:
        abs_path = resolve_stored_path(entry.get("path", ""), roots)
        enriched.append({
            **entry,
            "abs_path": abs_path,
            "exists": bool(abs_path and os.path.exists(abs_path)),
        })

    if list_docs:
        emit_json({"plan_paths": enriched})
        return

    if not enriched:
        emit_error(f"Error: no plan documents tracked for session '{session_id}'.", code=1)

    if doc_path:
        requested = os.path.normpath(doc_path)
        entry = next(
            (e for e in enriched if requested in (os.path.normpath(e["path"]), e["abs_path"])),
            None,
        )
        if entry is None:
            emit_error(
                f"Error: no tracked plan document '{doc_path}' for session "
                f"'{session_id}' (see --list for the tracked paths).",
                code=1,
            )
    else:
        entry = enriched[0]

    if not entry["abs_path"]:
        emit_error(f"Error: cannot resolve '{entry['path']}' to an absolute path.", code=1)
    try:
        content = open(entry["abs_path"], encoding="utf-8").read()
    except OSError:
        emit_error(f"Error: plan document '{entry['path']}' is missing on disk.", code=1)
    emit_json({"path": entry["path"], "abs_path": entry["abs_path"], "content": content})


#: The envelope keys a listing drops unless asked for. A denylist, not an
#: allowlist: the ``wf_*.json`` schema is fixed by the Claude Code runtime — 20
#: keys present in every run observed, plus ``args`` when the workflow took some
#: and ``error`` when it failed — and TwiCC's own synthesis emits the same shape.
#: A future key would therefore come from the runtime, most likely a scalar that
#: belongs in the general view; naming what is heavy keeps the default honest
#: instead of freezing today's field list and silently going stale.
#:
#: ``result`` is separated from the rest because "what did it produce" is a
#: different question from "how did it run".
WORKFLOW_RESULT_FIELDS = ("result",)
WORKFLOW_DETAIL_FIELDS = ("workflowProgress", "script", "logs", "args")


def _workflow_envelope(run, session_cutoff=None) -> dict:
    """The run's parsed ``raw_json`` with its ``runId`` key renamed ``id`` (first).

    Agent costs use published Session totals. The source envelope stays unchanged.
    An orphaned synthetic run (its session restarted or stopped before any
    ``wf_*.json`` landed) is surfaced as ``interrupted`` at read time — derived,
    not stored. ``session_cutoff`` is ``Session.cutoff`` (its lifecycle boundary).
    """
    from twicc.providers.claude_code.workflow_response import prepare_workflow_envelope

    raw = prepare_workflow_envelope(run, session_cutoff)
    if not isinstance(raw, dict):
        return {"id": run.run_id, "raw": raw}
    return {"id": raw.pop("runId", run.run_id), **raw}


def workflows(session_id: str, *, limit: int | None = None, offset: int = 0,
             result: bool = False, full: bool = False) -> None:
    """List a session's workflows as JSON to stdout (newest first).

    A run's execution trace is the bulk of its envelope — on the heaviest run
    measured, ``workflowProgress`` alone was 94% of 774 KB, because it carries a
    prompt and a result preview for each of its 99 agents. Listing twenty of
    those returned megabytes to answer "which runs are there".

    So the listing answers that question and no more: name, summary, status,
    timing, counts and phase progress. ``result`` adds what each run produced;
    ``full`` adds everything with current published agent costs, which is also
    what ``session workflow <id>`` gives for a single run.
    """
    import django

    django.setup()

    from twicc.core.models import Workflow

    session = _get_session(session_id)

    qs = Workflow.objects.filter(session_id=session_id).order_by("-updated_at")
    limit = resolve_limit(limit)
    total = qs.count()
    data = [_workflow_envelope(w, session.cutoff) for w in qs[offset : offset + limit]]

    if not full:
        dropped = set(WORKFLOW_DETAIL_FIELDS)
        if not result:
            dropped |= set(WORKFLOW_RESULT_FIELDS)
        data = [{k: v for k, v in run.items() if k not in dropped} for run in data]

    emit_list(data, limit=limit, offset=offset, total=total)


def workflow(session_id: str, workflow_id: str) -> None:
    """Show one of a session's workflows as JSON to stdout."""
    import django

    django.setup()

    from twicc.core.models import Workflow

    session = _get_session(session_id)

    try:
        run = Workflow.objects.get(run_id=workflow_id, session_id=session_id)
    except Workflow.DoesNotExist:
        emit_error(f"Error: workflow '{workflow_id}' not found for session '{session_id}'.", code=1)

    emit_json(_workflow_envelope(run, session.cutoff))


def wait_reply(session_id: str, *, from_line: int | None = None, since: str | None = None,
               wait_token: str | None = None, after_turn_id: str | None = None,
               timeout: float, want_text: bool = True, wait_background: bool = False) -> None:
    """Block until confirmed logical completion, past the strict cursor.

    The initial confirmation interval is one second. Return the last relevant
    indexed answer. A pending request takes priority over intermediate text.
    wait_token selects an accepted input and defaults to its admission cursor;
    explicit from_line or since bounds remain strict.

    The same wait ``--wait-reply`` runs on the commands that send, which is
    why it carries the same name: it ends on an answer or on a pending request,
    whichever comes first. Those rides on a command that triggered the turn, so
    their cursor falls out of the send. Here nothing was sent by this command:
    the caller supplies a token or cursor. Without either, it defaults to
    after the last user message.
    A named line is the ``line_num`` or ``since_line_num`` a previous wait
    already handed back. That is what makes a timed-out wait resumable.

    ``since`` names the same cursor as an instant instead of a line. A line
    number belongs to one session and nothing else, so it cannot address a
    batch; an instant addresses any number of them the same way.

    Without a token or explicit cursor, it goes after the session's last user message, so an
    answer already given is returned; while the session's compute is not
    current, it is its current ``last_line``. After a send without
    ``--wait-reply``, prefer its returned ``wait_token``. Without a token, pass
    ``--from-line`` the returned ``last_line``. The
    race that killed ``--transition`` does not apply: a marker read too late
    never moves again, but a session that is simply idle is observable, and an
    idle session with no answer past the cursor reports ``ended`` rather than
    hanging — after the loop's ~5 s flush window, which is what lets it tell a
    finished turn from one about to speak.
    """
    import django

    django.setup()

    from twicc.cli._wait_reply import default_wait_cursors, wait_for_reply_or_degrade

    # Every argument check before the lookup, so a bad flag is named as a bad
    # flag rather than being pre-empted by a session that does not exist.
    if timeout <= 0:
        emit_error(f"Error: --wait-timeout must be > 0 (got {timeout:g}).", code=1)
    if from_line is not None and from_line < 0:
        emit_error(f"Error: --from-line must be >= 0 (got {from_line}).", code=1)
    if from_line is not None and since is not None:
        emit_error("Error: --from-line and --since name the same cursor; pass one.", code=1)
    if after_turn_id is not None and (not after_turn_id or from_line is None or wait_token is not None):
        emit_error("Error: --after-turn-id requires --from-line and cannot be used with --wait-token.", code=1)
    # Parsed here rather than inside the lookup below, for the same reason the
    # two checks above run first: a bad instant is a bad instant, not a session
    # that does not exist.
    instant = None if since is None else _parse_instant(since)

    lookup = lookup_wait_session(session_id)
    session = lookup.session
    if session is not None:
        # The reply is the session's content.
        _refuse_unavailable(session)
    if not lookup.indexed and not lookup.live:
        # Maybe an agent-created ephemeral run: no session row, a result kept
        # by the backend. Its wait ignores the cursor and receipt options.
        import time

        started = time.monotonic()
        entry = ephemeral_lookup([session_id], timeout=timeout, want_text=want_text).get(session_id)
        if entry is None:
            emit_error(f"Error: session '{session_id}' not found.", code=1)
        # The lookup counts in the budget; an ended run concludes from its entry, with no request.
        reply = wait_for_reply_or_degrade(
            session_id, timeout=max(0.0, timeout - (time.monotonic() - started)), want_text=want_text,
            ephemeral=True, ephemeral_state=entry,
        )
        _emit_wait_reply(session_id, reply)
    if not lookup.indexed:
        cursor = from_line if from_line is not None else 0
    elif instant is not None:
        cursor = _cursor_at(session, instant)
    elif from_line is not None:
        cursor = from_line
    elif wait_token is not None:
        cursor = None
    else:
        cursor = default_wait_cursors([session])[session.id]

    reply = wait_for_reply_or_degrade(
        session_id, since_line_num=cursor, timeout=timeout, want_text=want_text,
        wait_background=wait_background,
        **({"wait_token": wait_token} if wait_token is not None else {}),
        **({"after_turn_id": after_turn_id} if after_turn_id is not None else {}),
    )
    _emit_wait_reply(session_id, reply)


def _emit_wait_reply(session_id: str, reply: dict) -> NoReturn:
    """Print the result of ``session <ID> wait-reply`` and exit with its code."""
    from twicc.cli._wait_reply import AWAITING, BACKEND_GONE, REPLIED, WAIT_FAILED

    emit_json({"session_id": session_id, "reply": reply})

    # Unlike `--wait-reply`, nothing was sent that must not be reported as a
    # failure: waiting IS the command, so the exit code is allowed to say how
    # it went, and a script can chain on it.
    outcome = reply["outcome"]
    if outcome in (REPLIED, AWAITING):
        raise typer.Exit(0)
    if outcome == BACKEND_GONE:
        raise typer.Exit(2)
    if outcome == WAIT_FAILED:
        raise typer.Exit(1)
    raise typer.Exit(5)  # timeout, ended, provider_error: no answer came


# The shortest wait for the answer of an ephemeral lookup, whatever the
# ``--wait-timeout``: a request read by the backend is answered at once.
EPHEMERAL_LOOKUP_FLOOR_SECONDS = 1.0


def ephemeral_lookup(session_ids: list[str], *, timeout: float, want_text: bool) -> dict[str, dict]:
    """The entries of the agent-created ephemeral runs among ``session_ids``.

    Asked only for ids with no session: the normal path costs nothing. Not
    asked with no live backend, so that no request file waits for the next
    boot. The whole lookup, all its requests together, waits at most the wait
    budget (at least :data:`EPHEMERAL_LOOKUP_FLOOR_SECONDS`, at most 10 s). A
    failed or late request reads as "no such run". Returns the ``live`` and
    ``ended`` entries only.
    """
    from twicc.cli._twicc_info import resolve_live_twicc
    from twicc.cli._wait_reply import fetch_ephemeral_states

    if not session_ids or resolve_live_twicc() is None:
        return {}
    states = fetch_ephemeral_states(
        session_ids, max_wait=0, want_text=want_text,
        timeout_seconds=min(10.0, max(EPHEMERAL_LOOKUP_FLOOR_SECONDS, timeout)),
    ) or {}
    asked = set(session_ids)
    return {
        session_id: entry for session_id, entry in states.items()
        if session_id in asked and isinstance(entry, dict) and entry.get("state") in ("live", "ended")
    }


class WaitSessionLookup(NamedTuple):
    """Keep row presence, indexed acceptance, and live acceptance separate."""

    session: "Session | None"
    indexed: bool
    live: bool

    @property
    def accepted(self) -> bool:
        return self.indexed or self.live


def lookup_wait_session(session_id: str, *, accept_history_epoch: bool = False) -> WaitSessionLookup:
    """Read the arrival row once, including rows outside the acceptance filter."""
    from twicc.core.models import Session

    session = Session.objects.filter(id=session_id).first()
    indexed = bool(session is not None and session.created_at is not None and (
        session.user_message_count > 0 or (accept_history_epoch and session.history_epoch > 0)
    ))
    live = not indexed and session_id in _live_session_ids([session_id])
    return WaitSessionLookup(session, indexed, live)


def _live_session_ids(session_ids: list[str]) -> set:
    """Those of ``session_ids`` with a live process on this TwiCC instance."""
    from twicc.cli._process_state import (
        live_session_ids,
        load_process_rows,
        resolve_listing_twicc_pid,
    )

    return live_session_ids(load_process_rows(session_ids, resolve_listing_twicc_pid()))


def _parse_instant(since: str) -> datetime:
    """Read what ``--since`` was given, or refuse it by name."""
    from django.utils.dateparse import parse_datetime

    try:
        # `2026-13-01` comes back empty, but an impossible *time* —
        # `…T25:00:00Z` — raises instead, and to a caller the two read
        # exactly alike. A bare date needs no help: this already returns
        # its midnight.
        parsed = parse_datetime(since.strip())
    except ValueError:
        parsed = None
    if parsed is None:
        emit_error(
            f"Error: invalid --since {since!r}. Pass an ISO 8601 instant, as "
            "`session messages` returns it — '2026-09-19T05:38:20+00:00', "
            "'2026-09-19 05:38:20', or a bare '2026-09-19' for its midnight.",
            code=1,
        )
    if parsed.tzinfo is None:
        # UTC, not the server's zone: every timestamp this CLI stores and
        # prints is UTC, so a value pasted back from one round-trips. Reading
        # it as local would silently shift the cursor by the offset.
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _cursor_at(session, instant: datetime) -> int:
    """Translate an instant into the line cursor the wait actually uses.

    Done here, before the loop, so the loop never learns about dates: it keeps
    taking one number, and the one behaviour both spellings share cannot drift
    apart.

    Found from the **first** line after the instant rather than the last one
    before it, so the cursor can only ever sit too low. The two differ when a
    timestamp goes backwards — 121 249 adjacent inversions in this machine's
    own database — and taking the last line at or before the instant puts the
    cursor above a line that was written after it, which nobody would ever see
    again. Re-reading a line is recoverable; losing one is not.

    Only a line that carries a timestamp can place an instant. A line without
    one is not a boundary in either direction: counting it as "after" pins the
    cursor just below the first of them, whatever the instant, and Claude Code
    writes untimed `system` lines early and often — line 14 of the session this
    was written in, and line 1 of 220 others. The cost is that an untimed line
    below the boundary is not re-scanned, which costs nothing: every untimed
    item in that database is a `system` line, and the loop only ever matches
    `assistant_message` and `api_error`.
    """
    from django.db import transaction

    # One snapshot for the three reads. Without it, a line stamped after the
    # instant landing between the first query and the last turns "nothing is
    # new" into a cursor sitting on top of it, and that line is never returned.
    with transaction.atomic():
        first_after = (
            session.items.filter(timestamp__gt=instant)
            .order_by("line_num")
            .values_list("line_num", flat=True)
            .first()
        )
        if first_after is not None:
            # The loop counts a line as new when it is strictly past the
            # cursor, so the cursor is the line *below* the first one to
            # return.
            return first_after - 1

        if not session.items.filter(timestamp__isnull=False).exists():
            # No line carries a timestamp — an empty transcript, or one whose
            # lines are all untimed. The instant cannot be placed at all, so
            # the whole thing is new rather than none of it: a wait that finds
            # nothing is recoverable, one that starts past the answer is not.
            return 0

        # Every stamped line is at or before the instant: nothing is new, and
        # the wait starts at the end. There is a line to end at, since one is
        # stamped.
        return session.items.order_by("-line_num").values_list("line_num", flat=True).first()
