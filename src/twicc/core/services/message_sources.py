"""Native message grouping shared by timeline capture and summary resolution."""

from twicc.agent.completion_types import NativeMessageRef
from twicc.core.content_storage.readers import iter_current_items
from twicc.core.session_queries import message_items
from twicc.providers.helpers import get_provider_helpers


def _refs(helpers, parsed):
    refs = list(helpers.completion_record_refs(parsed))
    if helpers.provider == 'codex':
        from twicc.providers.codex.canonical import completed_item
        item = completed_item(parsed)
        # Codex rollout files write ``client_id``; ``clientId`` is the app-server notification spelling.
        client_id = (item.get('client_id') or item.get('clientId')) if item and item.get('type') == 'UserMessage' else None
        if isinstance(client_id, str) and client_id:
            refs.append(NativeMessageRef('codex_client', client_id))
    return [ref for ref in refs if isinstance(ref.native_id, str) and ref.native_id]


def _record(session, helpers, item, parsed):
    """``(item, parsed, refs)`` for a native message record of ``session``, else ``None``."""
    if not parsed:
        return None
    if session.provider == 'claude_code' and not isinstance(parsed.get('message'), dict):
        return None
    if session.provider == 'codex':
        if not isinstance(parsed.get('payload'), dict):
            return None
        thread = (parsed.get('payload') or {}).get('thread_id')
        if thread is not None and thread != session.id:
            return None
    refs = _refs(helpers, parsed)
    return (item, parsed, refs) if refs else None


def _read(session, query):
    helpers = get_provider_helpers(session.provider)
    for item in iter_current_items(query.order_by('line_num'), 128, 8 * 1024 * 1024):
        record = _record(session, helpers, item, helpers.parse_item_content(item))
        if record is not None:
            yield record


def _read_parsed(session, records):
    """:func:`_read` over ``(item, parsed)`` pairs already in memory: a live slice's own records,
    parsed from their stored current content."""
    helpers = get_provider_helpers(session.provider)
    for item, parsed in sorted(records, key=lambda record: record[0].line_num):
        record = _record(session, helpers, item, parsed)
        if record is not None:
            yield record


def _canonical(session, record):
    item, parsed, refs = record
    kind = 'claude_message' if session.provider == 'claude_code' and parsed.get('type') == 'assistant' else (
        'claude_uuid' if session.provider == 'claude_code' else 'codex_item')
    return next((ref for ref in refs if ref.kind == kind), None)


def _dedupe_claude_records(records):
    """Keep the first source occurrence of each exact Claude native UUID."""
    seen = set()
    complete = []
    for record in records:
        uuid = next((ref.native_id for ref in record[2] if ref.kind == 'claude_uuid'), None)
        if uuid is None or uuid not in seen:
            complete.append(record)
        if uuid is not None:
            seen.add(uuid)
    return complete


def _groups(session, records):
    groups = {}
    for record in records:
        identity = _canonical(session, record)
        if identity is not None:
            groups.setdefault((identity.kind, identity.native_id), []).append(record)
    hydrated = []
    for (kind, identity), group in groups.items():
        if kind != 'claude_message':
            hydrated.append(group[:1])
            continue
        complete = _dedupe_claude_records(_read(session, message_items(session.id, identity)))
        if complete:
            hydrated.append(complete)
    yield from sorted(hydrated, key=lambda group: group[0][0].line_num)
