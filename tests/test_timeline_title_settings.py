from unittest.mock import AsyncMock, patch

import pytest

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, TimelineEvent
from twicc.core.services.session_update import persist_session_settings, update_session_title_from_payload
from tests.test_title_automation import env, session  # noqa: F401  (fixtures reused below)
from tests.db_write_helpers import run_with_direct_writes
from tests.timeline_helpers import kinds, mark_known

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def project():
    return Project.objects.create(id="-tl-title", directory="/tmp/tl-title")


@pytest.fixture(autouse=True)
def no_codex_rename(monkeypatch):
    """Keep a title change away from Codex: its rename starts a real app-server, for a thread that does not exist.

    The rename is the last step of a title change and its failure is ignored; the tests here read the timeline
    rows, which it does not write.
    """
    monkeypatch.setattr("twicc.providers.codex.titles.rename_thread_via_sdk", AsyncMock())


def make(project, **kw):
    return Session.objects.create(id="s1", file_path="s1.jsonl", project=project, provider="codex", **kw)


def test_user_title_update_records_source_user(project):
    make(project, title="Old")
    with patch("twicc.core.services.session_update.ensure_provider_running"):
        run_with_direct_writes(lambda: update_session_title_from_payload({"session_id": "s1", "title": "New"}))
    row = TimelineEvent.objects.get(session_id="s1")
    assert row.kind == "title.changed" and row.actor == "user"
    assert row.data == {"source": "user", "new": "New", "old": "Old"}


def test_user_title_update_with_the_same_text_records_nothing(project):
    make(project, title="Same")
    with patch("twicc.core.services.session_update.ensure_provider_running"):
        run_with_direct_writes(lambda: update_session_title_from_payload({"session_id": "s1", "title": "Same"}))
    assert kinds("s1") == []


def test_rest_title_patch_records_source_user(project):
    from django.test import RequestFactory

    from twicc.views import session_detail

    make(project, title="Old")
    request = RequestFactory().patch("/", data={"title": "New"}, content_type="application/json")
    with patch("twicc.views.ensure_provider_running"):
        response = run_with_direct_writes(lambda: session_detail(request, project.id, "s1"))
    assert response.status_code == 200
    assert TimelineEvent.objects.get(session_id="s1").data == {"source": "user", "new": "New", "old": "Old"}


def test_the_placeholder_title_records_nothing(project):
    from twicc.providers.compute_base import BaseSessionCompute

    make(project)
    mark_known("s1", project.id)
    assert BaseSessionCompute.apply_placeholder_title("s1", "First words")
    assert Session.objects.get(id="s1").title == "First words"
    assert kinds("s1") == ["session.created"]


def test_a_provider_title_on_a_null_title_records_source_auto(project):
    from twicc.providers.compute_base import BaseSessionCompute

    make(project)
    mark_known("s1", project.id)
    assert BaseSessionCompute._write_provider_title("s1", "From provider")
    assert TimelineEvent.objects.get(session_id="s1", kind="title.changed").data == {
        "source": "auto", "new": "From provider", "old": None,
    }


def test_the_title_replacing_the_placeholder_is_the_first_title(project):
    """One event, the replacing title, without the placeholder it replaces."""
    from twicc.providers.compute_base import BaseSessionCompute

    make(project)
    mark_known("s1", project.id)
    assert BaseSessionCompute.apply_placeholder_title("s1", "First words")
    assert BaseSessionCompute._write_provider_title("s1", "From provider")
    assert TimelineEvent.objects.get(session_id="s1", kind="title.changed").data == {
        "source": "agent", "new": "From provider", "old": None,
    }


def test_provider_title_overwrite_records_source_agent(project):
    from twicc.core.services.session_timeline import record_title_change
    from twicc.providers.compute_base import BaseSessionCompute

    make(project, title="Before", title_origin="user")
    mark_known("s1", project.id)
    record_title_change("s1", "Before", source="user", old=None)
    assert BaseSessionCompute._write_provider_title("s1", "From provider")
    assert TimelineEvent.objects.filter(session_id="s1", kind="title.changed").order_by("-id").first().data == {
        "source": "agent", "new": "From provider", "old": "Before",
    }


