from datetime import date, datetime, timedelta, UTC
from decimal import Decimal

import orjson
import pytest

from twicc.core.models import (
    ArtifactBookmark,
    DailyActivity,
    McpConnection,
    McpOAuthClient,
    McpOperation,
    Peer,
    PeerMessage,
    PeerMessageDirection,
    PeerMessageStatus,
    PeerState,
    PinMode,
    Project,
    Session,
    SessionCron,
    SessionType,
    Share,
    Workflow,
)
from twicc.telemetry import snapshot

DAY = date(2026, 7, 10)


def _at(hour: int) -> datetime:
    return datetime(DAY.year, DAY.month, DAY.day, hour, 0, tzinfo=UTC)


@pytest.fixture
def project(transactional_db):
    return Project.objects.create(id="-tmp-telemetry", directory="/tmp/telemetry-snapshot-test")


def _make_session(project, session_id, **overrides):
    defaults = {
        "id": session_id,
        "project": project,
        "provider": "claude_code",
        "file_path": f"{session_id}.jsonl",
        "type": SessionType.SESSION,
        "created_at": _at(9),
    }
    defaults.update(overrides)
    return Session.objects.create(**defaults)


def _make_peer(state=PeerState.ACTIVE):
    return Peer.objects.create(base_url="https://peer.example/", state=state)


_peer_message_seq = iter(range(1, 10_000))


def _make_peer_message(peer, *, direction, author=None, reply_to="", origin=None, created_at=None):
    """One peer message, backdated to ``DAY`` (``created_at`` is auto_now_add)."""
    message_id = f"pm_{next(_peer_message_seq):04d}"
    if origin is None:
        origin = {"sent_at": _at(9).isoformat(), "author": author}
    message = PeerMessage.objects.create(
        peer=peer,
        direction=direction,
        message_id=message_id,
        reply_to=reply_to,
        thread_id=reply_to or message_id,
        title="subject",
        payload={"text": "body", "images": [], "documents": []},
        origin=origin,
        status=PeerMessageStatus.PENDING,
    )
    PeerMessage.objects.filter(pk=message.pk).update(created_at=created_at or _at(9))
    return message


_mcp_seq = iter(range(1, 10_000))


def _make_mcp_connection(*, established=True, revoked=False):
    index = next(_mcp_seq)
    client = McpOAuthClient.objects.create(id=f"client-{index}")
    return McpConnection.objects.create(
        id=f"conn-{index}",
        client=client,
        name="A connector name",
        resource="https://mcp.example/mcp",
        established_at=_at(9) if established else None,
        revoked_at=_at(10) if revoked else None,
    )


def _make_mcp_operation(connection, tool, *, created_at=None):
    """One external tool call, backdated to ``DAY`` (``created_at`` is auto_now_add)."""
    operation = McpOperation.objects.create(
        connection=connection, name=connection.name, tool=tool,
        targets={"session_id": "target-session-abc789"},
    )
    McpOperation.objects.filter(pk=operation.pk).update(created_at=created_at or _at(9))
    return operation


