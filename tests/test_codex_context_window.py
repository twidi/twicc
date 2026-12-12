"""Tests for the per-model Codex context window.

The window is a fixed property of the model (``CodexModelExtra.context_window``),
not a user choice: ``enforce_agent_settings_consistency`` pins ``context_max``
to the resolved model's window in both directions, the synced defaults are
re-clamped against the default model, and ``extract_runtime_fields`` recovers
the values from the JSONL ``task_started`` lines (published as 95% of the
nominal input window).

GPT-5.6 Sol and Terra are retired: they resolve to GPT-6 Sol and GPT-6.1 Terra.

NOTE: ``GPT_56_CONTEXT_WINDOW_TEMPORARILY_REDUCED`` is currently on — OpenAI
rolled the GPT-5.6 tiers back to the pre-5.6 272K, so the 5.6 tiers resolve to
272K here. The 372K plumbing stays wired up (catalogue value, ``372k`` form,
95%-recovery of a 353_400 published window) and is still exercised below; only
the live per-model resolution reflects the rollback. Flip the switch back and
these 272K expectations for the 5.6 tiers revert to 372K. GPT-6.1 Sol, GPT-6.1
Terra and GPT-6.2 Sol run a 500K window.
"""

import pytest

import twicc.synced_settings as ss
from twicc.providers.codex.helpers import CodexHelpers
from twicc.providers.helpers import AgentSettings


@pytest.fixture
def temp_settings(tmp_path, monkeypatch):
    """Isolate synced settings so the default-model fallback is deterministic."""
    path = tmp_path / "settings.json"
    monkeypatch.setattr(ss, "get_synced_settings_path", lambda: path)
    ss._cache.clear()
    yield path
    ss._cache.clear()


@pytest.fixture
def helpers():
    return CodexHelpers()


# ─── selected_model_context_window ──────────────────────────────────────────

@pytest.mark.parametrize(
    ("selected_model", "expected"),
    [
        ("gpt-astra", 272_000),  # latest of family gpt-astra = gpt-6.3-astra
        ("gpt-astra-6.2", 272_000),
        ("gpt-astra-6", 272_000),
        ("gpt-sol", 500_000),    # latest of family gpt-sol = gpt-6.2-sol
        ("gpt-sol-6.1", 500_000),
        ("gpt-sol-6", 272_000),
        ("gpt-luna", 272_000),   # latest of family gpt-luna = gpt-6-luna
        # GPT-5.6 tiers temporarily rolled back to 272K (see module docstring).
        ("gpt-sol-5.6", 272_000),
        ("gpt-terra", 500_000),  # latest of family gpt-terra = gpt-6.1-terra
        ("gpt-terra-5.6", 272_000),
        ("gpt-luna-5.6", 272_000),
        ("gpt", 272_000),        # latest of family gpt = gpt-5.5
        ("gpt-5.4", 272_000),
        ("gpt-mini", 272_000),
    ],
)
def test_selected_model_context_window(helpers, selected_model, expected):
    assert helpers.selected_model_context_window(selected_model) == expected


def test_astra_alias_resolves_to_the_codex_model(helpers):
    assert helpers.resolve_sdk_model("gpt-astra") == "gpt-6.3-astra"
    assert helpers.resolve_sdk_model("gpt-astra-6.2") == "gpt-6.2-astra"
    assert helpers.resolve_sdk_model("gpt-astra-6") == "gpt-6-astra"
    constraints = helpers.get_agent_settings_constraints()["effort"]
    assert "gpt-astra" in constraints["max"]
    assert "gpt-astra" not in constraints["ultra"]


@pytest.mark.parametrize(
    ("selected_model", "sdk_model"),
    [
        # Bare tier aliases follow the latest generation; GPT-6 has no Terra, GPT-6.1 does.
        ("gpt-sol", "gpt-6.2-sol"),
        ("gpt-sol-6.1", "gpt-6.1-sol"),
        ("gpt-sol-6", "gpt-6-sol"),
        ("gpt-luna", "gpt-6-luna"),
        ("gpt-terra", "gpt-6.1-terra"),
        # Retired 5.6 tiers fall back to the nearest model by weight.
        ("gpt-terra-5.6", "gpt-6.1-terra"),
        ("gpt-sol-5.6", "gpt-6-sol"),
        # GPT-5.6 Luna stays reachable through its versioned alias.
        ("gpt-luna-5.6", "gpt-5.6-luna"),
    ],
)
def test_gpt6_tier_aliases_resolve_to_the_codex_model(helpers, selected_model, sdk_model):
    assert helpers.resolve_sdk_model(selected_model) == sdk_model


