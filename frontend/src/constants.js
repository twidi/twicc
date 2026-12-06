import { i18n } from './i18n/index.js'

// frontend/src/constants.js

/**
 * Shared constants for the application.
 */

/**
 * GitHub Sponsors page for the project maintainer. Single source of truth for
 * every place that links to it (settings footer, changelog sponsor screen, …).
 */
export const SPONSOR_URL = 'https://github.com/sponsors/twidi'

/**
 * Public (GitHub) URL of the Browser tab help page — put in the agent setup
 * instructions the Browser tab generates: an agent can't open TwiCC's in-app help.
 */
export const BROWSER_TAB_HELP_PUBLIC_URL = 'https://github.com/twidi/twicc/blob/main/frontend/public/help/browser-tab.md'

/**
 * Number of items to load at start (first N and last N) when viewing a session.
 * Also used during reconciliation to limit how many new items we fetch at once.
 */
export const INITIAL_ITEMS_COUNT = 100

/** Special project ID for "All Projects" mode. */
export const ALL_PROJECTS_ID = '__all__'

/**
 * Id of the special project of projectless sessions (each one runs in its own
 * folder under `<data_dir>/projectless/`). A real project row, never a path:
 * ordinary project ids start with `-`. Mirrors `PROJECTLESS_PROJECT_ID` in
 * `src/twicc/projectless.py`.
 */
export const PROJECTLESS_PROJECT_ID = 'projectless'

// Mobile breakpoint in pixels (must match CSS media query)
export const MOBILE_BREAKPOINT = 640

/**
 * Display mode values for session items.
 * - conversation: Show only user messages + last assistant message before each user message
 * - simplified: Show level 1, collapse level 2 groups, hide level 3
 * - normal: Show levels 1 and 2, hide level 3
 * - debug: Show all items (levels 1, 2, 3)
 */
export const DISPLAY_MODE = {
    DEBUG: 'debug',
    NORMAL: 'normal',
    SIMPLIFIED: 'simplified',
    CONVERSATION: 'conversation',
}

export const DEFAULT_DISPLAY_MODE = DISPLAY_MODE.SIMPLIFIED

/**
 * Color scheme values.
 * - system: Follow system preference (prefers-color-scheme)
 * - light: Force light mode
 * - dark: Force dark mode
 */
export const COLOR_SCHEME = {
    SYSTEM: 'system',
    LIGHT: 'light',
    DARK: 'dark',
}

export const DEFAULT_COLOR_SCHEME = COLOR_SCHEME.SYSTEM

/**
 * Session time format values.
 * - time: Show formatted time (smart format: hour if recent, date otherwise)
 * - relative_short: Show relative time with short format ("2 hr. ago")
 * - relative_narrow: Show relative time with narrow format ("2h ago")
 */
export const SESSION_TIME_FORMAT = {
    TIME: 'time',
    RELATIVE_SHORT: 'relative_short',
    RELATIVE_NARROW: 'relative_narrow',
}

export const DEFAULT_SESSION_TIME_FORMAT = SESSION_TIME_FORMAT.RELATIVE_SHORT

/**
 * Default maximum number of sessions kept alive in the cache (Vue KeepAlive).
 * Each cached session preserves its DOM, scroll position, and component state
 * for instant switching. Cost is ~150-500 KB per session (more with terminal).
 * Can be adjusted per device in settings.
 */
export const DEFAULT_MAX_CACHED_SESSIONS = 20

/**
 * Tool names that spawn subagent sessions.
 * "Task" is the legacy name, "Agent" is the new one — both behave identically.
 */
export const AGENT_TOOL_NAMES = new Set(['Task', 'Agent'])

/**
 * Display level values for session items (matches backend ItemDisplayLevel enum).
 * - ALWAYS: Always shown in all modes
 * - COLLAPSIBLE: Shown in Normal, grouped in Simplified
 * - DEBUG_ONLY: Only shown in Debug mode
 */
export const DISPLAY_LEVEL = {
    ALWAYS: 1,
    COLLAPSIBLE: 2,
    DEBUG_ONLY: 3,
}

