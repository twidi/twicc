"""
CLI entry point for TwiCC.

Lightweight dispatcher — subcommand modules must be imported lazily inside each
command function so that they never pay for Django startup.
"""

import os

import typer

from twicc.paths import ensure_env_loaded, get_env_load_warnings

# Load the instance ``.env`` into the environment BEFORE any command module is
# imported: ``twicc/__init__.py`` imports this package, so this runs on any
# ``import twicc``, and the command modules below pull the provider modules
# (``create_session.command`` → ``_drop_request/help_context`` →
# ``providers.*.constants``). Only the load happens at import; validation,
# warning output and any exit happen in ``main()`` (a module-level exit would
# kill every Django-only entry point during package import).
ensure_env_loaded()

from twicc.cli._drop_request.project import derive_project_id  # noqa: E402
from twicc.cli._output import (  # noqa: E402
    FULL_HELP, SESSIONS_GET_IDS_HELP, TOPOLOGY_FULL_HELP, WHOAMI_HELP, emit_error, limit_help,
)
from twicc.cli._session_group import HELP_REQUESTED, SessionGroup  # noqa: E402
from twicc.cli._wait_reply import WAIT_BACKGROUND_HELP  # noqa: E402
from twicc.version import get_version  # noqa: E402

# Ensure Django settings are discoverable for all subcommands that call django.setup().
# Force to twicc.settings unless already set to a twicc-specific variant (e.g. for tests).
# This prevents a stray DJANGO_SETTINGS_MODULE from another project from breaking twicc.
if not os.environ.get("DJANGO_SETTINGS_MODULE", "").startswith("twicc.settings"):
    os.environ["DJANGO_SETTINGS_MODULE"] = "twicc.settings"


app = typer.Typer(
    name="twicc",
    help="TwiCC — The Web Interface for Claude and Codex.",
    invoke_without_command=True,
    no_args_is_help=False,
)


def _version_callback(value: bool) -> None:
    if value:
        print(f"twicc {get_version()}")
        raise typer.Exit()


@app.callback()
def _default(
    ctx: typer.Context,
    version: bool = typer.Option(False, "--version", "-V", callback=_version_callback, is_eager=True, help="Show version and exit."),
) -> None:
    """Launch the TwiCC server (default when no subcommand is given)."""
    if ctx.invoked_subcommand is not None:
        return

    from twicc.cli.run import main as run_main

    run_main()


@app.command()
def run() -> None:
    """Start the TwiCC server (you can commit thr `run` command)."""
    from twicc.cli.run import main as run_main

    run_main()


projects_app = typer.Typer(
    name="projects",
    help="List projects, or look up specific project_ids in batch.",
    invoke_without_command=True,
)
app.add_typer(projects_app)


@projects_app.callback(invoke_without_command=True)
def _projects_default(
    ctx: typer.Context,
    limit: int = typer.Option(None, help=limit_help("projects")),
    offset: int = typer.Option(0, help="Skip first N projects."),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
    include_archived: bool = typer.Option(False, "--include-archived", help="Include archived projects."),
    workspace: str = typer.Option(None, "--workspace", help="Filter by workspace ID (only projects belonging to that workspace)."),
) -> None:
    """List all projects as JSON (ordered by most recently active, default action)."""
    if ctx.invoked_subcommand is not None:
        return

    from twicc.cli.projects import main as projects_main

    projects_main(limit=limit, offset=offset, archived=include_archived, workspace=workspace)


@projects_app.command(
    name="get",
    help=(
        "Look up projects by id or path (placeholder for missing, includes archived).\n\n"
        "Unlike ``twicc projects``, ``get`` takes no filter flags: when the "
        "caller names the projects it cares about, the archived-by-default "
        "filter would only blur the meaning of the placeholder rows."
    ),
)
def _projects_get(
    project_ids: list[str] = typer.Argument(
        ...,
        metavar="PROJECT...",
        help=(
            "One or more projects to look up. Each value is a project ID "
            "(with or without leading dash) or a directory path (absolute or "
            "relative); paths are resolved via realpath and converted to "
            "their canonical id. The output mirrors the input order "
            "(duplicates collapsed by canonical id, first occurrence wins). "
            "Each entry is either the full project metadata or a placeholder "
            "with `known: false` when no Project row exists for that id "
            "(applies the same way to a path that doesn't match any known "
            "project). Archived projects are returned just like active "
            "ones — the listing filter doesn't apply when you name explicit "
            "projects."
        ),
    ),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
) -> None:
    """Look up projects by id or path (placeholder for missing, includes archived).

    Unlike ``twicc projects``, ``get`` takes no filter flags: when the
    caller names the projects it cares about, the archived-by-default
    filter would only blur the meaning of the placeholder rows.
    """
    from twicc.cli.projects_get import main as projects_get_main

    projects_get_main([derive_project_id(pid)[0] for pid in project_ids])


@app.command()
def project(
    project_id: str = typer.Argument(
        help=(
            "Project ID (with or without leading dash) or directory path "
            "(absolute or relative)."
        ),
    ),
) -> None:
    """Show a single project as JSON."""
    from twicc.cli.project import main as project_main

    project_main(derive_project_id(project_id)[0])


workspaces_app = typer.Typer(
    name="workspaces",
    help="List workspaces, or look up specific workspace_ids in batch.",
    invoke_without_command=True,
)
app.add_typer(workspaces_app)


@workspaces_app.callback(invoke_without_command=True)
def _workspaces_default(
    ctx: typer.Context,
    limit: int = typer.Option(None, help=limit_help("workspaces")),
    offset: int = typer.Option(0, help="Skip first N workspaces."),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
    include_archived: bool = typer.Option(False, "--include-archived", help="Include archived workspaces."),
) -> None:
    """List all workspaces as JSON (in their stored order, default action)."""
    if ctx.invoked_subcommand is not None:
        return

    from twicc.cli.workspaces import main as workspaces_main

    workspaces_main(limit=limit, offset=offset, archived=include_archived)


@workspaces_app.command(
    name="get",
    help=(
        "Look up workspaces by id (placeholder for missing, includes archived).\n\n"
        "Unlike ``twicc workspaces``, ``get`` takes no filter flags: when the "
        "caller names the workspaces it cares about, the archived-by-default "
        "filter would only blur the meaning of the placeholder rows."
    ),
)
def _workspaces_get(
    workspace_ids: list[str] = typer.Argument(
        ...,
        metavar="WORKSPACE_ID...",
        help=(
            "One or more workspace IDs to look up. The output mirrors the "
            "input order (duplicates collapsed, first occurrence wins). "
            "Each entry is either the full workspace definition or a "
            "placeholder with `known: false` when no workspace exists for "
            "that id. Archived workspaces are returned just like active "
            "ones — the listing filter doesn't apply when you name "
            "explicit ids."
        ),
    ),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
) -> None:
    """Look up workspaces by id (placeholder for missing, includes archived).

    Unlike ``twicc workspaces``, ``get`` takes no filter flags: when the
    caller names the workspaces it cares about, the archived-by-default
    filter would only blur the meaning of the placeholder rows.
    """
    from twicc.cli.workspaces_get import main as workspaces_get_main

    workspaces_get_main(workspace_ids)


@app.command()
def workspace(
    workspace_id: str = typer.Argument(help="The workspace ID."),
) -> None:
    """Show a single workspace as JSON."""
    from twicc.cli.workspace import main as workspace_main

    workspace_main(workspace_id)


sessions_app = typer.Typer(
    name="sessions",
    help="List sessions, or look up specific session_ids in batch.",
    invoke_without_command=True,
)
app.add_typer(sessions_app)


