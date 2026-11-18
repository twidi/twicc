import { i18n } from '../../i18n/index.js'
import { matchesStreamingBlock } from './streamMatching.js'
import { buildEphemeralResultContent } from '../ephemeralContent.js'
import { BaseProviderHelpers, formatRetirementDate } from '../baseHelpers'
import { PROVIDER, SYNTHETIC_ITEM } from '../../constants'
import { getTwiccLaunchPrefix } from '../../utils/twiccLaunch'
import { CONTEXT_MAX, EFFORT, PERMISSION_MODE, UNTRUSTED_PERMISSION_MODES } from './constants'
import { useCodexStore } from './store'
import {
    buildOptimisticUserMessage,
    userMessageAttachmentCount,
    userMessageText,
} from './canonical'

// TwiCC-handled hardcoded commands for Codex, invoked with ``/``. Unlike
// Claude Code's built-ins (interpreted by the CLI once the raw text reaches
// it), these are captured and executed entirely on the backend — TwiCC drives
// Codex through the App Server, which has no slash-command surface (that
// layer belongs to the interactive Codex TUI, which never runs here), so
// TwiCC implements the client-side command behavior itself. Display-only
// here: this list feeds the ``/`` autocomplete; the backend owns capture
// (``agent/hardcoded_commands.py``) and execution (``CodexAgent``). ``$``
// stays reserved for skills.
//
// ``is_builtin`` is the frontend-only picker sentinel (renders ``(built-in)``);
// no matching ``Command`` row exists, same as Claude Code. ``compact`` takes
// no argument on Codex (``argument_hint: null``) — the SDK ``thread_compact``
// accepts only the thread id. ``goal`` sets/clears the thread's Codex goal via
// the ``thread/goal/*`` app-server RPCs: ``/goal <objective>`` to set, ``/goal
// clear`` to remove it. ``plan`` switches the thread into Codex's Plan
// collaboration mode (enter-only — it never toggles back to Default); an
// optional prompt runs as a normal turn right after the switch.
const BUILTIN_COMMANDS = () => [
    { name: 'compact', plugin_name: null, is_builtin: true, is_global: true, description: i18n.global.t('composer.commands.codex.compact'), argument_hint: null },
    { name: 'goal', plugin_name: null, is_builtin: true, is_global: true, description: i18n.global.t('composer.commands.codex.goal'), argument_hint: i18n.global.t('composer.commands.codex.goalHint') },
    { name: 'plan', plugin_name: null, is_builtin: true, is_global: true, description: i18n.global.t('composer.commands.codex.plan'), argument_hint: i18n.global.t('composer.commands.codex.planHint') },
]

// Map of agent-setting wire names → store getter/setter for the persisted
// default. Used by ``getDefaultValue`` / ``setDefaultValue`` so generic
// surfaces (palette, settings popover) can read/write defaults without
// knowing the field-specific store property names.
const FIELD_TO_DEFAULT_STORE_BINDING = {
    selected_model:  { getter: 'defaultModel',          setter: 'setDefaultModel' },
    effort:          { getter: 'defaultEffort',         setter: 'setDefaultEffort' },
    permission_mode: { getter: 'defaultPermissionMode', setter: 'setDefaultPermissionMode' },
    permission_mode_if_untrusted: { getter: 'defaultUntrustedPermissionMode', setter: 'setDefaultUntrustedPermissionMode' },
    context_max:     { getter: 'defaultContextMax',     setter: 'setDefaultContextMax' },
    fast_mode:       { getter: 'defaultFastMode',       setter: 'setDefaultFastMode' },
}

