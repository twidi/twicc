"""The Codex compaction history repair: persisted state (design §6), pages, candidates, preparation (§7.1-§7.3)."""

from datetime import UTC, datetime

import orjson
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from twicc.content_maintenance_task import read_sweep_state, record_sweep_state
from twicc.core.content_storage import compaction_repair
from twicc.core.content_storage.codec import ContentIntegrityError
from twicc.core.content_storage.compaction_repair import (
    PAGE_SIZE,
    RepairCandidate,
    RepairState,
    prepare_repair,
    read_repair_state,
    repair_candidates,
    repair_session_page,
    write_repair_done,
    write_repair_hint,
)
from twicc.core.enums import ItemKind
from twicc.core.models import ContentCompressionSweep, Project, Session, SessionItem, SessionItemContent
from twicc.providers.helpers import get_provider_helpers

# ``immediate_content_transaction()`` refuses to run inside the plain ``django_db`` atomic wrapper.
pytestmark = pytest.mark.django_db(transaction=True)

NOW = datetime(2026, 11, 26, 12, 0, tzinfo=UTC)


@pytest.fixture
def sweep_row():
    return ContentCompressionSweep.objects.create(pk=1, completed_at=NOW)


def test_state_is_none_without_a_sweep_row():
    assert read_repair_state() is None


def test_hint_and_marker_round_trip(sweep_row):
    write_repair_hint("s-42", frozenset())
    assert read_repair_state() == RepairState("s-42", None)
    write_repair_done(NOW, frozenset())
    assert read_repair_state() == RepairState("s-42", NOW)


def test_record_sweep_state_keeps_the_repair_columns(sweep_row):
    write_repair_hint("s-42", frozenset())
    write_repair_done(NOW, frozenset())
    record_sweep_state(frozenset(), {}, False, frozenset())
    assert read_repair_state() == RepairState("s-42", NOW)


def test_repair_writes_keep_the_sweep_columns(sweep_row):
    before = read_sweep_state()
    write_repair_hint(None, frozenset())
    assert read_sweep_state() == before


# --- Pages, candidates and preparation (design §7.1-§7.3) ---

UNREAD = ('replacement_history', 'replacement_history_metadata', 'guardian_history')
IMAGE = 'data:image/jpeg;base64,' + 'A' * 2000


def compacted(message='summary', **extra) -> str:
    """A native Codex ``compacted`` line with its three history copies."""
    return orjson.dumps({'timestamp': '2026-11-26T12:00:00Z', 'type': 'compacted', 'payload': {
        'message': message,
        'replacement_history': [{'type': 'message', 'role': 'user', 'content': [
            {'type': 'input_image', 'image_url': IMAGE}]}],
        'replacement_history_metadata': [{'history_sequence': 1}],
        'guardian_history': [{'type': 'message', 'role': 'user', 'content': [
            {'type': 'input_image', 'image_url': IMAGE}]}],
        'window_number': 3, **extra}}).decode()


def reduced(text: str) -> str:
    return get_provider_helpers('codex').source_line(text)


def make_session(name, provider='codex'):
    project, _ = Project.objects.get_or_create(id='repair', defaults={'directory': '/repair'})
    return Session.objects.create(id=name, project=project, provider=provider, file_path=name)


def make_item(session, line, current=None, original=None, kind=ItemKind.COMPACT_SUMMARY.value):
    return SessionItem.objects.create(
        session=session, line_num=line, content='', kind=kind, current_content=current, original_content=original)


def candidate_of(item) -> RepairCandidate:
    return RepairCandidate(item.pk, item.session_id, item.current_content_id, item.original_content_id)


def assert_rewrite(rewrite, row, old_text):
    """The rewrite targets ``row``, guards on its observed digest, and holds the reduced text, plain."""
    assert rewrite.content_id == row.pk
    assert rewrite.observed_sha256 == bytes(row.sha256)
    assert rewrite.encoded.codec == 'plain' and rewrite.encoded.dictionary_id is None
    assert rewrite.encoded.payload.decode() == reduced(old_text)
    assert not set(UNREAD) & set(orjson.loads(rewrite.encoded.payload)['payload'])


