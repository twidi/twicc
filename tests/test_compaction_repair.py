"""The Codex compaction history repair: persisted state (design §6), pages, candidates, preparation and
publication (§7.1-§7.4)."""

import hashlib
import logging
from datetime import UTC, datetime

import orjson
import pytest
from django.db import connection, transaction
from django.db.models import Q
from django.test.utils import CaptureQueriesContext

from twicc.content_maintenance_task import read_sweep_state, record_sweep_state
from twicc.core.content_storage import compaction_repair
from twicc.core.content_storage.codec import ContentIntegrityError, decode_content, encode_plain
from twicc.core.content_storage.compaction_repair import (
    PAGE_SIZE,
    RepairCandidate,
    RepairState,
    prepare_repair,
    publish_repair,
    read_repair_state,
    repair_candidates,
    repair_session_page,
    write_repair_done,
    write_repair_hint,
)
from twicc.core.content_storage.policy import CONTENT_STORAGE_VERSION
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


# --- Publication of one item (design §7.4) ---

def make_certified(name, **kwargs):
    """A hot session that holds a plaintext certificate (verified epoch == state epoch)."""
    project, _ = Project.objects.get_or_create(id='repair', defaults={'directory': '/repair'})
    return Session.objects.create(
        id=name, project=project, provider='codex', file_path=name, storage_incarnation=f'{name}-incarnation',
        content_storage_version=CONTENT_STORAGE_VERSION, content_state_epoch=4, plaintext_verified_epoch=4,
        **kwargs)


def epochs(*session_ids):
    return {row[0]: row[1:] for row in Session.objects.filter(pk__in=session_ids).values_list(
        'id', 'content_state_epoch', 'plaintext_verified_epoch')}


def snapshot():
    """Every content row, every item reference and every session epoch, to prove nothing changed."""
    return (
        [{**row, 'payload': bytes(row['payload']), 'sha256': bytes(row['sha256'])}
         for row in SessionItemContent.objects.order_by('pk').values()],
        list(SessionItem.objects.order_by('pk').values_list('id', 'current_content_id', 'original_content_id')),
        list(Session.objects.order_by('pk').values_list('id', 'content_state_epoch', 'plaintext_verified_epoch')),
    )


def decoded(row) -> str:
    return decode_content(SessionItemContent.objects.get(pk=row.pk))


def merge_pair(content_row_factory, session):
    """An item whose current and original rows reduce to the same text, the original owned by the session only."""
    original_text = compacted()
    current = content_row_factory(compacted(guardian_history=[IMAGE]), False, session_ids=[session.id])
    original = content_row_factory(original_text, False, session_ids=[session.id])
    item = make_item(session, 1, current, original)
    return item, current, original, reduced(original_text)


def test_rewrite_replaces_text_digest_and_size_in_place(content_row_factory):
    text = compacted()
    row = content_row_factory(text, False, session_ids=['s'])
    item = make_item(make_session('s'), 1, row)
    plan = prepare_repair(candidate_of(item))
    assert publish_repair(plan, frozenset()) == 'committed'
    stored = SessionItemContent.objects.get(pk=row.pk)
    assert decode_content(stored) == reduced(text)
    assert bytes(stored.sha256) == hashlib.sha256(reduced(text).encode()).digest()
    assert stored.raw_size == len(reduced(text).encode())
    assert stored.session_ids == ['s']
    item.refresh_from_db()
    assert (item.current_content_id, item.original_content_id) == (row.pk, None)
    assert SessionItemContent.objects.count() == 1


def test_rewrite_makes_a_zstd_row_plain(content_row_factory):
    text = compacted()
    row = content_row_factory(text, True, session_ids=['s'])
    SessionItemContent.objects.filter(pk=row.pk).update(compression_attempt_version='v1', compression_no_gain=True)
    item = make_item(make_session('s'), 1, row)
    assert publish_repair(prepare_repair(candidate_of(item)), frozenset()) == 'committed'
    stored = SessionItemContent.objects.get(pk=row.pk)
    assert stored.codec == 'plain' and stored.dictionary_id is None
    assert stored.compression_attempt_version is None and stored.compression_no_gain is False
    assert bytes(stored.payload) == reduced(text).encode()
    assert decode_content(stored) == reduced(text)
    assert list(SessionItemContent.objects.filter(codec='plain').values_list('pk', flat=True)) == [row.pk]