// Map of synced setting keys (the wire/storage names) → store action that
// applies the value. Used by both ``applySyncedSettings`` (input) and
// ``getSyncedSettings`` (output) so the two sides can never drift apart.
const SYNCED_SETTING_KEYS_TO_STORE = {
    codexDefaultModel:          { setter: 'setDefaultModel',          getter: 'defaultModel' },
    codexDefaultEffort:         { setter: 'setDefaultEffort',         getter: 'defaultEffort' },
    codexDefaultPermissionMode: { setter: 'setDefaultPermissionMode', getter: 'defaultPermissionMode' },
    codexDefaultUntrustedPermissionMode: { setter: 'setDefaultUntrustedPermissionMode', getter: 'defaultUntrustedPermissionMode' },
    codexDefaultContextMax:     { setter: 'setDefaultContextMax',     getter: 'defaultContextMax' },
    codexDefaultFastMode:       { setter: 'setDefaultFastMode',       getter: 'defaultFastMode' },
    codexUsageReadFileEnabled:  { setter: 'setUsageReadFileEnabled',  getter: 'usageReadFileEnabled' },
    codexUsageReadFilePath:     { setter: 'setUsageReadFilePath',     getter: 'usageReadFilePath' },
    codexUsageDumpFileEnabled:  { setter: 'setUsageDumpFileEnabled',  getter: 'usageDumpFileEnabled' },
    codexUsageDumpFilePath:     { setter: 'setUsageDumpFilePath',     getter: 'usageDumpFilePath' },
    codexQuotaWakeupTime:       { setter: 'setQuotaWakeupTime',       getter: 'quotaWakeupTime' },
}

// Map of usage-file field names (cross-provider) → Codex store
// getter/setter. Lets the generic ``getUsageFileSetting`` /
// ``setUsageFileSetting`` hooks proxy to this provider's own
// ``useCodexStore`` refs, so the on-disk shape and synced settings stay
// Codex-specific while the Settings UI stays provider-agnostic.
const USAGE_FILE_FIELD_TO_STORE_BINDING = {
    read_enabled: { getter: 'usageReadFileEnabled', setter: 'setUsageReadFileEnabled' },
    read_path:    { getter: 'usageReadFilePath',    setter: 'setUsageReadFilePath' },
    dump_enabled: { getter: 'usageDumpFileEnabled', setter: 'setUsageDumpFileEnabled' },
    dump_path:    { getter: 'usageDumpFilePath',    setter: 'setUsageDumpFilePath' },
}

// Statuspage display map: Statuspage v2 status values → footer rendering.
// Matches the status strings broadcast by the backend statuspage task.
const OPENAI_STATUS_DISPLAY = () => ({
    operational:          { label: i18n.global.t('agentSettings.status.operational'),      modifier: 'ok' },
    degraded_performance: { label: i18n.global.t('agentSettings.status.degraded'),         modifier: 'warning' },
    partial_outage:       { label: i18n.global.t('agentSettings.status.partialOutage'),   modifier: 'warning' },
    major_outage:         { label: i18n.global.t('agentSettings.status.majorOutage'),     modifier: 'error' },
    under_maintenance:    { label: i18n.global.t('agentSettings.status.maintenance'),      modifier: 'info' },
})