def test_build_day_block(project):
    s1 = _make_session(
        project, "s1", provider="claude_code", selected_model="opus",
        effort="high", permission_mode="bypassPermissions",
    )
    _make_session(
        project, "s2", provider="claude_code", selected_model="opus",
        effort="high", permission_mode="bypassPermissions", spawned_by=s1,
    )
    _make_session(
        project, "s3", provider="codex", selected_model="gpt-terra",
        effort="high", permission_mode="yolo",
    )
    _make_session(project, "sub1", type=SessionType.SUBAGENT)

    DailyActivity.objects.create(project=None, provider="claude_code", date=DAY, user_message_count=7, cost=Decimal("5.5"))
    DailyActivity.objects.create(project=None, provider="codex", date=DAY, user_message_count=3, cost=Decimal("7.0"))

    # created_at/updated_at are auto_now_add/auto_now: any value passed at
    # creation is overridden by Django at save() time, so backdate to DAY
    # with a bare update() after the row exists.
    share = Share.objects.create(kind="session", token="t" * 32, session=s1)
    Share.objects.filter(pk=share.pk).update(created_at=_at(9))
    bookmark = ArtifactBookmark.objects.create(
        session=s1, project=project, relative_path="demo/index.html", name="Demo", scope=PinMode.PROJECT,
    )
    ArtifactBookmark.objects.filter(pk=bookmark.pk).update(created_at=_at(9))

    block = snapshot.build_day_block(DAY, {"presence_minutes": 45, "peak_agents": 3})

    assert block["date"] == DAY.isoformat()
    # Nested provider -> family -> version -> effort counts; resolve the
    # current latest version from the registry so the test survives new
    # model releases.
    from twicc.providers.helpers import get_provider_helpers

    opus = get_provider_helpers("claude_code").find_model("opus")
    terra = get_provider_helpers("codex").find_model("gpt-terra")
    assert block["sessions_by_model_effort"] == {
        "claude_code": {"opus": {opus.version: {"high": 2}}},
        "codex": {"gpt-terra": {terra.version: {"high": 1}}},
    }
    assert block["sessions_by_permission_mode"] == {
        "claude_code": {"bypassPermissions": 2},
        "codex": {"yolo": 1},
    }
    assert block["messages_sent"] == 10
    assert block["subagents"] == 1
    assert block["sessions_spawned"] == 1
    assert block["shares_created"] == 1
    assert block["bookmarks_created"] == 1
    assert block["cost_bucket"] == "10-50"
    assert block["presence_bucket"] == "30-120"
    assert block["peak_agents"] == 3


def test_build_day_block_counts_workflow_runs_and_crons_created(project):
    session = _make_session(project, "wf-session")
    Workflow.objects.create(session=session, run_id="wf_test_1", raw_json="{}")
    Workflow.objects.filter(run_id="wf_test_1").update(updated_at=_at(9))
    SessionCron.objects.create(
        provider="claude_code", cron_id="cron-1", session_id=session.id,
        cron_expr="* * * * *", recurring=False, prompt="do it",
        created_at=_at(9), next_fire=_at(10),
    )

    block = snapshot.build_day_block(DAY, {})

    assert block["workflow_runs"] == 1
    assert block["crons_created"] == 1


def test_build_day_block_counts_peer_messages_by_direction_kind_author(project):
    peer = _make_peer()
    _make_peer_message(peer, direction=PeerMessageDirection.OUT, author="agent")
    _make_peer_message(peer, direction=PeerMessageDirection.OUT, author="human")
    _make_peer_message(peer, direction=PeerMessageDirection.OUT, author="agent", reply_to="pm_remote")
    _make_peer_message(peer, direction=PeerMessageDirection.IN, author="agent", reply_to="pm_ours")
    _make_peer_message(peer, direction=PeerMessageDirection.IN, author="agent", reply_to="pm_ours")
    # Outside the day: never counted.
    _make_peer_message(peer, direction=PeerMessageDirection.OUT, author="agent", created_at=_at(9) - timedelta(days=1))

    block = snapshot.build_day_block(DAY, {})

    assert block["peer_messages_by_direction_kind_author"] == {
        "out": {"new": {"agent": 1, "human": 1}, "reply": {"agent": 1}},
        "in": {"reply": {"agent": 2}},
    }


def test_build_day_block_omits_peer_messages_without_traffic(project):
    # Sparse like sessions_by_model_effort: no traffic, no keys.
    assert snapshot.build_day_block(DAY, {})["peer_messages_by_direction_kind_author"] == {}


def test_build_day_block_clamps_unknown_peer_author(project):
    # The author is sender-declared. Whatever a remote instance puts there, it
    # must never become a payload key (§3.3).
    peer = _make_peer()
    _make_peer_message(peer, direction=PeerMessageDirection.IN, author="arbitrary-remote-string")
    _make_peer_message(peer, direction=PeerMessageDirection.IN, origin={})

    block = snapshot.build_day_block(DAY, {})

    assert block["peer_messages_by_direction_kind_author"] == {"in": {"new": {"unknown": 2}}}
    assert "arbitrary-remote-string" not in orjson.dumps(block).decode()


def test_instance_block_counts_active_peers_only(project):
    _make_peer(state=PeerState.ACTIVE)
    _make_peer(state=PeerState.ACTIVE)
    _make_peer(state=PeerState.PENDING_SENT)
    _make_peer(state=PeerState.BROKEN)
    _make_peer(state=PeerState.REVOKED)

    assert snapshot.build_instance_block()["peers_active_bucket"] == "2-5"


