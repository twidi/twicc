"""A live slice certifies a plaintext root once, so later slices skip the full plaintext probe."""

from datetime import UTC, datetime

import orjson
import pytest
from django.db import transaction

from tests import content_storage_helpers
from tests.live_sync_helpers import drain_live_sync
from twicc.core.content_storage import ingestion, lifecycle, state
from twicc.core.content_storage.types import ContentBinding
from twicc.core.enums import Provider
from twicc.core.models import Session, SessionItem
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute
from twicc.providers.db_writer import CreateSessionPayload, _apply_create_session_payload

content_row_factory = content_storage_helpers.content_row_factory

# The lines are dated 2026-10-15: the clock is frozen one day later, so the sessions are hot.
pytestmark = [
    pytest.mark.django_db(transaction=True),
    pytest.mark.usefixtures("frozen_now"),
    pytest.mark.frozen_now_at(datetime(2026, 10, 16, 10, tzinfo=UTC)),
]


def _create(items=(), *, session_id='live-root', parent=None):
    session = Session(id=session_id, project_id='certificate-project', provider=Provider.CLAUDE_CODE,
                      file_path=f'/initial/{session_id}', parent_session=parent,
                      type='subagent' if parent else 'session')
    payload = CreateSessionPayload(Provider.CLAUDE_CODE, session.project_id, None, False,
                                   session, list(items), 100 if items else 0, len(items), 1.0)
    _apply_create_session_payload(payload)
    session.refresh_from_db()
    return session


def _line(text, minute):
    return orjson.dumps({'type': 'user', 'timestamp': f'2026-10-15T10:{minute:02d}:00Z',
                         'message': {'role': 'user', 'content': text}}).decode()


@pytest.fixture
def probes(monkeypatch):
    """The session ids of every full plaintext probe."""
    seen = []
    original = state._session_has_invalid_storage_metadata

    def probe(session_id, **kwargs):
        seen.append(session_id)
        return original(session_id, **kwargs)

    monkeypatch.setattr(state, '_session_has_invalid_storage_metadata', probe)
    return seen


@pytest.fixture
def promotion_requests(monkeypatch):
    seen = []
    monkeypatch.setattr(lifecycle, 'request_root_promotion', lambda target, **kwargs: seen.append(target))
    return seen


def test_a_live_slice_certifies_a_plaintext_root_once(tmp_path, probes, promotion_requests):
    owner = _create()
    assert owner.plaintext_verified_epoch is None
    path = tmp_path / 'live.jsonl'
    path.write_text(_line('first', 0) + '\n')
    compute = ClaudeCodeSessionCompute()

    drain_live_sync(compute, owner, path)
    owner.refresh_from_db()
    assert owner.plaintext_verified_epoch == owner.content_state_epoch
    assert probes.count(owner.id) == 2  # the lifecycle probe, then the final one before certifying
    first_epoch = owner.content_state_epoch

    with path.open('a') as source:
        source.write(_line('second', 1) + '\n')
    drain_live_sync(compute, owner, path)
    owner.refresh_from_db()
    assert owner.content_state_epoch > first_epoch
    assert owner.plaintext_verified_epoch == owner.content_state_epoch
    assert probes.count(owner.id) == 2  # the certificate is carried: no new probe
    assert promotion_requests == []


def test_a_live_slice_never_certifies_a_root_with_compressed_history(tmp_path, content_row_factory, probes):
    owner = _create()
    path = tmp_path / 'live.jsonl'
    path.write_text(_line('first', 0) + '\n')
    compute = ClaudeCodeSessionCompute()
    drain_live_sync(compute, owner, path)
    # The first item now points to compressed bytes, and the root lost its certificate.
    row = content_row_factory('{"compressed":"history"}', True, session_ids=[owner.id])
    SessionItem.objects.filter(session=owner, line_num=1).update(current_content_id=row.id)
    Session.objects.filter(pk=owner.id).update(plaintext_verified_epoch=None)
    probes.clear()

    with path.open('a') as source:
        source.write(_line('second', 1) + '\n')
    drain_live_sync(compute, owner, path)
    owner.refresh_from_db()
    assert probes.count(owner.id) == 1
    assert owner.plaintext_verified_epoch is None


@pytest.mark.parametrize('compressed', [False, True])
def test_a_reference_changed_after_the_probe_must_be_plaintext(content_row_factory, compressed):
    owner = _create([(1, '{}')])
    with transaction.atomic():
        state.invalidate_roots([owner.id])
    row = content_row_factory('{"bound":"after the probe"}', compressed, session_ids=[owner.id])
    with transaction.atomic(), ingestion.ingestion_plaintext_change(owner):
        ingestion.record_plaintext_probe(owner.id)
        # Any later change counts, even one that records no binding: the final probe reads the end state.
        SessionItem.objects.filter(session=owner, line_num=1).update(current_content_id=row.id)
    owner.refresh_from_db()
    if compressed:
        assert owner.plaintext_verified_epoch is None
    else:
        assert owner.plaintext_verified_epoch == owner.content_state_epoch is not None


def test_without_a_passing_probe_the_ingestion_never_certifies():
    owner = _create([(1, '{}')])
    with transaction.atomic():
        state.invalidate_roots([owner.id])
    with transaction.atomic(), ingestion.ingestion_plaintext_change(owner):
        ingestion.record_plaintext_probe('another-session')
    owner.refresh_from_db()
    assert owner.plaintext_verified_epoch is None