// Per-field choice catalogue for the Codex provider.
// ``selected_model`` is intentionally absent: the model list is served via
// the model registry (see ``getModelRegistry``).
const AGENT_SETTINGS_CHOICES = () => ({
    // ``icon``/``color`` drive the per-mode glyph shown in the permission
    // selects (see utils/permissionModeIcon.js + PermissionModeIcon.vue). Modes
    // mirror the same cross-provider tiers as Claude (claude_code/helpers.js):
    // strict↔dontAsk (blue), read_only↔default (green), auto/autonomous↔
    // acceptEdits (yellow), auto_review↔auto (orange), yolo↔bypass (red).
    // Order = severity ramp, most restrictive → most permissive.
    permission_mode: [
        {
            value: PERMISSION_MODE.STRICT,
            label: i18n.global.t('agentSettings.permission.strict'),
            description: i18n.global.t('agentSettings.permission.strictDescription'),
            icon: 'shield-halved',
            color: 'var(--wa-color-blue-60)',
        },
        {
            value: PERMISSION_MODE.READ_ONLY,
            label: i18n.global.t('agentSettings.permission.readOnly'),
            description: i18n.global.t('agentSettings.permission.readOnlyDescription'),
            icon: 'eye',
            color: 'var(--wa-color-green-60)',
        },
        {
            value: PERMISSION_MODE.AUTO,
            label: i18n.global.t('agentSettings.permission.auto'),
            description: i18n.global.t('agentSettings.permission.codexAutoDescription'),
            icon: 'pen-to-square',
            color: 'var(--wa-color-yellow-60)',
        },
        {
            value: PERMISSION_MODE.AUTONOMOUS,
            label: i18n.global.t('agentSettings.permission.autonomous'),
            description: i18n.global.t('agentSettings.permission.autonomousDescription'),
            icon: 'shield-check',
            color: 'var(--wa-color-yellow-60)',
        },
        {
            value: PERMISSION_MODE.AUTO_REVIEW,
            label: i18n.global.t('agentSettings.permission.autoReview'),
            description: i18n.global.t('agentSettings.permission.autoReviewDescription'),
            icon: 'shield-check',
            color: 'var(--wa-color-orange-60)',
        },
        {
            value: PERMISSION_MODE.YOLO,
            label: 'YOLO',
            description: i18n.global.t('agentSettings.permission.yoloDescription'),
            icon: 'triangle-exclamation',
            color: 'var(--wa-color-red-60)',
        },
    ],
    effort: [
        { value: EFFORT.LOW,    label: i18n.global.t('agentSettings.effort.low'),    display_label: i18n.global.t('agentSettings.effort.lowDisplay') },
        { value: EFFORT.MEDIUM, label: i18n.global.t('agentSettings.effort.medium'), display_label: i18n.global.t('agentSettings.effort.mediumDisplay') },
        { value: EFFORT.HIGH,   label: i18n.global.t('agentSettings.effort.high'),   display_label: i18n.global.t('agentSettings.effort.highDisplay') },
        { value: EFFORT.X_HIGH, label: i18n.global.t('agentSettings.effort.xhigh'),  display_label: i18n.global.t('agentSettings.effort.xhighDisplay') },
        { value: EFFORT.MAX,    label: i18n.global.t('agentSettings.effort.max'),    display_label: i18n.global.t('agentSettings.effort.maxDisplay') },
        // ``ultra`` is temporarily disabled product-wide (see the backend switch
        // ``ULTRA_EFFORT_TEMPORARILY_DISABLED`` in codex/constants.py). Kept out
        // of the selectable efforts so it drops from the picker and the
        // model×effort matrix; the ``EFFORT.ULTRA`` value and its demotion logic
        // below stay in place. Re-enable by restoring this row.
        // { value: EFFORT.ULTRA,  label: 'Ultra',  display_label: 'Ultra effort' },
    ],
    fast_mode: [
        {
            value: true,
            label: i18n.global.t('agentSettings.enabled'),
            display_label: i18n.global.t('agentSettings.summary.fastMode'),
            description: i18n.global.t('agentSettings.codex.fastDescription'),
        },
        { value: false, label: i18n.global.t('agentSettings.disabled'), display_label: i18n.global.t('agentSettings.summary.noFastMode') },
    ],
    // Not a user choice: the window is fixed by the model (272K for GPT-6,
    // GPT-6.2 Astra and pre-5.6, 372K for the GPT-5.6 tiers, 500K for GPT-6.1
    // Sol and Terra and GPT-6.2 Sol) — for the selected model the
    // non-matching option is disabled, a window no model supports is dropped entirely by
    // ``getFieldChoices``, and ``enforceAgentSettingsConsistency`` pins the
    // value to the model's.
    context_max: [
        { value: CONTEXT_MAX.DEFAULT, label: '272K' },
        { value: CONTEXT_MAX.LARGE, label: '372K' },
        { value: CONTEXT_MAX.XLARGE, label: '500K' },
    ],
})

export class CodexHelpers extends BaseProviderHelpers {
    matchesStreamingBlock(parsed, itemKind, messageId, block) {
        return matchesStreamingBlock(parsed, itemKind, messageId, block)
    }

    static provider = PROVIDER.CODEX
    static label = 'Codex'
    static icon = 'openai'
    static iconColor = 'var(--wa-color-green-70)'
    static serviceProductLabel = 'Codex'
    static serviceVendorLabel = 'OpenAI'
    static serviceStatusUrl = 'https://status.openai.com/'

    canSendMessage() {
        return true
    }

    canStopSubagent() {
        // Codex exposes a ``close_agent`` LLM tool the parent model can
        // call autonomously, but no host-callable RPC to terminate a
        // spawned subagent (``turn/interrupt`` only stops a single
        // turn, doesn't shut the agent down, and needs a turn id we
        // don't track). Until that backend ``stop_subagent`` plumbing
        // exists, hide the Stop buttons (tool card + subagent header)
        // so the UI doesn't dispatch requests the backend would drop.
        return false
    }

    canInterruptTurn() {
        // Codex's ``turn/interrupt`` aborts the active turn and leaves the
        // thread alive (back to USER_TURN) — wired via CodexAgent.soft_interrupt.
        return true
    }