def test_instance_block_reports_peer_messaging_gate(project, monkeypatch):
    # An empty peerBaseUrl disables the whole feature; the boolean is that gate.
    monkeypatch.setattr(snapshot, "peer_base_url", lambda: "")
    assert snapshot.build_instance_block()["peer_messaging"] is False

    monkeypatch.setattr(snapshot, "peer_base_url", lambda: "https://peer.example")
    assert snapshot.build_instance_block()["peer_messaging"] is True


@pytest.mark.parametrize("count, expected", [(0, "0"), (1, "1"), (2, "2-5"), (5, "2-5"),
                                            (6, "6-20"), (20, "6-20"), (21, "21+")])
def test_instance_configuration_buckets(project, monkeypatch, count, expected):
    snippets = [{"label": "private label", "text": "private text"} for _ in range(count)]
    # Split scopes and use a group: a snippet must count once regardless of presentation.
    config = {"snippets": {
        "global": snippets[:1],
        "project:private-id": [{"type": "group", "label": "private group", "items": snippets[1:]}],
        "workspace:private-id": [{"type": "group", "items": []}],
    }}
    monkeypatch.setattr(snapshot, "read_message_snippets_config", lambda: config)
    monkeypatch.setattr(snapshot, "read_terminal_config", lambda: {
        **config, "combos": [{"type": "group", "items": snippets}],
    })
    monkeypatch.setattr(snapshot, "read_layouts", lambda: {"layouts": [{"name": "private layout"}] * count})
    monkeypatch.setattr(snapshot, "read_synced_settings", lambda: {
        "externalNotificationTargets": [
            *[{"enabled": True, "url": "private notification URL"} for _ in range(count)],
            {"enabled": False}, {},
        ],
    })

    block = snapshot.build_instance_block()

    for key in ("message_snippets_bucket", "terminal_snippets_bucket", "terminal_combos_bucket",
                "saved_layouts_bucket", "external_notifications_bucket"):
        assert block[key] == expected
    serialized = orjson.dumps(block).decode()
    assert "private" not in serialized


@pytest.mark.parametrize("share_url, configured", [
    ("", False), ("https://share.example", True), ("not an origin", False),
])
@pytest.mark.parametrize("generation, auto_apply", [(False, False), (False, True), (True, False), (True, True)])
def test_instance_configuration_flags(project, monkeypatch, share_url, configured, generation, auto_apply):
    monkeypatch.setattr(snapshot, "read_synced_settings", lambda: {
        "shareBaseUrl": share_url, "titleGenerationEnabled": generation, "titleAutoApply": auto_apply,
        "titleAutoUpdate": generation,
    })
    block = snapshot.build_instance_block()
    assert block["sharing_configured"] is configured
    assert block["title_generation_enabled"] is generation
    assert block["title_auto_apply"] is auto_apply
    assert block["title_auto_update"] is generation
    assert "share.example" not in orjson.dumps(block).decode()


def test_instance_configuration_defaults(project, monkeypatch):
    monkeypatch.setattr(snapshot, "read_message_snippets_config", lambda: {"snippets": {}})
    monkeypatch.setattr(snapshot, "read_terminal_config", lambda: {"snippets": {}, "combos": []})
    monkeypatch.setattr(snapshot, "read_layouts", dict)
    monkeypatch.setattr(snapshot, "read_synced_settings", dict)
    block = snapshot.build_instance_block()
    assert block["message_snippets_bucket"] == "0"
    assert block["terminal_snippets_bucket"] == "0"
    assert block["terminal_combos_bucket"] == "0"
    assert block["saved_layouts_bucket"] == "0"
    assert block["external_notifications_bucket"] == "0"
    assert block["sharing_configured"] is False
    assert block["title_generation_enabled"] is True
    assert block["title_auto_apply"] is True
    assert block["title_auto_update"] is True


