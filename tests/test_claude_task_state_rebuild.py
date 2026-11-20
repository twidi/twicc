"""The Claude task state rebuilt from the indexed TOOL_CALL facts equals the one a full scan rebuilds."""
import orjson
import pytest

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionItem
from twicc.providers.claude_code import compute as compute_module
from twicc.providers.claude_code.compute import ClaudeCodeSessionCompute, _SessionTaskState
from twicc.providers.claude_code.history_facts import extract_history_facts
from twicc.providers.helpers import get_provider_helpers
from twicc.providers.history_facts import append_history_facts

pytestmark = pytest.mark.django_db

SID = 'task-state-session'


def _assistant(*blocks):
    return {'type': 'assistant', 'message': {'role': 'assistant', 'content': list(blocks)}}


def _tool(block_id, name, **tool_input):
    return {'type': 'tool_use', 'id': block_id, 'name': name, 'input': tool_input}


def _user(text):
    return {'type': 'user', 'message': {'role': 'user', 'content': text}}


TRANSCRIPT = [
    _user('plan the work'),
    _assistant(_tool('tu1', 'TaskCreate', subject='Write the parser', description='d1')),
    _assistant(_tool('tu2', 'TaskCreate', subject='Test the parser', description='d2'),
               _tool('tu3', 'TaskUpdate', taskId='1', status='in_progress')),
    _assistant({'type': 'text', 'text': 'working'}),
    _assistant(_tool('tu4', 'TaskUpdate', taskId='1', status='completed')),
    _assistant(_tool('tu1', 'TaskCreate', subject='Write the parser', description='d1')),  # compaction copy
    _assistant(_tool('tu5', 'TaskList')),
    _assistant(_tool('tu6', 'TaskUpdate', taskId='2', status='in_progress')),
    _assistant(_tool('tu7', 'TaskCreate', subject='Ship it', description='d3')),
]


@pytest.fixture
def session():
    project = Project.objects.create(id='task-state', directory='/tmp/task-state')
    return Session.objects.create(
        id=SID, project=project, provider=Provider.CLAUDE_CODE, file_path='task-state/s.jsonl',
        storage_incarnation='storage', compute_version=get_provider_helpers(Provider.CLAUDE_CODE).current_compute_version,
    )


def _store(session, transcript, *, enrich: bool):
    """Store the transcript as live sync does: enriched in order, with its TOOL_CALL facts."""
    writer = ClaudeCodeSessionCompute()
    writer._session_task_states[SID] = _SessionTaskState()
    for line_num, record in enumerate(transcript, start=1):
        record = orjson.loads(orjson.dumps(record))
        content = (record.get('message') or {}).get('content')
        if enrich and isinstance(content, list):
            writer._enrich_task_tool_uses(content, SID, line_num)
        SessionItem.objects.create(session=session, line_num=line_num, content=orjson.dumps(record).decode())
        append_history_facts(SID, extract_history_facts(record, line_num=line_num, history=None))
    Session.objects.filter(pk=SID).update(last_line=len(transcript))


def _rebuilt(method: str, current_line_num: int) -> _SessionTaskState:
    state = _SessionTaskState()
    compute = ClaudeCodeSessionCompute()
    if method == 'facts':
        assert compute._rebuild_state_from_facts(state, SID, current_line_num)
    else:
        compute._rebuild_state_by_scan(state, SID, current_line_num)
    return state


@pytest.mark.parametrize('enrich', [True, False], ids=['with-snapshots', 'without-snapshots'])
@pytest.mark.parametrize('current_line_num', [3, 6, 8, 10])
def test_the_facts_rebuild_the_state_a_scan_rebuilds(session, enrich, current_line_num):
    _store(session, TRANSCRIPT, enrich=enrich)
    from_facts, from_scan = _rebuilt('facts', current_line_num), _rebuilt('scan', current_line_num)
    assert from_facts.tasks == from_scan.tasks
    assert from_facts.seen_tool_use_ids == from_scan.seen_tool_use_ids
    assert from_facts.duplicates_seen == from_scan.duplicates_seen
    if current_line_num == 10:
        assert [task['subject'] for task in from_facts.tasks.values()] == [
            'Write the parser', 'Test the parser', 'Ship it']
        assert from_facts.duplicates_seen  # line 6 repeats tu1


def test_a_repeated_id_on_one_line_is_a_duplicate(session):
    _store(session, [_assistant(_tool('tu1', 'TaskCreate', subject='A'), _tool('tu1', 'TaskCreate', subject='A'))],
           enrich=False)
    assert _rebuilt('facts', 2).duplicates_seen == _rebuilt('scan', 2).duplicates_seen is True


def test_the_facts_read_only_the_snapshot_and_the_items_after_it(session, monkeypatch):
    _store(session, TRANSCRIPT, enrich=True)
    loaded = []
    original = compute_module.load_current

    def tracked(items):
        loaded.extend(item.line_num for item in items)
        return original(items)

    monkeypatch.setattr(compute_module, 'load_current', tracked)
    _rebuilt('facts', 10)
    # Line 9 (the last task item) carries the latest snapshot: nothing else is read.
    assert loaded == [9]


def test_stale_facts_fall_back_to_the_scan(session, monkeypatch):
    _store(session, TRANSCRIPT, enrich=True)
    current = get_provider_helpers(Provider.CLAUDE_CODE).current_compute_version
    Session.objects.filter(pk=SID).update(compute_version=current - 1)  # facts not current
    compute = ClaudeCodeSessionCompute()
    assert compute._rebuild_state_from_facts(_SessionTaskState(), SID, 10) is False
    scans = []
    original = ClaudeCodeSessionCompute._rebuild_state_by_scan
    monkeypatch.setattr(ClaudeCodeSessionCompute, '_rebuild_state_by_scan',
                        lambda self, *args: scans.append(args) or original(self, *args))
    state = compute._rebuild_state_if_missing(SID, 10)
    assert scans == [(state, SID, 10)]
    assert len(state.tasks) == 3