def test_page_orders_codex_ids_after_the_cursor_and_ignores_other_providers(monkeypatch):
    for name in ('c3', 'c1', 'c2'):
        make_session(name)
    make_session('a0', provider='claude_code')
    make_session('c15', provider='claude_code')
    assert PAGE_SIZE == 50
    assert repair_session_page(None) == ['c1', 'c2', 'c3']
    assert repair_session_page('c1') == ['c2', 'c3']
    assert repair_session_page('c3') == []
    monkeypatch.setattr(compaction_repair, 'PAGE_SIZE', 2)
    assert repair_session_page(None) == ['c1', 'c2']


def test_candidates_read_only_compact_summary_items(content_row_factory):
    s, t = make_session('s'), make_session('t')
    row = content_row_factory(compacted(), False, session_ids=['s'])
    other = content_row_factory(compacted('other'), False, session_ids=['s'])
    late = make_item(s, 3, row, other)
    make_item(s, 2, row, kind=ItemKind.USER_MESSAGE.value)
    early = make_item(s, 1, row)
    inline = make_item(t, 1)
    with CaptureQueriesContext(connection) as queries:
        found = repair_candidates(['s', 't'])
    assert len(queries) == 2  # one seek per session
    assert found == [
        RepairCandidate(early.pk, 's', row.pk, None),
        RepairCandidate(late.pk, 's', row.pk, other.pk),
        RepairCandidate(inline.pk, 't', None, None),
    ]
    assert repair_candidates([]) == []


def test_prepare_skips_an_item_without_a_current_row():
    item = make_item(make_session('s'), 1)
    assert prepare_repair(candidate_of(item)) is None


@pytest.mark.parametrize('same_original', [False, True])
def test_prepare_skips_an_already_reduced_item_without_a_distinct_original(content_row_factory, same_original):
    row = content_row_factory(reduced(compacted()), False, session_ids=['s'])
    item = make_item(make_session('s'), 1, row, row if same_original else None)
    assert prepare_repair(candidate_of(item)) is None


@pytest.mark.parametrize('same_original', [False, True])
def test_prepare_rewrites_the_current_row_without_a_distinct_original(content_row_factory, same_original):
    text = compacted()
    row = content_row_factory(text, False, session_ids=['s'])
    item = make_item(make_session('s'), 1, row, row if same_original else None)
    plan = prepare_repair(candidate_of(item))
    assert_rewrite(plan.current, row, text)
    assert plan.item_id == item.pk and plan.session_id == 's'
    assert plan.original is None
    assert not plan.merge and not plan.empty_original
    assert plan.original_id == (row.pk if same_original else None)
    assert plan.observed_current_id == row.pk
    assert plan.observed_original_sha256 is None


def test_prepare_decodes_a_zstd_row(content_row_factory):
    text = compacted()
    row = content_row_factory(text, True, session_ids=['s'])
    assert row.codec == 'zstd'
    item = make_item(make_session('s'), 1, row)
    plan = prepare_repair(candidate_of(item))
    assert_rewrite(plan.current, row, text)


def test_prepare_raises_on_a_corrupt_row(content_row_factory):
    text = compacted()
    row = content_row_factory(text, False, session_ids=['s'])
    SessionItemContent.objects.filter(pk=row.pk).update(payload=text.replace('summary', 'Summary').encode())
    item = make_item(make_session('s'), 1, row)
    with pytest.raises(ContentIntegrityError):
        prepare_repair(candidate_of(item))


@pytest.mark.parametrize('current_reduced', [False, True])
def test_prepare_plans_a_merge_that_empties_an_original_owned_by_the_session_only(
        content_row_factory, current_reduced):
    original_text = compacted()
    # The current text reduces to the original's reduction (already reduced, or with other history copies).
    current_text = reduced(original_text) if current_reduced else compacted(guardian_history=[IMAGE])
    current = content_row_factory(current_text, False, session_ids=['s'])
    original = content_row_factory(original_text, False, session_ids=['s'])
    item = make_item(make_session('s'), 1, current, original)
    plan = prepare_repair(candidate_of(item))
    # The current rewrite is planned even when its text already is the reduction (the row becomes plain).
    assert_rewrite(plan.current, current, current_text)
    assert plan.original is None
    assert plan.merge and plan.empty_original
    assert plan.original_id == original.pk
    assert plan.observed_current_id == current.pk
    assert plan.observed_original_sha256 == bytes(original.sha256)