/**
 * Synthetic items injected client-side (not from backend).
 * Each entry has:
 * - lineNum: negative to avoid collision with real backend line numbers (1-based)
 * - kind: string identifier used as syntheticKind and data-synthetic-kind attribute
 */
export const SYNTHETIC_ITEM = {
    // Failed sends use baseLineNum - seq as their lineNum (e.g., -3000, -3001, ...)
    FAILED_USER_MESSAGE: { baseLineNum: -3000, kind: 'failed-user-message' },
    OPTIMISTIC_USER_MESSAGE: { lineNum: -2000, kind: 'optimistic-user-message' },
    // Mid-turn bubbles use baseLineNum - (seq % span) as their lineNum (-2001 ... -2998).
    // Same kind as the idle bubble, so they render the same.
    MID_TURN_USER_MESSAGE: { baseLineNum: -2001, span: 998, kind: 'optimistic-user-message' },
    STARTING_ASSISTANT_MESSAGE: { lineNum: -1500, kind: 'starting-assistant-message' },
    // Streaming blocks use baseLineNum - blockIndex as their lineNum (e.g., -1000, -1001, ...)
    STREAMING_BLOCK: { baseLineNum: -1000, kind: 'streaming-block' },
    WORKING_ASSISTANT_MESSAGE: { lineNum: -500, kind: 'working-assistant-message' },
    EPHEMERAL_RESULT: { lineNum: -400, kind: 'ephemeral-result' },
    // Static USER_TURN status line (background shells, active crons), always last.
    BACKGROUND_WORK_STATUS: { lineNum: -300, kind: 'background-work-status' },
}

/**
 * Process state values (matches backend ProcessState enum).
 */
export const PROCESS_STATE = {
    STARTING: 'starting',
    ASSISTANT_TURN: 'assistant_turn',
    USER_TURN: 'user_turn',
    DEAD: 'dead',
}

/**
 * Human-friendly names for each process state.
 */
export const PROCESS_STATE_NAMES = {
    get [PROCESS_STATE.STARTING]() { return i18n.global.t('session.processState.starting') },
    get [PROCESS_STATE.ASSISTANT_TURN]() { return i18n.global.t('session.processState.assistant_turn') },
    get [PROCESS_STATE.USER_TURN]() { return i18n.global.t('session.processState.user_turn') },
    get [PROCESS_STATE.DEAD]() { return i18n.global.t('session.processState.dead') },
}

/**
 * CSS color variables for each process state.
 * Used for consistent coloring across components (indicators, text, etc.).
 */
export const PROCESS_STATE_COLORS = {
    [PROCESS_STATE.STARTING]: 'var(--wa-color-warning-60)',
    [PROCESS_STATE.ASSISTANT_TURN]: 'var(--wa-color-blue-60)',
    [PROCESS_STATE.USER_TURN]: 'var(--wa-color-success-60)',
    [PROCESS_STATE.DEAD]: 'var(--wa-color-danger-60)',
}

/**
 * Backend provider values (matches backend Provider enum).
 * Identifies the backend that produced a session.
 */
export const PROVIDER = {
    CLAUDE_CODE: 'claude_code',
    CODEX: 'codex',
}

/**
 * Generic settings keys synced across devices via backend settings.json.
 * Provider-owned synced keys are declared by each provider's helper
 * (``BaseProviderHelpers.getSyncedSettingsKeys``) — they are dispatched to
 * provider stores by the settings orchestrator and must not be listed here.
 * All other settings remain local to the browser (localStorage only).
 */
