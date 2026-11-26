"""A live slice counts its inserted rows from the values it inserted, as a read back would."""

from collections import Counter

import pytest

from tests.test_timeline_messages import live_session  # noqa: F401 (fixture)
from twicc.core.models import SessionItem, SessionItemContent
from twicc.providers import compute_base
from twicc.providers.live_aggregates import item_contributions

pytestmark = pytest.mark.django_db


def test_inserted_contributions_equal_the_stored_rows(live_session, monkeypatch):  # noqa: F811
    f = live_session
    seen = []
    original = compute_base.apply_contribution_changes

    def capture(before, after, **kwargs):
        seen.append(list(after))
        return original(before, after, **kwargs)

    monkeypatch.setattr(compute_base, 'apply_contribution_changes', capture)
    f.append(f.message('u1', 'Hello', user=True), f.message('a1', 'Answer'))
    stored = item_contributions(SessionItem.objects.filter(session=f.session))
    # Counted: equal values must also hash equal (an enum kind hashes apart from its string).
    assert Counter(seen[-1]) == Counter(stored) and len(stored) == 2
    assert all(type(contribution.kind) is str for contribution in seen[-1])


def test_a_new_content_row_is_born_owned_and_a_reused_one_gains_the_owner(live_session, content_row_factory):  # noqa: F811
    import hashlib

    import orjson

    f = live_session
    reused = f.message('a1', 'Shared answer')
    content_row_factory(orjson.dumps(reused).decode(), False, f.provider, session_ids=['elsewhere'])
    f.append(f.message('u1', 'Hello', user=True), reused)
    rows = {bytes(row.sha256): row for row in SessionItemContent.objects.all()}
    shared = rows[hashlib.sha256(orjson.dumps(reused)).digest()]
    assert shared.session_ids == sorted(['elsewhere', f.session.id])
    assert all(f.session.id in row.session_ids for row in rows.values())
