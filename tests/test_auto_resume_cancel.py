"""Cancel and display surface of the auto-resume series after a provider error.

Design: ``docs/plans/2026-12-02-provider-error-auto-resume-design.md``, §4.7 and §4.11:
the error card's Cancel button (REST), ``update-session <ID> cancel-auto-resume`` (CLI and
its drop-request service), and the ``auto_resume`` field of the session payloads.
"""

from unittest.mock import AsyncMock

import pytest
from django.test import AsyncClient
from typer.testing import CliRunner

from tests.db_write_helpers import run_with_direct_writes
from twicc.agent import auto_resume
from twicc.cli._drop_request import output, transport, whoami
from twicc.cli._drop_request.polling import PollOutcome
from twicc.cli.update_session.command import update_session_app
from twicc.core.models import Project, Session, SessionType
from twicc.core.serializers import SESSION_LISTING_FIELDS, serialize_session, slim_session
from twicc.core.services.session_update import cancel_session_auto_resume_from_payload
from twicc.drop_requests_watcher import execute_drop_payload

SERIES = {
    "phase": "scheduled", "due_at": "2026-12-02T03:05:00+00:00", "attempt": 2,
    "first_failure_at": "2026-12-02T02:00:00+00:00", "category": "limit",
    "reason": "quota", "anchor_event_id": 42,
}


@pytest.fixture
def broadcasts(monkeypatch):
    """The sessions ``cancel_and_clear`` broadcast (no channel layer needed)."""
    sent = AsyncMock()
    monkeypatch.setattr(auto_resume, "_broadcast", sent)
    return sent


def _session(tmp_path, sid="ar-cancel", **extra):
    project, _ = Project.objects.get_or_create(id="ar-cancel-project", defaults={"directory": str(tmp_path)})
    values = {
        "id": sid, "project": project, "provider": "codex", "file_path": f"{sid}.jsonl",
        "type": SessionType.SESSION, "user_message_count": 1,
    }
    return Session.objects.create(**(values | extra))


def _column(sid="ar-cancel"):
    return Session.objects.get(pk=sid).auto_resume


# ---------------------------------------------------------------------------
# Payloads
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_serializer_and_the_reduced_projection_carry_the_series(tmp_path):
    session = _session(tmp_path, auto_resume=SERIES)
    payload = serialize_session(session)

    assert payload["auto_resume"] == SERIES
    assert "auto_resume" in SESSION_LISTING_FIELDS
    assert slim_session(payload)["auto_resume"] == SERIES
    session.auto_resume = None
    assert serialize_session(session)["auto_resume"] is None


# ---------------------------------------------------------------------------
# REST: the error card's Cancel button
# ---------------------------------------------------------------------------


def _post(session):
    return run_with_direct_writes(lambda: AsyncClient().post(
        f"/api/projects/{session.project_id}/sessions/{session.id}/auto-resume/cancel/",
    ))


@pytest.mark.django_db(transaction=True)
def test_the_cancel_endpoint_clears_an_existing_series(tmp_path, broadcasts):
    session = _session(tmp_path, auto_resume=SERIES)

    response = _post(session)

    assert response.status_code == 200
    assert response.json() == {"cancelled": True}
    assert _column() is None
    broadcasts.assert_awaited_once_with(session.id)


@pytest.mark.django_db(transaction=True)
def test_the_cancel_endpoint_without_series_reports_nothing_cancelled(tmp_path, broadcasts):
    session = _session(tmp_path)

    response = _post(session)

    assert response.status_code == 200
    assert response.json() == {"cancelled": False}
    assert _column() is None
    broadcasts.assert_not_awaited()


@pytest.mark.django_db(transaction=True)
def test_the_cancel_endpoint_drops_the_timers_of_the_series(tmp_path, broadcasts):
    session = _session(tmp_path, auto_resume=SERIES)
    service = auto_resume._service
    handle = type("Handle", (), {"cancelled": False, "cancel": lambda self: setattr(self, "cancelled", True)})()
    service.series[session.id] = SERIES
    service.timers[session.id] = handle
    try:
        _post(session)
    finally:
        service.series.pop(session.id, None)
        service.timers.pop(session.id, None)

    assert handle.cancelled is True
    assert session.id not in service.series


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("case", ["other_project", "subagent", "hidden", "unknown"])
def test_the_cancel_endpoint_answers_404_outside_the_visible_sessions_of_the_project(tmp_path, broadcasts, case):
    session = _session(tmp_path, auto_resume=SERIES)
    url_project = session.project_id
    url_session = session.id
    if case == "other_project":
        url_project = "another-project"
    elif case == "subagent":
        Session.objects.filter(pk=session.pk).update(parent_session_id=_session(tmp_path, "ar-parent").id,
                                                     type=SessionType.SUBAGENT)
    elif case == "hidden":
        Session.objects.filter(pk=session.pk).update(hidden=True)
    else:
        url_session = "nope"

    response = run_with_direct_writes(lambda: AsyncClient().post(
        f"/api/projects/{url_project}/sessions/{url_session}/auto-resume/cancel/",
    ))

    assert response.status_code == 404
    assert _column() == SERIES


