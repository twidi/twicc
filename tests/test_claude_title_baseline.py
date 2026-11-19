"""The Claude title baseline: the last custom-title record, read from the end, without the write lane."""
import orjson
import pytest

from tests import content_storage_helpers
from twicc.core.content_storage import readers
from twicc.core.enums import ItemKind, Provider
from twicc.core.models import Project, Session, SessionItem
from twicc.providers.claude_code.title_publication import read_claude_title_baseline
from twicc.providers.claude_code.title_sync import SourceCursor

pytestmark = pytest.mark.django_db

content_row_factory = content_storage_helpers.content_row_factory

SID = 'baseline-session'


def _title(value, target=SID):
    return {'type': 'custom-title', 'sessionId': target, 'customTitle': value}


def _user(text):
    return {'type': 'user', 'uuid': f'u-{text}', 'message': {'role': 'user', 'content': text}}


@pytest.fixture
def session():
    project = Project.objects.create(id='baseline', directory='/tmp/baseline')
    return Session.objects.create(id=SID, project=project, provider=Provider.CLAUDE_CODE,
                                  file_path='baseline/baseline-session.jsonl', storage_incarnation='storage')


def _lines(session, *entries):
    """Store *entries* as lines 1..n: ``(record, kind)`` pairs, the kind of a classified line."""
    for line_num, (record, kind) in enumerate(entries, start=1):
        SessionItem.objects.create(session=session, line_num=line_num, content=orjson.dumps(record).decode(),
                                   kind=kind)
    Session.objects.filter(pk=session.pk).update(last_line=len(entries))


@pytest.fixture
def decoded(monkeypatch):
    """The line numbers whose content the baseline read parses, in order (it loads them by small pages)."""
    lines = []
    original = readers.effective_current

    def tracked(item):
        lines.append(item.line_num)
        return original(item)

    monkeypatch.setattr(readers, 'effective_current', tracked)
    return lines


SYSTEM = ItemKind.SYSTEM.value


def test_the_baseline_is_the_last_title_of_the_session(session, decoded):
    _lines(session,
           (_title('First'), SYSTEM),
           (_user('hello'), ItemKind.USER_MESSAGE.value),
           (_title('Second'), SYSTEM),
           (_title('Elsewhere', target='another-session'), SYSTEM),
           ({'type': 'queue-operation'}, SYSTEM))
    committed, baseline = read_claude_title_baseline(SID)
    assert committed == SourceCursor(SID, 'storage', 0, 5)
    assert (baseline.kind, baseline.title, baseline.target_session_id) == ('title', 'Second', SID)
    assert baseline.cursor == committed._replace(line_num=3)
    # From the end, stopping at the match: never the lines before it, never a non-system line.
    assert decoded == [5, 4, 3]


def test_an_unclassified_line_is_a_candidate(session, decoded):
    _lines(session, (_title('Classified'), SYSTEM), (_title('Not classified yet'), None))
    _, baseline = read_claude_title_baseline(SID)
    assert baseline.title == 'Not classified yet'
    assert decoded == [2]


def test_a_title_past_the_committed_line_is_not_the_baseline(session):
    _lines(session, (_title('Committed'), SYSTEM), (_title('Not committed yet'), SYSTEM))
    Session.objects.filter(pk=session.pk).update(last_line=1)
    committed, baseline = read_claude_title_baseline(SID)
    assert committed.line_num == 1
    assert baseline.title == 'Committed'


def test_a_large_system_item_is_never_decoded(session, decoded, content_row_factory, monkeypatch):
    from twicc.providers.claude_code import title_publication
    loaded = []
    original_load = readers.load_current

    def tracked_load(items):
        loaded.extend(item.line_num for item in items)
        return original_load(items)

    monkeypatch.setattr(readers, 'load_current', tracked_load)

    def stored(line_num, record):
        text = orjson.dumps(record).decode()
        row = content_row_factory(text, True, 'claude_code', session_ids=[SID])
        SessionItem.objects.create(session=session, line_num=line_num, content='', current_content=row,
                                   kind=ItemKind.SYSTEM.value)

    longest = 'é' * 250  # the longest title Session.title holds, 2 bytes a character
    stored(1, _title(longest))
    stored(2, {'type': 'attachment', 'data': 'x' * title_publication._BASELINE_MAX_LINE_BYTES})
    stored(3, {'type': 'api-request', 'payload': 'y' * 100_000})
    Session.objects.filter(pk=session.pk).update(last_line=3)
    _, baseline = read_claude_title_baseline(SID)
    assert baseline.title == longest
    # The two large items are neither loaded (decompressed) nor parsed.
    assert loaded == decoded == [1]


def test_no_title_gives_no_baseline(session, decoded):
    _lines(session,
           (_user('hello'), ItemKind.USER_MESSAGE.value),
           ({'type': 'queue-operation'}, SYSTEM),
           (_title(''), SYSTEM))  # an empty title is no title
    committed, baseline = read_claude_title_baseline(SID)
    assert committed.line_num == 3
    assert baseline is None
    assert decoded == [3, 2]
