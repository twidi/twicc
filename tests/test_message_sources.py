"""Native message references read from stored provider lines (``twicc.core.services.message_sources``)."""

import orjson
import pytest

from twicc.agent.completion_types import NativeMessageRef
from twicc.core.services.message_sources import _refs
from twicc.providers.helpers import get_provider_helpers

#: A completed user message as a Codex rollout file stores it (shape copied from a real rollout line, text shortened):
#: the client id key is ``client_id``.
ROLLOUT_USER_MESSAGE = (
    '{"timestamp":"2026-11-17T20:38:24.380Z","ordinal":132,"type":"event_msg","payload":{"type":"item_completed",'
    '"thread_id":"01a1eb03-1c35-7c62-ab9d-21450bd95bf9","turn_id":"01a1eb3b-7350-7cd2-bddb-b1af23512eef",'
    '"item":{"type":"UserMessage","id":"01a1eb3b-737b-74e3-ba63-c458ff6a3e00",'
    '"client_id":"244779fc-4d09-4f60-a3d6-f3364cdbf13d","content":[{"type":"text","text":"let\'s go"}]}}}'
)


def _client_refs(parsed):
    return [ref for ref in _refs(get_provider_helpers("codex"), parsed) if ref.kind == "codex_client"]


def test_a_rollout_user_message_yields_its_client_reference():
    parsed = orjson.loads(ROLLOUT_USER_MESSAGE)
    assert _client_refs(parsed) == [NativeMessageRef("codex_client", "244779fc-4d09-4f60-a3d6-f3364cdbf13d")]


def test_the_notification_spelling_is_still_read():
    parsed = orjson.loads(ROLLOUT_USER_MESSAGE)
    item = parsed["payload"]["item"]
    item["clientId"] = item.pop("client_id")
    assert _client_refs(parsed) == [NativeMessageRef("codex_client", "244779fc-4d09-4f60-a3d6-f3364cdbf13d")]


@pytest.mark.parametrize("value", [None, "", 42])
def test_a_missing_or_invalid_client_id_gives_no_client_reference(value):
    parsed = orjson.loads(ROLLOUT_USER_MESSAGE)
    parsed["payload"]["item"]["client_id"] = value
    assert _client_refs(parsed) == []