@sessions_app.callback(invoke_without_command=True)
def _sessions_default(
    ctx: typer.Context,
    project: str = typer.Option(
        None,
        help=(
            "Filter by project: either a project ID (with or without "
            "leading dash) or a directory path (absolute or relative)."
        ),
    ),
    workspace: str = typer.Option(None, "--workspace", help="Filter by workspace ID (only sessions of projects in that workspace, worktrees included). Mutually exclusive with --project."),
    limit: int = typer.Option(None, help=limit_help("sessions")),
    slim: bool = typer.Option(False, "--slim", hidden=True),
    full: bool = typer.Option(False, "--full", help=FULL_HELP),
    provider: str = typer.Option(
        None, "--provider",
        help="Filter by backend provider (e.g. 'claude_code', 'codex').",
    ),
    state: list[str] = typer.Option(
        [], "--state",
        help=(
            "Filter by the session's live process state: 'starting', "
            "'assistant_turn' (actively generating), 'awaiting_user_input' "
            "(blocked on a user click), 'user_turn' (turn finished, agent "
            "still loaded) or 'dead'. Repeatable, **OR**-combined — a session "
            "holds one state, so naming several means any of them (e.g. "
            "--state assistant_turn --state awaiting_user_input for 'busy or "
            "blocked'); naming all five is the unfiltered listing. 'dead' "
            "is accepted and means no TwiCC-managed process — which is also every session when no "
            "backend is running. Mutually exclusive with --active."
        ),
    ),
    active: bool = typer.Option(
        False, "--active",
        help=(
            "Only sessions TwiCC is currently running — any state but 'dead'. "
            "'user_turn' counts: the agent is loaded and idle, not gone. "
            "Shorthand for the four live states; mutually exclusive with "
            "--state. Hidden sessions stay hidden unless you ask for them "
            "(--include-hidden, or any filiation scope)."
        ),
    ),
    offset: int = typer.Option(0, help="Skip first N sessions."),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
    include_archived: bool = typer.Option(False, "--include-archived", help="Include archived sessions."),
    include_hidden: bool = typer.Option(False, "--include-hidden", help="Include hidden sessions in the listing."),
    only_hidden: bool = typer.Option(False, "--only-hidden", help="Show ONLY hidden sessions (mutually exclusive with --include-hidden)."),
    spawned_by: str = typer.Option(
        None,
        "--spawned-by",
        help=(
            "Filter to sessions spawned by the given session_id, 'self' for the "
            "current session, or 'parent' for the session that spawned the current "
            "one (= my siblings, myself included). Implies --include-hidden by "
            "default: a filiation query shows every matching child whatever its "
            "visibility. Add --only-hidden to narrow to hidden children, or pass an "
            "explicit ID and rely on the JSON output's `hidden` field to filter "
            "further. Mutually exclusive with --spawn-tree."
        ),
    ),
    spawn_tree: str = typer.Option(
        None,
        "--spawn-tree",
        help=(
            "Filter to every session in the spawn tree that contains the given "
            "session_id — any id in the tree works (root, middle, or leaf): the "
            "CLI looks it up and resolves to the tree it belongs to. Use 'self' "
            "for the tree containing the current session. Mutually exclusive "
            "with --spawned-by and --descendants. Implies --include-hidden by "
            "default."
        ),
    ),
    descendants: str = typer.Option(
        None,
        "--descendants",
        help=(
            "Filter to the proper descendants of the given session_id (every session "
            "transitively spawned by it, at any depth, target excluded), 'self' for "
            "the descendants of the current session, or 'parent' for the descendants "
            "of the current session's spawner (= my siblings, their subtrees, and my "
            "own subtree). Mutually exclusive with --spawned-by, --spawn-tree and "
            "--siblings. Implies --include-hidden by default."
        ),
    ),
    siblings: str = typer.Option(
        None,
        "--siblings",
        help=(
            "Filter to the siblings of the given session_id — the other sessions "
            "spawned by the same parent — or 'self' for the current session's "
            "siblings. The target itself is always excluded (use --spawned-by "
            "parent to include yourself). 'parent' is not supported. Mutually "
            "exclusive with --spawned-by, --spawn-tree and --descendants. Implies "
            "--include-hidden by default."
        ),
    ),
    annotation: list[str] = typer.Option(
        [],
        "--annotation",
        help=(
            "Filter sessions by annotation. Repeatable, AND-combined. "
            "Operators: KEY=VALUE, KEY!=VALUE, KEY:exists, KEY:not-exists, "
            "KEY:in:V1,V2. KEY is a dotted path. Values are typed "
            "(true/false/null/int/float/string), same rules as "
            "create-session --annotation. See twicc-sessions skill for details."
        ),
    ),
) -> None:
    """List sessions as JSON (ordered by most recently active, default action)."""
    if ctx.invoked_subcommand is not None:
        return

    if include_hidden and only_hidden:
        emit_error("Error: --include-hidden and --only-hidden are mutually exclusive.", code=2)

    if sum(x is not None for x in (spawned_by, spawn_tree, descendants, siblings)) > 1:
        emit_error(
            "Error: --spawned-by, --spawn-tree, --descendants and --siblings are mutually exclusive.",
            code=2,
        )

    if project is not None and workspace is not None:
        # Their scopes (project + its worktrees / workspace members + their
        # worktrees) only ever intersect to "the project's scope" (when the
        # project belongs to the workspace) or to nothing — never a useful
        # different subset. Reject rather than silently return either.
        emit_error("Error: --project and --workspace are mutually exclusive.", code=2)

    from twicc.cli.sessions import main as sessions_main

    sessions_main(
        project=derive_project_id(project)[0] if project is not None else None,
        workspace=workspace,
        limit=limit,
        offset=offset,
        archived=include_archived,
        include_hidden=include_hidden,
        only_hidden=only_hidden,
        spawned_by=spawned_by,
        spawn_tree=spawn_tree,
        descendants=descendants,
        siblings=siblings,
        annotation=annotation,
        full=full,
        provider=provider,
        state=state,
        active=active,
    )


@sessions_app.command(
    "stop",
    help=(
        "Stop the agents behind selected sessions (only those actually running). "
        "A bare call is refused; the calling session is never stopped."
    ),
)
def _sessions_stop(
    session_ids: list[str] = typer.Argument(
        None, metavar="[SESSION_ID...]",
        help=(
            "Sessions to stop. Omit them to select with the filters below; at "
            "least one id or one filter is required — a bare call is refused. "
            "The calling session is never stopped (`skipped_self`); use "
            "`session self stop`. Named ids are added to the filters' selection "
            "(unioned)."
        ),
    ),
    timeout: int = typer.Option(
        30, "--timeout",
        help=(
            "Seconds to wait for the server's final status across the whole "
            "batch (stops run in parallel server-side, so this is a wall-clock "
            "budget, not N*30). Must be > 0."
        ),
    ),
    force: bool = typer.Option(
        False, "--force",
        help=(
            "Hard kill: SIGKILL each process tree now, bypassing the grace "
            "window (no clean turn finalization). For wedged agents."
        ),
    ),
    project: str = typer.Option(None, "--project", help="Restrict to a project (id or directory path)."),
    workspace: str = typer.Option(None, "--workspace", help="Restrict to a workspace id."),
    provider: str = typer.Option(None, "--provider", help="Restrict to a backend provider."),
    state: list[str] = typer.Option(
        [], "--state",
        help=(
            "Restrict to sessions in these live states (repeatable, "
            "OR-combined). 'dead' is refused: it selects sessions with no "
            "process, which there is nothing to stop."
        ),
    ),
    spawned_by: str = typer.Option(None, "--spawned-by", help="Sessions spawned by this id, or 'self'."),
    spawn_tree: str = typer.Option(None, "--spawn-tree", help="Every session in the spawn tree containing this id, or 'self'."),
    descendants: str = typer.Option(None, "--descendants", help="Proper descendants of this id, or 'self'."),
    siblings: str = typer.Option(None, "--siblings", help="Siblings of this id, or 'self'."),
    annotation: list[str] = typer.Option(None, "--annotation", help="Narrow the selection by annotation (repeatable, AND-combined)."),
) -> None:
    """Stop the agents behind selected sessions.

    Only sessions that currently have a process are targeted: a stopped one
    has nothing to stop, so the selection is always a subset of
    ``sessions --active``. Hidden sessions are included — skipping them would
    quietly spare the orchestration workers, which are hidden by convention.
    A bare call (no id, no filter) is refused, and the calling session is never
    stopped: it is reported ``skipped_self``. The output is
    ``{summary, results}``.
    """
    from twicc.cli.sessions_stop import main as sessions_stop_main

    sessions_stop_main(
        list(session_ids or []),
        timeout=timeout, force=force,
        # Same normalisation the listing applies: the help promises a
        # directory path works, and an un-normalised one matches nothing.
        project=derive_project_id(project)[0] if project is not None else None,
        workspace=workspace, provider=provider,
        state=list(state or []),
        spawned_by=spawned_by, spawn_tree=spawn_tree,
        descendants=descendants, siblings=siblings,
        annotation=list(annotation or []),
    )