def test_new_configuration_snapshots_are_not_content(project, monkeypatch):
    from twicc.telemetry import configuration
    from twicc.core.enums import Provider
    fields = {'model': 'future-vendor/tts-2099-custom', 'voice': 'private voice',
              'response_format': 'mp3', 'speed': None, 'instructions': 'private instructions'}
    monkeypatch.setattr(configuration, 'read_tts_config', lambda: {
        'active_id': 'private-config', 'configs': [{'id': 'private-config', 'kind': 'openrouter',
            **fields, 'validated': fields}]})
    monkeypatch.setattr(configuration, 'openrouter_api_key', lambda: 'private key')
    monkeypatch.setattr(configuration, 'get_enabled_providers', lambda: {Provider.CODEX})
    monkeypatch.setattr(configuration, 'read_agent_settings_presets', lambda provider: {'presets': [
        {'name': 'private preset', 'selected_model': 'private model'}] * 2})
    monkeypatch.setattr(snapshot, 'read_synced_settings', lambda: {
        'summaryModel': 'auto', 'titleSuggestionModel': 'openrouter', 'defaultLayoutId': 'private-layout'})
    monkeypatch.setattr(snapshot, 'read_layouts', lambda: {'layouts': [{'id': 'private-layout'}]})
    block = snapshot.build_instance_block()
    assert block['tts'] == {'kind': 'openrouter', 'model': 'future-vendor/tts-2099-custom'}
    assert block['summary_model'] == 'luna'
    assert block['title_model'] == 'openrouter'
    assert block['default_layout'] == 'custom'
    assert all(value == '2-5' for value in block['agent_presets_bucket'].values())
    assert 'private' not in orjson.dumps(block).decode()


@pytest.mark.parametrize('choice, providers, key, expected', [
    ('auto', ['claude_code', 'codex'], False, 'haiku'),
    ('haiku', ['codex'], False, 'luna'),
    ('luna', ['claude_code'], False, 'haiku'),
    ('openrouter', [], True, 'openrouter'),
    ('openrouter', [], False, 'none'),
])
def test_effective_summary_snapshot_matches_ui(project, monkeypatch, choice, providers, key, expected):
    from twicc.telemetry import configuration
    from twicc.core.enums import Provider
    monkeypatch.setattr(configuration, 'get_enabled_providers', lambda: {Provider(p) for p in providers})
    monkeypatch.setattr(configuration, 'openrouter_api_key', lambda: 'key' if key else None)
    assert configuration.build_configuration_block({'summaryModel': choice}, [])['summary_model'] == expected


def test_build_day_block_groups_mcp_calls(project):
    connection = _make_mcp_connection()
    _make_mcp_operation(connection, "sessions")
    _make_mcp_operation(connection, "session_content")
    _make_mcp_operation(connection, "send_message")
    _make_mcp_operation(connection, "update_session_pin")
    _make_mcp_operation(connection, "share_create_session")
    _make_mcp_operation(connection, "peer_send")
    # Another day: never counted here.
    _make_mcp_operation(connection, "sessions", created_at=_at(9) - timedelta(days=1))

    block = snapshot.build_day_block(DAY, {})

    assert block["mcp_calls_by_group"] == {
        "read": 2, "drive": 1, "manage": 1, "publish": 1, "peer": 1,
    }


def test_build_day_block_omits_mcp_calls_without_traffic(project):
    _make_mcp_connection()
    assert snapshot.build_day_block(DAY, {})["mcp_calls_by_group"] == {}


def test_build_day_block_groups_unknown_mcp_tool_as_other(project):
    # A tool absent from the registry must never become a payload key itself,
    # and neither the connection name nor the operation targets may leak (§3.3).
    connection = _make_mcp_connection()
    _make_mcp_operation(connection, "some-removed-tool-xyz789")

    block = snapshot.build_day_block(DAY, {})
    serialized = orjson.dumps(block).decode()

    assert block["mcp_calls_by_group"] == {"other": 1}
    assert "some-removed-tool-xyz789" not in serialized
    assert "A connector name" not in serialized
    assert "target-session-abc789" not in serialized


def test_every_mcp_root_has_a_telemetry_group():
    # A new CLI command adds a registry root; unclassified, it would silently
    # land in "other". This test is what makes the hand-written map safe.
    from twicc.mcp.tools import build_mcp_registry

    roots = {path.split("/")[0] for path in build_mcp_registry()}
    assert roots <= set(snapshot.MCP_TOOL_GROUPS)
    assert "other" not in set(snapshot.mcp_group_by_tool().values())


