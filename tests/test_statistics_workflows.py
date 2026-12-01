from decimal import Decimal
import pytest
import orjson
from twicc.core.models import Workflow
from tests.test_statistics_activity import read, root

pytestmark = pytest.mark.django_db(transaction=True)


def test_workflow_contract_empty():
    session = root('workflow-root')
    workflow = Workflow.objects.create(session=session, run_id='run', raw_json='{}')
    assert read('prepare_workflow_cost', workflow.pk)[0] == (Decimal(0), {})


def test_nested_workflow_phases_and_repeated_entries():
    from twicc.core.models import AgentLink, Session
    owner = root('owner')
    for sid, total in (('run:a', '9'), ('run:b', '5')):
        Session.objects.create(id=sid, project=owner.project, provider=owner.provider,
                               file_path=f'/{sid}', type='subagent', parent_session=owner,
                               total_cost=Decimal(total))
    AgentLink.objects.create(session_id='run:a', agent_id='run:b', tool_use_line_num=1, tool_use_id='b')
    envelope = {'workflowProgress': [
        {'type': 'workflow_agent', 'agentId': agent, 'phaseIndex': phase}
        for agent, phase in (('a', 1), ('b', 2), ('b', 3), ('a', 1))]}
    workflow = Workflow.objects.create(session=owner, run_id='run', raw_json=orjson.dumps(envelope).decode())
    assert read('prepare_workflow_cost', workflow.pk)[0] == (Decimal(9), {'1': 4.0, '2': 5.0})


def test_orphan_and_unlisted_descendant_keep_existing_phase_semantics():
    from twicc.core.models import Session
    owner = root('owner')
    for sid, total in (('run:a', '7'), ('run:orphan', '2'), ('run:null', None)):
        Session.objects.create(id=sid, project=owner.project, provider=owner.provider,
                               file_path=f'/{sid}', type='subagent', parent_session=owner, total_cost=total)
    # The unlisted nested contribution is already part of a's total_cost.
    Session.objects.create(id='native-child', project=owner.project, provider=owner.provider,
                           file_path='/native', type='subagent', parent_session=owner, total_cost=3)
    envelope = {'workflowProgress': [{'type': 'workflow_agent', 'agentId': 'a', 'phaseIndex': 1}]}
    workflow = Workflow.objects.create(session=owner, run_id='run', raw_json=orjson.dumps(envelope).decode())
    assert read('prepare_workflow_cost', workflow.pk)[0] == (Decimal(9), {'1': 7.0})


def _workflow_sessions(owner, totals):
    from twicc.core.models import Session
    for sid, total in totals:
        Session.objects.create(id=sid, project=owner.project, provider=owner.provider, file_path=f'/{sid}',
                               type='subagent', parent_session=owner, total_cost=total)


def _plain(workflow):
    """``Workflow.compute_costs`` reading its run's sessions itself (``id__startswith``)."""
    return Workflow.compute_costs(workflow.run_id, orjson.loads(workflow.raw_json))


def test_run_sessions_are_one_key_range_while_no_id_has_capitals():
    """``startswith`` is a case-insensitive LIKE on SQLite (a scan of every session): the same sessions,
    read as one range of the primary key."""
    owner = root('owner')
    _workflow_sessions(owner, (('run:a', '1.5'), ('run:b', '0.25'), ('run;after', '9'), ('run', '9'),
                               ('ru:n', '9'), ('run_x:a', '9')))
    workflow = Workflow.objects.create(session=owner, run_id='run', raw_json='{}')
    values, queries = read('prepare_workflow_costs', (workflow.pk,))
    assert values == ((workflow.pk, Decimal('1.75'), {}),)
    assert values[0][1:] == _plain(workflow)
    assert not any(' LIKE ' in sql for sql in queries)
    # A run id with capitals: its lower-case sessions are its own (LIKE ignores the case).
    capital = Workflow.objects.create(session=owner, run_id='RUN', raw_json='{}')
    assert read('prepare_workflow_cost', capital.pk)[0] == (Decimal('1.75'), {}) == _plain(capital)


def test_a_session_id_with_capitals_reads_as_startswith_does():
    owner = root('owner')
    _workflow_sessions(owner, (('run:a', '1.5'), ('RUN:Shadow', '4'), ('Run:b', '0.5')))
    workflow = Workflow.objects.create(session=owner, run_id='run', raw_json='{}')
    values, queries = read('prepare_workflow_costs', (workflow.pk,))
    assert values == ((workflow.pk, Decimal(6), {}),)
    assert values[0][1:] == _plain(workflow)
    assert any(' LIKE ' in sql for sql in queries)