def test_merge_points_both_slots_to_the_reduced_row_and_empties_the_original(content_row_factory):
    session = make_session('s')
    item, current, original, text = merge_pair(content_row_factory, session)
    plan = prepare_repair(candidate_of(item))
    assert plan.merge and plan.empty_original
    assert publish_repair(plan, frozenset()) == 'committed'
    item.refresh_from_db()
    assert (item.current_content_id, item.original_content_id) == (current.pk, current.pk)
    assert decoded(current) == text
    emptied = SessionItemContent.objects.get(pk=original.pk)
    marker = orjson.loads(decode_content(emptied))
    assert list(marker) == ['twicc_unreferenced_content', 'repaired_at']
    assert marker['twicc_unreferenced_content'] == original.pk
    assert datetime.fromisoformat(marker['repaired_at']).tzinfo is not None
    assert bytes(emptied.sha256) == hashlib.sha256(bytes(emptied.payload)).digest()
    assert emptied.raw_size == len(bytes(emptied.payload))
    assert emptied.codec == 'plain' and emptied.dictionary_id is None
    assert emptied.compression_attempt_version is None and emptied.compression_no_gain is False
    assert emptied.session_ids == []
    assert not SessionItem.objects.filter(
        Q(current_content_id=original.pk) | Q(original_content_id=original.pk)).exists()


def test_merge_without_emptying_keeps_the_original(content_row_factory):
    session = make_session('s')
    item, current, original, text = merge_pair(content_row_factory, session)
    make_item(session, 2, original, kind=ItemKind.USER_MESSAGE.value)
    plan = prepare_repair(candidate_of(item))
    assert plan.merge and not plan.empty_original
    before = SessionItemContent.objects.filter(pk=original.pk).values().get()
    assert publish_repair(plan, frozenset()) == 'committed'
    item.refresh_from_db()
    assert (item.current_content_id, item.original_content_id) == (current.pk, current.pk)
    assert decoded(current) == text
    assert SessionItemContent.objects.filter(pk=original.pk).values().get() == before


def test_merge_fences_the_root_and_carries_the_certificate(content_row_factory):
    root = make_certified('root')
    child = make_certified('child', type='subagent', parent_session=root)
    item, _current, _original, _text = merge_pair(content_row_factory, child)
    plan = prepare_repair(candidate_of(item))
    assert epochs('root', 'child') == {'root': (4, 4), 'child': (4, 4)}
    assert publish_repair(plan, frozenset()) == 'committed'
    assert epochs('root', 'child') == {'root': (5, 5), 'child': (5, 5)}


def test_plain_rewrite_bumps_no_epoch(content_row_factory):
    session = make_certified('s')
    current = content_row_factory(compacted('current'), False, session_ids=['s'])
    original = content_row_factory(compacted('original'), False, session_ids=['s'])
    item = make_item(session, 1, current, original)
    plan = prepare_repair(candidate_of(item))
    assert plan.current is not None and plan.original is not None and not plan.merge
    assert publish_repair(plan, frozenset()) == 'committed'
    assert epochs('s') == {'s': (4, 4)}


def _change_row_text(row):
    encoded = encode_plain(compacted('changed meanwhile'))
    SessionItemContent.objects.filter(pk=row.pk).update(
        payload=encoded.payload, sha256=encoded.sha256, raw_size=encoded.raw_size)


@pytest.mark.parametrize('change', [
    'rewrite-current-sha', 'rewrite-original-sha', 'merge-current-sha', 'merge-original-sha',
    'merge-item-original', 'merge-item-current', 'merge-original-owners',
])
def test_changed_row_or_item_is_stale_and_changes_nothing(content_row_factory, change):
    session = make_certified('s')
    if change.startswith('rewrite'):
        current = content_row_factory(compacted('current'), False, session_ids=['s'])
        original = content_row_factory(compacted('original'), False, session_ids=['s'])
        item = make_item(session, 1, current, original)
    else:
        item, current, original, _text = merge_pair(content_row_factory, session)
    plan = prepare_repair(candidate_of(item))
    assert plan.merge == change.startswith('merge')
    assert plan.empty_original == change.startswith('merge')
    other = content_row_factory('other', False, session_ids=['s'])
    if change.endswith('current-sha'):
        _change_row_text(current)
    elif change.endswith('original-sha'):
        _change_row_text(original)
    elif change == 'merge-item-original':
        SessionItem.objects.filter(pk=item.pk).update(original_content_id=other.pk)
    elif change == 'merge-item-current':
        SessionItem.objects.filter(pk=item.pk).update(current_content_id=other.pk)
    else:
        SessionItemContent.objects.filter(pk=original.pk).update(session_ids=['s', 't'])
    before = snapshot()
    assert publish_repair(plan, frozenset()) == 'stale'
    assert snapshot() == before