    getCommandActivationChars() {
        // Two prefixes for Codex: ``/`` for TwiCC's hardcoded commands
        // (captured + executed on the backend — the Codex CLI has no native
        // slash vocabulary) surfaced via ``getBuiltInCommands`` below, and
        // ``$`` for the skill catalogue (rows synced into the ``Command``
        // table by ``commands_task``; system/admin skills carry
        // ``is_builtin=true`` from the backend rather than a frontend constant).
        return ['/', '$']
    }

    getBuiltInCommands(activationChar) {
        // ``/`` surfaces TwiCC's hardcoded commands (compact, …); ``$`` is
        // skills-only (served from the backend ``Command`` table, no frontend
        // constant). See ``BUILTIN_COMMANDS`` above and the backend
        // ``agent/hardcoded_commands.py``.
        return activationChar === '/' ? BUILTIN_COMMANDS() : []
    }

    buildEphemeralResultContent(text) {
        return buildEphemeralResultContent('codex', text)
    }

    buildOptimisticUserMessageContent(text, attachments) {
        // The frontend ships images through the Claude-shaped block format
        // (``{ type, source: { type: 'base64', media_type, data } }``), so
        // we re-pack each block as canonical UserMessage image content.
        const images = (attachments?.images ?? [])
            .filter(block => block.source?.type === 'base64' && block.source?.data)
            .map(block => ({
                type: 'image',
                image_url: `data:${block.source.media_type || 'image/png'};base64,${block.source.data}`,
            }))
        const content = buildOptimisticUserMessage(text, images)
        content.syntheticKind = SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.kind
        return content
    }

    extractUserMessageText(parsed) {
        return userMessageText(parsed)?.trim() || null
    }

    extractUserMessageAttachmentCount(parsed) {
        return userMessageAttachmentCount(parsed)
    }

    // ─── Authentication ─────────────────────────────────────────────────

    getAuthState() {
        return () => useCodexStore().authenticated
    }

    getAuthLoginCommand() {
        return `${getTwiccLaunchPrefix()} codex login`
    }

    async requestAuthRecheck() {
        // Lazy import to break the cycle between helpers and ws (ws imports
        // useWebSocket, which depends on providers/index, which imports
        // helpers).
        const { sendCheckAuth } = await import('./ws')
        sendCheckAuth()
    }

    getUntrustedPermissionModes() {
        return UNTRUSTED_PERMISSION_MODES
    }

    getDefaultValue(field) {
        const binding = FIELD_TO_DEFAULT_STORE_BINDING[field]
        if (!binding) return null
        return useCodexStore()[binding.getter]
    }

    setDefaultValue(field, value) {
        const binding = FIELD_TO_DEFAULT_STORE_BINDING[field]
        if (!binding) return
        const store = useCodexStore()
        store[binding.setter](value)
        if (field === 'selected_model') {
            const adjusted = this.enforceAgentSettingsConsistency({
                selectedModel: store.defaultModel,
                contextMax: store.defaultContextMax,
                effort: store.defaultEffort,
                fastMode: store.defaultFastMode,
            })
            if (adjusted.contextMax !== store.defaultContextMax) store.setDefaultContextMax(adjusted.contextMax)
            if (adjusted.effort !== store.defaultEffort) store.setDefaultEffort(adjusted.effort)
            if (adjusted.fastMode !== store.defaultFastMode) store.setDefaultFastMode(adjusted.fastMode)
        }
    }

    getSyncedSettingsKeys() {
        return Object.keys(SYNCED_SETTING_KEYS_TO_STORE)
    }

    applySyncedSettings(settings) {
        if (!settings || typeof settings !== 'object') return
        const store = useCodexStore()
        for (const [key, { setter }] of Object.entries(SYNCED_SETTING_KEYS_TO_STORE)) {
            if (key in settings) store[setter](settings[key])
        }
    }

    getSyncedSettings() {
        const store = useCodexStore()
        const result = {}
        for (const [key, { getter }] of Object.entries(SYNCED_SETTING_KEYS_TO_STORE)) {
            result[key] = store[getter]
        }
        return result
    }

    getAgentSettingsCategories() {
        return useCodexStore().agentSettingsCategories
    }

    getAgentSettingsChoices() {
        return AGENT_SETTINGS_CHOICES()
    }