def _certified_child(tmp_path, compute):
    owner = _create()
    child = _create(session_id='live-child', parent=owner)
    path = tmp_path / 'child.jsonl'
    path.write_text(_line('first', 0) + '\n')
    drain_live_sync(compute, child, path)
    child.refresh_from_db()
    return owner, child, path


def test_a_live_slice_certifies_a_subagent_once(tmp_path, probes, promotion_requests):
    compute = ClaudeCodeSessionCompute()
    owner, child, path = _certified_child(tmp_path, compute)
    assert child.plaintext_verified_epoch == child.content_state_epoch is not None
    assert probes.count(child.id) == 2  # the lifecycle probe, then the final one before certifying
    first_epoch = child.content_state_epoch

    with path.open('a') as source:
        source.write(_line('second', 1) + '\n')
    drain_live_sync(compute, child, path)
    child.refresh_from_db()
    assert child.content_state_epoch > first_epoch  # its own reference changes move its own epoch
    assert child.plaintext_verified_epoch == child.content_state_epoch
    assert probes.count(child.id) == 2  # the certificate is carried: no new probe
    assert promotion_requests == []


def test_binding_a_subagent_reference_moves_its_own_epoch():
    from twicc.core.content_storage.references import bind_persisted_items

    owner = _create()
    child = _create([(1, '{}')], session_id='bound-child', parent=owner)
    item = SessionItem.objects.get(session=child, line_num=1)
    epoch = child.content_state_epoch or 0
    with transaction.atomic():
        bind_persisted_items([ContentBinding(item.id, child.id, item.current_content_id, item.original_content_id)])
    child.refresh_from_db()
    assert child.content_state_epoch == epoch + 1


def test_a_subagent_certificate_does_not_survive_its_cold_period(tmp_path, content_row_factory):
    owner, child, _ = _certified_child(tmp_path, ClaudeCodeSessionCompute())
    assert child.plaintext_verified_epoch == child.content_state_epoch
    # The child turns cold by its own lifecycle while its root stays hot: its certificate stops
    # counting, and compression may now place its bytes without moving any epoch.
    old = datetime(2026, 8, 1, tzinfo=UTC)
    Session.objects.filter(pk=child.id).update(
        created_at=old, last_started_at=old, last_updated_at=old, last_stopped_at=old,
    )
    with transaction.atomic():
        assert state.capture_plaintext_certificate(child.id) is None
    row = content_row_factory('{"compressed":"child"}', True, session_ids=[child.id])
    SessionItem.objects.filter(session=child, line_num=1).update(current_content_id=row.id)
    # A lifecycle write revives the child without binding any reference.
    child.refresh_from_db()
    child.last_updated_at = datetime(2026, 10, 16, 9, tzinfo=UTC)
    with transaction.atomic():
        lifecycle.save_lifecycle(child, update_fields=['last_updated_at'])
    child.refresh_from_db()
    assert child.plaintext_verified_epoch != child.content_state_epoch
    with transaction.atomic():
        assert state.capture_plaintext_certificate(child.id) is None


def test_a_hot_subagent_of_a_cold_root_is_certified_by_its_own_lifecycle():
    """A hot child keeps its rows plain under a cold root: only its own lifecycle lets them be compressed."""
    old = datetime(2026, 8, 1, tzinfo=UTC)
    owner = _create()
    Session.objects.filter(pk=owner.id).update(
        created_at=old, last_started_at=old, last_updated_at=old, last_stopped_at=old,
    )
    child = _create(session_id='hot-child', parent=owner)
    Session.objects.filter(pk=child.id).update(content_state_epoch=7, last_updated_at=datetime(2026, 10, 16, tzinfo=UTC))
    with transaction.atomic(), ingestion.ingestion_plaintext_change(child):
        ingestion.record_plaintext_probe(child.id)
    child.refresh_from_db()
    assert child.plaintext_verified_epoch == 7
    with transaction.atomic():
        assert state.capture_plaintext_certificate(child.id) is not None
    # The child turning cold by its own lifecycle still voids it, whatever its root's state.
    Session.objects.filter(pk=child.id).update(
        created_at=old, last_started_at=old, last_updated_at=old, last_stopped_at=old,
    )
    with transaction.atomic():
        assert state.capture_plaintext_certificate(child.id) is None


def test_a_parent_side_lifecycle_change_keeps_a_subagent_certificate_without_probe(tmp_path, probes):
    owner, child, _ = _certified_child(tmp_path, ClaudeCodeSessionCompute())
    probes.clear()
    with transaction.atomic():
        lifecycle.update_lifecycle(Session.objects.filter(pk=child.id),
                                   last_stopped_at=datetime(2026, 10, 16, 9, tzinfo=UTC))
    child.refresh_from_db()
    assert probes.count(child.id) == 0
    assert child.plaintext_verified_epoch == child.content_state_epoch


def test_a_cold_root_is_never_certified():
    owner = _create([(1, '{}')])
    with transaction.atomic():
        state.invalidate_roots([owner.id])
    old = datetime(2026, 8, 1, tzinfo=UTC)
    Session.objects.filter(pk=owner.id).update(
        created_at=old, last_started_at=old, last_updated_at=old, last_stopped_at=old,
    )
    with transaction.atomic(), ingestion.ingestion_plaintext_change(owner):
        ingestion.record_plaintext_probe(owner.id)
    owner.refresh_from_db()
    assert owner.content_state_epoch is not None
    assert owner.plaintext_verified_epoch is None