def test_merge_whose_original_already_holds_the_reduced_text_succeeds(content_row_factory):
    session = make_session('s')
    full = compacted()
    current = content_row_factory(full, False, session_ids=['s'])
    original = content_row_factory(reduced(full), False, session_ids=['s'])
    item = make_item(session, 1, current, original)
    plan = prepare_repair(candidate_of(item))
    assert plan.merge and plan.empty_original
    assert publish_repair(plan, frozenset()) == 'committed'
    item.refresh_from_db()
    assert (item.current_content_id, item.original_content_id) == (current.pk, current.pk)
    assert decoded(current) == reduced(full)
    assert orjson.loads(decoded(original))['twicc_unreferenced_content'] == original.pk


def test_merge_supersedes_a_compute_application_prepared_before_it(content_row_factory):
    from tests.test_content_extraction import message
    from twicc.core.content_storage import extraction

    session = make_certified('s')
    item, _current, _original, _text = merge_pair(content_row_factory, session)
    plan = prepare_repair(candidate_of(item))
    session.refresh_from_db()
    operation = extraction.begin_compute_application(message(session))
    try:
        assert extraction.validate_compute_application(operation)
        assert publish_repair(plan, frozenset()) == 'committed'
        with pytest.raises(extraction.SupersededStorageResult):
            extraction.validate_compute_application(operation)
        msg = operation.message
        with pytest.raises(extraction.SupersededStorageResult), \
                extraction._compute_scope(operation, frozenset()), transaction.atomic():
            extraction.guard_storage(msg['session_id'], msg['observed_incarnation'], msg['observed_epoch'],
                                     msg['observed_upper_line'], msg.get('observed_last_offset'))
    finally:
        extraction.close_compute_application(operation)


def test_unique_digest_conflict_is_refused_and_the_next_item_publishes(content_row_factory, caplog, monkeypatch):
    # settings_test's ``disable_existing_loggers: True`` can disable this logger, depending on the suite order.
    monkeypatch.setattr(compaction_repair.logger, 'disabled', False)
    monkeypatch.setattr(compaction_repair.logger, 'propagate', True)
    session = make_session('s')
    first_text, second_text = compacted('first'), compacted('second')
    first = content_row_factory(first_text, False, session_ids=['s'])
    content_row_factory(reduced(first_text), False, session_ids=['s'])  # a later row already holds the reduction
    second = content_row_factory(second_text, False, session_ids=['s'])
    first_item, second_item = make_item(session, 1, first), make_item(session, 2, second)
    first_plan, second_plan = prepare_repair(candidate_of(first_item)), prepare_repair(candidate_of(second_item))
    before = snapshot()
    with caplog.at_level(logging.INFO, logger=compaction_repair.__name__):
        assert publish_repair(first_plan, frozenset()) == 'refused'
    assert snapshot() == before
    refusals = [record for record in caplog.records if record.name == compaction_repair.__name__]
    assert len(refusals) == 1 and refusals[0].levelno == logging.INFO
    assert str(first_item.pk) in refusals[0].getMessage() and str(first.pk) in refusals[0].getMessage()
    assert publish_repair(second_plan, frozenset()) == 'committed'
    assert decoded(second) == reduced(second_text)


def test_publication_never_deletes(content_row_factory):
    session = make_session('s')
    item, _current, _original, _text = merge_pair(content_row_factory, session)
    plain = content_row_factory(compacted('plain'), False, session_ids=['s'])
    plain_item = make_item(session, 2, plain)
    plans = [prepare_repair(candidate_of(item)), prepare_repair(candidate_of(plain_item))]
    with CaptureQueriesContext(connection) as queries:
        assert [publish_repair(plan, frozenset()) for plan in plans] == ['committed', 'committed']
    statements = [query['sql'].lstrip().upper() for query in queries]
    assert any(sql.startswith('UPDATE') for sql in statements)
    assert not any(sql.startswith('DELETE') for sql in statements)
