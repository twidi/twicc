"""``twicc update-session <ID> cancel-auto-resume`` sub-command.

Cancels the session's auto-resume series: after a provider error (rate limit,
quota, outage), TwiCC resumes the session on its own at a later time. This
command stops that. The result says whether a series existed (``cancelled``).
Design: docs/plans/2026-12-02-provider-error-auto-resume-design.md, §4.7.
"""

from __future__ import annotations

import typer


def update_cancel_auto_resume_cmd(
    ctx: typer.Context,
    timeout: int = typer.Option(
        30,
        "--timeout",
        help=(
            "Seconds to wait for the server's final status before giving up. "
            "The request is not cancelled; the auto-resume may still be "
            "cancelled on the server side."
        ),
    ),
) -> None:
    """Cancel the pending automatic resume of this session after a provider error.

    The result carries `cancelled`: true when a series existed and is now
    cleared, false when there was nothing to cancel.
    """
    import os

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "twicc.settings")
    import django

    django.setup()

    from twicc.cli._drop_request import transport
    from twicc.cli._drop_request.discovery import ServerDownError
    from twicc.cli._drop_request.output import emit_final, emit_validation_errors
    from twicc.cli._drop_request.session_lookup import (
        SessionLookupError,
        lookup_session,
    )
    from twicc.cli._drop_request.validation import ValidationError
    from twicc.cli._output import emit_error

    try:
        transport.ensure_server_available()
    except ServerDownError as e:
        emit_error(str(e), code=2)

    try:
        resolved = lookup_session(ctx.obj)
    except SessionLookupError as e:
        emit_validation_errors([ValidationError("SESSION_ID", e.code, e.message)])
        raise typer.Exit(1)

    sub = transport.submit(
        {"session_id": resolved.session_id},
        kind="session:cancel_auto_resume",
    )
    outcome = transport.wait(sub, timeout_seconds=timeout)
    sub.cleanup()

    emit_final(outcome, request_uuid=sub.request_uuid, timeout=timeout)

    if outcome.status == "updated":
        raise typer.Exit(0)
    if outcome.status == "rejected":
        raise typer.Exit(3)
    if outcome.status == "failed":
        raise typer.Exit(4)
    raise typer.Exit(5)