def test_instance_block_counts_established_and_unrevoked_connections_only(project):
    _make_mcp_connection()
    _make_mcp_connection()
    _make_mcp_connection(established=False)
    _make_mcp_connection(revoked=True)

    assert snapshot.build_instance_block()["mcp_connections_bucket"] == "2-5"


def test_instance_block_reports_external_mcp_gate(project, monkeypatch):
    # An unusable MCP base URL keeps the whole surface off; the boolean is that gate.
    monkeypatch.setattr(snapshot, "external_mcp_base_url", lambda: "")
    assert snapshot.build_instance_block()["external_mcp"] is False

    monkeypatch.setattr(snapshot, "external_mcp_base_url", lambda: "https://mcp.example")
    assert snapshot.build_instance_block()["external_mcp"] is True


def test_build_day_block_defaults_missing_day_state_to_zero(project):
    block = snapshot.build_day_block(DAY, {})
    assert block["presence_bucket"] == "0"
    assert block["peak_agents"] == 0
    assert block["cost_bucket"] == "0"
    assert block["messages_sent"] == 0


def test_bucket_edges():
    assert snapshot.bucket(0, snapshot.WORKSPACE_BUCKETS) == "0"
    assert snapshot.bucket(1, snapshot.WORKSPACE_BUCKETS) == "1"
    assert snapshot.bucket(2, snapshot.WORKSPACE_BUCKETS) == "2-5"
    assert snapshot.bucket(5, snapshot.WORKSPACE_BUCKETS) == "2-5"
    assert snapshot.bucket(6, snapshot.WORKSPACE_BUCKETS) == "6-20"
    assert snapshot.bucket(20, snapshot.WORKSPACE_BUCKETS) == "6-20"
    assert snapshot.bucket(21, snapshot.WORKSPACE_BUCKETS) == "21+"

    assert snapshot.bucket(20, snapshot.PROJECT_BUCKETS) == "6-20"
    assert snapshot.bucket(21, snapshot.PROJECT_BUCKETS) == "21-50"
    assert snapshot.bucket(50, snapshot.PROJECT_BUCKETS) == "21-50"
    assert snapshot.bucket(51, snapshot.PROJECT_BUCKETS) == "51-100"
    assert snapshot.bucket(100, snapshot.PROJECT_BUCKETS) == "51-100"
    assert snapshot.bucket(101, snapshot.PROJECT_BUCKETS) == "101+"

    assert snapshot.bucket(Decimal(0), snapshot.COST_BUCKETS) == "0"
    assert snapshot.bucket(Decimal("0.5"), snapshot.COST_BUCKETS) == "<1"
    assert snapshot.bucket(Decimal(1), snapshot.COST_BUCKETS) == "1-10"
    assert snapshot.bucket(Decimal(10), snapshot.COST_BUCKETS) == "10-50"
    assert snapshot.bucket(Decimal(50), snapshot.COST_BUCKETS) == "50-100"
    assert snapshot.bucket(Decimal(100), snapshot.COST_BUCKETS) == "100-250"
    assert snapshot.bucket(Decimal(250), snapshot.COST_BUCKETS) == "250-500"
    assert snapshot.bucket(Decimal(500), snapshot.COST_BUCKETS) == "500-1000"
    assert snapshot.bucket(Decimal(1000), snapshot.COST_BUCKETS) == "1000+"

    assert snapshot.bucket(0, snapshot.PRESENCE_BUCKETS) == "0"
    assert snapshot.bucket(29, snapshot.PRESENCE_BUCKETS) == "<30"
    assert snapshot.bucket(30, snapshot.PRESENCE_BUCKETS) == "30-120"
    assert snapshot.bucket(120, snapshot.PRESENCE_BUCKETS) == "120-360"
    assert snapshot.bucket(360, snapshot.PRESENCE_BUCKETS) == "360-720"
    assert snapshot.bucket(720, snapshot.PRESENCE_BUCKETS) == "720+"


def test_instance_block_contains_no_forbidden_fields(project):
    block = snapshot.build_instance_block()
    serialized = orjson.dumps(block).decode()

    import socket

    assert socket.gethostname() not in serialized
    assert project.directory not in serialized
    assert "/tmp/telemetry-snapshot-test" not in serialized


