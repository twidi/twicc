"""Top-level ``twicc create-session`` command (stub)."""

from __future__ import annotations

import typer

from twicc.cli._drop_request.help_context import load_help_context
from twicc.cli._drop_request.help_strings import (
    ATTACH_HELP,
    EFFORT_ALIAS_HINT,
    NO_EXPAND_HELP,
    PERMISSION_ALIAS_HINT,
    PERMISSION_UNTRUSTED_HINT,
    PROMPT_INCLUDE_HINT,
    context_max_help,
    default_suffix,
    model_help,
    preset_help,
    provider_help,
)
from twicc.cli._wait_reply import WAIT_BACKGROUND_HELP

# Default ceiling for ``--wait-reply``. 300 s is the limit MCP callers are
# asked to respect, so the default is safe there without anyone opting in.
DEFAULT_WAIT_TIMEOUT_SECONDS = 300.0

# Load the user's current providers + presets at module import time so the
# Typer ``help=`` strings can mention them. Cheap (~30 ms, pure file I/O,
# no Django) and degrades to "no extra info" on missing / malformed files.
_HELP_CTX = load_help_context()


def create_session_cmd(
    prompt: str = typer.Argument(
        ...,
        help=(
            "Prompt text, or path to a file whose content is the prompt. Over "
            "--remote the file is read locally; prefix an absolute path with "
            "'remote:' to read it on the remote server instead."
        ) + PROMPT_INCLUDE_HINT,
    ),
    no_expand: bool = typer.Option(
        False,
        "--no-expand",
        help=NO_EXPAND_HELP,
    ),
    project: str | None = typer.Option(
        None,
        "--project",
        help=(
            "Project id (with or without leading dash) or directory path "
            "(absolute or relative). New directories are auto-resolved to "
            "their canonical project id via realpath. Defaults to the current "
            "working directory."
        ),
    ),
    projectless: bool = typer.Option(
        False,
        "--projectless",
        help=(
            "Create the session without a project, in a NEW session folder "
            "under the projectless root. Cannot be combined with --project, "
            "--worktree-branch or --worktree-path. To join an existing session "
            "folder instead, pass a path inside it as --project; the id "
            "'projectless' (or the projectless root path) joins your own "
            "folder when you are a projectless session, else creates a new one."
        ),
    ),
    worktree_branch: str | None = typer.Option(
        None,
        "--worktree-branch",
        help=(
            "Create the session in a NEW git worktree of --project on this "
            "branch (existing local branch => checked out; new => created with "
            "-b). --project is then the source repository and the session lands "
            "in the worktree, registered as its own project linked back to it. "
            "Requires --worktree-path."
        ),
    ),
    worktree_path: str | None = typer.Option(
        None,
        "--worktree-path",
        help=(
            "Absolute path of the git worktree's directory. With "
            "--worktree-branch the NEW worktree is created there (git rejects "
            "a non-empty target). WITHOUT --worktree-branch it must point to "
            "an EXISTING worktree of --project, which is adopted (registered + "
            "session opened) without creating anything."
        ),
    ),
    worktree_start_from: str | None = typer.Option(
        None,
        "--worktree-start-from",
        help=(
            "Branch/revision the new branch starts from (only when "
            "--worktree-branch does not yet exist). Defaults to the source "
            "repo's current HEAD. Ignored for an existing-branch checkout."
        ),
    ),
    provider: str | None = typer.Option(
        None,
        "--provider",
        help=provider_help(_HELP_CTX),
    ),
    preset: str | None = typer.Option(
        None,
        "--preset",
        help=preset_help(_HELP_CTX),
    ),
    model: str | None = typer.Option(
        None,
        "--model",
        help=model_help(_HELP_CTX),
    ),
    effort: str | None = typer.Option(
        None,
        "--effort",
        help=(
            "Reasoning effort. Claude Code: 'low', 'medium', 'high', 'xhigh', 'max' "
            "(xhigh/max require a capable model; otherwise silently demoted). "
            "Codex: 'low', 'medium', 'high', 'xhigh'."
            + EFFORT_ALIAS_HINT
            + default_suffix(_HELP_CTX,"effort")
        ),
    ),
    permission_mode: str | None = typer.Option(
        None,
        "--permission-mode",
        help=(
            "Tool permission policy. Claude Code: 'default', 'acceptEdits', 'plan', "
            "'dontAsk', 'bypassPermissions'. Codex: 'read_only', 'strict', 'auto', "
            "'autonomous', 'yolo'."
            + PERMISSION_ALIAS_HINT
            + PERMISSION_UNTRUSTED_HINT
            + default_suffix(_HELP_CTX,"permission_mode")
        ),
    ),
    thinking: bool | None = typer.Option(
        None,
        "--thinking/--no-thinking",
        help=(
            "Claude Code only. Enable extended thinking. Omit to keep the "
            "preset's value (or the default from settings)."
            + default_suffix(_HELP_CTX,"thinking_enabled")
        ),
    ),
    claude_in_chrome: bool | None = typer.Option(
        None,
        "--claude-in-chrome/--no-claude-in-chrome",
        help=(
            "Claude Code only. Enable the Chrome MCP integration. Omit to "
            "keep the preset's value (or the default from settings)."
            + default_suffix(_HELP_CTX,"claude_in_chrome")
        ),
    ),
    fast_mode: bool | None = typer.Option(
        None,
        "--fast-mode/--no-fast-mode",
        help=(
            "Enable fast mode on supported Claude Code or Codex models (higher token "
            "throughput and credit usage). Omit to keep the preset's value "
            "(or the default from settings)."
            + default_suffix(_HELP_CTX,"fast_mode")
        ),
    ),
    question_widget: bool | None = typer.Option(
        None,
        "--question-widget/--no-question-widget",
        help=(
            "Enable interactive question widgets. Pass --no-question-widget to "
            "force the agent to ask its questions as plain text instead of using "
            "a UI widget (useful for CLI workflows where you want to read and "
            "answer questions textually, without going through the TwiCC UI). "
            "Honored by providers that map this flag to a widget tool: Claude "
            "Code (AskUserQuestion) and Codex (request_user_input). Omit to use "
            "the default (widget enabled)."
            + default_suffix(_HELP_CTX,"question_widget")
        ),
    ),
    hidden: bool = typer.Option(
        False,
        "--hidden",
        help=(
            "Create the session as hidden — invisible from every list, "
            "search, broadcast, and counter shown to the user. Use it when "
            "you create the session for your own work (a test, a check, a "
            "throwaway task) and the user has no reason to see it. Leave it "
            "off if the user may want to follow or open the session. "
            "See also --mute-on-user-turn, to avoid bothering the user if "
            "you can't or don't want to hide the session. "
            "Requires a non-interactive permission_mode "
            "(bypassPermissions/dontAsk for Claude Code; yolo/strict for "
            "Codex) and question_widget=False."
        ),
    ),
    ephemeral: bool = typer.Option(
        False,
        "--ephemeral",
        help=(
            "Start an ephemeral run: no transcript, no session row. Requires a "
            "non-interactive permission mode. Cannot be combined with --hidden, "
            "--mute-on-user-turn, --tree-detached, --title, --annotation or "
            "--annotations-file. A permission request is approved only when the "
            "approval-timeout setting would approve it, else denied; questions "
            "are declined. With the default rules, in an untrusted folder the "
            "run cannot write files or run commands. The result is kept 1 hour "
            "in the backend memory; read it with --wait-reply or `session <id> "
            "wait-reply`. With --projectless (or the projectless value from a "
            "session that is not projectless), the run gets a new folder that "
            "TwiCC deletes when the run ends."
        ),
    ),
    mute_on_user_turn: bool = typer.Option(
        False,
        "--mute-on-user-turn",
        help=(
            "Suppress this session's finished-working toast, sound, browser "
            "notification, and Apprise user-turn event, and its unread state "
            "(unread icon, project/workspace badges, favicon). Use it when "
            "the user may look at the session but does not need to be told "
            "when it ends, for example a sub-session you wait on yourself. "
            "Questions, approvals, failures, and usage alerts remain enabled."
        ),
    ),
    tree_detached: bool = typer.Option(
        False,
        "--tree-detached",
        help=(
            "Show the new session detached from you in the sidebar tree. Matters "
            "only when the caller is itself a session. Use it when the new session "
            "has no topical link with you (you are a coordinator spawning "
            "independent work in other projects or on other subjects); leave it "
            "off when the child serves your own work (a sub-task, a bug found "
            "while working on this). Only the sidebar tree display changes; "
            "filiation, orchestration and reporting are unchanged."
        ),
    ),
    context_max: str | None = typer.Option(
        None,
        "--context-max",
        help=context_max_help(_HELP_CTX),
    ),
    title: str | None = typer.Option(
        None,
        "--title",
        help=(
            "Custom session title (max 200 characters). When omitted, the "
            "title is auto-derived from the first message."
        ),
    ),
    attach: list[str] = typer.Option([], "--attach", help=ATTACH_HELP),
    annotation: list[str] = typer.Option(
        [],
        "--annotation",
        help=(
            "Free-form session annotation as key=value (repeatable). Keys may "
            "use dotted paths; values support true, false, null, numbers, or strings."
        ),
    ),
    annotations_file: str | None = typer.Option(
        None,
        "--annotations-file",
        help="Path to a JSON object containing session annotations.",
    ),
    timeout: int = typer.Option(
        30,
        "--timeout",
        help=(
            "Seconds to wait for the server's final status before giving up. "
            "The request is not cancelled; the session may still be created on "
            "the server side."
        ),
    ),
    wait_reply: bool = typer.Option(
        False,
        "--wait-reply",
        help=(
            "Wait for confirmed logical completion after creation: initially one second "
            "without root activity, pending delivery, or assistant holds. Return the "
            "last relevant indexed answer. A pending request takes priority over "
            "intermediate text. For a later wait, prefer `session <ID> wait-reply "
            "--wait-token <TOKEN>` with the returned wait_token (--ephemeral "
            "has none: omit --wait-token). "
            "Adds a `reply` block to the result with the answer's text, "
            "its `line_num`, and an `outcome` saying what ended the wait: "
            "'replied' (the message closing the turn), 'awaiting_user_input' "
            "(a pending request that only a human can clear), "
            "'provider_error' (the turn stopped on an error: the provider "
            "refused it — quota, outage, login — or the agent process "
            "crashed), "
            "'ended' (the turn is over and nothing closed it: interruption, "
            "stop, or empty answer), 'timeout', "
            "'backend_gone' (TwiCC stopped or restarted), or 'wait_failed' "
            "(the wait itself broke; the session is unaffected). The exit code "
            "never changes: read `outcome`, not the status code."
        ),
    ),
    wait_timeout: float = typer.Option(
        # ``None`` rather than the default value: comparing against 300 would
        # make an explicit ``--wait-timeout 300`` indistinguishable from not
        # passing it, and MCP clients that echo defaults send exactly that.
        None,
        "--wait-timeout",
        help=(
            "Seconds the wait may last, whatever ends it — an answer, a "
            "pending request, a crash (default 300, the ceiling "
            "MCP callers are asked to respect). A timeout is not a failure and "
            "nothing is lost — the agent keeps working, and the result carries "
            "the cursor to resume from — `line_num` when the ending consumed a "
            "line (`replied`, `provider_error`), `since_line_num` otherwise. "
            "Raise it for a session whose "
            "first turn is long; there is no way to wait forever on purpose. "
            "For the same input after an ordinary timeout, reuse its wait_token "
            "with `session <ID> wait-reply --wait-token <TOKEN>`. "
            "To wait past a consumed or ignored answer, omit the old token and use line_num. "
            "Requires --wait-reply."
        ),
    ),
    no_reply_text: bool = typer.Option(
        False,
        "--no-reply-text",
        help=(
            "With --wait-reply, report that the answer arrived without "
            "returning its text — `line_num` is still there to fetch it. Use "
            "it when you only need the go-ahead and not the payload in your "
            "context. Requires --wait-reply."
        ),
    ),
    wait_background: bool = typer.Option(
        False,
        "--wait-background",
        help=WAIT_BACKGROUND_HELP + " Requires --wait-reply.",
    ),
) -> None:
    """Create a new session.

    All options are optional — only the PROMPT argument is required. With no
    flags, the command uses the default provider from settings, falls back
    to the current directory as the project, and lets the defaults from
    settings drive model / effort / permission mode / etc.

    Asynchronous by default: a "created" status only means the session was
    started and the prompt handed to the agent — not that the agent has
    finished, which can take a while. It keeps working in the background.

    Pass --wait-reply to keep going until it concludes — an answer, or a pending
    request only a human can clear — and get the answer back
    with the result, in one call. That is the way to collect a worker's
    output; to check whether it is still running, read `process.state` from
    "twicc session <SESSION_ID>" or "twicc sessions get <SESSION_ID>...".
    For a separate wait, prefer `session <ID> wait-reply --wait-token <TOKEN>`
    with the returned wait_token. Reuse it after an ordinary timeout for the same
    input. Without a token, use the returned last_line as --from-line, or line 0
    for a new session. To wait past a consumed or ignored answer, omit the old
    token and use its line_num as --from-line.
    With --wait-background, a final read during background work does not
    count.
    An --ephemeral run returns no wait_token and no last_line: read its result
    with `session <ID> wait-reply`, with no token or cursor, within 1 hour
    after the run ends.
    """
    # Lazy imports to keep --help fast (no Django setup until we need it).
    import os
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "twicc.settings")
    import django
    django.setup()

    from twicc.cli._drop_request.aliases import clamp_untrusted_permission_mode, resolve_overrides
    from twicc.cli._drop_request.annotations import parse_annotations
    from twicc.cli._drop_request import attach_sources, transport
    from twicc.cli._drop_request.bootstrap_local import load_local_bootstrap
    from twicc.cli._drop_request.discovery import ServerDownError
    from twicc.cli._drop_request.output import emit_final, emit_validation_errors
    from twicc.cli._drop_request.prompt import resolve_prompt, PromptError
    from twicc.cli._drop_request.project import ResolvedProject, resolve_project, resolve_projectless
    from twicc.cli._drop_request.presets import apply_preset_and_overrides, PresetError
    from twicc.cli._drop_request.validation import (
        ValidationError,
        validate_hidden_constraints,
        validate_provider,
        validate_settings,
    )
    from twicc.cli._output import emit_error
    from twicc.core.services.attachments.inline import INLINE_TOO_LARGE_HINT
    from twicc.projectless import PROJECTLESS_PROJECT_ID, is_projectless
    from twicc.providers.helpers import get_provider_helpers

    # Refused rather than ignored: a caller who tuned the wait and forgot to
    # ask for one would otherwise get the pre-wait behaviour back, silently.
    # Reported through the structured payload like every other local check —
    # an MCP client echoing the documented default is exactly who trips the
    # first one, and it parses `errors`, not stderr prose.
    wait_errors: list[ValidationError] = []
    if not wait_reply:
        for flag, given in (("--wait-timeout", wait_timeout is not None),
                            ("--no-reply-text", no_reply_text),
                            ("--wait-background", wait_background)):
            if given:
                wait_errors.append(ValidationError(
                    flag, "requires_wait_reply", f"{flag} requires --wait-reply.",
                ))
    if wait_timeout is not None and wait_timeout <= 0:
        wait_errors.append(ValidationError(
            "--wait-timeout", "invalid_value",
            f"--wait-timeout must be > 0 (got {wait_timeout:g}).",
        ))
    if wait_errors:
        emit_validation_errors(wait_errors)
        raise typer.Exit(1)
    if wait_timeout is None:
        wait_timeout = DEFAULT_WAIT_TIMEOUT_SECONDS

    # An agent-created ephemeral run has no session row: these options have no
    # meaning for it. Same code as the server (design 2026-12-06
    # projectless-ephemeral §4.4).
    if ephemeral:
        option_errors = [
            ValidationError(flag, "ephemeral_option_unsupported", f"--ephemeral cannot be combined with {flag}.")
            for flag, given in (
                ("--hidden", hidden), ("--mute-on-user-turn", mute_on_user_turn),
                ("--tree-detached", tree_detached), ("--title", title is not None),
                ("--annotation", bool(annotation)), ("--annotations-file", annotations_file is not None),
            ) if given
        ]
        if option_errors:
            emit_validation_errors(option_errors)
            raise typer.Exit(1)
        # Before the project checks, as on the server: the answer does not
        # depend on the project.
        if worktree_branch is not None or worktree_path is not None:
            emit_validation_errors([ValidationError(
                "--worktree-branch", "ephemeral_worktree_unsupported",
                "--ephemeral cannot be combined with --worktree-branch or --worktree-path.",
            )])
            raise typer.Exit(1)

    if projectless:
        conflicting = [flag for flag, given in (
            ("--project", project is not None), ("--worktree-branch", worktree_branch is not None),
            ("--worktree-path", worktree_path is not None),
        ) if given]
        if conflicting:
            emit_error(f"--projectless cannot be combined with {', '.join(conflicting)}.", code=2)

    try:
        transport.ensure_server_available()
    except ServerDownError as e:
        emit_error(str(e), code=2)

    bootstrap = load_local_bootstrap()

    # The calling session, via PID ancestry (or the MCP connection). It fills
    # spawned_by silently — no CLI flag exposes it, the agent never has to
    # know its own session_id — and gives the caller's session folder: a
    # projectless caller that names ``projectless`` joins its own folder.
    try:
        from twicc.cli._drop_request.whoami import resolve_current_session
        current = resolve_current_session()
    except Exception:
        current = None
    # An ephemeral run records no spawner; it still runs in the caller's folder.
    spawned_by_session_id = current.id if current is not None and not ephemeral else None
    caller_folder = (
        current.projectless_folder
        if current is not None and is_projectless(current.project_id) else None
    )

    alias_errors: list[ValidationError] = []
    try:
        text = resolve_prompt(prompt, expand=not no_expand)
        target = resolve_projectless(project, flag=projectless, caller_folder=caller_folder)
        if target is None:
            resolved_project = resolve_project(project)
        else:
            # The session folder is the session directory: the projectless
            # project row (created at boot) has none.
            resolved_project = ResolvedProject(PROJECTLESS_PROJECT_ID, None, exists=True)

        # Resolve provider: explicit flag wins; otherwise the project chain's
        # inherited default provider (worktree main repo / path ancestors —
        # same resolution the frontend applies when creating a draft), then
        # the global default from settings. If none resolves, fail fast with
        # a clear validation error.
        if provider is None:
            from twicc.project_agent_defaults import resolve_project_default_provider
            provider = resolve_project_default_provider(
                resolved_project.project_id, directory=resolved_project.directory,
            ) or bootstrap.default_provider
            if provider is None:
                emit_validation_errors(
                    [ValidationError(
                        "--provider",
                        "no_default_provider",
                        "No --provider given and no default provider set in settings.",
                    )],
                )
                raise typer.Exit(1)
        # Whether the target project is untrusted (unknown trust counts as
        # untrusted). Drives permission_mode alias resolution + the clamp, so a
        # CLI-created session in an untrusted project gets the same restricted
        # permission set the UI offers there, with a clear note on a downgrade.
        # A projectless target uses the decision of its session folder, or
        # the global initial decision for a new folder.
        if target is not None:
            from twicc.core.services.projectless_folders import default_folder_trust, folder_trusted
            untrusted_project = not (
                folder_trusted(target.folder) if target.folder is not None else default_folder_trust()
            )
        else:
            from twicc.core.services.trust import project_is_untrusted
            untrusted_project = project_is_untrusted(
                resolved_project.project_id, directory=resolved_project.directory,
            )
        overrides = {
            "selected_model": model,
            "effort": effort,
            "permission_mode": permission_mode,
            "thinking_enabled": thinking,
            "claude_in_chrome": claude_in_chrome,
            "fast_mode": fast_mode,
            # Raw string: aliases (``max``/``min``) and the literal
            # token forms are resolved + parsed per-provider just below.
            "context_max": context_max,
            "question_widget": question_widget,
        }
        # Resolve aliases (``max``/``open``/...), parse context_max, and
        # drop fields this provider doesn't support — against the resolved
        # provider, so the rest of the pipeline sees concrete literals only.
        if provider in bootstrap.providers:
            overrides, alias_errors = resolve_overrides(
                overrides, bootstrap.providers[provider], untrusted=untrusted_project,
            )
        preset_list = bootstrap.providers[provider].presets if provider in bootstrap.providers else []
        settings = apply_preset_and_overrides(
            preset, preset_list, overrides, untrusted=untrusted_project,
        )
        # Materialize the inherited defaults (project chain → global synced
        # default) onto every still-unset supported field — the CLI
        # counterpart of the frontend draft pre-fill: a new session stores a
        # concrete snapshot at creation and never follows later default
        # changes.
        if provider in bootstrap.providers:
            from twicc.project_agent_defaults import materialize_inherited_defaults

            settings = materialize_inherited_defaults(
                settings,
                project_id=resolved_project.project_id,
                directory=resolved_project.directory,
                provider=provider,
                pb=bootstrap.providers[provider],
                untrusted=untrusted_project,
            )
        if untrusted_project and provider in bootstrap.providers:
            # Creation: seed the untrusted default when no permission_mode was
            # given (frontend parity; the materialization above normally
            # leaves nothing to seed), and clamp an out-of-set value.
            settings = clamp_untrusted_permission_mode(
                settings, bootstrap.providers[provider], seed_when_absent=True,
            )
    except PromptError as e:
        emit_validation_errors([ValidationError("prompt", "invalid_prompt", str(e))])
        raise typer.Exit(1)
    except PresetError as e:
        emit_validation_errors([ValidationError("--preset", "invalid_preset", str(e))])
        raise typer.Exit(1)

    # ``resolve_project`` only raises in API mode (the relative-path guard,
    # via ``emit_error``); otherwise, when the input is an id with no matching
    # Project row and no on-disk directory backing it, it returns
    # ``directory=None``. ``create-session`` needs the directory (to seed
    # the project server-side), so reject here with the same UX as before.
    if target is None and resolved_project.directory is None:
        emit_validation_errors(
            [ValidationError(
                "--project", "invalid_project",
                f"--project: {project!r} is neither an existing directory "
                f"nor a known project_id (tried also with leading '-').",
            )],
        )
        raise typer.Exit(1)
    if ephemeral and target is None and not resolved_project.exists:
        # An ephemeral creation never registers a project. Same code as the server.
        emit_validation_errors(
            [ValidationError(
                "--project", "ephemeral_project_unregistered",
                f"--project: {resolved_project.directory!r} is not a registered project. "
                f"An ephemeral session never registers one.",
            )],
        )
        raise typer.Exit(1)

    errors: list[ValidationError] = []
    annotations, annotation_errors = parse_annotations(annotation or [], annotations_file)
    errors.extend(annotation_errors)
    provider_errors = validate_provider(provider, bootstrap)
    errors.extend(provider_errors)
    errors.extend(alias_errors)  # invalid_format from --context-max (per-provider)
    if not provider_errors:  # only validate settings if the provider is OK
        errors.extend(validate_settings(provider, settings, bootstrap))

    # --hidden auto-forces question_widget=False so the agent never lands
    # in an interactive state nobody can see. Only error when the user
    # explicitly contradicts that with --question-widget — the validator
    # below catches that case once the effective bundle is built.
    # --ephemeral follows the same rule: nobody sees an agent-created run.
    if (hidden or ephemeral) and settings.question_widget is not True:
        settings = settings._replace(question_widget=False)

    # Resolve effective settings (None → synced default, then consistency
    # demotion) for the hidden-session constraints. The back-end service redoes
    # this for the actual session creation; the duplicated call is cheap and local.
    helpers_obj = (
        get_provider_helpers(provider) if provider in bootstrap.providers else None
    )
    if helpers_obj is not None and not errors:
        effective_settings = helpers_obj.resolve_agent_settings(settings)
        effective_settings = helpers_obj.enforce_agent_settings_consistency(
            effective_settings
        )
        errors.extend(validate_hidden_constraints(
            provider, effective_settings, hidden=hidden or ephemeral,
            flag="--ephemeral" if ephemeral else "--hidden",
        ))

    sources, attach_errors = attach_sources.resolve(attach or [], hint=INLINE_TOO_LARGE_HINT)
    errors.extend(attach_errors)

    # Worktree flags: --worktree-branch turns --project into the source repo
    # and creates the session in a NEW worktree; --worktree-path alone (no
    # branch) adopts an EXISTING worktree of --project instead. A path is
    # required to create and must be absolute either way (no caller CWD to
    # resolve it against, like every other path the CLI hands the server).
    # --worktree-start-from only shapes new-branch creation. Git-level and
    # worktree-membership checks are the server's authority.
    wt_branch = (worktree_branch or "").strip()
    wt_path = (worktree_path or "").strip()
    wt_start_from = (worktree_start_from or "").strip()
    if wt_start_from and not wt_branch:
        errors.append(ValidationError(
            "--worktree-branch", "missing_worktree_branch",
            "--worktree-start-from requires --worktree-branch.",
        ))
    if wt_branch and not wt_path:
        errors.append(ValidationError(
            "--worktree-path", "missing_worktree_path",
            "--worktree-branch requires --worktree-path (absolute path of "
            "the new worktree directory).",
        ))
    if wt_path and not os.path.isabs(wt_path):
        errors.append(ValidationError(
            "--worktree-path", "invalid_worktree_path",
            "--worktree-path must be an absolute path.",
        ))

    if errors:
        emit_validation_errors(errors)
        raise typer.Exit(1)

    # Build the WS-compatible payload. ``directory`` is passed alongside
    # ``project_id`` so the server (DropRequestsWatcher → service) can
    # auto-create the Project from inside the main process — that's where
    # the WS broadcasts of ``project_added`` and ``workspaces_updated``
    # need to originate to reach connected UI clients live.
    from twicc.mcp.identity import external_caller
    if external_caller.get() is not None:
        from twicc.cli._drop_request.sender_header import prefix_sender_header
        text = prefix_sender_header(text, None, recipient_id="", recipient_spawned_by_id=None)
    payload = {
        "project_id": resolved_project.project_id,
        "provider": provider,
        "text": text,
        "title": title,
        "hidden": hidden,
        "mute_on_user_turn": mute_on_user_turn,
        "tree_detached": tree_detached,
        "spawned_by_session_id": spawned_by_session_id,
        "annotations": annotations,
        **settings._asdict(),
    }
    if ephemeral:
        payload["ephemeral"] = True
    # A projectless session runs in its session folder: no directory; the
    # folder to join, or none for a new folder (the server allocates it).
    if target is None:
        payload["directory"] = resolved_project.directory
    elif target.folder is not None:
        payload["projectless_folder"] = target.folder
    # ``project_id``/``directory`` stay the SOURCE repo; the server creates (or
    # adopts) the worktree from it and retargets the session at it. The server
    # disambiguates on the presence of ``worktree_branch``: present => create a
    # new worktree; absent with ``worktree_path`` => adopt an existing one.
    if wt_branch:
        payload["worktree_branch"] = wt_branch
        payload["worktree_path"] = wt_path
        if wt_start_from:
            payload["worktree_start_from"] = wt_start_from
    elif wt_path:
        payload["worktree_path"] = wt_path

    # Staged last, after every local check: a refused command leaves no entry behind.
    if sources:
        refs, stage_errors = attach_sources.stage(sources, bucket=attach_sources.new_request_bucket())
        if stage_errors:
            emit_validation_errors(stage_errors)
            raise typer.Exit(1)
        payload["attachments"] = attach_sources.as_payload(refs)

    sub = transport.submit(payload, kind="session:create")
    outcome = transport.wait(sub, timeout_seconds=timeout)
    sub.cleanup()

    if wait_reply and outcome.status == "created":
        # The session is brand new, so its transcript is empty and any final
        # message is ours: cursor 0, no risk of catching an earlier turn's
        # answer the way ``send-message`` would.
        from twicc.cli._output import emit_json
        from twicc.cli._drop_request.output import build_final
        from twicc.cli._wait_reply import wait_for_reply_or_degrade

        final = build_final(outcome, request_uuid=sub.request_uuid, timeout=timeout)
        if ephemeral:
            # No transcript: no cursor, no wait token. The backend keeps the result.
            final["reply"] = wait_for_reply_or_degrade(
                final.get("session_id"), timeout=wait_timeout, want_text=not no_reply_text, ephemeral=True,
            )
            emit_json(final)
            raise typer.Exit(0)
        final["reply"] = wait_for_reply_or_degrade(
            final.get("session_id"),
            since_line_num=0,
            timeout=wait_timeout,
            want_text=not no_reply_text,
            wait_background=wait_background,
            **({"wait_token": final["wait_token"]} if "wait_token" in final else {}),
        )
        emit_json(final)
        raise typer.Exit(0)

    emit_final(
        outcome,
        request_uuid=sub.request_uuid,
        timeout=timeout,
    )

    # Exit code mapping (spec §2.5)
    if outcome.status == "created":
        raise typer.Exit(0)
    if outcome.status == "rejected":
        raise typer.Exit(3)
    if outcome.status == "failed":
        raise typer.Exit(4)
    raise typer.Exit(5)  # timeout


# _materialize_inherited_defaults moved to
# twicc.project_agent_defaults.materialize_inherited_defaults (shared with the
# server-side peer-message delivery path).