def test_settings_change_records_only_changed_bundle_fields(project):
    make(project, selected_model="sonnet", effort="medium")
    persist_session_settings("s1", {"selected_model": "opus", "effort": "medium"})
    row = TimelineEvent.objects.get(session_id="s1")
    assert row.kind == "settings.changed" and row.data == {"changes": {"selected_model": ["sonnet", "opus"]}}


def test_non_bundle_columns_are_not_recorded(project):
    make(project, selected_model="sonnet")
    persist_session_settings("s1", {"title_checked_at": None})
    assert kinds("s1") == []


def test_settings_update_without_a_bundle_change_records_nothing(project):
    make(project, selected_model="sonnet")
    persist_session_settings("s1", {"selected_model": "sonnet"})
    assert kinds("s1") == []


def test_settings_actor_and_reason_are_passed_through(project):
    make(project, selected_model="sonnet")
    persist_session_settings("s1", {"selected_model": "opus"}, actor="system", reason="model_retired")
    row = TimelineEvent.objects.get(session_id="s1")
    assert row.actor == "system" and row.reason == "model_retired"


def test_retire_job_records_a_system_settings_change(project):
    from twicc.providers import db_writer

    make(project, selected_model="old-model")
    job = db_writer._RetireSessionsJob(provider=Provider.CODEX, updates={"s1": {"selected_model": "new-model"}}, future=None)
    db_writer._apply_retire_sessions_job(job)
    row = TimelineEvent.objects.get(session_id="s1")
    assert row.actor == "system" and row.reason == "model_retired"
    assert row.data == {"changes": {"selected_model": ["old-model", "new-model"]}}


def test_set_mode_suggestion_records_a_user_settings_change_once(project):
    from twicc.providers.claude_code.ws import update_session_permission_mode

    make(project, permission_mode="default", hidden=True)  # hidden: no broadcast needed
    run_with_direct_writes(lambda: update_session_permission_mode("s1", "acceptEdits"))
    run_with_direct_writes(lambda: update_session_permission_mode("s1", "acceptEdits"))
    row = TimelineEvent.objects.get(session_id="s1")
    assert row.data == {"changes": {"permission_mode": ["default", "acceptEdits"]}}
    assert row.actor == "user" and row.reason == "set_mode"


def test_hybrid_switch_resets_claude_in_chrome_as_system(project):
    make(project, claude_in_chrome=True)
    persist_session_settings("s1", {"claude_in_chrome": False}, actor="system", reason="switch-hybrid")
    row = TimelineEvent.objects.get(session_id="s1")
    assert row.data == {"changes": {"claude_in_chrome": [True, False]}}
    assert row.actor == "system" and row.reason == "switch-hybrid"


def test_automatic_title_check_records_source_auto(env, session):  # noqa: F811
    """Uses the ``env`` / ``session`` fixtures of ``tests/test_title_automation.py``."""
    from asgiref.sync import async_to_sync

    from tests.test_title_automation import NOW
    from twicc.title_cadence import TitleCheckState

    mark_known(session.id, session.project_id)
    async_to_sync(env.module._apply_check)(
        session, TitleCheckState(7, NOW), title="New title", now=NOW, closing=False, succeeded=True)
    row = TimelineEvent.objects.get(session_id=session.id, kind="title.changed")
    # The first recorded title: the title it replaces (the placeholder) was never recorded.
    assert row.data == {"source": "auto", "new": "New title", "old": None} and row.actor == "agent"


def test_a_later_automatic_title_keeps_the_recorded_title_it_replaces(env, session):  # noqa: F811
    from asgiref.sync import async_to_sync

    from tests.test_title_automation import NOW
    from twicc.core.services.session_timeline import record_title_change
    from twicc.title_cadence import TitleCheckState

    mark_known(session.id, session.project_id)
    record_title_change(session.id, session.title, source="auto")
    async_to_sync(env.module._apply_check)(
        session, TitleCheckState(7, NOW), title="New title", now=NOW, closing=False, succeeded=True)
    row = TimelineEvent.objects.filter(session_id=session.id, kind="title.changed").order_by("-id").first()
    assert row.data == {"source": "auto", "new": "New title", "old": session.title}


