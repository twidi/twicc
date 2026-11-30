"""Capture the JSON-RPC requests a real (unstarted) Codex SDK client would send.

The SDK client is built for real, but no app-server process starts: the
transport-level ``_request_raw`` is replaced by a recorder. Everything above it
runs unchanged: params serialization (wire aliases), the SDK's client-side
runtime-version gate, and response validation.
"""

from __future__ import annotations

from typing import Any

from openai_codex.client import CodexClient


def resume_response(thread_id: str) -> dict[str, Any]:
    """Smallest ``thread/resume`` result ``ThreadResumeResponse`` accepts."""
    return {
        "approvalPolicy": "on-request",
        "approvalsReviewer": "user",
        "cwd": "/tmp",
        "model": "test-model",
        "modelProvider": "openai",
        "sandbox": {"type": "dangerFullAccess"},
        "thread": {
            "cliVersion": "0.0.1",
            "createdAt": 0,
            "cwd": "/tmp",
            "ephemeral": False,
            "id": thread_id,
            "modelProvider": "openai",
            "preview": "",
            "sessionId": thread_id,
            "source": "appServer",
            "status": {"type": "idle"},
            "turns": [],
            "updatedAt": 0,
        },
    }


def record_wire_requests(client: CodexClient, *, runtime_version: str) -> list[tuple[str, dict[str, Any]]]:
    """Make ``client`` answer ``thread/resume`` locally and record every request sent.

    ``runtime_version`` is what the app-server would report at ``initialize``;
    the SDK gates some fields (``excludeTurns``) on it before sending.
    """
    sent: list[tuple[str, dict[str, Any]]] = []

    def fake_request_raw(method: str, params: dict[str, Any] | None = None) -> Any:
        sent.append((method, dict(params or {})))
        if method != "thread/resume":
            raise AssertionError(f"unexpected request {method}")
        return resume_response(str((params or {}).get("threadId")))

    client._runtime_version = runtime_version
    client._request_raw = fake_request_raw
    return sent