    /**
     * Drop ``context_max`` windows no model in the live registry actually runs,
     * so the picker never lists a window nothing supports. Today this removes
     * 372K while the GPT-5.6 window is rolled back to 272K (backend
     * ``GPT_56_CONTEXT_WINDOW_TEMPORARILY_REDUCED``); it reappears on its own
     * once the registry re-seeds 372K models. Falls through to the full list
     * when the registry is not seeded yet (never render an empty picker).
     */
    getFieldChoices(field) {
        const choices = super.getFieldChoices(field)
        if (field === 'context_max') {
            const supported = new Set(
                this.getModelRegistry()
                    .filter(e => !this.isModelRetired(e))
                    .map(e => e?.provider_extra?.context_window)
                    .filter(Boolean),
            )
            if (supported.size) return choices.filter(c => supported.has(c.value))
        }
        return choices
    }

    /**
     * Effective context window for a Codex session.
     *
     * The window is a fixed per-model property (272K for GPT-6, GPT-6.2 Astra
     * and pre-5.6, 372K for the GPT-5.6 tiers, 500K for GPT-6.1 Sol and Terra
     * and GPT-6.2 Sol — the registry's
     * ``provider_extra.context_window``), so
     * when the session names a model the registry knows, that window wins
     * over the persisted ``session.context_max``: rows written before the
     * per-model split (or by an out-of-date client) may carry the other
     * bucket, and the ring must reflect what Codex actually runs.
     *
     * The persisted value is the first fallback — it covers sessions whose
     * ``selected_model`` is null (imported JSONL rollouts, where the compute
     * pipeline derived ``context_max`` from ``task_started`` and it is
     * therefore trustworthy). The default model's window, then the
     * hard-coded ``CONTEXT_MAX.DEFAULT``, close the chain so the progress
     * ring never divides by ``null``.
     */
    getEffectiveContextMax(session, overrideModel = undefined) {
        const store = useCodexStore()
        const model = overrideModel !== undefined ? overrideModel : session?.selected_model
        if (model) {
            const entry = store.modelRegistry.find(e => e.selected_model === model)
            const windowSize = entry?.provider_extra?.context_window
            if (windowSize) return windowSize
        }
        return session?.context_max ?? this.modelContextWindow(null) ?? CONTEXT_MAX.DEFAULT
    }

    /**
     * Build a human-friendly label for a Codex ``selected_model`` value.
     * "gpt" → "GPT", "gpt-5.5" → "GPT 5.5", "gpt-sol" → "GPT sol",
     * "gpt-sol-5.6" → "GPT sol 5.6" (versioned alias of an older tier).
     */
    getModelLabel(selectedModel) {
        if (!selectedModel) return ''
        const [model, ...rest] = selectedModel.split('-')
        return [model.toUpperCase(), ...rest].join(' ')
    }

    /**
     * Short grid-row label: drop the "gpt-" prefix so "gpt-sol" → "Sol",
     * "gpt-mini" → "Mini", "gpt-sol-5.6" → "Sol 5.6"; the bare "gpt" family
     * stays "GPT". Numeric-suffixed legacy aliases ("gpt-5.4") keep the full
     * "GPT 5.4" label to stay clear.
     */
    getModelShortLabel(selectedModel) {
        if (!selectedModel) return ''
        if (selectedModel === 'gpt') return 'GPT'
        const suffix = selectedModel.startsWith('gpt-') ? selectedModel.slice(4) : selectedModel
        const match = suffix.match(/^([a-z]+)(?:-(.+))?$/i)
        if (match) {
            const tier = match[1].charAt(0).toUpperCase() + match[1].slice(1)
            return match[2] ? `${tier} ${match[2]}` : tier
        }
        return this.getModelLabel(selectedModel)
    }

    getModelRegistry() {
        return useCodexStore().modelRegistry
    }

    /**
     * Complete registry entry label with the end-of-service date
     * when the model has one, otherwise the family version for a family's
     * latest, otherwise nothing.
     *
     * The retirement date wins over "(latest: vX)" because the two are
     * independent on Codex — ``gpt-mini`` is a single-entry family, so it is
     * both its family's latest *and* dated — and because a model about to
     * disappear has nothing useful to advertise about being the latest.
     */
    _modelLabelWithMetadata(entry, model) {
        if (entry?.retirement_date) return i18n.global.t('agentSettings.model.until', { model, date: formatRetirementDate(entry.retirement_date) })
        if (entry?.latest) return i18n.global.t('agentSettings.model.latest', { model, version: entry.version })
        return model
    }