def test_codex_title_import_records_auto_for_a_null_title_and_agent_otherwise(project):
    from twicc.providers.codex.titles import SyncSessionTitlesJob, _apply_sync_session_titles_job

    make(project, title=None)
    Session.objects.create(id="s2", file_path="s2.jsonl", project=project, provider="codex", title="Old")
    mark_known("s1", project.id)
    mark_known("s2", project.id)
    _apply_sync_session_titles_job(SyncSessionTitlesJob({"s1": "Imported", "s2": "Renamed"}, None))
    assert TimelineEvent.objects.get(session_id="s1", kind="title.changed").data == {
        "source": "auto", "new": "Imported", "old": None,
    }
    # "Old" was never recorded: the imported title is the first one.
    assert TimelineEvent.objects.get(session_id="s2", kind="title.changed").data == {
        "source": "agent", "new": "Renamed", "old": None,
    }


def test_pending_title_flush_records_source_user(project):
    from types import SimpleNamespace

    from twicc.agent.base_manager import BaseAgentManager

    make(project, title=None)
    manager = SimpleNamespace(
        _broadcast_session_updated=lambda sid: BaseAgentManager._broadcast_session_updated(None, sid),
    )
    run_with_direct_writes(lambda: BaseAgentManager._try_flush_pending_title(
        manager, SimpleNamespace(session_id="s1", provider="codex"), "Chosen"))
    assert TimelineEvent.objects.get(session_id="s1").data == {"source": "user", "new": "Chosen", "old": None}


def test_record_title_change_never_raises(project, monkeypatch):
    from twicc.core.services.session_timeline import record_title_change

    make(project)
    monkeypatch.setattr("twicc.core.services.session_timeline.Session.objects",
                        type("M", (), {"filter": staticmethod(lambda **k: (_ for _ in ()).throw(RuntimeError("db")))})())
    assert record_title_change("s1", "New", source="user") is None


def test_settings_write_survives_a_failing_timeline_lookup(project, monkeypatch):
    make(project, permission_mode="default")
    monkeypatch.setattr("twicc.core.services.session_update.project_id_of",
                        lambda sid: (_ for _ in ()).throw(RuntimeError("db")))
    persist_session_settings("s1", {"permission_mode": "acceptEdits"})
    assert Session.objects.get(id="s1").permission_mode == "acceptEdits"
    assert kinds("s1") == []


def test_the_hybrid_agent_records_its_chrome_withholding_as_system(project):
    from types import SimpleNamespace
    from typing import NamedTuple

    from twicc.providers.claude_code.agent.hybrid.agent import HybridClaudeAgent

    class Settings(NamedTuple):
        claude_in_chrome: bool

    make(project, claude_in_chrome=True, hidden=True)  # hidden: no broadcast
    agent = SimpleNamespace(session_id="s1", agent_settings=Settings(True))
    run_with_direct_writes(lambda: HybridClaudeAgent._withhold_chrome(agent))
    row = TimelineEvent.objects.get(session_id="s1", kind="settings.changed")
    assert row.data == {"changes": {"claude_in_chrome": [True, False]}}
    assert row.actor == "system" and row.reason == "switch-hybrid" and row.project_id == project.id
    assert agent.agent_settings.claude_in_chrome is False


def test_an_automatic_or_agent_title_of_an_unknown_session_is_not_recorded(project):
    from twicc.core.services.session_timeline import record_title_change

    make(project)
    record_title_change("s1", "Auto", source="auto")
    record_title_change("s1", "Agent", source="agent", old="Auto")
    assert kinds("s1") == []


def test_a_user_title_of_an_unknown_session_is_recorded(project):
    from twicc.core.services.session_timeline import record_title_change

    make(project)
    record_title_change("s1", "Mine", source="user", old=None)
    assert kinds("s1") == ["title.changed"]