@pytest.mark.parametrize('slot', ['current', 'original'])
def test_prepare_keeps_a_merge_when_another_item_of_the_session_references_the_original(
        content_row_factory, slot):
    original_text = compacted()
    current_text = reduced(original_text)
    current = content_row_factory(current_text, False, session_ids=['s'])
    original = content_row_factory(original_text, False, session_ids=['s'])
    session = make_session('s')
    item = make_item(session, 1, current, original)
    other_current = content_row_factory('other', False, session_ids=['s'])
    if slot == 'current':
        make_item(session, 2, original, kind=ItemKind.USER_MESSAGE.value)
    else:
        make_item(session, 2, other_current, original, kind=ItemKind.USER_MESSAGE.value)
    plan = prepare_repair(candidate_of(item))
    assert_rewrite(plan.current, current, current_text)
    assert plan.original is None
    assert plan.merge and not plan.empty_original
    assert plan.original_id == original.pk
    assert plan.observed_current_id == current.pk


def test_prepare_rewrites_only_the_current_row_when_the_original_has_other_owners(content_row_factory):
    original_text = compacted()
    current_text = compacted(guardian_history=[IMAGE])
    current = content_row_factory(current_text, False, session_ids=['s'])
    original = content_row_factory(original_text, False, session_ids=['s', 'shared'])
    item = make_item(make_session('s'), 1, current, original)
    plan = prepare_repair(candidate_of(item))
    assert_rewrite(plan.current, current, current_text)
    assert plan.original is None
    assert not plan.merge and not plan.empty_original
    assert plan.original_id == original.pk
    assert plan.observed_original_sha256 is None


def test_prepare_skips_a_reduced_current_when_the_original_has_other_owners(content_row_factory):
    original_text = compacted()
    current = content_row_factory(reduced(original_text), False, session_ids=['s'])
    original = content_row_factory(original_text, False, session_ids=['s', 'shared'])
    item = make_item(make_session('s'), 1, current, original)
    assert prepare_repair(candidate_of(item)) is None


def test_prepare_rewrites_each_changed_row_when_the_reductions_differ(content_row_factory):
    current_text, original_text = compacted('current'), compacted('original')
    current = content_row_factory(current_text, False, session_ids=['s'])
    original = content_row_factory(original_text, False, session_ids=['s'])
    item = make_item(make_session('s'), 1, current, original)
    plan = prepare_repair(candidate_of(item))
    assert_rewrite(plan.current, current, current_text)
    assert_rewrite(plan.original, original, original_text)
    assert not plan.merge and not plan.empty_original
    assert plan.original_id == original.pk
    assert plan.observed_original_sha256 is None


@pytest.mark.parametrize('changed', ['current', 'original'])
def test_prepare_rewrites_only_the_changed_row_when_the_reductions_differ(content_row_factory, changed):
    full, done = compacted(changed), reduced(compacted('reduced'))
    current_text, original_text = (full, done) if changed == 'current' else (done, full)
    current = content_row_factory(current_text, False, session_ids=['s'])
    original = content_row_factory(original_text, False, session_ids=['s'])
    item = make_item(make_session('s'), 1, current, original)
    plan = prepare_repair(candidate_of(item))
    if changed == 'current':
        assert_rewrite(plan.current, current, current_text)
        assert plan.original is None
    else:
        assert plan.current is None
        assert_rewrite(plan.original, original, original_text)
    assert not plan.merge


def test_prepare_skips_when_both_distinct_rows_are_already_reduced(content_row_factory):
    current = content_row_factory(reduced(compacted('current')), False, session_ids=['s'])
    original = content_row_factory(reduced(compacted('original')), False, session_ids=['s'])
    item = make_item(make_session('s'), 1, current, original)
    assert prepare_repair(candidate_of(item)) is None