    // ─── Model capabilities ──────────────────────────────────────────────
    // Mirrors the backend ``selected_model_supports_*`` helpers: when the
    // explicit ``selectedModel`` is unknown to the registry, fall back to the
    // current synced default model. The conservative last-resort answer is
    // ``false`` so an effort isn't advertised before the registry is seeded.

    _resolveRegistryEntry(selectedModel) {
        const store = useCodexStore()
        const registry = store.modelRegistry
        let entry = selectedModel ? registry.find(e => e.selected_model === selectedModel) : undefined
        if (!entry) {
            const defaultModel = store.defaultModel
            if (defaultModel) entry = registry.find(e => e.selected_model === defaultModel)
        }
        return entry
    }

    modelSupportsEffortMax(selectedModel) {
        const entry = this._resolveRegistryEntry(selectedModel)
        return entry ? !!entry.provider_extra?.supports_effort_max : false
    }

    modelSupportsEffortUltra(selectedModel) {
        const entry = this._resolveRegistryEntry(selectedModel)
        return entry ? !!entry.provider_extra?.supports_effort_ultra : false
    }

    modelSupportsFast(selectedModel) {
        const entry = this._resolveRegistryEntry(selectedModel)
        return entry ? !!entry.provider_extra?.supports_fast : false
    }

    /**
     * The model's fixed Codex input window (272K for GPT-6, GPT-6.2 Astra and
     * pre-5.6, 372K for the GPT-5.6 tiers, 500K for GPT-6.1 Sol and Terra and
     * GPT-6.2 Sol), from the registry's
     * ``provider_extra.context_window``.
     * Falls back to the default model when ``selectedModel`` is unknown
     * (same convention as the effort capability checks); ``null`` when
     * nothing resolves (registry not seeded yet). Mirrors the backend
     * ``selected_model_context_window``.
     */
    modelContextWindow(selectedModel) {
        const entry = this._resolveRegistryEntry(selectedModel)
        return entry?.provider_extra?.context_window ?? null
    }

    /**
     * Pipeline mirroring the backend ``CodexHelpers.enforce_agent_settings_consistency``:
     * substitute a retired model (``super``), demote ``ultra`` → ``max`` →
     * ``xhigh`` against the resolved model, disable unsupported Fast mode,
     * then pin ``contextMax`` to the model's fixed window (not a user choice
     * on Codex — both directions).
     * Called by ``useSessionAgentSettings`` whenever the model or effort
     * changes, so the popover selection follows the model immediately instead
     * of waiting for the backend to correct it.
     */
    enforceAgentSettingsConsistency(settings) {
        const result = super.enforceAgentSettingsConsistency(settings)
        const model = result.selectedModel

        if (result.effort === EFFORT.ULTRA && !this.modelSupportsEffortUltra(model)) {
            result.effort = this.modelSupportsEffortMax(model) ? EFFORT.MAX : EFFORT.X_HIGH
        }
        if (result.effort === EFFORT.MAX && !this.modelSupportsEffortMax(model)) {
            result.effort = EFFORT.X_HIGH
        }

        if (result.fastMode && !this.modelSupportsFast(model)) {
            result.fastMode = false
        }

        const windowSize = this.modelContextWindow(model)
        if (result.contextMax != null && windowSize && result.contextMax !== windowSize) {
            result.contextMax = windowSize
        }
        return result
    }

    isChoiceDisabled(field, choiceValue, context) {
        if (super.isChoiceDisabled(field, choiceValue, context)) return true
        if (field === 'effort') {
            if (choiceValue === EFFORT.MAX) return !this.modelSupportsEffortMax(context?.effectiveModel)
            if (choiceValue === EFFORT.ULTRA) return !this.modelSupportsEffortUltra(context?.effectiveModel)
        }
        if (field === 'fast_mode' && choiceValue === true) {
            return !this.modelSupportsFast(context?.effectiveModel)
        }
        if (field === 'context_max') {
            const windowSize = this.modelContextWindow(context?.effectiveModel)
            if (windowSize) return choiceValue !== windowSize
        }
        return false
    }