def test_the_codex_import_records_nothing_for_an_unknown_session(project):
    from twicc.providers.codex.titles import SyncSessionTitlesJob, _apply_sync_session_titles_job

    make(project, title=None)
    _apply_sync_session_titles_job(SyncSessionTitlesJob({"s1": "Imported"}, None))
    assert Session.objects.get(id="s1").title == "Imported"
    assert kinds("s1") == []


def test_live_slice_titles_of_an_unknown_session_are_not_recorded(project):
    """The live slice (`BaseSessionCompute._sync_session_slice`) applies its titles through these two writers."""
    from twicc.providers.compute_base import BaseSessionCompute

    make(project)
    assert BaseSessionCompute.apply_placeholder_title("s1", "First words")
    assert BaseSessionCompute._write_provider_title("s1", "From provider")
    assert Session.objects.get(id="s1").title == "From provider"
    assert kinds("s1") == []


def test_the_automatic_title_task_records_nothing_for_an_unknown_session(env, session):  # noqa: F811
    """Same call as test_automatic_title_check_records_source_auto, without mark_known."""
    from asgiref.sync import async_to_sync

    from tests.test_title_automation import NOW
    from twicc.title_cadence import TitleCheckState

    async_to_sync(env.module._apply_check)(
        session, TitleCheckState(7, NOW), title="New title", now=NOW, closing=False, succeeded=True)
    assert Session.objects.get(id=session.id).title == "New title"
    assert not TimelineEvent.objects.filter(session_id=session.id, kind="title.changed").exists()


# --- A user title over the unrecorded placeholder ---------------------------------------------------------------


def test_a_user_title_over_the_unrecorded_placeholder_is_the_first_title(project):
    make(project, title="First words of the prompt", title_origin="auto")
    with patch("twicc.core.services.session_update.ensure_provider_running"):
        run_with_direct_writes(lambda: update_session_title_from_payload({"session_id": "s1", "title": "Chosen"}))
    assert TimelineEvent.objects.get(session_id="s1").data == {"source": "user", "new": "Chosen", "old": None}


def test_a_user_title_over_a_recorded_automatic_title_keeps_it(project):
    from twicc.core.services.session_timeline import record_title_change

    make(project, title="Generated", title_origin="auto")
    mark_known("s1", project.id)
    record_title_change("s1", "Generated", source="auto")
    with patch("twicc.core.services.session_update.ensure_provider_running"):
        run_with_direct_writes(lambda: update_session_title_from_payload({"session_id": "s1", "title": "Chosen"}))
    assert TimelineEvent.objects.filter(session_id="s1", kind="title.changed").order_by("-id").first().data == {
        "source": "user", "new": "Chosen", "old": "Generated",
    }


def test_a_rest_title_over_the_unrecorded_placeholder_is_the_first_title(project):
    from django.test import RequestFactory

    from twicc.views import session_detail

    make(project, title="First words of the prompt", title_origin="auto")
    request = RequestFactory().patch("/", data={"title": "Chosen"}, content_type="application/json")
    with patch("twicc.views.ensure_provider_running"):
        assert run_with_direct_writes(lambda: session_detail(request, project.id, "s1")).status_code == 200
    assert TimelineEvent.objects.get(session_id="s1").data == {"source": "user", "new": "Chosen", "old": None}


def test_a_creation_title_flushed_after_the_placeholder_is_the_first_title(project):
    """The title a parent session gives at creation lands after the placeholder of the first prompt."""
    from types import SimpleNamespace

    from twicc.agent.base_manager import BaseAgentManager

    make(project, title="First words of the prompt", title_origin="auto")
    mark_known("s1", project.id)
    manager = SimpleNamespace(
        _broadcast_session_updated=lambda sid: BaseAgentManager._broadcast_session_updated(None, sid),
    )
    run_with_direct_writes(lambda: BaseAgentManager._try_flush_pending_title(
        manager, SimpleNamespace(session_id="s1", provider="codex"), "Chosen"))
    assert TimelineEvent.objects.get(session_id="s1", kind="title.changed").data == {
        "source": "user", "new": "Chosen", "old": None,
    }