export const SYNCED_SETTINGS_KEYS = new Set([
    'defaultProvider', 'defaultLayoutId', 'disabledProviders', 'orchestrationDisabledProviders',
    'titleGenerationEnabled', 'titleAutoApply', 'titleAutoUpdate',
    'summaryModel', 'timelineSummaryEnabled', 'timelineSpeechFinalOnly',
    'titleSuggestionModel', 'titleSystemPrompt', 'autoUnpinOnArchive',
    'approvalTimeoutAction', 'approvalTimeoutSeconds',
    'worktreeDirectoryTemplate',
    'terminalUseTmux', 'terminalTmuxConfigPath',
    'externalNotificationTargets', 'publicBaseUrl', 'shareBaseUrl', 'peerBaseUrl', 'peerDisplayName',
    'notifyOnExtraUsageStart', 'hideFiveHourUsage',
    'sortProjectsAlphabetically',
    'allowAgentSessionShares', 'allowAgentArtifactShares',
    // Synced but intentionally never shown in the settings panel: records that
    // the user has seen the hybrid-mode explainer dialog (so it stops gating
    // the toggle). Written only via the dialog's "don't show again" switch.
    'claudeHybridExplainerSeen',
    'ephemeralExplainerSeen',
    // Start new Claude Code sessions in hybrid mode by default (drafts only;
    // never enforced on existing sessions). Shown in the Claude settings section.
    'claudeHybridDefault',
    // Anonymous telemetry opt-in/out, and whether the user has seen the
    // telemetry notice (gates a one-time explainer). Shown in the General section.
    'telemetryEnabled', 'telemetryNoticeSeen',
    // Initial trust decision of a new projectless session folder (human-only).
    'projectlessTrustByDefault',
])

export const TITLE_SUGGESTION_MODEL = Object.freeze({
    PROVIDER: 'provider',
    HAIKU: 'haiku',
    LUNA: 'luna',
    // A fast model through OpenRouter (see ``OPENROUTER_MODEL_DESCRIPTION``):
    // no provider, it needs the OpenRouter key.
    OPENROUTER: 'openrouter',
})

/**
 * The model behind the ``openrouter`` choice, for titles and for the speech
 * adaptation, as the notes and hints name it. A model change edits three
 * places: this constant, ``OPENROUTER_TEXT_MODEL`` in
 * ``src/twicc/openrouter_text.py``, and the help page
 * ``frontend/public/help/text-to-speech.md``.
 */
/** The shortest source text a summary is offered for. Same value as MIN_SOURCE_CHARS in summaries/sources.py. */
export const SUMMARY_MIN_CHARS = 500

export const OPENROUTER_MODEL_DESCRIPTION_KEY = 'settings.models.openrouterDescription'
export const OPENROUTER_MODEL_DESCRIPTION = 'Qwen3.8 27B on Cerebras'

const TITLE_SUGGESTION_MODEL_VALUES = new Set(Object.values(TITLE_SUGGESTION_MODEL))

export function resolveTitleSuggestionModel(value) {
    return TITLE_SUGGESTION_MODEL_VALUES.has(value) ? value : TITLE_SUGGESTION_MODEL.PROVIDER
}

/**
 * The provider each forced title model runs on. Mirrors the backend routing
 * table (``asgi.TITLE_SUGGESTION_MODEL_PROVIDERS``); the ``provider`` mode is
 * absent on purpose — it has no fixed provider, it follows the session's.
 */
export const TITLE_SUGGESTION_MODEL_PROVIDERS = Object.freeze({
    [TITLE_SUGGESTION_MODEL.HAIKU]: PROVIDER.CLAUDE_CODE,
    [TITLE_SUGGESTION_MODEL.LUNA]: PROVIDER.CODEX,
})

/**
 * The title model actually in use, given which providers are enabled and
 * whether the OpenRouter key is set.
 *
 * The stored setting is a preference, never rewritten when its provider is
 * disabled or the key is removed: that would destroy the choice for good
 * (re-enabling the provider, or setting the key again, could not restore it),
 * and the backend falls back at runtime anyway. So the resolution is
 * display-only, and the settings form shows what will really run.
 *
 * ``provider`` (follow the session) is never resolved away: it works whatever
 * is enabled. ``openrouter`` needs the OpenRouter key and no provider; without the
 * key it works as ``provider``, as the backend does. A forced agent model whose
 * provider is disabled resolves to the other enabled agent model, and to
 * ``provider`` when there is none — a state the UI cannot reach (one provider
 * must stay enabled) but the CLI can.
 *
 * @param {string} value - The stored ``titleSuggestionModel``.
 * @param {string[]|Set<string>} enabledProviders - Provider keys currently enabled.
 * @param {boolean} [openrouterKeySet=false] - Whether ``TWICC_OPENROUTER_API_KEY`` is set.
 * @returns {string} One of the ``TITLE_SUGGESTION_MODEL`` values.
 */