def test_gpt6_tiers_effort_support(helpers):
    constraints = helpers.get_agent_settings_constraints()["effort"]
    assert {"gpt-sol", "gpt-luna"} <= set(constraints["max"])
    # ``ultra`` stays disabled product-wide (ULTRA_EFFORT_TEMPORARILY_DISABLED).
    assert "gpt-sol" not in constraints["ultra"]


def test_context_window_unknown_model_falls_back_to_default(helpers, temp_settings):
    # Synced default model is gpt-sol (SYNCED_SETTINGS_DEFAULTS), i.e. GPT-6.2 Sol,
    # whose window is 500K.
    assert helpers.SYNCED_SETTINGS_DEFAULTS["codexDefaultContextMax"] == 500_000
    assert helpers.selected_model_context_window("no-such-model") == 500_000
    assert helpers.selected_model_context_window(None) == 500_000


# ─── enforce_agent_settings_consistency ─────────────────────────────────────

def test_enforce_pins_window_down_for_56_model_during_rollback(helpers):
    # While the GPT-5.6 window is rolled back to 272K, a stale 372K value on a
    # 5.6 tier is pinned back down to the temporary window.
    s = AgentSettings(selected_model="gpt-luna-5.6", context_max=372_000)
    assert helpers.enforce_agent_settings_consistency(s).context_max == 272_000


@pytest.mark.parametrize("selected_model", ["gpt-sol", "gpt-sol-6.1", "gpt-terra"])
def test_enforce_pins_window_up_for_500k_models(helpers, selected_model):
    # GPT-6.2 Sol, GPT-6.1 Sol and GPT-6.1 Terra run 500K: a 272K value stored
    # before the window grew is pinned up.
    s = AgentSettings(selected_model=selected_model, context_max=272_000)
    assert helpers.enforce_agent_settings_consistency(s).context_max == 500_000


def test_enforce_pins_window_down_when_leaving_a_500k_model(helpers):
    # GPT-6.3 Astra keeps the 272K window.
    s = AgentSettings(selected_model="gpt-astra", context_max=500_000)
    assert helpers.enforce_agent_settings_consistency(s).context_max == 272_000


def test_enforce_pins_window_down_for_272k_model(helpers):
    # Bidirectional, unlike Claude's 1M cap: a 372K value on a 272K model
    # is replaced too.
    s = AgentSettings(selected_model="gpt-sol-6", context_max=372_000)
    assert helpers.enforce_agent_settings_consistency(s).context_max == 272_000


def test_enforce_leaves_none_context_max_untouched(helpers):
    s = AgentSettings(selected_model="gpt-terra", context_max=None)
    assert helpers.enforce_agent_settings_consistency(s).context_max is None


def test_enforce_matching_window_returns_same_instance(helpers):
    # gpt-luna-5.6 resolves to 272K during the rollback, so a matching value is a no-op.
    s = AgentSettings(selected_model="gpt-luna-5.6", context_max=272_000)
    assert helpers.enforce_agent_settings_consistency(s) is s
    s = AgentSettings(selected_model="gpt-sol", context_max=500_000)
    assert helpers.enforce_agent_settings_consistency(s) is s


def test_enforce_combines_effort_demotion_and_window_pin(helpers):
    # GPT-6 Luna: max but no ultra, native 272K window — neither depends on a
    # retirement date nor on the temporary ultra / GPT-5.6 rollbacks.
    s = AgentSettings(selected_model="gpt-luna", effort="ultra", context_max=372_000)
    adjusted = helpers.enforce_agent_settings_consistency(s)
    assert adjusted.effort == "max"
    assert adjusted.context_max == 272_000


# ─── enforce_synced_settings_consistency ────────────────────────────────────

def test_synced_context_reclamped_against_default_model(helpers, temp_settings):
    synced = {"codexDefaultModel": "gpt-sol-6", "codexDefaultContextMax": 372_000}
    helpers.enforce_synced_settings_consistency(synced, dict(synced))
    assert synced["codexDefaultContextMax"] == 272_000


def test_synced_context_not_written_back_when_absent_from_changes(helpers, temp_settings):
    # Base contract: never mutate a key the client didn't send.
    synced = {"codexDefaultModel": "gpt-sol-6", "codexDefaultContextMax": 372_000}
    helpers.enforce_synced_settings_consistency(synced, {"codexDefaultModel": "gpt-sol-6"})
    assert synced["codexDefaultContextMax"] == 372_000


# ─── choices / constraints catalogue ────────────────────────────────────────

