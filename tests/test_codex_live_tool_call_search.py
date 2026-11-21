"""Live Codex tool links: the remap hook's tool call search serves the link's own search."""

import orjson
import pytest

from tests.test_codex_code_mode import (  # noqa: F401 (fixture)
    _create_items, _function_call_line, _function_output_line, _run_batch_compute, codex_session,
)
from twicc.core.models import HistoryFactKind, SessionItem, ToolResultLink
from twicc.providers import compute_base
from twicc.providers.codex import compute as codex_compute
from twicc.providers.codex.compute import CodexSessionCompute, get_compute


@pytest.fixture
def tool_call_searches(monkeypatch):
    """The tool call ids searched, by the remap hook and by the link: ``(id, below line)``."""
    searched = []
    for module in (compute_base, codex_compute):
        original = module.iter_resolver_items

        def counted(session_id, kind, key=None, *args, _original=original, **kwargs):
            if kind == HistoryFactKind.TOOL_CALL:
                searched.append((key, kwargs.get("before_line")))
            return _original(session_id, kind, key, *args, **kwargs)

        monkeypatch.setattr(module, "iter_resolver_items", counted)
    return searched


def _link_live(session, line_num, line):
    item = SessionItem.objects.create(session=session, line_num=line_num, content=line)
    item = SessionItem.objects.get(pk=item.pk)
    return get_compute().create_tool_result_link_live(session.id, item, orjson.loads(line))


def _links(session):
    return list(ToolResultLink.objects.filter(session=session).values_list(
        "tool_use_line_num", "tool_result_line_num", "tool_use_id", "tool_name"))


def test_a_result_searches_its_call_once(codex_session, tool_call_searches):
    _create_items(codex_session, [_function_call_line("call_ls", "exec_command", {"cmd": "ls"})])
    _run_batch_compute(codex_session)
    tool_call_searches.clear()
    update = _link_live(codex_session, 2, _function_output_line("call_ls", "Process exited with code 0\nOutput:\nx"))
    assert update is not None and update.tool_use_id == "call_ls"
    assert _links(codex_session) == [(1, 2, "call_ls", "exec_command")]
    assert tool_call_searches == [("call_ls", 2)]


def test_a_result_without_its_call_links_nothing_after_one_search(codex_session, tool_call_searches):
    _create_items(codex_session, [_function_call_line("call_other", "exec_command", {"cmd": "ls"})])
    _run_batch_compute(codex_session)
    tool_call_searches.clear()
    assert _link_live(codex_session, 2, _function_output_line("call_missing", "x")) is None
    assert _links(codex_session) == []
    assert tool_call_searches == [("call_missing", 2)]


@pytest.mark.parametrize("shared", [True, False])
def test_an_ignored_newer_call_leaves_the_link_to_the_older_one(codex_session, monkeypatch, tool_call_searches, shared):
    # ``wait_agent`` is a call the remap hook finds but a link never pairs with: the link's
    # search goes on below it. ``shared=False`` runs the plain search, the reference result.
    if not shared:
        monkeypatch.setattr(CodexSessionCompute, "tool_call_candidates_live",
                            compute_base.BaseSessionCompute.tool_call_candidates_live)
    _create_items(codex_session, [
        _function_call_line("call_reused", "exec_command", {"cmd": "ls"}),
        _function_call_line("call_reused", "wait_agent", {"targets": ["a"]}),
    ])
    _run_batch_compute(codex_session)
    tool_call_searches.clear()
    _link_live(codex_session, 3, _function_output_line("call_reused", "Process exited with code 0\nOutput:\n"))
    assert _links(codex_session) == [(1, 3, "call_reused", "exec_command")]
    if shared:
        # The link's search resumes below the call the remap hook found, never above it.
        assert tool_call_searches == [("call_reused", 3), ("call_reused", 2)]


def test_the_shared_search_lives_for_one_link_only(codex_session):
    _create_items(codex_session, [_function_call_line("call_ls", "exec_command", {"cmd": "ls"})])
    _run_batch_compute(codex_session)
    _link_live(codex_session, 2, _function_output_line("call_ls", "x"))
    assert codex_compute._live_found_tool_calls.get() is None