export function resolveEffectiveTitleSuggestionModel(value, enabledProviders, openrouterKeySet = false) {
    const model = resolveTitleSuggestionModel(value)
    if (model === TITLE_SUGGESTION_MODEL.PROVIDER) return model
    if (model === TITLE_SUGGESTION_MODEL.OPENROUTER) {
        return openrouterKeySet ? model : TITLE_SUGGESTION_MODEL.PROVIDER
    }

    const enabled = enabledProviders instanceof Set ? enabledProviders : new Set(enabledProviders || [])
    if (enabled.has(TITLE_SUGGESTION_MODEL_PROVIDERS[model])) return model

    const alternative = Object.keys(TITLE_SUGGESTION_MODEL_PROVIDERS).find(
        (candidate) => candidate !== model && enabled.has(TITLE_SUGGESTION_MODEL_PROVIDERS[candidate]),
    )
    return alternative || TITLE_SUGGESTION_MODEL.PROVIDER
}

/**
 * Display names of the forced title models, as the Settings > Titles options
 * and the rename dialog show them. The speech adaptation (utils/ttsConfig.js)
 * names its engines with them too.
 */
export const TITLE_SUGGESTION_MODEL_LABELS = Object.freeze({
    [TITLE_SUGGESTION_MODEL.HAIKU]: 'Claude Haiku 5.5',
    [TITLE_SUGGESTION_MODEL.LUNA]: 'GPT-6 Luna',
    [TITLE_SUGGESTION_MODEL.OPENROUTER]: 'OpenRouter',
})

/**
 * The forced title model that runs on ``provider``, or null when none does.
 * @param {string|null|undefined} provider
 * @returns {string|null}
 */
export function titleModelForProvider(provider) {
    return Object.keys(TITLE_SUGGESTION_MODEL_PROVIDERS).find(
        (model) => TITLE_SUGGESTION_MODEL_PROVIDERS[model] === provider,
    ) || null
}

/**
 * The title model a session's suggestion runs on by default.
 *
 * A forced model is the default for every session. ``provider`` follows the
 * session: Haiku for a Claude Code session, Luna for a Codex one. Null when the
 * session's provider has no title model.
 * @param {string} effectiveModel - ``getEffectiveTitleSuggestionModel``.
 * @param {string|null|undefined} sessionProvider
 * @returns {string|null}
 */
export function resolveSessionTitleModel(effectiveModel, sessionProvider) {
    const model = resolveTitleSuggestionModel(effectiveModel)
    if (model !== TITLE_SUGGESTION_MODEL.PROVIDER) return model
    return titleModelForProvider(sessionProvider)
}

/**
 * The title models the user can try instead of ``currentModel``: every other
 * forced agent model whose provider is enabled, then OpenRouter while its
 * key is set.
 * @param {string|null} currentModel
 * @param {string[]|Set<string>} enabledProviders
 * @param {boolean} [openrouterKeySet=false] - Whether ``TWICC_OPENROUTER_API_KEY`` is set.
 * @returns {string[]}
 */
export function titleModelAlternatives(currentModel, enabledProviders, openrouterKeySet = false) {
    const enabled = enabledProviders instanceof Set ? enabledProviders : new Set(enabledProviders || [])
    const alternatives = Object.keys(TITLE_SUGGESTION_MODEL_PROVIDERS).filter(
        (model) => model !== currentModel && enabled.has(TITLE_SUGGESTION_MODEL_PROVIDERS[model]),
    )
    if (openrouterKeySet && currentModel !== TITLE_SUGGESTION_MODEL.OPENROUTER) {
        alternatives.push(TITLE_SUGGESTION_MODEL.OPENROUTER)
    }
    return alternatives
}