    isFieldDisabled(field, context) {
        if (field === 'fast_mode') return !this.modelSupportsFast(context?.effectiveModel)
        return super.isFieldDisabled(field, context)
    }

    getChoiceDisabledReason(field, choiceValue, context) {
        if (field === 'context_max') {
            const windowSize = this.modelContextWindow(context?.effectiveModel)
            if (windowSize && choiceValue !== windowSize) {
                return i18n.global.t('agentSettings.codex.fixedContext')
            }
        }
        return super.getChoiceDisabledReason(field, choiceValue, context)
    }

    getFieldHelpText(field, context) {
        if (field === 'fast_mode') {
            if (!this.modelSupportsFast(context?.effectiveModel)) {
                return i18n.global.t('agentSettings.codex.fastUnavailable')
            }
            return null
        }
        if (field === 'context_max') {
            // GPT-5.6's 372K window is temporarily rolled back to 272K (backend
            // GPT_56_CONTEXT_WINDOW_TEMPORARILY_REDUCED), so the help text names
            // only the 500K and 272K windows. Add the 372K of the 5.6 tiers to
            // the wording when it returns.
            return super.getFieldHelpText(field, context)
                ?? i18n.global.t('agentSettings.codex.contextHelp')
        }
        return super.getFieldHelpText(field, context)
    }

    getFieldNotice(field, context) {
        if (field === 'fast_mode') {
            const on = (context?.selectedValue ?? context?.defaultValue) === true
            const enabled = this.getFieldChoices('fast_mode').find(c => c.value === true)
            return {
                icon: on ? 'triangle-exclamation' : 'circle-exclamation',
                variant: on ? 'warning' : 'brand',
                text: enabled?.description ?? '',
            }
        }
        return super.getFieldNotice(field, context)
    }

    // ─── Usage quota tracking ────────────────────────────────────────────

    tracksUsage() {
        return true
    }

    getUsageExternalLink() {
        return {
            url: 'https://chatgpt.com/settings/usage?tab=overview',
            label: i18n.global.t('agentSettings.codex.usageLink'),
        }
    }

    supportsUsageRefresh() {
        return true
    }

    async requestUsageRefresh() {
        // Lazy import to break the helpers ↔ ws cycle (see requestAuthRecheck).
        const { sendCheckUsage } = await import('./ws')
        sendCheckUsage()
    }

    getUsageFileSetting(field) {
        const binding = USAGE_FILE_FIELD_TO_STORE_BINDING[field]
        if (!binding) return null
        return useCodexStore()[binding.getter]
    }

    setUsageFileSetting(field, value) {
        const binding = USAGE_FILE_FIELD_TO_STORE_BINDING[field]
        if (!binding) return
        useCodexStore()[binding.setter](value)
    }

    supportsQuotaWakeup() {
        return true
    }

    getQuotaWakeupTime() {
        return useCodexStore().quotaWakeupTime || ''
    }

    setQuotaWakeupTime(value) {
        useCodexStore().setQuotaWakeupTime(value)
    }

    // ─── Service status (OpenAI statuspage) ──────────────────────────────

    getServiceStatus() {
        return () => useCodexStore().openaiStatus
    }

    getServiceStatusDisplay(status) {
        const entry = OPENAI_STATUS_DISPLAY()[status] ?? { label: status, modifier: 'ok' }
        return {
            ...entry,
            url: this.constructor.serviceStatusUrl,
            tooltip: i18n.global.t('agentSettings.codex.statusTooltip'),
        }
    }

    applyServiceStatus(status) {
        if (typeof status === 'string' && status) useCodexStore().setOpenaiStatus(status)
    }

    getDefaultValueLabel(field, value) {
        if (field === 'selected_model') {
            const resolved = this.resolveToAvailableModel(value)
            const entry = this.getModelRegistry().find(e => e.selected_model === resolved)
            return this._modelLabelWithMetadata(entry, this.getModelLabel(resolved))
        }
        return super.getDefaultValueLabel(field, value)
    }

    buildModelSelectGroups(registry) {
        const list = registry ?? []
        const option = e => this.buildModelOption(
            e, this._modelLabelWithMetadata(e, this.getModelLabel(e.selected_model)),
        )
        return [
            { entries: list.filter(e => e.latest).map(option) },
            { entries: list.filter(e => !e.latest).map(option) },
        ]
    }

}

export const codexHelpers = new CodexHelpers()