def test_context_max_choices_derived_from_live_windows(helpers):
    # Derived from the registry: during the GPT-5.6 rollback no model is at
    # 372K, so 372K drops out of the catalogue entirely (it returns on revert).
    assert helpers.get_agent_settings_choices()["context_max"] == [272_000, 500_000]


def test_constraints_map_each_window_to_its_models(helpers):
    # During the GPT-5.6 rollback 372K is no longer a catalogue value, so only
    # the 272K and 500K buckets are present.
    constraints = helpers.get_agent_settings_constraints()["context_max"]
    assert set(constraints[272_000]) == {
        "gpt-astra-6.3", "gpt-astra-6.2", "gpt-astra", "gpt-astra-6", "gpt-sol-6", "gpt-luna-6",
        "gpt-5.5", "gpt", "gpt-5.4", "gpt-mini-5.4", "gpt-mini",
        "gpt-sol-5.6", "gpt-terra-5.6", "gpt-luna-5.6", "gpt-luna",
    }
    assert set(constraints[500_000]) == {
        "gpt-sol-6.2", "gpt-sol", "gpt-sol-6.1", "gpt-terra-6.1", "gpt-terra",
    }
    assert 372_000 not in constraints


# ─── extract_runtime_fields (task_started window recovery) ──────────────────

@pytest.mark.parametrize(
    ("published", "expected"),
    [
        (258_400, 272_000),  # pre-5.6: 272K x 0.95
        (353_400, 372_000),  # GPT-5.6 tiers: 372K x 0.95
        (475_000, 500_000),  # GPT-6.1 Sol and Terra, GPT-6.2 Sol: 500K x 0.95
    ],
)
def test_runtime_window_recovered_from_task_started(published, expected):
    from twicc.providers.codex.compute import CodexSessionCompute

    line = {
        "type": "event_msg",
        "payload": {"type": "task_started", "model_context_window": published},
    }
    assert CodexSessionCompute().extract_runtime_fields(line)["context_max"] == expected


# ─── CLI alias resolution (--context-max) ───────────────────────────────────

class _FakeBootstrap:
    """Duck-typed ProviderBootstrap built from the live Codex catalogue."""

    def __init__(self, helpers):
        self.agent_settings_categories = {
            k.value if hasattr(k, "value") else k: v
            for k, v in helpers.AGENT_SETTINGS_CATEGORIES.items()
        }
        self.agent_settings_choices = helpers.get_agent_settings_choices()
        self.agent_settings_aliases = helpers.AGENT_SETTINGS_ALIASES
        self.model_registry = helpers.serialize_model_registry()
        self.untrusted_permission_modes = list(helpers.UNTRUSTED_PERMISSION_MODES)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("min", 272_000),
        ("max", 500_000),
        ("272k", 272_000),
        ("372k", 372_000),
        ("500k", 500_000),
    ],
)
def test_cli_context_max_alias_resolution(helpers, raw, expected):
    from twicc.cli._drop_request.aliases import resolve_overrides

    resolved, errors = resolve_overrides({"context_max": raw}, _FakeBootstrap(helpers))
    assert errors == []
    assert resolved["context_max"] == expected


# ─── Live slices persist the JSONL window ───────────────────────────────────

@pytest.mark.django_db(transaction=True)
def test_live_slice_persists_the_window_read_from_task_started(tmp_path):
    import orjson

    from twicc.core.enums import Provider
    from twicc.core.models import Project, Session
    from twicc.providers.codex.compute import CodexSessionCompute
    from twicc.providers.live_sync import LiveSyncLimits

    def task_started(window):
        return orjson.dumps({"timestamp": "2026-11-22T10:00:00.000Z", "type": "event_msg",
                             "payload": {"type": "task_started", "model_context_window": window}}) + b"\n"

    session = Session.objects.create(id="s", project=Project.objects.create(id="p"), provider=Provider.CODEX,
                                     context_max=272_000)
    path = tmp_path / "s.jsonl"
    path.write_bytes(task_started(475_000))
    compute = CodexSessionCompute()
    compute.sync_session_slice(session.id, path, limits=LiveSyncLimits())
    session.refresh_from_db()
    assert session.context_max == 500_000

    # A slice without a window keeps the persisted one.
    with path.open("ab") as stream:
        stream.write(b'{"timestamp": "2026-11-22T10:00:01.000Z", "type": "event_msg", "payload": {"type": "other"}}\n')
    compute.sync_session_slice(session.id, path, limits=LiveSyncLimits())
    session.refresh_from_db()
    assert session.context_max == 500_000