@sessions_app.command("wait-reply")
def _sessions_wait_reply(
    session_ids: list[str] = typer.Argument(
        None,
        help=(
            "Session ids to wait on ('self' / 'parent' accepted). UNIONED "
            "with whatever the filters select, never replaced by them."
        ),
    ),
    since: str = typer.Option(
        None, "--since",
        help=(
            "Start each session above the instant instead of after its last "
            "user message: only a line written strictly after it counts, "
            "and an out-of-order timestamp can only push the cursor lower, "
            "never past a line. A line with no timestamp is not a boundary. "
            "ISO 8601 "
            "— '2026-09-19T05:38:20+00:00', exactly what `session messages` "
            "returns, and also '2026-09-19 05:38:20' or a bare '2026-09-19' "
            "for its midnight. No offset means UTC. There is no --from-line here: "
            "a line number belongs to one transcript and means something "
            "else in every other, which is why an instant is what addresses "
            "a batch. After `send-messages` without --wait-reply, prefer singular waits "
            "with each returned wait_token. For this cursor-based batch, pass an "
            "instant taken before the send."
        ),
    ),
    wait_timeout: float = typer.Option(
        300.0, "--wait-timeout",
        help=(
            "Seconds the wait may last, whatever ends it. ONE wall-clock "
            "budget for the batch, not N x timeout: the sessions are polled "
            "together. Default 300, the ceiling MCP callers are asked to "
            "respect."
        ),
    ),
    wait_first: bool = typer.Option(
        False, "--wait-first/--wait-all",
        help=(
            "--wait-all (default): wait until EVERY selected session "
            "concludes. --wait-first: stop as soon as ONE has — an answer or "
            "a pending request — leaving the rest `outcome: pending`. A "
            "session whose turn crashed or was refused never ends a "
            "--wait-first batch: the others may still answer."
        ),
    ),
    no_reply_text: bool = typer.Option(
        False, "--no-reply-text",
        help=(
            "Report that the answers arrived without returning their text; "
            "each `line_num` is still there to fetch one."
        ),
    ),
    wait_background: bool = typer.Option(
        False, "--wait-background",
        help=(
            WAIT_BACKGROUND_HELP
            + " Applied to each session on its own; with --wait-first, the "
            "first session to conclude under that rule ends the batch, and a "
            "'pending' session carries its last ignored final message like a "
            "'timeout' one."
        ),
    ),
    project: str = typer.Option(None, "--project", help="Restrict to a project (id or directory path)."),
    workspace: str = typer.Option(None, "--workspace", help="Restrict to a workspace id."),
    provider: str = typer.Option(None, "--provider", help="Restrict to a backend provider."),
    state: list[str] = typer.Option(
        None, "--state",
        help=(
            "Restrict to sessions in this live process state (repeatable, "
            "OR-combined). Same vocabulary as the listing, minus `dead`: a "
            "session with no process will never speak again."
        ),
    ),
    active: bool = typer.Option(
        False, "--active",
        help=(
            "Restrict to sessions TwiCC is currently running — every state "
            "but `dead`. The batch shorthand for \"wait on everything that is "
            "alive\". Mutually exclusive with --state."
        ),
    ),
    only_hidden: bool = typer.Option(
        False, "--only-hidden",
        help=(
            "Restrict to hidden sessions. Hidden ones are waited on either "
            "way — orchestration workers are hidden by convention — so this "
            "narrows rather than reveals."
        ),
    ),
    spawned_by: str = typer.Option(None, "--spawned-by", help="Sessions spawned by this id, or 'self'."),
    spawn_tree: str = typer.Option(None, "--spawn-tree", help="Every session in the spawn tree containing this id, or 'self'."),
    descendants: str = typer.Option(None, "--descendants", help="Proper descendants of this id, or 'self'."),
    siblings: str = typer.Option(None, "--siblings", help="Siblings of this id, or 'self'."),
    annotation: list[str] = typer.Option(None, "--annotation", help="Narrow the selection by annotation (repeatable, AND-combined)."),
) -> None:
    # The MCP tool uses a short description instead: twicc/mcp/descriptions.py (keep in sync).
    """Block until several sessions conclude, past their own cursors.

    The plural of `session <ID> wait-reply`, on sessions nobody just messaged:
    spawned earlier, steered from the UI, or messaged by someone else — or ones
    you messaged with `send-messages` without `--wait-reply` (prefer
    `session <id> wait-reply --wait-token <TOKEN>` per returned token;
    without a token, use `--from-line <last_line>`). This plural command
    accepts no tokens; for a single batch, pass `--since` an instant taken
    before the send. One
    loop polls them all and one budget covers the batch, so it costs a
    wall-clock wait, not N of them.

    Each concludes the same two ways the singular does — an answer, the
    message closing a turn, or a pending request only a human can clear — and
    a current pending request takes priority over intermediate text. --wait-background applies the
    singular's rule to each session: a final message read while background
    work runs behind it does not count, and the first one read once that work
    has ended is returned.

    Selection takes the listing's filters — --project, --workspace, --provider,
    --state, --active, --only-hidden, --spawned-by, --spawn-tree, --descendants,
    --siblings and --annotation — with explicit ids UNIONED on top rather than
    replacing them.
    --include-hidden and --include-archived do not apply: hidden is always on
    (orchestration workers are hidden by convention) and archived always off,
    since archiving kills the agent. --only-hidden still narrows. `--state
    dead` is refused: a session with no process will never speak.

    A bare call is refused too. The listing with no filter shows a page; a wait
    with no filter would poll every session TwiCC has indexed until the
    deadline, so at least one id or one filter is required.

    Each session starts after its own last user message — so an answer already
    given is returned — (its current last line while its compute is not
    current), or above the instant --since names, translated per session.
    There is no --from-line: line 42 is a different place in every transcript.
    After `send-messages` without --wait-reply, prefer a singular wait per
    returned token. For this cursor-based batch, pass --since an instant taken
    before the send.

    Returns `summary` + `results`, one `reply` block per id — the block the
    singular returns. A named id with a live process but no indexed transcript
    yet (just spawned) is waited on from line 0, --since not applying to it. A
    named id with neither a session nor a live process comes back as
    `outcome: unknown_session` carrying only that and `session_id` — none of
    the four keys every other block has, since nothing was waited on.
    `summary` carries `total` (every id asked for, unknown ones included),
    `replied`, `awaiting_user_input`, `concluded` and `all_replied`. `replied`
    counts `outcome: replied` alone; `concluded` also counts the ones that
    ended on a pending request, so `all_replied` can be false
    with nothing left to wait for.

    Exit 0 whatever the outcomes — the batch ran, and a per-id verdict does not
    fit in one code; branch on `summary.all_replied` or on each `outcome`. Exit
    1 on a local refusal, before anything is waited on.

    Resuming a timed-out batch: re-running resumes, except for a session whose
    compute is not current; `--since <the instant the batch started>` resumes
    in every case. The per-session alternative is each block's
    `since_line_num` handed to `session <ID> wait-reply --from-line`.
    """
    from twicc.cli.sessions_wait_reply import main as sessions_wait_reply_main

    sessions_wait_reply_main(
        list(session_ids or []),
        since=since, timeout=wait_timeout, first=wait_first,
        want_text=not no_reply_text, wait_background=wait_background,
        active=active, only_hidden=only_hidden,
        # Same normalisation the listing applies: the help promises a
        # directory path works, and an un-normalised one matches nothing.
        project=derive_project_id(project)[0] if project is not None else None,
        workspace=workspace, provider=provider,
        state=list(state or []),
        spawned_by=spawned_by, spawn_tree=spawn_tree,
        descendants=descendants, siblings=siblings,
        annotation=list(annotation or []),
    )


@sessions_app.command(
    name="get",
    # An explicit help, not the docstring: the help is also the MCP tool description.
    help=(
        "Look up sessions by id (placeholder for missing, includes subagents).\n\n"
        "Unlike ``twicc sessions``, ``get`` takes no filter flags: when the "
        "caller names the sessions it cares about, layering archived / "
        "hidden / subagent filters on top would only blur the meaning of the "
        "placeholder rows."
    ),
)
def _sessions_get(
    session_ids: list[str] = typer.Argument(
        ...,
        metavar="SESSION_ID...",
        help=SESSIONS_GET_IDS_HELP,
    ),
    slim: bool = typer.Option(False, "--slim", hidden=True),
    full: bool = typer.Option(False, "--full", help=FULL_HELP),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
) -> None:
    """Look up sessions by id (placeholder for missing, includes subagents)."""

    from twicc.cli.sessions_get import main as sessions_get_main

    sessions_get_main(session_ids, full=full)


session_app = typer.Typer(
    name="session",
    cls=SessionGroup,
    help="Inspect a session.",
    invoke_without_command=True,
)
app.add_typer(session_app)


@session_app.callback(invoke_without_command=True)
def _session_default(
    ctx: typer.Context,
    session_id: str = typer.Argument(help=(
        "The session ID (for normal sessions or agents) to look up, or 'self' "
        "(your own session) or 'parent' (the session that spawned you)."
    )),
    slim: bool = typer.Option(False, "--slim", hidden=True),
    full: bool = typer.Option(False, "--full", help=FULL_HELP),
) -> None:
    """Show a single session as JSON."""
    if ctx.invoked_subcommand is not None and (slim or full):
        emit_error(
            "Error: --slim / --full apply to `session <id>` alone, not to "
            f"`{ctx.invoked_subcommand}`.",
            code=2,
        )
    if ctx.invoked_subcommand == "wait-reply" and session_id == "self" and not ctx.meta.get(HELP_REQUESTED):
        # The caller is mid-turn while this runs: its own answer cannot come
        # before the deadline, so the wait could only ever end on `timeout`.
        emit_error(
            "Error: a session cannot wait on its own reply: `session self wait-reply` "
            "would block until its --wait-timeout.",
            code=1,
        )
    if not ctx.resilient_parsing:
        from twicc.cli._session_keywords import (
            SELF_PARENT_KEYWORDS,
            resolve_session_keyword,
            resolve_session_keyword_quietly,
        )

        if ctx.meta.get(HELP_REQUESTED):
            # A `--help` token may also be an option's value (`content
            # --contains --help`): resolve when possible, never refuse.
            session_id = resolve_session_keyword_quietly(session_id, allowed=SELF_PARENT_KEYWORDS)
        else:
            session_id = resolve_session_keyword(
                session_id, param_name="SESSION_ID", allowed=SELF_PARENT_KEYWORDS,
            )
    ctx.obj = session_id
    if ctx.invoked_subcommand is not None:
        return

    from twicc.cli.session import main as session_main

    session_main(session_id, full=full)


@session_app.command(help="Show session item(s) content as JSON.")
def content(
    ctx: typer.Context,
    range: str = typer.Argument(None, help="Line number or range (e.g. '5' or '10-20'). Optional: without any selector, the first page of items is returned."),
    contains: list[str] = typer.Option(
        [],
        "--contains",
        help=(
            "Case-insensitive substring filter on the raw item content. "
            "Repeatable, AND-combined (an item must contain every term). "
            "Combinable with a line/range to scope the search. "
            "Requires complete plaintext for the requested session and a hot requested session; cold, warming and unresolved ancestry fail. Search does not schedule promotion. "
            "Use global full-text search or read lines without --contains otherwise."
        ),
    ),
    limit: int = typer.Option(None, "--limit", help=limit_help("items", suffix=" Applied after the range and --contains.")),
    offset: int = typer.Option(0, "--offset", help="Skip first N matching items."),
    tail: int = typer.Option(None, "--tail", help="Return the last N matching items (mutually exclusive with --limit/--offset)."),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
) -> None:
    """Show session item(s) content as JSON."""
    from twicc.cli.session import content as session_content

    session_content(ctx.obj, range_str=range, contains=contains, limit=limit, offset=offset, tail=tail)


