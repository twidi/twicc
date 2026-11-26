"""
Codex implementation of :class:`BaseProviderHelpers`.

Centralizes the per-provider surface that the core consumes through the
provider helpers registry.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from decimal import Decimal
from typing import TYPE_CHECKING, Any, ClassVar

import orjson
from django.conf import settings

from twicc.core.content_storage.readers import effective_current, load_current
from twicc.core.enums import Provider
from twicc.core.ui_messages import ui_message_text
from twicc.pricing import FamilyPrices
from twicc.providers.message_text import clean_message_text
from twicc.providers.helpers import (
    AgentSettingCategory,
    AgentSettings,
    AttachmentPolicy,
    BaseProviderHelpers,
    ModelVersion,
    StatuspageConfig,
    humanize_identifier,
)

from .constants import (
    AGENT_SETTINGS_ALIASES as _AGENT_SETTINGS_ALIASES,
    AGENT_SETTINGS_CATEGORIES as _AGENT_SETTINGS_CATEGORIES,
    AGENT_SETTINGS_DESCRIPTIONS as _AGENT_SETTINGS_DESCRIPTIONS,
    AGENT_SETTINGS_FIELDS_MAPPING as _AGENT_SETTINGS_FIELDS_MAPPING,
    MODEL_VERSIONS as _MODEL_VERSIONS,
    SYNCED_SETTINGS_DEFAULTS as _SYNCED_SETTINGS_DEFAULTS,
    UNTRUSTED_PERMISSION_MODE_SYNCED_KEY as _UNTRUSTED_PERMISSION_MODE_SYNCED_KEY,
    UNTRUSTED_PERMISSION_MODES as _UNTRUSTED_PERMISSION_MODES,
)
from .canonical import (
    agent_message_phase,
    agent_message_text,
    canonical_call_id,
    canonical_result_item,
    completed_item,
    user_message_text,
)
from .pricing import extract_model_info

logger = logging.getLogger(__name__)


# Wrapper-level types and their tool-result payload sub-types. Mirrors
# the discovery rules in ``codex.compute``; kept inline to avoid a
# cross-module dependency for these tiny lookups. Two shapes carry a
# tool_result and pair with their function_call by ``call_id``:
# - ``response_item.{function_call_output, custom_tool_call_output}`` —
#   the LLM-facing output string of a standard / custom function call.
# - ``event_msg.item_completed`` carrying a canonical ``FileChange`` or
#   ``McpToolCall`` item (see :mod:`.canonical`). ``CommandExecution``
#   items are intentionally not *returned* as results: we reconstruct shell
#   transcripts from the chain of function_call_output rows instead. An
#   exited process's item is linked to its call (it closes the chain, see
#   ``codex.compute._command_execution_end``) but carries no body to show.
_TYPE_RESPONSE_ITEM = "response_item"
_TYPE_EVENT_MSG = "event_msg"
_RESPONSE_TOOL_RESULT_PAYLOAD_TYPES = frozenset({"function_call_output", "custom_tool_call_output"})

# The two ``AgentMessage.phase`` values Codex emits: the final answer role
# and commentary between tool calls. Async delivery never closes a turn. Both are matched
# explicitly so a third value Codex might add reports "unknown" instead of
# silently joining one camp — same rule as Claude's ``stop_reason`` sets.
# The top-level record Codex writes at each compaction (``codex.compute._TYPE_COMPACTED``). Its type
# key comes right after ``timestamp`` (and ``ordinal``): looking for the marker in the line's first
# characters keeps every other line unparsed.
_COMPACTED_TYPE = "compacted"
_COMPACTED_MARKER = '"compacted"'
_COMPACTED_MARKER_SPAN = 512
# Its copies of the conversation, never read by TwiCC (it reads only the record type and
# ``payload.message``): the kept context with every image again (``replacement_history``, up to
# 17 MB, with its per-entry ``replacement_history_metadata``) and the safety reviewer's own history
# (``guardian_history``, up to 6 MB). Written at each compaction and in each forked subagent.
_COMPACTED_UNREAD_KEYS = ("replacement_history", "replacement_history_metadata", "guardian_history")
_FINAL_ANSWER_PHASE = "final_answer"
_COMMENTARY_PHASE = "commentary"

if TYPE_CHECKING:
    from twicc.agent.completion_types import NativeMessageRef
    from twicc.core.models import SessionItem


AGENT_SETTINGS_CHOICES: dict[str, list] = {
    # ``max`` and ``ultra`` are model-gated (see ``CONSTRAINT_FLAG_MAPPING``):
    # this catalogue is model-agnostic, the constraints narrow it per model.
    "effort": ["low", "medium", "high", "xhigh", "max", "ultra"],
    "permission_mode": ["read_only", "strict", "auto", "autonomous", "auto_review", "yolo"],
    "fast_mode": [True, False],
    # One entry per distinct ``CodexModelExtra.context_window`` value, derived
    # from the live registry so it never lists a window no model runs. Unlike
    # Claude's 200K/1M these are not a user choice: the window is pinned to the
    # model by ``enforce_agent_settings_consistency`` (272K for GPT-6, GPT-6.2
    # Astra and pre-5.6, 372K for the GPT-5.6 tiers, 500K for GPT-6.1 Sol and
    # Terra and GPT-6.2 Sol); the catalogue only tells validation
    # which concrete values exist. While ``GPT_56_CONTEXT_WINDOW_TEMPORARILY_REDUCED`` is on the
    # 5.6 tiers run at 272K, so 372K drops out here and reappears on revert — no
    # extra edit needed, the single backend switch drives it.
    "context_max": sorted(
        {mv.provider_extra.context_window for mv in _MODEL_VERSIONS if mv.provider_extra is not None}
    ),
}


# Native delivery of web composer attachments (design 2026-10-03 §6.3). Codex has no
# document input: only images are native. 1,500 images is the public API's per-request
# limit; there is no per-image byte limit. Codex has no hybrid mode nor platform switch,
# so the hybrid and third-party values repeat the plain ones.
ATTACHMENT_POLICY = AttachmentPolicy(
    native_kinds=frozenset({"image"}),
    hybrid_native_kinds=frozenset({"image"}),
    pdf_native_max_bytes=None,
    text_native_max_bytes=None,
    max_native_items=1500,
    max_native_items_1m=1500,
    volume_budget=16 * 1024 * 1024,
    volume_budget_third_party=16 * 1024 * 1024,
    image_long_edge=2576,
    per_image_base64_limit=None,
    per_image_base64_limit_third_party=None,
)


_SYSTEM_PROMPT_STATIC_ADDENDUM = """\
## Generated images