def test_day_block_contains_no_forbidden_fields(project):
    # A bogus/unresolvable selected_model must collapse to "unknown" — the raw
    # string is a per-session identifier and must never reach the payload,
    # which is exactly what would happen if it leaked as a dict key (§3.3).
    bogus_model = "definitely-not-a-real-model-id-xyz789"
    _make_session(project, "bogus-model-session", selected_model=bogus_model)

    block = snapshot.build_day_block(DAY, {})
    serialized = orjson.dumps(block).decode()

    import socket

    assert bogus_model not in serialized
    assert block["sessions_by_model_effort"] == {"claude_code": {"unknown": {"unknown": {"unknown": 1}}}}
    assert socket.gethostname() not in serialized
    assert project.directory not in serialized
    assert "/tmp/telemetry-snapshot-test" not in serialized


def test_model_family_falls_back_to_raw_sdk_model_id(project):
    # Sessions not created through TwiCC (external CLI runs, benchmarks) have
    # no agent-settings bundle (selected_model NULL) but carry the raw SDK
    # model id in Session.model — the family must resolve from it.
    _make_session(project, "external-session", selected_model=None, model="claude-opus-4-8")

    block = snapshot.build_day_block(DAY, {})

    assert block["sessions_by_model_effort"] == {"claude_code": {"opus": {"4.8": {"unknown": 1}}}}


def test_build_payload_returns_none_without_complete_unsent_day(project):
    today = snapshot.datetime.now(UTC).date()
    state = {
        "instance_id": "abc-123",
        "last_sent_date": today.isoformat(),
        "days": {},
    }
    assert snapshot.build_payload(state) is None


def test_build_payload_covers_complete_days_after_last_sent(project):
    today = snapshot.datetime.now(UTC).date()
    complete_day = today - timedelta(days=1)  # yesterday: the most recent complete UTC day
    last_sent = complete_day - timedelta(days=1)

    _make_session(
        project, "payload-session",
        created_at=datetime(complete_day.year, complete_day.month, complete_day.day, 9, tzinfo=UTC),
        selected_model="opus", effort="high", permission_mode="bypassPermissions",
    )

    state = {
        "instance_id": "abc-123",
        "last_sent_date": last_sent.isoformat(),
        "days": {complete_day.isoformat(): {"presence_minutes": 10, "peak_agents": 1}},
    }
    payload = snapshot.build_payload(state)

    assert payload is not None
    assert payload["schema"] == snapshot.SCHEMA_VERSION
    assert payload["instance_id"] == "abc-123"
    assert payload["days"][-1]["date"] == complete_day.isoformat()
    from twicc.providers.helpers import get_provider_helpers

    opus = get_provider_helpers("claude_code").find_model("opus")
    assert payload["days"][-1]["sessions_by_model_effort"] == {
        "claude_code": {"opus": {opus.version: {"high": 1}}}
    }
    # "today" itself is never a complete day.
    assert today.isoformat() not in [d["date"] for d in payload["days"]]


def _homes_config(**overrides):
    config = {"homes": [], "defaultHomeId": None, "hiddenHomeIds": [], "order": []}
    config.update(overrides)
    return config


def _home(home_id, *widgets):
    return {"id": home_id, "name": f"private name {home_id}", "maxColumns": 3, "modules": [
        {"key": f"w{index}", "type": "widget", "span": 1, "widget": {"bookmarkId": bookmark_id, "path": path}}
        for index, (bookmark_id, path) in enumerate(widgets)
    ]}


@pytest.mark.parametrize("overrides, expected", [
    ({}, "classic"),
    ({"defaultHomeId": "complete"}, "complete"),
    ({"defaultHomeId": "custom-mine", "homes": [_home("custom-mine")]}, "custom"),
    # A deleted home, or the board, is not a candidate: the first visible home in switcher order wins.
    ({"defaultHomeId": "custom-gone", "order": ["complete"]}, "complete"),
    ({"defaultHomeId": "twicc-artifacts-board", "homes": [_home("twicc-artifacts-board")]}, "classic"),
    # A hidden chosen home falls back the same way.
    ({"defaultHomeId": "complete", "hiddenHomeIds": ["complete"]}, "classic"),
    ({"hiddenHomeIds": ["classic"], "order": ["custom-mine"], "homes": [_home("custom-mine")]}, "custom"),
    ({"hiddenHomeIds": ["classic"], "homes": [_home("custom-mine")]}, "complete"),
    # Every home hidden: the default official home.
    ({"hiddenHomeIds": ["classic", "complete"]}, "classic"),
])
def test_default_home_resolution(overrides, expected):
    from twicc.homes import resolve_default_home_id

    resolved = resolve_default_home_id(_homes_config(**overrides))
    assert (resolved if resolved in ("classic", "complete") else "custom") == expected