@session_app.command(help="Show all user/assistant messages of a session as JSON (cross-provider).")
def messages(
    ctx: typer.Context,
    range: str = typer.Option(None, "--range", help="Restrict to a line number or range (e.g. '5' or '10-20')."),
    role: str = typer.Option(None, "--role", help="Filter by author: 'user' or 'assistant'."),
    contains: list[str] = typer.Option(
        [],
        "--contains",
        help=(
            "Case-insensitive substring filter on the message text. "
            "Repeatable, AND-combined (a message must contain every term). "
            "Applied before --tail/--limit/--offset. "
            "Requires complete plaintext for the requested session and a hot requested session; cold, warming and unresolved ancestry fail. Search does not schedule promotion. "
            "Use global full-text search or read lines without --contains otherwise."
        ),
    ),
    is_final: list[str] = typer.Option(
        [],
        "--is-final",
        help=(
            "Filter on the `is_final` field: 'true' (the message closing a "
            "turn), 'false' (one the model emits between tool calls) or "
            "'null' (unknown). Repeatable and OR-combined — a message matches "
            "when its own value is any of the listed ones, since it carries a "
            "single value. Omitted, nothing is filtered: 'null' is only ever "
            "dropped by asking for a set without it. "
            "Applied before --tail/--limit/--offset."
        ),
    ),
    limit: int = typer.Option(None, "--limit", help=limit_help("messages")),
    offset: int = typer.Option(0, "--offset", help="Skip first N messages."),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
    tail: int = typer.Option(None, "--tail", help="Return the last N messages (mutually exclusive with --limit/--offset)."),
) -> None:
    """Show all user/assistant messages of a session as JSON (cross-provider)."""
    from twicc.cli.session import messages as session_messages

    session_messages(ctx.obj, range_str=range, role=role, contains=contains, is_final=is_final,
                     limit=limit, offset=offset, tail=tail)


@session_app.command("wait-reply")
def _session_wait_reply(
    ctx: typer.Context,
    wait_token: str = typer.Option(
        None, "--wait-token", help=(
            "Prefer the wait_token returned by create/send to select that accepted input. "
            "Without an explicit cursor, use its admission boundary. Reuse it after an ordinary timeout "
            "for the same input. To wait past a consumed or ignored answer, omit the old token and use --from-line."
        ),
    ),
    from_line: int = typer.Option(
        None, "--from-line",
        help=(
            "Only a line strictly past this one counts, including with --wait-token. This makes "
            "a timed-out wait resumable. Pass the `line_num` of an ending "
            "that consumed a line (`replied`, `provider_error`) or the "
            "`since_line_num` of one that did not — resuming a "
            "`provider_error` from `since_line_num` re-matches the same "
            "error forever. For an ignored background answer, use its line_num without "
            "the old token, with --wait-background again. Omitted, the wait starts after the session's last "
            "user message (its current last line while its compute is not "
            "current) when no token is supplied. After `send-message` without --wait-reply, "
            "prefer --wait-token. If no token is available, pass the returned last_line here."
        ),
    ),
    from_legacy: int = typer.Option(None, "--from", hidden=True),
    after_turn_id: str = typer.Option(
        None, "--after-turn-id",
        help="Skip a concluded logical turn by ID. Pair with --from-line using its resume_from_line. Omit --wait-token.",
    ),
    since: str = typer.Option(
        None, "--since",
        help=(
            "The same cursor as an instant instead of a line, mutually "
            "exclusive with --from-line: only a line written strictly after it "
            "counts, and an out-of-order timestamp can only push the cursor "
            "lower. A line with no timestamp is not a boundary; one below the "
            "boundary is not re-scanned. ISO 8601 — '2026-09-19T05:38:20+00:00', exactly what "
            "`session messages` returns, and also '2026-09-19 05:38:20' or a "
            "bare '2026-09-19' for its midnight. No offset means UTC, which "
            "is what this CLI stores and prints. An instant older than the "
            "session starts the wait above the first stamped line."
        ),
    ),
    wait_timeout: float = typer.Option(
        300.0, "--wait-timeout",
        help=(
            "Seconds the wait may last, whatever ends it. Default 300, the "
            "ceiling MCP callers are asked to respect — an MCP client may "
            "itself give up on a tool silent that long, so over MCP pass a "
            "shorter value. After an ordinary timeout, reuse the same wait_token; without "
            "one, use since_line_num. For an ignored background answer, omit the old "
            "token and use its line_num as --from-line, with --wait-background again."
        ),
    ),
    no_reply_text: bool = typer.Option(
        False, "--no-reply-text",
        help=(
            "Report that the answer arrived without returning its text — "
            "`line_num` is still there to fetch it."
        ),
    ),
    wait_background: bool = typer.Option(
        False, "--wait-background", help=WAIT_BACKGROUND_HELP,
    ),
) -> None:
    # The MCP tool uses a short description instead: twicc/mcp/descriptions.py (keep in sync).
    """Block until this session concludes, past the cursor.

    The same wait `--wait-reply` runs on the commands that send, on a session
    nobody just messaged: one spawned earlier, steered from the UI, or
    messaged by someone else — or one you messaged yourself without
    `--wait-reply` (prefer `--wait-token` with the returned token; without one,
    pass `--from-line` the returned `last_line`).
    Nothing is sent by this command. A wait_token selects its accepted input.
    Reuse it after an ordinary timeout to keep waiting for the same input.
    To wait past a consumed or ignored answer, omit the old token and use its line_num.
    Without an explicit cursor, use its stored admission cursor. Explicit
    --from-line and --since bounds remain strict. Otherwise the cursor defaults
    to after the last user message.

    Managed answers require confirmed logical completion: initially one second
    without root activity, pending delivery, or assistant holds. Return the last
    relevant indexed answer. Background shells do not extend confirmation.
    It ends on a confirmed answer or on a pending
    request, a tool approval or a question only a human can clear. Both are
    "it is no longer my turn to wait"; a current pending request takes priority over intermediate text.

    --wait-background: a final message read while background work runs
    behind the agent (`background_work_in_progress` not null) does not count;
    the first confirmed logical answer read once that work has ended is the answer, so a
    wait started or resumed after the work ended counts the final messages
    already written. An idle agent with that work still running keeps the wait
    open; once a final message was ignored, an alive idle agent keeps it open
    until the next one comes, however late (a dead agent ends it, `ended`).
    Claude Code reopens a turn when a background shell ends; Codex answers
    after a process ends only if the agent waited for it within its turn, so
    a process it left running on purpose brings no new answer and the wait
    ends in `timeout`. A `timeout` then carries the last ignored final
    message, with the current `background_work_in_progress`: resume with
    --from-line its `line_num` and the flag to wait for the next answer. A pending
    request still ends the wait at once and carries no ignored final message.

    Exit 0 when it answered or blocked, 5 when neither came, 2 when TwiCC
    stopped, 1 on a local refusal (a bad --from-line or --since, the two cursors
    passed together, --after-turn-id without --from-line or with --wait-token,
    a non-positive --wait-timeout, an id with no session and
    no live process) or the wait itself breaking — so a script can chain on
    it. A session whose live process runs but which is not indexed yet (just
    spawned) is waited on from line 0.

    --from-line is the cursor, and only a line strictly past it counts. --since is
    the same cursor as an instant, mutually exclusive with it: the wait starts
    just below the first line stamped strictly after that moment. A timestamp
    that goes backwards can only push the cursor lower, never past a line, and
    a line carrying no timestamp is not a boundary. A line number belongs to
    one session and nothing else; an instant addresses any number of them
    alike. An ending
    that consumed a line — `replied`, and `provider_error`, which points at
    the error the provider wrote — resumes from its `line_num`; every other
    one resumes from its `since_line_num`, except an ignored background
    answer: use its line_num without the old token, with --wait-background
    again. Getting
    this backwards on a `provider_error` re-matches the same error forever.
    Without a token or explicit cursor, the wait starts after the session's
    last user message (its current last line while its compute is not current).
    After `send-message` without --wait-reply, prefer the returned wait_token;
    without a token, pass the returned last_line as --from-line.

    `outcome` is `replied` (the message closing the turn),
    `awaiting_user_input` (a pending request), `ended` (the turn is over and
    nothing closed it — an interruption, a stop, an empty answer), `timeout`,
    `provider_error` (the turn stopped on an error: the provider refused it —
    quota, outage, login — or the agent process crashed), `backend_gone`, or
    `wait_failed`.
    """
    from twicc.cli.session import wait_reply as session_wait_reply

    # `--from` is the former name of `--from-line`, kept (hidden) for scripts.
    if from_legacy is not None:
        if from_line is not None:
            emit_error("Error: --from-line and --from name the same cursor; pass --from-line.", code=1)
        from_line = from_legacy

    session_wait_reply(
        ctx.obj, from_line=from_line, since=since, timeout=wait_timeout,
        want_text=not no_reply_text, wait_background=wait_background,
        **({"wait_token": wait_token} if wait_token is not None else {}),
        **({"after_turn_id": after_turn_id} if after_turn_id is not None else {}),
    )


@session_app.command("move")
def _session_move(
    ctx: typer.Context,
    project: str = typer.Option(..., "--project", help="Existing destination project or worktree ID or directory."),
    after_turn: bool = typer.Option(False, "--after-turn", help="Wait for the current turn to finish before moving."),
    timeout: int = typer.Option(
        90, "--timeout", min=1, help="Seconds to wait for the result. An accepted move can finish after a timeout.",
    ),
    copy_files: bool = typer.Option(
        False, "--copy-files",
        help=("Human CLI only: copy the files of a projectless session into the destination before the move. "
              "Refused from a session, RPC or MCP. Raise --timeout for a large folder."),
    ),
    copy_to: str = typer.Option(
        None, "--copy-to",
        help=("Human CLI only, with --copy-files: target folder relative to the destination directory, "
              "created when absent (default: its root)."),
    ),
    overwrite: bool = typer.Option(
        False, "--overwrite",
        help="Human CLI only, with --copy-files: overwrite every conflicting file (default: skip conflicts).",
    ),
) -> None:
    """Move a saved session to an existing project or worktree. A required trust decision must be made in TwiCC.

    With --copy-files, the result lists the copied, overwritten, skipped and excluded files, also on a failure.
    """
    from twicc.cli._drop_request import transport
    from twicc.cli._drop_request.discovery import ServerDownError
    from twicc.cli._drop_request.output import emit_final

    if not project.strip():
        emit_error("A destination project ID or directory is required.", code=2)
    project_id, directory = derive_project_id(project)
    try:
        transport.ensure_server_available()
    except ServerDownError as exc:
        emit_error(str(exc), code=2)
    payload = {"session_id": ctx.obj, "project": directory or project_id, "after_turn": after_turn}
    # Copy options travel only when set: the service refuses them from any caller but a person at the CLI.
    if copy_files:
        payload["copy_files"] = True
    if copy_to is not None:
        payload["copy_to"] = copy_to
    if overwrite:
        payload["overwrite"] = True
    submission = transport.submit(payload, kind="session:move")
    try:
        outcome = transport.wait(submission, timeout_seconds=timeout)
    finally:
        submission.cleanup()
    emit_final(outcome, request_uuid=submission.request_uuid, timeout=timeout)
    raise typer.Exit({"updated": 0, "rejected": 3, "failed": 4}.get(outcome.status, 5))