@pytest.mark.django_db
def test_the_cancel_endpoint_accepts_only_post(tmp_path):
    session = _session(tmp_path, auto_resume=SERIES)

    response = run_with_direct_writes(lambda: AsyncClient().get(
        f"/api/projects/{session.project_id}/sessions/{session.id}/auto-resume/cancel/",
    ))

    assert response.status_code == 405
    assert _column() == SERIES


# ---------------------------------------------------------------------------
# Drop-request service (what the CLI and the MCP tool reach)
# ---------------------------------------------------------------------------


@pytest.fixture
def provider_running(monkeypatch):
    monkeypatch.setattr("twicc.core.services.session_update.ensure_provider_running", lambda provider: None)


@pytest.mark.django_db(transaction=True)
def test_the_service_clears_the_series_and_says_so(tmp_path, broadcasts, provider_running):
    _session(tmp_path, auto_resume=SERIES)

    status = run_with_direct_writes(
        lambda: execute_drop_payload({"session_id": "ar-cancel"}, "session:cancel_auto_resume"))

    assert status["status"] == "updated"
    assert status["cancelled"] is True
    assert status["session_id"] == "ar-cancel"
    assert _column() is None
    final = output.build_final(PollOutcome("updated", status, True), request_uuid="r", timeout=30)
    assert final["cancelled"] is True


@pytest.mark.django_db(transaction=True)
def test_the_service_without_series_succeeds_with_nothing_cancelled(tmp_path, broadcasts, provider_running):
    _session(tmp_path)

    status = run_with_direct_writes(
        lambda: execute_drop_payload({"session_id": "ar-cancel"}, "session:cancel_auto_resume"))

    assert status["status"] == "updated"
    assert status["cancelled"] is False


@pytest.mark.django_db(transaction=True)
def test_the_service_applies_the_standard_guards(tmp_path, broadcasts, provider_running):
    parent = _session(tmp_path, "ar-parent")
    _session(tmp_path, type=SessionType.SUBAGENT, parent_session=parent, auto_resume=SERIES)

    missing = run_with_direct_writes(lambda: cancel_session_auto_resume_from_payload({}))
    unknown = run_with_direct_writes(lambda: cancel_session_auto_resume_from_payload({"session_id": "nope"}))
    subagent = run_with_direct_writes(lambda: cancel_session_auto_resume_from_payload({"session_id": "ar-cancel"}))

    assert (missing.success, missing.errors[0].code) == (False, "missing")
    assert (unknown.success, unknown.errors[0].code) == (False, "session_not_found")
    assert (subagent.success, subagent.errors[0].code) == (False, "is_subagent")
    assert _column() == SERIES


def test_other_results_do_not_grow_a_cancelled_key():
    final = output.build_final(PollOutcome("updated", {"session_id": "s"}, True), request_uuid="r", timeout=30)

    assert "cancelled" not in final


# ---------------------------------------------------------------------------
# CLI: ``update-session <ID> cancel-auto-resume``
# ---------------------------------------------------------------------------


@pytest.fixture
def submitted(monkeypatch, tmp_path):
    """The submitted ``(kind, payload)`` pairs; the server answers ``cancelled: true``."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("TWICC_DATA_DIR", str(data_dir))
    calls: list = []

    class _Submission:
        request_uuid = "req-0"

        def __init__(self, payload):
            self.session_id = payload["session_id"]

        def outcome(self):
            return PollOutcome("updated", {
                "session_id": self.session_id, "provider": "codex",
                "project_id": "ar-cancel-project", "cancelled": True,
            }, True)

        def cleanup(self):
            pass

    def submit(payload, *, kind):
        calls.append((kind, payload))
        return _Submission(payload)

    monkeypatch.setattr(transport, "ensure_server_available", lambda: None)
    monkeypatch.setattr(transport, "submit", submit)
    monkeypatch.setattr(transport, "wait", lambda sub, timeout_seconds: sub.outcome())
    monkeypatch.setattr(whoami, "resolve_current_session", lambda: None)
    return calls


@pytest.mark.django_db
def test_the_cli_submits_the_cancel_and_prints_the_outcome(tmp_path, submitted):
    _session(tmp_path, auto_resume=SERIES)

    result = CliRunner().invoke(update_session_app, ["ar-cancel", "cancel-auto-resume"])

    assert result.exit_code == 0, result.output
    assert submitted == [("session:cancel_auto_resume", {"session_id": "ar-cancel"})]
    assert '"cancelled": true' in result.output


@pytest.mark.django_db
def test_the_cli_refuses_a_subagent_locally(tmp_path, submitted):
    parent = _session(tmp_path, "ar-parent")
    _session(tmp_path, type=SessionType.SUBAGENT, parent_session=parent)

    result = CliRunner().invoke(update_session_app, ["ar-cancel", "cancel-auto-resume"])

    assert result.exit_code == 1
    assert "is_subagent" in result.output
    assert submitted == []


def test_the_mcp_tool_exists():
    from twicc.mcp.tools import tools_by_name

    assert "update_session_cancel_auto_resume" in tools_by_name()
