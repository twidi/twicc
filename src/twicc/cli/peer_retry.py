"""Top-level ``twicc peer-retry`` command (write, drop-request)."""

from __future__ import annotations

import typer

from twicc.cli._drop_request.help_strings import PEER_RETRY_TIMEOUT_HELP


def peer_retry_cmd(
    message_id: str = typer.Argument(
        ...,
        help="The message_id of a failed outbound message (pm_...), from peer-send or peer-message.",
    ),
    peer: str | None = typer.Option(
        None,
        "--peer",
        help="Peer id (peer_...) or exact local name; needed only when two peers hold this message id.",
    ),
    timeout: int | None = typer.Option(None, "--timeout", help=PEER_RETRY_TIMEOUT_HELP),
) -> None:
    """Send a failed outbound peer message again.

    The same message goes out again, under the same message_id: if the peer
    already stored it, it does not receive it twice. Only a message whose
    status is "failed" can be retried, and not once its attachments were
    purged. Never use peer-send to send a failed message again: that makes a
    new message, and the peer may then receive it twice.
    """
    # Lazy imports to keep --help fast (no Django setup until we need it).
    import os
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "twicc.settings")
    import django
    django.setup()

    from twicc.cli._drop_request import transport
    from twicc.cli._drop_request.discovery import ServerDownError
    from twicc.cli._drop_request.output import build_final, emit_validation_errors
    from twicc.cli._drop_request.validation import ValidationError
    from twicc.cli._output import emit_error, emit_json
    from twicc.core.models import PeerMessageStatus
    from twicc.core.services.attachments.inline import PEER_SEND_TIMEOUT_WITH_FILES
    from twicc.core.services.peer_messages import find_outbound_message
    from twicc.cli.peer_send import PEER_SEND_DEFAULT_TIMEOUT

    try:
        transport.ensure_server_available()
    except ServerDownError as e:
        emit_error(str(e), code=2)

    # Local pre-check (the watcher-side service re-checks everything, peer
    # state included, under the write lock).
    row, error = find_outbound_message(message_id, peer)
    if error is not None:
        field = "--peer" if error.field == "peer" else "MESSAGE_ID"
        emit_validation_errors([ValidationError(field, error.code, str(error.message))])
        raise typer.Exit(1)
    if row.status != PeerMessageStatus.FAILED:
        emit_validation_errors([ValidationError(
            "MESSAGE_ID", "not_failed",
            f"This message is {row.status}: only a failed message can be sent again.",
        )])
        raise typer.Exit(1)
    if row.purged_at is not None and row.attachments_meta:
        emit_validation_errors([ValidationError(
            "MESSAGE_ID", "attachments_purged",
            "The attachments of this message were removed. It cannot be sent again.",
        )])
        raise typer.Exit(1)

    if timeout is None:
        timeout = PEER_SEND_TIMEOUT_WITH_FILES if row.attachments_meta else PEER_SEND_DEFAULT_TIMEOUT

    sub = transport.submit({"message_id": row.message_id, "peer": row.peer_id}, kind="peer:retry")
    outcome = transport.wait(sub, timeout_seconds=timeout)
    sub.cleanup()

    final = build_final(outcome, request_uuid=sub.request_uuid, timeout=timeout)
    # Every outcome names the message, so the caller can check it with ``peer-message``.
    if not final.get("message_id"):
        final["message_id"] = row.message_id
    if not final.get("peer_id"):
        final["peer_id"] = row.peer_id
    emit_json(final)

    if outcome.status == "sent":
        raise typer.Exit(0)
    if outcome.status == "rejected":
        raise typer.Exit(3)
    if outcome.status == "failed":
        raise typer.Exit(4)
    raise typer.Exit(5)  # timeout