@session_app.command("stop", help="Stop the live agent behind this session.")
def _session_stop(
    ctx: typer.Context,
    timeout: int = typer.Option(
        30, "--timeout",
        help=(
            "Seconds to wait for the server's final status before giving up. "
            "The request is not cancelled; the kill may still apply server-side."
        ),
    ),
    force: bool = typer.Option(
        False, "--force",
        help=(
            "Hard kill: SIGKILL the process tree now, bypassing the grace "
            "window (no clean turn finalization). For a wedged process."
        ),
    ),
) -> None:
    """Stop the live agent attached to this session.

    Idempotent: stopping a session whose process is already gone still
    reports ``stopped``.
    """
    from twicc.cli.session_stop import stop_cmd

    stop_cmd(ctx.obj, timeout=timeout, force=force)


pending_requests_app = typer.Typer(
    name="pending-requests",
    help="Report what this session's live agent is waiting on.",
    invoke_without_command=True,
)
session_app.add_typer(pending_requests_app)


@pending_requests_app.callback(invoke_without_command=True)
def _session_pending_requests(
    ctx: typer.Context,
    raw: bool = typer.Option(
        False, "--raw",
        help=(
            "Add each request's untouched tool input under 'raw'. Covers every "
            "entry, answerable or not. A request carrying a large diff returns "
            "that diff."
        ),
    ),
    timeout: int = typer.Option(
        30, "--timeout",
        help="Seconds to wait for the server's answer before giving up.",
    ),
) -> None:
    """Report every pending request of this session's live agent.

    Both the questions this command can answer (kind ``question``) and
    everything else (kind ``out_of_scope``, with the reason): a session frozen
    on a tool approval is waiting even though nothing here can unblock it.

    Exit 0 with an empty list when nothing is pending, and exit 0 with
    ``agent_state: "dead"`` when no agent is attached. A non-match is not an
    error.
    """
    if ctx.invoked_subcommand is not None:
        return

    from twicc.cli.pending_question import read_cmd

    read_cmd(ctx.obj, raw=raw, timeout=timeout)


@session_app.command("answer-questions",
                     help="Answer the question this session is waiting on.")
def _session_answer_questions(
    ctx: typer.Context,
    request_id: str = typer.Option(
        None, "--request-id",
        help=(
            "The pending request to act on, as reported by 'pending-requests'. Optional when one question is pending; required when several are. Naming it is also how a script makes sure it answers the request it read, and not one that arrived since."
        ),
    ),
    choice: list[str] = typer.Option(
        [], "--choice",
        help=(
            "One answer as ID=VALUE, the id from 'pending-requests'. Repeatable: "
            "once per question, or several times on one id for a multi-select "
            "question. A value matching no option is free text, accepted when "
            "the question allows it."
        ),
    ),
    timeout: int = typer.Option(
        30, "--timeout",
        help="Seconds to wait for the server's answer before giving up.",
    ),
) -> None:
    """Answer the question this session's agent is waiting on.

    Only a question: tool approvals and MCP elicitations are refused, and stay
    the web UI's business. Answering every question submits; answering some of
    them sends the agent a partial answer where the provider has one; answering
    none is an error, since declining is what ``cancel-questions`` is for.

    A session cannot answer its own question.
    """
    from twicc.cli.pending_question import answer_cmd

    answer_cmd(ctx.obj, "answer", request_id=request_id, raw_answers=choice,
               timeout=timeout)


@session_app.command("cancel-questions",
                     help="Decline the question this session is waiting on.")
def _session_cancel_questions(
    ctx: typer.Context,
    request_id: str = typer.Option(
        None, "--request-id",
        help=(
            "The pending request to act on, as reported by 'pending-requests'. Optional when one question is pending; required when several are. Naming it is also how a script makes sure it answers the request it read, and not one that arrived since."
        ),
    ),
    timeout: int = typer.Option(
        30, "--timeout",
        help="Seconds to wait for the server's answer before giving up.",
    ),
) -> None:
    """Decline the question this session's agent is waiting on.

    The agent is told the user chose not to answer and hands control back; it
    is not an interrupt. This is also the way out of a question no answer can
    address — one with no id, two sharing one id, a secret one, or none at all.
    """
    from twicc.cli.pending_question import answer_cmd

    answer_cmd(ctx.obj, "cancel", request_id=request_id, raw_answers=[],
               timeout=timeout)


@session_app.command(help="List subagents of a session as JSON.")
def agents(
    ctx: typer.Context,
    limit: int = typer.Option(None, help=limit_help("subagents")),
    slim: bool = typer.Option(False, "--slim", hidden=True),
    full: bool = typer.Option(False, "--full", help=FULL_HELP),
    offset: int = typer.Option(0, help="Skip first N subagents."),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
) -> None:
    """List subagents of a session as JSON."""

    from twicc.cli.session import agents as session_agents

    session_agents(ctx.obj, limit=limit, offset=offset, full=full)


@session_app.command()
def plan(
    ctx: typer.Context,
    path: str = typer.Argument(
        None,
        help="A tracked document's path (project-relative or absolute, see --list). Default: the most recently updated one.",
    ),
    list_docs: bool = typer.Option(False, "--list", help="List every tracked plan-like document (plan_paths)."),
) -> None:
    """Show a tracked plan document as JSON (most recently updated by default; --list to enumerate them)."""
    from twicc.cli.session import plan as session_plan

    session_plan(ctx.obj, list_docs=list_docs, doc_path=path)


@session_app.command(help="List the session's workflows as JSON (Claude Code only).")
def workflows(
    ctx: typer.Context,
    limit: int = typer.Option(None, help=limit_help("workflows")),
    offset: int = typer.Option(0, help="Skip first N workflows."),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
    result: bool = typer.Option(
        False,
        "--result",
        help="Include each run's `result` — what it produced. Omitted by default: it is the run's full output.",
    ),
    full: bool = typer.Option(
        False,
        "--full",
        help=(
            "Return each run's envelope verbatim, execution trace included "
            "(`workflowProgress`, `script`, `logs`, `args`, `result`). Megabytes on a "
            "long run; prefer `session workflow <id>` for one run."
        ),
    ),
) -> None:
    """List the session's workflows as JSON (Claude Code only)."""
    from twicc.cli.session import workflows as session_workflows

    session_workflows(ctx.obj, limit=limit, offset=offset, result=result, full=full)


@session_app.command()
def workflow(
    ctx: typer.Context,
    id: str = typer.Argument(help="The workflow ID."),
) -> None:
    """Show one of the session's workflows as JSON (Claude Code only)."""
    from twicc.cli.session import workflow as session_workflow

    session_workflow(ctx.obj, id)


artifacts_app = typer.Typer(
    name="artifacts",
    help="List bookmarked artifacts, or bookmark / unbookmark one.",
    invoke_without_command=True,
)
app.add_typer(artifacts_app)


# Mirrors :class:`twicc.core.models.PinMode`. Kept as a flat tuple so the CLI
# validates a scope locally without importing Django (the check happens before
# ``django.setup()`` so --help / validation paths stay fast).
_VALID_ARTIFACT_SCOPES: tuple[str, ...] = ("project", "workspace", "all")


def _validate_artifact_scope(scope: str | None) -> None:
    """Reject an unknown ``--scope`` value with the standard validation envelope."""
    if scope is None or scope in _VALID_ARTIFACT_SCOPES:
        return
    from twicc.cli._drop_request.output import emit_validation_errors
    from twicc.cli._drop_request.validation import ValidationError
    emit_validation_errors([ValidationError(
        "--scope", "invalid_scope",
        f"Unknown scope {scope!r}. Accepted: {list(_VALID_ARTIFACT_SCOPES)}.",
    )])
    raise typer.Exit(1)


@artifacts_app.callback(invoke_without_command=True)
def _artifacts_default(
    ctx: typer.Context,
    project: str = typer.Option(
        None,
        help=(
            "Filter by project: a project ID (with or without leading dash) or a "
            "directory path (absolute or relative). Includes the project's git "
            "worktrees. Mutually exclusive with --workspace."
        ),
    ),
    workspace: str = typer.Option(
        None,
        "--workspace",
        help=(
            "Filter by workspace ID: bookmarks of the workspace's projects, each "
            "member's git worktrees included. Mutually exclusive with --project."
        ),
    ),
    scope: str = typer.Option(
        None,
        "--scope",
        help=(
            "Filter by each bookmark's own visibility scope: 'project', "
            "'workspace', or 'all'. E.g. --scope all for the ones bookmarked "
            "everywhere. Independent of --project / --workspace."
        ),
    ),
    limit: int = typer.Option(None, help=limit_help("bookmarks")),
    offset: int = typer.Option(0, help="Skip first N bookmarks."),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
) -> None:
    """List bookmarked artifacts as JSON (most recently updated first, default action)."""
    if ctx.invoked_subcommand is not None:
        return

    if project is not None and workspace is not None:
        emit_error("Error: --project and --workspace are mutually exclusive.", code=2)

    from twicc.cli.artifacts import main as artifacts_main

    artifacts_main(
        project=derive_project_id(project)[0] if project is not None else None,
        workspace=workspace,
        scope=scope,
        limit=limit,
        offset=offset,
    )