Images from the `image_generation` tool are already shown to the user — TwiCC
renders each inline from its base64. No need to copy them into the artifacts dir
for the user to see them; only save a copy if the user asks for it.
"""


async def _broadcast_flagged_session(job) -> None:
    """Push the session row after a flag job changed what the UI shows.

    ``unavailable_reason`` and a reset ``compute_version`` are both read by
    the frontend from ``session_updated`` (the unavailable notice, the
    "being prepared" state that gates live items and triggers the reload
    once the rebuild lands). The jobs run outside any compute, so nothing
    else broadcasts the row.
    """
    if job.future.cancelled() or job.future.exception() is not None or not job.future.result():
        return
    from twicc.providers.db_writer import broadcast_session_updated

    await broadcast_session_updated(job.session_id)


class CodexHelpers(BaseProviderHelpers):
    """Helpers for sessions produced by the Codex CLI."""

    def drop_unread_source_parts(self, parsed: dict) -> bool:
        # A ``compacted`` record keeps everything but its history copies (``_COMPACTED_UNREAD_KEYS``).
        if parsed.get("type") != _COMPACTED_TYPE:
            return False
        payload = parsed.get("payload")
        if not isinstance(payload, dict):
            return False
        dropped = [key for key in _COMPACTED_UNREAD_KEYS if key in payload]
        for key in dropped:
            del payload[key]
        return bool(dropped)

    def source_line(self, line: str) -> str:
        # The record type sits in the first keys of a rollout line: other lines are never parsed here.
        if _COMPACTED_MARKER not in line[:_COMPACTED_MARKER_SPAN]:
            return line
        try:
            parsed = orjson.loads(line)
        except orjson.JSONDecodeError:
            return line
        if not isinstance(parsed, dict) or not self.drop_unread_source_parts(parsed):
            return line
        return orjson.dumps(parsed).decode()

    def is_command_message(self, content: str) -> bool:
        from .compute import is_command_message

        return is_command_message(content)


    def normalize_pending_request(self, pending, *, raw: bool = False) -> dict:
        from .pending_question import normalize_pending_request

        return normalize_pending_request(pending, raw=raw)

    def build_question_response(self, pending, *, action: str, answers: dict):
        from .pending_question import build_question_response

        return build_question_response(pending, action=action, answers=answers)

    def get_spawn_display_name(self, item, tool_use_id) -> str | None:
        """``Frontend reader`` from the ``spawn_agent`` call's ``task_name``.

        Multi-agent v2 only: the parent names each delegation, and that name is
        unique where the nickname is not (three agents of one session all
        answer to ``Epicurus``). A v1 spawn carries no name at all — only its
        ``message``, which is the whole prompt — so it falls back to the
        nickname downstream.
        """
        from .compute import _SPAWN_AGENT_FUNCTION_NAME

        try:
            load_current([item])
            parsed = orjson.loads(effective_current(item))
        except (orjson.JSONDecodeError, TypeError):
            return None
        if not isinstance(parsed, dict):
            return None
        payload = parsed.get("payload") if isinstance(parsed.get("payload"), dict) else parsed
        if payload.get("name") != _SPAWN_AGENT_FUNCTION_NAME or payload.get("call_id") != tool_use_id:
            return None
        arguments = payload.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = orjson.loads(arguments)
            except orjson.JSONDecodeError:
                return None
        if not isinstance(arguments, dict):
            return None
        task_name = arguments.get("task_name")
        return humanize_identifier(task_name) or None if isinstance(task_name, str) else None

    provider: ClassVar[Provider] = Provider.CODEX
    LABEL: ClassVar[str] = "Codex"
    SYSTEM_PROMPT_STATIC_ADDENDUM: ClassVar[str] = _SYSTEM_PROMPT_STATIC_ADDENDUM

    # Constants are defined in ``.constants`` (Django-free module) so the
    # CLI's ``--help`` enrichment can read them without ``django.setup()``.
    # Re-exposed as ClassVars to preserve the existing ``self.XXX`` access
    # patterns used throughout the codebase.
    SYNCED_SETTINGS_DEFAULTS: ClassVar[dict] = _SYNCED_SETTINGS_DEFAULTS
    AGENT_SETTINGS_CATEGORIES: ClassVar[dict[AgentSettingCategory, list[str]]] = _AGENT_SETTINGS_CATEGORIES
    AGENT_SETTINGS_FIELDS_MAPPING: ClassVar[dict[str, str]] = _AGENT_SETTINGS_FIELDS_MAPPING
    AGENT_SETTINGS_DESCRIPTIONS: ClassVar[dict[str, dict]] = _AGENT_SETTINGS_DESCRIPTIONS
    AGENT_SETTINGS_ALIASES: ClassVar[dict[str, dict[str, str]]] = _AGENT_SETTINGS_ALIASES

    # Codex permission modes that do not require interactive approval.
    NON_INTERACTIVE_PERMISSION_MODES: ClassVar[frozenset[str]] = frozenset({"yolo", "strict"})

    # Permission modes allowed in untrusted projects + the synced key of the
    # untrusted default (see ``.constants`` for the rationale).
    UNTRUSTED_PERMISSION_MODES: ClassVar[frozenset[str]] = _UNTRUSTED_PERMISSION_MODES
    UNTRUSTED_PERMISSION_MODE_SYNCED_KEY: ClassVar[str | None] = _UNTRUSTED_PERMISSION_MODE_SYNCED_KEY

    # Polled every 5 minutes by ``codex.usage_task`` against ChatGPT's
    # ``/backend-api/wham/usage`` endpoint (the same one the Codex CLI's
    # /status command hits) to refresh the 5-hour and weekly quotas.
    USAGE_SYNC_INTERVAL: ClassVar[int | None] = 5 * 60

    # OpenAI's status page (incident.io, Statuspage-v2-compatible endpoint).
    # Codex CLI traffic goes through the "Codex API" component, the most
    # direct signal for this provider's runtime.
    STATUSPAGE: ClassVar[StatuspageConfig | None] = StatuspageConfig(
        components_url="https://status.openai.com/api/v2/components.json",
        component_name="Codex API",
    )

    # Daily quota warm-up time lives in the synced settings under this key
    # ("HH:MM", empty = off). See :meth:`warm_up_quota`.
    QUOTA_WAKEUP_SETTING_KEY: ClassVar[str | None] = "codexQuotaWakeupTime"

    # The session JSONL files live under ``<codex home>/sessions/`` (one
    # folder per ``YYYY/MM/DD`` — not per project, unlike Claude Code — with
    # one ``rollout-*.jsonl`` per session): read via
    # ``twicc.provider_homes.codex_sessions_dir()`` at call time, never an
    # import-time constant (the home is configurable per instance).

    OPENROUTER_MODEL_PREFIX: ClassVar[str | None] = "openai/"

    # Per-(field, value) capability flag in :class:`CodexModelExtra` gating the
    # value. Values not listed here are universally available. GPT-5.6's two
    # extra effort levels are the only model-gated values Codex has; the exact
    # per-model set comes from the CLI (``model/list``), not from the tier name.
    CONSTRAINT_FLAG_MAPPING: ClassVar[dict[tuple[str, Any], str]] = {
        ("effort", "ultra"): "supports_effort_ultra",
        ("effort", "max"):   "supports_effort_max",
        ("fast_mode", True):   "supports_fast",
    }

    # Per-family default prices (USD per million tokens) — fallback when no
    # ``ModelPrice`` row matches and no other version of the same family is
    # in the DB. Covers the families Codex CLI actually runs: Astra, the pre-5.6
    # ``gpt`` / ``gpt-codex`` / ``gpt-codex-max``, plus one bucket per tier
    # (each tier is its own family, priced at its latest version). Other
    # OpenAI families (``gpt-pro``, …) get parsed correctly by
    # :meth:`extract_family_and_version` but rely entirely on the synced
    # OpenRouter rows since Codex CLI doesn't run them today.
    #
    # Cache writes: OpenRouter exposes no ``input_cache_write`` price for the
    # pre-5.6 OpenAI models (hence their zeros), but does for the GPT-6 and
    # GPT-5.6 tiers — 1.25x the uncached input rate, with no 5m/1h split (that
    # distinction is Anthropic's). The figures below mirror the synced rows. They stay inert
    # either way: :func:`codex.pricing.to_token_usage` always reports zero
    # cache-write tokens, because OpenAI's Responses counters have no such
    # bucket. Keep them honest anyway, so the fallback never understates a cost
    # if those tokens ever start being counted.
    DEFAULT_FAMILY_PRICES: ClassVar[dict[str, FamilyPrices]] = {
        "gpt-astra": FamilyPrices(  # gpt-6.2-astra pricing (gpt-6-astra: $10/$50, cache read 1.00)
            input_price=Decimal("8.00"),
            output_price=Decimal("40.00"),
            cache_read_price=Decimal("0.40"),
            cache_write_5m_price=Decimal("10.00"),
            cache_write_1h_price=Decimal("10.00"),
        ),
        "gpt": FamilyPrices(  # gpt-5.5 pricing (the family's latest; gpt-5.4 retires 2026-08-31)
            input_price=Decimal("5.00"),
            output_price=Decimal("30.00"),
            cache_read_price=Decimal("0.50"),
            cache_write_5m_price=Decimal(0),
            cache_write_1h_price=Decimal(0),
        ),
        "gpt-codex": FamilyPrices(  # gpt-5-codex pricing
            input_price=Decimal("1.25"),
            output_price=Decimal("10.00"),
            cache_read_price=Decimal("0.125"),
            cache_write_5m_price=Decimal(0),
            cache_write_1h_price=Decimal(0),
        ),
        "gpt-codex-max": FamilyPrices(  # gpt-5.1-codex-max pricing
            input_price=Decimal("1.25"),
            output_price=Decimal("10.00"),
            cache_read_price=Decimal("0.125"),
            cache_write_5m_price=Decimal(0),
            cache_write_1h_price=Decimal(0),
        ),
        "gpt-sol": FamilyPrices(  # gpt-6.2-sol and gpt-6.1-sol pricing (gpt-6-sol reads cache at 0.20)
            input_price=Decimal("2.00"),
            output_price=Decimal("10.00"),
            cache_read_price=Decimal("0.10"),
            cache_write_5m_price=Decimal("2.50"),
            cache_write_1h_price=Decimal("2.50"),
        ),
        "gpt-terra": FamilyPrices(  # gpt-6.1-terra pricing
            input_price=Decimal("1.00"),
            output_price=Decimal("5.00"),
            cache_read_price=Decimal("0.05"),
            cache_write_5m_price=Decimal("1.25"),
            cache_write_1h_price=Decimal("1.25"),
        ),
        "gpt-luna": FamilyPrices(  # gpt-6-luna pricing
            input_price=Decimal("0.10"),
            output_price=Decimal("0.50"),
            cache_read_price=Decimal("0.01"),
            cache_write_5m_price=Decimal("0.125"),
            cache_write_1h_price=Decimal("0.125"),
        ),
    }

    MODEL_VERSIONS: ClassVar[list[ModelVersion]] = _MODEL_VERSIONS

    # Env vars Codex injects into the *commands it runs under its sandbox*
    # (verified empirically on Linux: ``codex sandbox env`` only sets
    # ``CODEX_SANDBOX_NETWORK_DISABLED``; ``CODEX_SANDBOX`` itself is the
    # macOS/seatbelt marker). When TwiCC is launched from inside such a
    # sandboxed command (e.g. a Codex agent restarting TwiCC), these would
    # be inherited and make a freshly-spawned Codex CLI think it is already
    # inside a sandbox. Each var name *starts with* one of these prefixes.
    #
    # These are deliberately narrow — NOT a blanket ``CODEX_`` — so user
    # config / auth (``CODEX_HOME``, ``CODEX_API_KEY``, ``CODEX_*_TOKEN``,
    # ``CODEX_*_URL``, ``CODEX_OSS_*``, ``CODEX_CA_*`` …) is left untouched
    # and still reaches the spawned Codex CLI. ``CODEX_ESCALATE`` /
    # ``CODEX_NETWORK_`` are runtime sandbox/exec state (never config) and
    # are included as zero-risk insurance against the in-session exec path
    # injecting them under approval configs we could not reproduce here.
    _ENV_VAR_PREFIXES: ClassVar[tuple[str, ...]] = (
        "CODEX_SANDBOX",
        "CODEX_ESCALATE",
        "CODEX_NETWORK_",
    )

    def purge_env_vars(self, env: dict) -> None:
        """Strip Codex sandbox/exec env vars from ``env`` in place.

        See :attr:`_ENV_VAR_PREFIXES` for the affected names (and why the
        prefixes are narrow rather than a blanket ``CODEX_``). Called
        before TwiCC spawns any subprocess (login shell, tmux server, the
        provider CLI itself) that must start with a clean Codex
        environment.
        """
        for key in list(env):
            if key.startswith(self._ENV_VAR_PREFIXES):
                del env[key]

    @property
    def current_compute_version(self) -> int | None:
        """Return :data:`settings.CODEX_COMPUTE_VERSION`.

        Classifies user/assistant messages, tool_use lines
        (function_call / custom_tool_call), and pairs each tool_use with
        its result through the inherited ``ToolResultLink`` machinery.
        Canonical ``FileChange`` / ``McpToolCall`` completed items get
        their own ``ToolResultLink`` row alongside the matching
        ``function_call_output``.
        ``exec_command_end`` is no longer persisted by Codex CLI, so for
        long-running shells we instead chain the parent ``exec_command``
        and every ``write_stdin`` polling output onto a single
        ``tool_use_id`` via :meth:`CodexSessionCompute.remap_tool_result_id`.
        Every other JSONL line goes to ``ItemKind.SYSTEM``. Bump this
        constant when the pipeline learns a new mapping so existing
        sessions are recomputed.
        """
        return settings.CODEX_COMPUTE_VERSION

    def get_agent_settings_choices(self) -> dict[str, list]:
        return AGENT_SETTINGS_CHOICES

    def get_attachment_policy(self) -> AttachmentPolicy:
        return ATTACHMENT_POLICY

    def validate_usage_file_payload(self, payload: dict) -> tuple[bool, str]:
        """Accept a payload that has the shape of a Codex ``wham/usage`` response.

        The cross-provider envelope (``twicc.usage.validate_usage_file``)
        already asserts existence + JSON object; here we only check
        for the Codex-specific top-level ``rate_limit`` block, which is
        what :func:`twicc.providers.codex.usage.save_usage_snapshot`
        reads from. We don't drill into ``primary_window`` /
        ``secondary_window`` because both can legitimately be missing
        when the user has never consumed any quota in the matching
        window.
        """
        from .usage import USAGE_REQUIRED_KEYS

        missing = USAGE_REQUIRED_KEYS - payload.keys()
        if missing:
            return False, ui_message_text(f"Missing required keys: {', '.join(sorted(missing))}",
                                          "backend.codex.usageMissingKeys", {"keys": ", ".join(sorted(missing))})
        return True, ui_message_text("Valid Codex usage file", "backend.codex.usageFileValid")

    def extract_family_and_version(
        self, model_id: str,
    ) -> tuple[str | None, str | None]:
        """Parse an OpenAI OpenRouter ``model_id`` into ``(family, version)``.

        Handles the layout used by every OpenAI entry on OpenRouter:
        ``openai/gpt-<version>[-<variant>...]`` where ``<version>`` is
        the dotted-numeric portion (``"5"``, ``"5.1"``, ``"5.4"``) and
        the optional variant suffix names a pricing-equivalence bucket
        folded into the family so siblings under the same variant
        share a single fallback bucket:

        - ``openai/gpt-5-codex``       → ``("gpt-codex", "5")``
        - ``openai/gpt-5.1-codex-max`` → ``("gpt-codex-max", "5.1")``
        - ``openai/gpt-5.4``           → ``("gpt", "5.4")``
        - ``openai/gpt-5.4-mini``      → ``("gpt-mini", "5.4")``
        - ``openai/gpt-5.5-pro``       → ``("gpt-pro", "5.5")``

        Returns ``(None, None)`` for ids that don't follow the
        ``gpt-<version>...`` pattern: missing ``openai/`` prefix, bare
        prefix without a body, non-numeric first segment
        (``openai/gpt-audio``, ``openai/gpt-chat-latest``,
        ``openai/gpt-oss-120b``), version mixing digits with letters
        (``openai/gpt-4o``, ``openai/gpt-4o-mini``), or anything outside
        the ``openai/gpt-`` namespace (``openai/o3-deep-research``,
        ``anthropic/claude-opus-4.5``).
        """
        prefix = "openai/"
        if not model_id.startswith(prefix):
            return None, None
        info = extract_model_info(model_id.removeprefix(prefix))
        if info is None:
            return None, None
        return info.family, info.version

    def serialize_model(self, model: str | None) -> dict | None:
        """Serialize a Codex model identifier as ``{raw, family, version}``.

        Returns ``None`` for an empty input. Defers to
        :func:`extract_model_info` so the wire shape matches the
        pricing-equivalence buckets used by
        :meth:`extract_family_and_version` (e.g. ``"gpt-5-codex"`` →
        family ``"gpt-codex"`` on both sides). Falls back to
        ``{raw, None, None}`` when the format is not recognised.
        """
        if not model:
            return None
        info = extract_model_info(model)
        if info is None:
            return {"raw": model, "family": None, "version": None}
        return {"raw": model, "family": info.family, "version": info.version}

    # ------------------------------------------------------------------
    # Model registry — alias resolution
    # ------------------------------------------------------------------

    def find_model(self, identifier: str) -> ModelVersion | None:
        """Look up a Codex model by its ``selected_model`` alias.

        ``Session.selected_model`` (and the WS / preset wire) stores the
        compact alias produced by :meth:`selected_model_value`, not the
        SDK ``full_name``:

        - ``"gpt"``       → latest of family ``gpt`` (gpt-5.5 today)
        - ``"gpt-5.4"``   → versioned alias (family=gpt, version=5.4)
        - ``"gpt-mini"``  → latest of family ``gpt-mini`` (gpt-5.4-mini today)

        We check the bare alias first to disambiguate family names that
        themselves contain a dash (``"gpt-mini"``), then fall back to the
        versioned form. The base implementation matches on ``full_name``
        which would never hit our alias-shaped identifiers.
        """
        for mv in self.MODEL_VERSIONS:
            if mv.latest and mv.model == identifier:
                return mv
        for mv in self.MODEL_VERSIONS:
            if identifier == f"{mv.model}-{mv.version}":
                return mv
        return None

    def resolve_sdk_model(self, selected_model: str | None) -> str | None:
        """Resolve a ``selected_model`` alias to the Codex SDK model name.

        The SDK's ``thread_start(model=...)`` expects an exact id such as
        ``"gpt-5.5"`` or ``"gpt-5.4-mini"``, but our wire-side identifiers
        are aliases (see :meth:`find_model`). When the alias matches a
        known entry, return its ``full_name``; otherwise pass the input
        through so a hand-typed value still reaches the CLI (which will
        reject it server-side with a clear error if unknown).
        """
        if not selected_model:
            return None
        # Defense in depth: a disabled/retired model must never reach the SDK,
        # even if a call site skipped enforce_agent_settings_consistency.
        selected_model = self.sdk_model_safety_net(selected_model)
        mv = self.find_model(selected_model)
        return mv.full_name if mv else selected_model

    # ------------------------------------------------------------------
    # Model capabilities — the ``max`` / ``ultra`` effort gate
    # ------------------------------------------------------------------

    def _resolve_to_default_model_version(self) -> ModelVersion | None:
        """Return the :class:`ModelVersion` for the synced default model.

        Defensive fallback for the capability checks below, used when the
        caller passes ``None`` or a model the registry doesn't know. Returns
        ``None`` when the synced default is itself missing or unknown.
        """
        from twicc.synced_settings import SYNCED_SETTINGS_DEFAULTS, read_synced_settings

        default_model = (
            read_synced_settings().get("codexDefaultModel")
            or SYNCED_SETTINGS_DEFAULTS.get("codexDefaultModel")
        )
        if not default_model:
            return None
        return self.find_model(default_model)

    def selected_model_supports_effort_max(self, selected_model: str | None) -> bool:
        """Return ``True`` if the model (or default fallback) unlocks the ``"max"`` effort."""
        mv = self.find_model(selected_model) if selected_model else None
        if mv is None:
            mv = self._resolve_to_default_model_version()
        return bool(mv and mv.provider_extra and mv.provider_extra.supports_effort_max)

    def selected_model_supports_effort_ultra(self, selected_model: str | None) -> bool:
        """Return ``True`` if the model (or default fallback) unlocks the ``"ultra"`` effort."""
        mv = self.find_model(selected_model) if selected_model else None
        if mv is None:
            mv = self._resolve_to_default_model_version()
        return bool(mv and mv.provider_extra and mv.provider_extra.supports_effort_ultra)

    def selected_model_supports_fast(self, selected_model: str | None) -> bool:
        """Return ``True`` if the model (or default fallback) exposes Codex Fast mode."""
        mv = self.find_model(selected_model) if selected_model else None
        if mv is None:
            mv = self._resolve_to_default_model_version()
        return bool(mv and mv.provider_extra and mv.provider_extra.supports_fast)

    def selected_model_context_window(self, selected_model: str | None) -> int | None:
        """Return the model's Codex input window (or the default fallback's).

        The window is a fixed per-model property (272K for GPT-6, GPT-6.2
        Astra and pre-5.6, 372K for the GPT-5.6 tiers, 500K for GPT-6.1 Sol and
        Terra and GPT-6.2 Sol — see :class:`CodexModelExtra`), not a user
        choice.
        Returns ``None`` when neither the given model nor the synced default
        resolves in the registry, so callers can leave ``context_max``
        untouched rather than guess.
        """
        mv = self.find_model(selected_model) if selected_model else None
        if mv is None:
            mv = self._resolve_to_default_model_version()
        return mv.provider_extra.context_window if mv and mv.provider_extra else None

    def serialize_model_extra(self, mv: ModelVersion) -> dict:
        """Expose Codex's :class:`CodexModelExtra` flags on the wire."""
        return mv.provider_extra._asdict() if mv.provider_extra else {}

    def get_agent_settings_constraints(self) -> dict[str, dict]:
        """Add per-model ``context_max`` restrictions to the flag-based base.

        ``CONSTRAINT_FLAG_MAPPING`` only expresses boolean capability flags;
        the context window is a *valued* per-model property
        (``CodexModelExtra.context_window``), so each catalogue value gets its
        ``restricted_to`` list built here instead: the models whose fixed
        window IS that value. Same output shape as the base
        (``{field: {value: [supported_identifiers]}}``), consumed by
        ``twicc info agent-settings``.
        """
        result = super().get_agent_settings_constraints()
        for value in AGENT_SETTINGS_CHOICES["context_max"]:
            supported: list = []
            for mv in self.MODEL_VERSIONS:
                if mv.provider_extra and mv.provider_extra.context_window == value:
                    supported.append(f"{mv.model}-{mv.version}")
                    if mv.latest:
                        supported.append(mv.model)
            result.setdefault("context_max", {})[value] = supported
        return result

    def enforce_agent_settings_consistency(self, settings: AgentSettings) -> AgentSettings:
        """Substitute an unavailable model, then normalise capability rules.

        Pipeline:
        1. Delegates to :meth:`BaseProviderHelpers.enforce_agent_settings_consistency`
           to substitute a disabled/retired ``selected_model`` with the
           nearest-by-weight available model.
        2. Demotes ``effort == "ultra"`` to ``"max"`` (or straight to ``"xhigh"``
           when the model unlocks neither), then ``effort == "max"`` to
           ``"xhigh"``. Every Codex model takes ``xhigh`` and below, so the
           cascade stops there. Luna is what makes the two steps distinct: it
           takes ``max`` but not ``ultra``, so ``ultra`` lands on ``max`` rather
           than falling all the way down.
        3. Clears ``fast_mode`` when the model does not expose the Priority
           service tier (currently GPT-5.4 mini).
        4. Pins ``context_max`` to the (post-substitution) model's fixed
           window (272K for GPT-6, GPT-6.2 Astra and pre-5.6, 372K for the
           GPT-5.6 tiers, 500K for GPT-6.1 Sol and Terra and GPT-6.2 Sol).
           Unlike Claude's 1M cap this is bidirectional — the window is not a
           user choice, so any stored value that diverges (stale row, cross-model preset) is
           replaced, in both directions. A ``None`` ``context_max`` stays
           ``None`` (resolution to defaults is the caller's job), and an
           unresolvable model leaves the value untouched.
        """
        settings = super().enforce_agent_settings_consistency(settings)

        model = settings.selected_model
        effort = settings.effort
        fast_mode = settings.fast_mode
        context_max = settings.context_max

        if effort == "ultra" and not self.selected_model_supports_effort_ultra(model):
            effort = "max" if self.selected_model_supports_effort_max(model) else "xhigh"
        if effort == "max" and not self.selected_model_supports_effort_max(model):
            effort = "xhigh"

        if fast_mode and not self.selected_model_supports_fast(model):
            fast_mode = False

        if context_max is not None:
            window = self.selected_model_context_window(model)
            if window is not None:
                context_max = window

        if (
            effort == settings.effort
            and fast_mode == settings.fast_mode
            and context_max == settings.context_max
        ):
            return settings
        return settings._replace(effort=effort, fast_mode=fast_mode, context_max=context_max)

    def enforce_synced_settings_consistency(self, synced: dict, changes: dict) -> None:
        """Re-clamp ``codexDefaultEffort`` / ``codexDefaultContextMax`` against ``codexDefaultModel``.

        Any of the three keys is a pivot: choosing a default model that doesn't
        unlock the stored default effort — or raising the effort past what the
        current default model takes, or storing a context window that isn't the
        default model's fixed one — would otherwise leave a global default that
        every new session silently corrects. Only writes back keys the client
        actually sent, per the base contract.
        """
        if not {
            "codexDefaultModel", "codexDefaultEffort", "codexDefaultFastMode", "codexDefaultContextMax",
        } & changes.keys():
            return
        candidate = AgentSettings(
            selected_model=synced.get(
                "codexDefaultModel", self.SYNCED_SETTINGS_DEFAULTS["codexDefaultModel"],
            ),
            effort=synced.get(
                "codexDefaultEffort", self.SYNCED_SETTINGS_DEFAULTS["codexDefaultEffort"],
            ),
            fast_mode=synced.get(
                "codexDefaultFastMode", self.SYNCED_SETTINGS_DEFAULTS["codexDefaultFastMode"],
            ),
            context_max=synced.get(
                "codexDefaultContextMax", self.SYNCED_SETTINGS_DEFAULTS["codexDefaultContextMax"],
            ),
        )
        adjusted = self.enforce_agent_settings_consistency(candidate)
        if "codexDefaultEffort" in changes and adjusted.effort != candidate.effort:
            synced["codexDefaultEffort"] = adjusted.effort
        if "codexDefaultFastMode" in changes and adjusted.fast_mode != candidate.fast_mode:
            synced["codexDefaultFastMode"] = adjusted.fast_mode
        if "codexDefaultContextMax" in changes and adjusted.context_max != candidate.context_max:
            synced["codexDefaultContextMax"] = adjusted.context_max

    async def generate_title(
        self, prompt: str, system_prompt: str, *, current_title: str | None = None,
    ) -> str | None:
        """Run a short gpt-6-luna SDK query to suggest a title for ``prompt``."""
        from .title_suggest import generate_title as _generate_title

        return await _generate_title(prompt, system_prompt, current_title=current_title)

    async def warm_up_quota(self) -> bool | None:
        """Open the Codex 5-hour window via the existing auth-probe throwaway turn.

        ``probe_auth_via_codex_sdk`` runs one ephemeral gpt-6-luna turn over
        the ChatGPT OAuth credentials and reports whether it completed — the
        same minimal turn we want for the warm-up, and the same
        accepted/rejected signal. Reused rather than duplicated.
        """
        from .credentials import probe_auth_via_codex_sdk

        return await probe_auth_via_codex_sdk()

    async def rename_session(self, session_id: str, title: str) -> None:
        """Persist the new title in Codex's state DB via ``thread/name/set``.

        The Codex SDK is async-first; we await it directly. No JSONL
        append and no ``protect_title`` machinery — but **the Codex
        app-server can silently re-flush the row** in the threads table
        right after our explicit set (most often with a derived name
        from ``first_user_message``). The post-write guard lives in
        :meth:`verify_session_title`, called after a delay by
        :meth:`BaseAgentManager._verify_pending_title_after_delay`.
        """
        from .titles import rename_thread_via_sdk

        await rename_thread_via_sdk(session_id, title)

    async def verify_session_title(self, session_id: str, expected_title: str) -> None:
        """Read ``threads.title`` back and re-issue ``thread/name/set`` on mismatch.

        One-shot — if Codex re-overwrites again after our re-set, we
        accept the loss (the DB row ``Session.title`` remains our value;
        the only divergence is the Codex side of the world).

        Errors during read or re-set are logged at WARNING and otherwise
        swallowed — we don't want a verify failure to escalate above the
        background task layer.
        """
        from .titles import read_title_from_codex, rename_thread_via_sdk

        current = await read_title_from_codex(session_id)
        if current == expected_title:
            return

        logger.warning(
            "Codex title verify mismatch for session %s: stored=%r expected=%r — re-pushing",
            session_id, current, expected_title,
        )
        try:
            await rename_thread_via_sdk(session_id, expected_title)
            logger.info(
                "Codex title verify — re-pushed expected value for session %s",
                session_id,
            )
        except Exception as e:
            logger.warning(
                "Codex title verify — re-push failed for session %s: %s",
                session_id, e,
            )

    # ------------------------------------------------------------------
    # Full-text search indexing
    # ------------------------------------------------------------------
    #
    # Codex stores chat message bodies as canonical ``UserMessage`` /
    # ``AgentMessage`` completed items whose text entries we join (see
    # :mod:`.canonical`). We use that single string both as the
    # searchable text and as the title-suggest input.

    def extract_indexable_text_from_parsed(self, parsed: dict) -> str:
        return clean_message_text(user_message_text(parsed) or agent_message_text(parsed) or "")

    def extract_timeline_text_from_parsed(self, parsed: dict) -> str:
        return clean_message_text(user_message_text(parsed) or agent_message_text(parsed) or "")

    def completion_record_refs(self, parsed: dict) -> tuple[NativeMessageRef, ...]:
        from twicc.agent.completion_types import NativeMessageRef

        item = completed_item(parsed)
        if item is None or item.get("delivery") == "async" or not item.get("id"):
            return ()
        payload = parsed.get("payload") or {}
        return (NativeMessageRef("codex_item", item["id"], payload.get("turn_id")),)

    def is_final_assistant_message(self, parsed: dict) -> bool | None:
        # One ``AgentMessage`` item = one JSONL line = one message, and the
        # item carries its own role in the turn. No lookahead needed.
        item = completed_item(parsed)
        if item is not None and item.get("type") == "AgentMessage" and item.get("delivery") == "async":
            return False
        phase = agent_message_phase(parsed)
        if phase == _FINAL_ANSWER_PHASE:
            return True
        if phase == _COMMENTARY_PHASE:
            return False
        return None

    # ------------------------------------------------------------------
    # Tool results
    # ------------------------------------------------------------------

    def get_tool_results(
        self,
        items: Iterable[SessionItem],
        tool_use_id: str,
    ) -> list[dict]:
        """Return the tool-result payloads matching ``tool_use_id``.

        Three line shapes can carry a tool_result paired by ``call_id``
        (or rebound to one):

        - ``response_item.{function_call_output, custom_tool_call_output}``
          (the LLM-facing string — for long-running shells, every
          ``write_stdin`` polling output is rebound to the parent
          ``exec_command``'s ``call_id`` via
          :meth:`CodexSessionCompute.remap_tool_result_id`, so the
          payload's own ``call_id`` legitimately diverges from
          ``tool_use_id`` on every chunk past the first).
        - ``event_msg.item_completed`` lines carrying a canonical
          ``FileChange`` / ``McpToolCall`` item (the structured results
          we consume; the item itself is returned, unwrapped). A direct
          call's item carries the call's own id; a code-mode nested
          call's item carries a
          synthesized ``exec-<uuid>`` and is rebound DB-side to the
          outer ``exec`` (see
          :meth:`CodexSessionCompute._remap_orphan_end_event`), so its
          ``call_id`` legitimately diverges from ``tool_use_id``.
        - ``response_item.message role=user`` whose text body opens with
          ``<subagent_notification>``: synthetic tool_result for the
          originating ``spawn_agent``, rebound by
          :meth:`CodexSessionCompute.remap_tool_result_id` /
          :meth:`remap_tool_result_id_live`. Its payload doesn't carry
          a ``call_id`` at all (the rebind is purely DB-side).
        - ``response_item.agent_message`` opening with
          ``Message Type: FINAL_ANSWER``: the multi-agent v2 form of the
          same signal (the subagent's answer to its parent), rebound the
          same way and equally call_id-less.

        Callers already filtered ``items`` to the lines linked via
        :class:`ToolResultLink` for this ``tool_use_id``, which is the
        authoritative mapping once any DB-side rebind kicks in. We
        therefore trust the link table and skip a payload-level
        ``call_id`` re-check on the rebound shapes — including
        ``event_msg`` events carrying the nested ``exec-`` prefix; the
        equality check is kept only for a direct call's event, as a
        defensive mirror of :func:`_event_msg_call_id`. Each surviving
        payload is returned as-is so the frontend can dispatch on the
        payload's own ``type`` (the wrapper ``type`` is dropped).
        """
        results: list[dict] = []
        for item in items:
            try:
                load_current([item])
                parsed = orjson.loads(effective_current(item))
            except orjson.JSONDecodeError:
                continue
            if not isinstance(parsed, dict):
                continue
            wrapper_type = parsed.get("type")
            payload = parsed.get("payload")
            if not isinstance(payload, dict):
                continue
            if wrapper_type == _TYPE_RESPONSE_ITEM:
                payload_type = payload.get("type")
                if payload_type in _RESPONSE_TOOL_RESULT_PAYLOAD_TYPES:
                    # No payload-level call_id check: write_stdin polling
                    # outputs land here with their own call_id but
                    # ToolResultLink already rebound them to the parent
                    # exec_command's tool_use_id.
                    pass
                elif payload_type == "message" and payload.get("role") == "user":
                    # Subagent notification (multi-agent v1) — same:
                    # rebound DB-side and no call_id on this shape anyway.
                    pass
                elif payload_type == "agent_message":
                    # ``FINAL_ANSWER`` inter-agent message (multi-agent
                    # v2): the subagent's answer handed back to its
                    # parent, rebound DB-side to the originating
                    # ``spawn_agent`` exactly like the v1 notification
                    # (and equally call_id-less). Only the linked lines
                    # reach us, so the envelope's own type check above
                    # is enough — the other inter-agent envelopes
                    # (``NEW_TASK`` / ``MESSAGE``) are never linked.
                    pass
                else:
                    continue
            elif wrapper_type == _TYPE_EVENT_MSG:
                result_item = canonical_result_item(parsed)
                if result_item is None:
                    continue
                event_call_id = canonical_call_id(parsed)
                if event_call_id is None:
                    continue
                # A code-mode nested call's event carries a synthesized
                # ``exec-<uuid>`` — the DB-side rebind to the outer
                # ``exec`` is authoritative, so no equality to enforce.
                if event_call_id != tool_use_id and not event_call_id.startswith("exec-"):
                    continue
                payload = result_item
            else:
                continue
            results.append(payload)
        return results

    async def try_handle_async_job(self, job, settle_async_job) -> bool:
        """Route Codex-specific async-queue jobs to their handler.

        Currently :class:`SyncSessionTitlesJob` only (boot-time bulk title
        import from ``thread_list``). Defined alongside the type, the sync
        apply, and the post-apply broadcast in :mod:`.titles`.

        Pattern: delegate the sync apply to ``settle_async_job`` (which
        runs it in ``transaction.atomic`` on a worker thread and resolves
        ``job.future`` with the result or exception), then read the
        result off ``job.future`` and run the async broadcast as a
        post-apply side effect. Skip the broadcast if the future carries
        an exception — it will propagate to the producer through
        ``submit_async_job``'s ``await asyncio.shield(job.future)``.
        """
        from .rollout_migration import (
            CaptureSnapshotAnchorsJob,
            ClearSnapshotAnchorsJob,
            MarkSessionRebuildJob,
            MarkSessionUnavailableJob,
            ReplaceCodexHistoryJob,
            _apply_capture_snapshot_anchors_job,
            _apply_clear_snapshot_anchors_job,
            _apply_mark_session_rebuild_job,
            _apply_mark_session_unavailable_job,
            apply_replace_codex_history_job_in_slices,
        )
        from .titles import (
            SyncSessionTitlesJob,
            _apply_sync_session_titles_job,
            _broadcast_changed_titles,
        )

        from .source_binding import ReconcileCodexSourceJob, process_codex_source_payload

        if isinstance(job, ReconcileCodexSourceJob):
            try:
                if job.payload.ingestion is not None:
                    raise ValueError("Codex reconciliation jobs only repair source associations")
                if job.provider != job.payload.provider:
                    raise ValueError("Codex reconciliation job provider mismatch")
                applied = await process_codex_source_payload(job.payload)
            except Exception as exc:
                if not job.future.done():
                    job.future.set_exception(exc)
            else:
                if not job.future.done():
                    job.future.set_result(applied)
            return True
        if isinstance(job, CaptureSnapshotAnchorsJob):
            await settle_async_job(job, _apply_capture_snapshot_anchors_job, "Codex snapshot anchor capture")
            return True
        if isinstance(job, ClearSnapshotAnchorsJob):
            await settle_async_job(job, _apply_clear_snapshot_anchors_job, "Codex snapshot anchor cleanup")
            return True
        if isinstance(job, ReplaceCodexHistoryJob):
            # Sliced: several short transactions on the compute worker rather
            # than one long one (see REPLACE_HISTORY_CHUNK_SIZE).
            try:
                count = await apply_replace_codex_history_job_in_slices(job)
            except Exception as exc:
                logger.error("Error applying Codex history replacement job: %s", exc, exc_info=True)
                if not job.future.done():
                    job.future.set_exception(exc)
                return True
            if not job.future.done():
                job.future.set_result(count)
            return True
        if isinstance(job, MarkSessionUnavailableJob):
            await settle_async_job(job, _apply_mark_session_unavailable_job, "Codex session unavailable flag")
            await _broadcast_flagged_session(job)
            return True
        if isinstance(job, MarkSessionRebuildJob):
            await settle_async_job(job, _apply_mark_session_rebuild_job, "Codex session rebuild request")
            await _broadcast_flagged_session(job)
            return True
        if isinstance(job, SyncSessionTitlesJob):
            await settle_async_job(
                job, _apply_sync_session_titles_job, "title sync",
            )
            if not job.future.cancelled() and job.future.exception() is None:
                changed = job.future.result()
                if changed:
                    try:
                        await _broadcast_changed_titles(changed)
                    except Exception as e:
                        logger.error(
                            "Title sync broadcast failed: %s", e, exc_info=True,
                        )
                    logger.info("DB writer: %d title(s) applied", len(changed))
            return True
        return False