def test_default_home_kind(project):
    custom = _homes_config(defaultHomeId="custom-mine", homes=[_home("custom-mine")])
    assert snapshot.build_homes_block(custom)["default_home"] == "custom"
    assert snapshot.build_homes_block(_homes_config(defaultHomeId="complete"))["default_home"] == "complete"


def test_homes_block_counts_custom_homes_and_distinct_live_widgets(project):
    session = _make_session(project, "widget-session")
    live = ArtifactBookmark.objects.create(
        session=session, project=project, relative_path="a/index.html", name="A", scope=PinMode.PROJECT,
    )
    config = _homes_config(homes=[
        _home("custom-one", (live.pk, "twicc_widget.html"), (live.pk, "twicc_widgets/b.html"), (live.pk + 99, "twicc_widget.html")),
        _home("custom-two", (live.pk, "twicc_widget.html")),
        _home("twicc-artifacts-board", (live.pk, "twicc_widgets/b.html"), (live.pk, "twicc_widgets/c.html")),
    ])

    block = snapshot.build_homes_block(config)

    # Two custom homes (the board is not one); three distinct widgets of an existing bookmark.
    assert block["custom_homes_bucket"] == "2"
    assert block["placed_widgets_bucket"] == "2-3"
    assert "private" not in orjson.dumps(block).decode()
    assert "custom-" not in orjson.dumps(block).decode()


def test_homes_block_skips_the_bookmark_query_without_widget(project, django_assert_num_queries):
    with django_assert_num_queries(0):
        block = snapshot.build_homes_block(_homes_config(homes=[_home("custom-one")]))
    assert block == {"default_home": "classic", "custom_homes_bucket": "1", "placed_widgets_bucket": "0"}


def test_instance_block_reads_the_homes_configuration(project, monkeypatch):
    monkeypatch.setattr(snapshot, "read_homes_config", lambda: _homes_config(
        defaultHomeId="custom-private", homes=[_home("custom-private")],
    ))
    block = snapshot.build_instance_block()
    assert block["default_home"] == "custom"
    assert block["custom_homes_bucket"] == "1"
    assert "custom-private" not in orjson.dumps(block).decode()


def test_home_and_widget_bucket_edges():
    for value, expected in [(0, "0"), (1, "1"), (2, "2"), (3, "3"), (4, "4-5"), (5, "4-5"),
                            (6, "6-10"), (10, "6-10"), (11, "11+")]:
        assert snapshot.bucket(value, snapshot.HOME_BUCKETS) == expected
    for value, expected in [(0, "0"), (1, "1"), (2, "2-3"), (3, "2-3"), (4, "4-5"), (5, "4-5"),
                            (6, "6-10"), (10, "6-10"), (11, "11-20"), (20, "11-20"), (21, "21-50"),
                            (50, "21-50"), (51, "51-100"), (100, "51-100"), (101, "101+")]:
        assert snapshot.bucket(value, snapshot.WIDGET_BUCKETS) == expected


def test_official_home_ids_mirror_the_frontend():
    import re
    from pathlib import Path

    from twicc.homes import OFFICIAL_HOME_IDS

    source = (Path(__file__).resolve().parents[1] / "frontend/src/homes/officialHomes.js").read_text()
    constants = dict(re.findall(r"^export const (\w+_HOME_ID) = '([^']+)'", source, re.MULTILINE))
    official = source[source.index("export const OFFICIAL_HOMES"):]
    ids = [constants.get(value, value.strip("'")) for value in re.findall(r"^        id: ([\w']+),", official, re.MULTILINE)]
    assert tuple(ids) == OFFICIAL_HOME_IDS