@artifacts_app.command(name="bookmark")
def _artifacts_bookmark(
    session_id: str = typer.Argument(help="The session that owns the artifact: a session id, 'self', or 'parent'."),
    path: str = typer.Argument(
        metavar="PATH",
        help=(
            "Artifact path, relative to the session's artifacts directory (the "
            "value `twicc artifacts` prints as relative_path), or an absolute path "
            "confined to that directory."
        ),
    ),
    name: str = typer.Option(..., "--name", help="Bookmark name (required)."),
    scope: str = typer.Option(
        None,
        "--scope",
        help=(
            "Visibility scope: 'project' (default on create), 'workspace', or "
            "'all'. Omit when updating to keep the current scope."
        ),
    ),
    timeout: int = typer.Option(
        30,
        "--timeout",
        help=(
            "Seconds to wait for the server's final status before giving up. The "
            "request is not cancelled; the write may still apply on the server side."
        ),
    ),
) -> None:
    """Bookmark an artifact (or rename / re-scope an existing bookmark).

    Upserts on the (session, path) key — same effect as the UI's bookmark
    button + dialog. Requires the live TwiCC server.
    """
    from twicc.cli._session_keywords import (
        SELF_PARENT_KEYWORDS,
        resolve_session_keyword,
    )

    session_id = resolve_session_keyword(
        session_id, param_name="SESSION_ID", allowed=SELF_PARENT_KEYWORDS,
    )
    _validate_artifact_scope(scope)

    from twicc.cli.artifacts_mutation import run_bookmark

    run_bookmark(session_id=session_id, path=path, name=name, scope=scope, timeout=timeout)


@artifacts_app.command(name="unbookmark")
def _artifacts_unbookmark(
    session_id: str = typer.Argument(help="The session that owns the artifact: a session id, 'self', or 'parent'."),
    path: str = typer.Argument(
        metavar="PATH",
        help=(
            "Artifact path, relative to the session's artifacts directory (the "
            "value `twicc artifacts` prints as relative_path), or an absolute path "
            "confined to that directory."
        ),
    ),
    timeout: int = typer.Option(
        30,
        "--timeout",
        help=(
            "Seconds to wait for the server's final status before giving up. The "
            "request is not cancelled; the removal may still apply on the server side."
        ),
    ),
) -> None:
    """Remove an artifact bookmark by its (session, path) key.

    Symmetric with ``bookmark`` — the artifact file need not still exist on
    disk. Requires the live TwiCC server.
    """
    from twicc.cli._session_keywords import (
        SELF_PARENT_KEYWORDS,
        resolve_session_keyword,
    )

    session_id = resolve_session_keyword(
        session_id, param_name="SESSION_ID", allowed=SELF_PARENT_KEYWORDS,
    )
    from twicc.cli.artifacts_mutation import run_unbookmark

    run_unbookmark(session_id=session_id, path=path, timeout=timeout)


share_app = typer.Typer(
    name="share",
    help="List / show shares (read). Manage share links (create/revoke/…).",
    invoke_without_command=True,
)
app.add_typer(share_app)


@share_app.callback(invoke_without_command=True)
def _share_default(
    ctx: typer.Context,
    kind: str = typer.Option(None, "--kind", help="Filter by kind: session | artifact."),
    session: str = typer.Option(None, "--session", help="Filter by session id; accepts 'self' and 'parent'."),
    project: str = typer.Option(None, "--project", help="Filter by project (worktrees included)."),
    include_revoked: bool = typer.Option(False, "--include-revoked", help="Include revoked shares."),
    limit: int = typer.Option(None, help=limit_help("shares")), offset: int = typer.Option(0),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
) -> None:
    """List shares as JSON (default action; read-only, direct DB)."""
    if ctx.invoked_subcommand is not None:
        return
    if session is not None:
        from twicc.cli._session_keywords import (
            SELF_PARENT_KEYWORDS,
            resolve_session_keyword,
        )

        session = resolve_session_keyword(
            session, param_name="--session", allowed=SELF_PARENT_KEYWORDS,
        )
    from twicc.cli.share import list_main
    list_main(kind=kind, session=session,
              project=derive_project_id(project)[0] if project else None,
              include_revoked=include_revoked, limit=limit, offset=offset)


@share_app.command(name="show")
def _share_show(share_id: str = typer.Argument(help="Share id (shr_…).")) -> None:
    """Show one share as JSON (read-only)."""
    from twicc.cli.share import show_main
    show_main(share_id)


# ── Mutation commands (agent-gated: two Settings → Sharing switches + the
#    spawn-subtree scope — core/services/share_agent_gate.py; the human
#    surfaces bypass the gate. Design: docs/archives/plans/2026-08-10-agent-sharing-design.md) ──
share_create_app = typer.Typer(name="create", help="Create a share link.")
share_app.add_typer(share_create_app)


@share_create_app.command(name="session")
def _share_create_session(
    session_id: str = typer.Argument(help="Session to share: a session id, 'self', or 'parent'."),
    label: str = typer.Option("", "--label"),
    password: str = typer.Option(None, "--password"),
    expires: str = typer.Option(None, "--expires", help="ISO 8601."),
    live: bool | None = typer.Option(
        None, "--live/--frozen",
        help="Live-follow or snapshot. Default: live for a human caller, frozen for an agent caller.",
    ),
    max_display: str = typer.Option("normal", "--max-display"),
    include_subagents: bool = typer.Option(True, "--include-subagents/--no-subagents"),
    include_inline_artifacts: bool = typer.Option(True, "--include-inline-artifacts/--no-inline-artifacts",
                                                 help="Include root inline pages, assets, and saved data as read-only exports."),
    title: str = typer.Option(None, "--title", help="Public title shown to viewers (default: the session title). Ignored with --no-title."),
    show_title: bool = typer.Option(True, "--show-title/--no-title", help="Show a title to viewers; --no-title shows a generic label instead."),
    timeout: int = typer.Option(30, "--timeout"),
) -> None:
    """Create a public read-only link to a session transcript."""
    from twicc.cli._session_keywords import (
        SELF_PARENT_KEYWORDS,
        resolve_session_keyword,
    )

    session_id = resolve_session_keyword(
        session_id, param_name="SESSION_ID", allowed=SELF_PARENT_KEYWORDS,
    )
    from twicc.cli.share_mutation import run_create_session
    run_create_session(
        session_id=session_id, label=label, password=password, expires_at=expires,
        mode=None if live is None else ("live" if live else "snapshot"),
        options={"max_display_mode": max_display, "include_subagents": include_subagents,
                 "include_inline_artifacts": include_inline_artifacts,
                 "show_title": show_title, "display_title": (title or "") if show_title else ""},
        timeout=timeout,
    )


@share_create_app.command(name="artifact")
def _share_create_artifact(
    bookmark_id: int = typer.Argument(...),
    label: str = typer.Option("", "--label"),
    password: str = typer.Option(None, "--password"),
    expires: str = typer.Option(None, "--expires"),
    title: str = typer.Option(None, "--title", help="Public title shown to viewers (default: the bookmark name). Ignored with --no-title."),
    show_title: bool = typer.Option(True, "--show-title/--no-title", help="Show a title to viewers; --no-title shows a generic label instead."),
    timeout: int = typer.Option(30, "--timeout"),
) -> None:
    """Create a public read-only link to a bookmarked artifact."""
    from twicc.cli.share_mutation import run_create_artifact
    run_create_artifact(
        bookmark_id=bookmark_id, label=label, password=password, expires_at=expires,
        options={"show_title": show_title, "display_title": (title or "") if show_title else ""},
        timeout=timeout,
    )


@share_app.command(name="revoke")
def _share_revoke(share_id: str = typer.Argument(...), timeout: int = typer.Option(30)) -> None:
    """Revoke a share link: viewers lose access. Reversible with unrevoke."""
    from twicc.cli.share_mutation import run_simple
    run_simple(share_id=share_id, kind="share:revoke", success="updated", timeout=timeout)


@share_app.command(name="unrevoke")
def _share_unrevoke(share_id: str = typer.Argument(...), timeout: int = typer.Option(30)) -> None:
    """Restore a revoked share link."""
    from twicc.cli.share_mutation import run_simple
    run_simple(share_id=share_id, kind="share:unrevoke", success="updated", timeout=timeout)


@share_app.command(name="delete")
def _share_delete(share_id: str = typer.Argument(...), timeout: int = typer.Option(30)) -> None:
    """Delete a share link (and its snapshot, if any). Not reversible."""
    from twicc.cli.share_mutation import run_simple
    run_simple(share_id=share_id, kind="share:delete", success="deleted", timeout=timeout)


@share_app.command(name="propagate")
def _share_propagate(share_id: str = typer.Argument(...), timeout: int = typer.Option(30)) -> None:
    """Refresh a frozen share to the newest content: a snapshot session share or an artifact share."""
    from twicc.cli.share_mutation import run_simple
    run_simple(share_id=share_id, kind="share:propagate", success="updated", timeout=timeout)


@share_app.command(name="update")
def _share_update(
    share_id: str = typer.Argument(...),
    label: str = typer.Option(None, "--label"),
    password: str = typer.Option(None, "--password"),
    expires: str = typer.Option(None, "--expires"),
    timeout: int = typer.Option(30),
) -> None:
    """Update a share link's label, password, or expiry."""
    from twicc.cli.share_mutation import run_update
    fields = {}
    if label is not None:
        fields["label"] = label
    if password is not None:
        fields["password"] = password
    if expires is not None:
        fields["expires_at"] = expires or None
    run_update(share_id=share_id, fields=fields, timeout=timeout)


@app.command()
def usage() -> None:
    """Show the latest usage quota snapshot as JSON."""
    from twicc.cli.usage import main as usage_main

    usage_main()


@app.command(help="Show the spawned-session tree containing a session as JSON.")
def topology(
    session_id: str = typer.Argument(
        help=(
            "Session ID to anchor the topology, or 'self' from inside an "
            "agent session."
        ),
    ),
    processes: bool = typer.Option(
        True,
        "--processes/--no-processes",
        help=(
            "Include compact live process state when a TwiCC backend is running. "
            "If no backend is running, topology is still returned with process "
            "data marked unavailable."
        ),
    ),
    slim: bool = typer.Option(False, "--slim", hidden=True),
    full: bool = typer.Option(False, "--full", help=TOPOLOGY_FULL_HELP),
    annotation: list[str] = typer.Option(
        [],
        "--annotation",
        help=(
            "Filter sessions by annotation. Repeatable, AND-combined. "
            "Operators: KEY=VALUE, KEY!=VALUE, KEY:exists, KEY:not-exists, "
            "KEY:in:V1,V2. KEY is a dotted path. Values are typed "
            "(true/false/null/int/float/string), same rules as "
            "create-session --annotation. See twicc-sessions skill for details."
        ),
    ),
    siblings: bool = typer.Option(
        False,
        "--siblings",
        help=(
            "Mark the anchor session's siblings (the other sessions spawned by "
            "its parent, anchor excluded) with a `matches_siblings` flag on "
            "every node. The full tree is preserved — this annotates, it does "
            "not prune. Combinable with --annotation."
        ),
    ),
) -> None:
    """Show the spawned-session tree containing a session as JSON."""

    from twicc.cli.topology import main as topology_main

    topology_main(
        session_id,
        include_processes=processes,
        full=full,
        annotation=annotation,
        siblings=siblings,
    )


@app.command()
def status() -> None:
    """Report the live TwiCC backend's status as JSON (exit 0 only when running)."""
    from twicc.cli.status import main as status_main

    status_main()


@app.command(
    context_settings={"allow_extra_args": True, "allow_interspersed_args": False, "ignore_unknown_options": True, "help_option_names": []},
)
def claude(ctx: typer.Context) -> None:
    """Run the Claude Code CLI bundled with claude-agent-sdk."""
    from twicc.cli.claude import main as claude_main

    claude_main(ctx.args)


@app.command(
    context_settings={"allow_extra_args": True, "allow_interspersed_args": False, "ignore_unknown_options": True, "help_option_names": []},
)
def codex(ctx: typer.Context) -> None:
    """Run the Codex CLI bundled with codex-app-server."""
    from twicc.cli.codex import main as codex_main

    codex_main(ctx.args)


@app.command()
def timeline(
    project: str = typer.Option(None, "--project", help="Project ID or path; includes its own worktrees."),
    workspace: str = typer.Option(None, "--workspace", help="Workspace ID; includes members and their worktrees."),
    session: str = typer.Option(None, "--session", help="Only this session's events; ID, self or parent."),
    provider: str = typer.Option(None, "--provider", help="Filter by the session's current provider."),
    annotation: list[str] = typer.Option(
        [], "--annotation", help="Current session annotation filter; repeatable and AND-combined, as in sessions.",
    ),
    spawned_by: str = typer.Option(None, "--spawned-by", help="Direct children of ID, self or parent."),
    spawn_tree: str = typer.Option(None, "--spawn-tree", help="Whole spawn tree containing ID or self, root included."),
    descendants: str = typer.Option(None, "--descendants", help="Proper descendants of ID, self or parent."),
    siblings: str = typer.Option(None, "--siblings", help="Other children of the target's spawner; ID or self."),
    state: list[str] = typer.Option(
        [], "--state", help="Current process state; repeatable and OR-combined, as in sessions.",
    ),
    active: bool = typer.Option(False, "--active", help="Sessions with any current live process, including user_turn."),
    include_hidden: bool = typer.Option(
        False, "--include-hidden", help="Include hidden sessions; filiation filters already include them, as in sessions.",
    ),
    only_hidden: bool = typer.Option(False, "--only-hidden", help="Only hidden sessions; conflicts with --include-hidden."),
    include_archived: bool = typer.Option(
        False, "--include-archived", help="Compatibility flag: archived sessions are already included by default.",
    ),
    limit: int = typer.Option(None, "--limit", help="Maximum events per page (default: 20; range: 1–100)."),
    before: str = typer.Option(None, "--before", help="Previous next_cursor value; keep the same filters for older pages."),
    after_id: int = typer.Option(None, "--after-id", help="Read new inserts in ID order after this exclusive cursor."),
    full: bool = typer.Option(False, "--full", help=FULL_HELP),
) -> None:
    """Read recorded timeline events, newest first, with cursor pagination.

    Choose one scope: all projects (default), --project, --workspace or --session.
    Session filters use current metadata. Hidden sessions are excluded unless
    filiation filters or visibility flags include them. Archived sessions are included.
    Returns items, pagination (limit, has_more, next_cursor), sessions and projects.
    Sessions use the sessions command's format: reduced by default, complete with --full.
    Projects are fully serialized. Workspace scope also returns the complete workspace.
    """
    from twicc.cli.timeline import main as timeline_main

    timeline_main(
        project=derive_project_id(project)[0] if project is not None else None,
        workspace=workspace, session=session, provider=provider, annotation=annotation,
        spawned_by=spawned_by, spawn_tree=spawn_tree, descendants=descendants, siblings=siblings,
        state=state, active=active, include_hidden=include_hidden, only_hidden=only_hidden,
        include_archived=include_archived, limit=limit, before=before, after_id=after_id, full=full,
    )


@app.command(help="Query the TwiCC search index using raw Tantivy query syntax.")
def search(
    query: str = typer.Argument(help="Tantivy query string (e.g. 'websocket', 'body:websocket AND from_role:user')"),
    project: str = typer.Option(
        None,
        help=(
            "Scope the search to a project: either a project ID (with or "
            "without leading dash) or a directory path (absolute or relative). "
            "A normal project also includes its git worktrees' sessions; a "
            "worktree project is scoped to its own only. Mutually exclusive "
            "with --workspace."
        ),
    ),
    workspace: str = typer.Option(
        None,
        "--workspace",
        help=(
            "Scope the search to all projects in the given workspace, each "
            "member's git worktrees included. Mutually exclusive with --project."
        ),
    ),
    limit: int = typer.Option(None, help=limit_help("session groups")),
    offset: int = typer.Option(0, help="Skip first N session groups."),
    paginated: bool = typer.Option(False, "--paginated", hidden=True),
    include_hidden: bool = typer.Option(False, "--include-hidden", help="Include hidden sessions in search results."),
    only_hidden: bool = typer.Option(False, "--only-hidden", help="Search ONLY hidden sessions (mutually exclusive with --include-hidden)."),
    spawned_by: str = typer.Option(
        None,
        "--spawned-by",
        help=(
            "Filter to sessions spawned by the given session_id, 'self' for the "
            "current session, or 'parent' for the session that spawned the current "
            "one (= my siblings, myself included). Implies --include-hidden by "
            "default: a filiation query matches every spawned child whatever its "
            "visibility. Mutually exclusive with --spawn-tree."
        ),
    ),
    spawn_tree: str = typer.Option(
        None,
        "--spawn-tree",
        help=(
            "Filter to every session in the spawn tree that contains the given "
            "session_id — any id in the tree works (root, middle, or leaf): the "
            "CLI looks it up and resolves to the tree it belongs to. Use 'self' "
            "for the tree containing the current session. Mutually exclusive "
            "with --spawned-by and --descendants. Implies --include-hidden by "
            "default."
        ),
    ),
    descendants: str = typer.Option(
        None,
        "--descendants",
        help=(
            "Filter to hits in the proper descendants of the given session_id "
            "(every session transitively spawned by it, at any depth, target "
            "excluded), 'self' for the descendants of the current session, or "
            "'parent' for the descendants of the current session's spawner (= my "
            "siblings, their subtrees, and my own subtree). Mutually exclusive "
            "with --spawned-by, --spawn-tree and --siblings. Implies --include-hidden "
            "by default."
        ),
    ),
    siblings: str = typer.Option(
        None,
        "--siblings",
        help=(
            "Filter to hits in the siblings of the given session_id — the other "
            "sessions spawned by the same parent — or 'self' for the current "
            "session's siblings. The target itself is always excluded (use "
            "--spawned-by parent to include yourself). 'parent' is not supported. "
            "Mutually exclusive with --spawned-by, --spawn-tree and --descendants. "
            "Implies --include-hidden by default."
        ),
    ),
    annotation: list[str] = typer.Option(
        [],
        "--annotation",
        help=(
            "Filter sessions by annotation. Repeatable, AND-combined. "
            "Operators: KEY=VALUE, KEY!=VALUE, KEY:exists, KEY:not-exists, "
            "KEY:in:V1,V2. KEY is a dotted path. Values are typed "
            "(true/false/null/int/float/string), same rules as "
            "create-session --annotation. See twicc-sessions skill for details."
        ),
    ),
) -> None:
    """Query the TwiCC search index using raw Tantivy query syntax."""
    if include_hidden and only_hidden:
        emit_error("Error: --include-hidden and --only-hidden are mutually exclusive.", code=2)

    if sum(x is not None for x in (spawned_by, spawn_tree, descendants, siblings)) > 1:
        emit_error(
            "Error: --spawned-by, --spawn-tree, --descendants and --siblings are mutually exclusive.",
            code=2,
        )

    if project is not None and workspace is not None:
        # Same redundant-or-empty intersection as ``twicc sessions``: scoping to
        # a project and a workspace at once never yields a useful different set.
        emit_error("Error: --project and --workspace are mutually exclusive.", code=2)

    from twicc.cli.search import main as search_main

    search_main(
        query,
        limit=limit,
        offset=offset,
        include_hidden=include_hidden,
        only_hidden=only_hidden,
        spawned_by=spawned_by,
        spawn_tree=spawn_tree,
        descendants=descendants,
        siblings=siblings,
        project=derive_project_id(project)[0] if project is not None else None,
        workspace=workspace,
        annotation=annotation,
    )


# ``create-session`` is registered directly from its module: the function
# already declares all its Typer options and performs lazy Django setup
# inside its body, so importing it here is cheap (no Django bootstrap).
from twicc.cli.create_session.command import create_session_cmd  # noqa: E402
app.command(name="create-session")(create_session_cmd)


# ``send-message`` follows the same pattern: lazy Django setup inside the
# function body keeps ``--help`` fast.
from twicc.cli.send_message.command import send_message_cmd  # noqa: E402
app.command(name="send-message")(send_message_cmd)


# ``send-messages`` is the batch sibling: same message to several sessions,
# selected with the same model as ``update-sessions``.
from twicc.cli.send_messages import send_messages_cmd  # noqa: E402
app.command(name="send-messages")(send_messages_cmd)


# ``update-session`` is a Typer sub-app: ``twicc update-session <ID>
# <subcommand>`` (only ``settings`` for now; ``title``, ``archive``,
# ``pin``, ``stop`` will plug into the same sub-app later).
from twicc.cli.update_session.command import update_session_app  # noqa: E402
app.add_typer(update_session_app)


# ``update-sessions`` is the batch sibling: ``twicc update-sessions <subcommand>
# [SESSION_ID...] [--spawned-by ...] [--descendants ...]`` applies the same
# update to every resolved session at once.
from twicc.cli.update_sessions.command import update_sessions_app  # noqa: E402
app.add_typer(update_sessions_app)


# ``password`` is a Typer sub-app (set/clear/status). The module is lightweight
# (no Django setup) so importing it at module load is cheap.
from twicc.cli.password import app as password_app  # noqa: E402
app.add_typer(password_app)


# ``token`` manages RPC API tokens. Local/human only — never exposed via
# ``/rpc/`` (chicken-and-egg). Lightweight module, cheap to import at load.
from twicc.cli.token import app as token_app  # noqa: E402
app.add_typer(token_app)


# ``whoami`` resolves the TwiCC session owning the calling process via PID
# ancestry. The function performs lazy Django setup inside its body.
from twicc.cli.whoami import whoami_cmd  # noqa: E402
app.command("whoami", help=WHOAMI_HELP)(whoami_cmd)


# ``create-workspace`` / ``update-workspace`` / ``delete-workspace`` write
# to ``workspaces.json`` through the drop-request protocol. The functions
# declare all their Typer options inline and perform lazy Django setup
# inside their body, so importing them here stays cheap.
from twicc.cli.create_workspace import create_workspace_cmd  # noqa: E402
app.command(name="create-workspace")(create_workspace_cmd)

from twicc.cli.update_workspace import update_workspace_cmd  # noqa: E402
app.command(name="update-workspace")(update_workspace_cmd)

from twicc.cli.delete_workspace import delete_workspace_cmd  # noqa: E402
app.command(name="delete-workspace")(delete_workspace_cmd)


# ``create-project`` / ``update-project`` write to the ``Project`` table
# through the drop-request protocol. No ``delete-project`` by design —
# a Project row is bound to its sessions; projects are archived,
# never deleted.
from twicc.cli.create_project import create_project_cmd  # noqa: E402
app.command(name="create-project")(create_project_cmd)

# ``update-project`` is a Typer group: the flat field patch lives on the
# callback (``twicc update-project <PROJECT> --name X`` keeps working) and
# ``settings`` is a sub-command (``twicc update-project <PROJECT> settings
# --provider P ...``) for the per-provider agent-settings defaults.
from twicc.cli.update_project.command import update_project_app  # noqa: E402
app.add_typer(update_project_app)


# ``settings`` is a Typer group: the bare callback prints the full synced
# settings JSON, and ``get`` retrieves a single key. Both are offline reads
# with lazy Django setup inside their bodies, so importing here is cheap.
from twicc.cli.settings.command import settings_app  # noqa: E402
app.add_typer(settings_app)


# Peer messaging agent surface (design 2026-07-24): read-only ``peers`` /
# ``peer-message`` plus the write ``peer-send`` (drop-request kind
# ``peer:send``). Relationship management (add/verify/accept/revoke) is
# deliberately NOT on the CLI — human-only, web UI REST only.
from twicc.cli.peers import peers_cmd  # noqa: E402
app.command(
    name="peers",
    help=(
        "List peer instances approved for cross-instance messaging.\n\n"
        "Peers are other TwiCC instances the user has paired with (friend-request "
        "flow, managed in the web UI only). Use this to resolve a peer's id or "
        "exact name before ``twicc peer-send``. Output includes ``active`` peers "
        "(messageable) and ``broken`` ones (revoked/unreachable — listed so a "
        "failing send can be explained instead of \"peer unknown\")."
    ),
)(peers_cmd)

from twicc.cli.peer_message import peer_message_cmd  # noqa: E402
app.command(name="peer-message")(peer_message_cmd)

from twicc.cli.peer_send import peer_send_cmd  # noqa: E402
app.command(name="peer-send")(peer_send_cmd)


# ``info`` is a single read-only command taking zero or more positional
# section names (presets, commands, models, agent-settings). The command
# performs lazy Django setup inside its body, so importing it here stays
# cheap.
from twicc.cli.info.command import info_cmd  # noqa: E402
app.command(name="info")(info_cmd)


# --- Advertise remote forwarding in each forwardable command's --help --------
# ``--remote`` / ``--remote-token`` are global *leading* flags resolved in
# ``main()`` before Typer ever runs (see ``_remote.parse_remote_invocation``), so
# they cannot be declared as real per-command options. Instead we attach an
# epilog note to every command the forwarder accepts — that is, everything except
# the local-only commands — so ``twicc <command> --help`` advertises the
# capability without polluting the root ``twicc --help``.
#
# Done as a one-shot post-registration sweep rather than an ``epilog=`` on each of
# the ~40 registrations: it keeps the wording in one place, lets new commands
# inherit the note automatically, and reuses the very gate the forwarder itself
# uses (``LOCAL_ONLY_COMMANDS``). The two stay in lockstep — every non-local-only
# command is exactly the set of routes in the RPC registry.
from typer.main import get_command_name  # noqa: E402

from twicc.cli._local_only import LOCAL_ONLY_COMMANDS  # noqa: E402

_REMOTE_EPILOG = (
    "Remote: this command can run against a remote TwiCC over its /rpc/ API. "
    "Prefix it with --remote <url> (and optionally --remote-token <tok>); the "
    "url and token also fall back to the TWICC_REMOTE_URL / TWICC_REMOTE_TOKEN "
    "environment variables. The flags lead the command, e.g. "
    "`twicc --remote <url> <command>`."
)

# Commands that accept a file path (the prompt / --message body and --attach):
# over --remote those paths are read on the client and inlined, so they get an
# extra note about the `remote:` scheme that defers resolution to the server.
# Kept in lockstep with the inliner in _remote.py (_PROMPT_PARAM_NAMES + the
# --attach option) — the only CLI commands that read a path from disk.
_PATH_COMMANDS = frozenset({"create-session", "send-message", "send-messages"})

_REMOTE_EPILOG_WITH_PATHS = _REMOTE_EPILOG + (
    " File paths you pass (the prompt or --message body, and --attach files) are "
    "read locally over --remote; prefix an absolute path with 'remote:' to read "
    "it on the remote server instead, e.g. --attach remote:/abs/file."
)


def _registered_command_name(info) -> str | None:
    """Resolve a registered command's CLI name (Typer derives it from the callback when unset)."""
    if info.name:
        return info.name
    if info.callback is not None:
        return get_command_name(info.callback.__name__)
    return None


def _advertise_remote_in_help() -> None:
    """Stamp the remote epilog onto every forwardable command and sub-typer."""
    for info in app.registered_commands:
        name = _registered_command_name(info)
        if name in LOCAL_ONLY_COMMANDS:
            continue
        info.epilog = _REMOTE_EPILOG_WITH_PATHS if name in _PATH_COMMANDS else _REMOTE_EPILOG
    for group in app.registered_groups:
        sub = group.typer_instance
        if sub.info.name in LOCAL_ONLY_COMMANDS:
            continue
        group.epilog = _REMOTE_EPILOG
        for info in sub.registered_commands:
            info.epilog = _REMOTE_EPILOG


_advertise_remote_in_help()


def main() -> None:
    """Entry point for ``pyproject.toml`` scripts and ``__main__.py``.

    Keep the common LOCAL path fast: a cheap argv pre-check avoids importing the
    ``_remote`` module (httpx, the registry, …) on every invocation. Only when a
    ``--remote`` token is actually present do we load the forwarder. A non-leading
    literal ``--remote`` in free text trips this cheap check, but ``maybe_forward``
    then returns ``None`` via its front-parse — so the local app still runs (a
    rare, harmless extra import).
    """
    import sys

    argv = sys.argv[1:]
    if any(a == "--remote" or a.startswith("--remote=") for a in argv):
        from twicc.cli._remote import maybe_forward

        code = maybe_forward(argv)
        if code is not None:
            raise SystemExit(code)

    # The ``.env`` was loaded at package import; surface what it dropped, then
    # fail fast on an unusable provider home — for EVERY local invocation
    # (server, ``twicc claude`` / ``twicc codex``, drop-request commands,
    # ``--version`` / ``--help`` included), before any Django setup or
    # traceback. A remote-forwarded command (above) must not be blocked by a
    # broken local ``.env``.
    for warning in get_env_load_warnings():
        print(f"Warning: {warning}", file=sys.stderr)
    from twicc.provider_homes import ProviderHomeConfigError, validate

    try:
        validate()
    except ProviderHomeConfigError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
    app()
