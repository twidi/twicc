/**
 * Registry of the keyboard shortcuts that the user can disable one by one.
 *
 * Pure module: no imports. It declares the shortcut ids, the helpers that map
 * a key event to an id, and the rows of the Settings "Keyboard shortcuts"
 * section. Command activation characters (`/`, `$`, ...) are dynamic: they
 * depend on the enabled providers, so only their id helper lives here.
 */

/** Shortcut constant name -> stable id string (stored in `disabledShortcuts`). */
export const SHORTCUT = Object.freeze({
    PALETTE: 'palette',
    SEARCH: 'search',
    SWITCHER_RECENT: 'switcherRecent',
    SWITCHER_DISPLAYED: 'switcherDisplayed',
    TOGGLE_SIDEBAR: 'toggleSidebar',
    SESSION_TABS_JUMP: 'sessionTabsJump',
    SESSION_TABS_STEP: 'sessionTabsStep',
    SESSION_TABS_LAST: 'sessionTabsLast',
    PROJECT_TABS_JUMP: 'projectTabsJump',
    PROJECT_TABS_STEP: 'projectTabsStep',
    PROJECT_TABS_LAST: 'projectTabsLast',
    TERMINAL_TABS_JUMP: 'terminalTabsJump',
    TERMINAL_TABS_STEP: 'terminalTabsStep',
    TERMINAL_TABS_LAST: 'terminalTabsLast',
    WORKFLOW_TABS_JUMP: 'workflowTabsJump',
    WORKFLOW_TABS_STEP: 'workflowTabsStep',
    WORKFLOW_TABS_LAST: 'workflowTabsLast',
    FOCUS_INPUT: 'focusInput',
    GO_INPUT: 'goInput',
    GO_PENDING: 'goPending',
    TOGGLE_HYBRID_INPUT: 'toggleHybridInput',
    TOGGLE_HYBRID: 'toggleHybrid',
    EMERGENCY_STOP: 'emergencyStop',
    HARD_KILL: 'hardKill',
    MAXIMIZE: 'maximize',
    MINIMIZE: 'minimize',
    AGENT_SETTINGS: 'agentSettings',
    TOGGLE_EDIT: 'toggleEdit',
    FIND_SESSION: 'findSession',
    NEXT_MATCH: 'nextMatch',
    PREVIOUS_MATCH: 'previousMatch',
    SEND: 'send',
    INSERT_FILE: 'insertFile',
    HISTORY_START: 'historyStart',
    HISTORY_FIRST_LINE: 'historyFirstLine',
    SUBMIT_PENDING: 'submitPending',
    TERMINAL_COPY_INSTEAD_SIGNAL: 'terminalCopyInsteadSignal',
    TERMINAL_COPY: 'terminalCopy',
    TERMINAL_EOF: 'terminalEof',
})

/** Id of the command activation shortcut for `char` (one id per character). */
export function commandActivationShortcutId(char) {
    return `commandActivation:${char}`
}

/** True when `id` is in the `disabled` list. */
export function isShortcutIdDisabled(disabled, id) {
    return disabled.includes(id)
}

const TAB_IDS = {
    session: {
        direct: SHORTCUT.SESSION_TABS_JUMP,
        prev: SHORTCUT.SESSION_TABS_STEP,
        next: SHORTCUT.SESSION_TABS_STEP,
        'last-visited': SHORTCUT.SESSION_TABS_LAST,
    },
    project: {
        direct: SHORTCUT.PROJECT_TABS_JUMP,
        prev: SHORTCUT.PROJECT_TABS_STEP,
        next: SHORTCUT.PROJECT_TABS_STEP,
        'last-visited': SHORTCUT.PROJECT_TABS_LAST,
    },
    terminal: {
        direct: SHORTCUT.TERMINAL_TABS_JUMP,
        prev: SHORTCUT.TERMINAL_TABS_STEP,
        next: SHORTCUT.TERMINAL_TABS_STEP,
        'last-visited': SHORTCUT.TERMINAL_TABS_LAST,
    },
    workflow: {
        direct: SHORTCUT.WORKFLOW_TABS_JUMP,
        prev: SHORTCUT.WORKFLOW_TABS_STEP,
        next: SHORTCUT.WORKFLOW_TABS_STEP,
        'last-visited': SHORTCUT.WORKFLOW_TABS_LAST,
    },
}

/**
 * Shortcut id of a tab action in a tab family, or null when the key belongs
 * to no row (project routes only have digits 1-5).
 */
export function tabShortcutId(family, tabAction) {
    if (family === 'project' && tabAction.type === 'direct'
        && !(tabAction.index >= 1 && tabAction.index <= 5)) {
        return null
    }
    return TAB_IDS[family]?.[tabAction.type] ?? null
}

/** True for the `Alt+Shift+PageUp/PageDown` chord (no Ctrl, no Meta). */
export function isGoPendingChord(e) {
    const isPage = e.code === 'PageUp' || e.code === 'PageDown'
        || e.key === 'PageUp' || e.key === 'PageDown'
    return isPage && e.altKey && e.shiftKey && !e.ctrlKey && !e.metaKey
}

/** Static rows (id + toggleable). `terminalEof` is informational only. */
export const SHORTCUT_ROWS = Object.freeze(
    Object.values(SHORTCUT).map(id => Object.freeze({ id, toggleable: id !== SHORTCUT.TERMINAL_EOF })),
)

/**
 * Static shortcut groups for the Settings section.
 * Command activation rows are dynamic and added by the caller.
 */
export function buildShortcutGroups({ t, mod, backquoteKeyLabel, hybridEnabled }) {
    const row = (id, keys, description) => ({
        id,
        toggleable: id !== SHORTCUT.TERMINAL_EOF,
        keys,
        description,
    })
    const tripleEscape = t('settings.shortcuts.tripleEscape')

    return [
        {
            id: 'global',
            label: t('settings.shortcuts.groups.global'),
            shortcuts: [
                row(SHORTCUT.PALETTE, [mod, 'K'], t('settings.shortcuts.openPalette')),
                row(SHORTCUT.SEARCH, [mod, 'Shift', 'F'], t('settings.shortcuts.openSearch')),
                // Always Ctrl (even on macOS, where Cmd+` is an OS shortcut).
                row(SHORTCUT.SWITCHER_RECENT, ['Ctrl', backquoteKeyLabel], t('settings.shortcuts.recentSwitcher')),
                row(SHORTCUT.SWITCHER_DISPLAYED, ['Ctrl', 'Shift', backquoteKeyLabel], t('settings.shortcuts.displayedSwitcher')),
                row(SHORTCUT.TOGGLE_SIDEBAR, ['Alt', 'Shift', 'B'], t('settings.shortcuts.toggleSidebar')),
            ],
        },
        {
            id: 'sessionTabs',
            label: t('settings.shortcuts.groups.sessionTabs'),
            shortcuts: [
                row(SHORTCUT.SESSION_TABS_JUMP, ['Alt', 'Shift', '1–9, 0'], t('settings.shortcuts.jumpSessionTab')),
                row(SHORTCUT.SESSION_TABS_STEP, ['Alt', 'Shift', '←/→'], t('settings.shortcuts.previousNextTab')),
                row(SHORTCUT.SESSION_TABS_LAST, ['Alt', 'Shift', '↑/↓'], t('settings.shortcuts.lastTab')),
            ],
        },
        {
            id: 'sessionChat',
            label: t('settings.shortcuts.groups.sessionChat'),
            shortcuts: [
                row(SHORTCUT.FOCUS_INPUT, ['Alt', 'Shift', 'M'], t('settings.shortcuts.focusInput')),
                row(SHORTCUT.GO_INPUT, ['Alt', 'Shift', 'PageDown'], t('settings.shortcuts.goInput')),
                // PageUp is dual-purpose: pending-request nav always, plus the
                // hybrid CLI terminal only when hybrid mode is enabled.
                row(
                    SHORTCUT.GO_PENDING,
                    ['Alt', 'Shift', 'PageUp'],
                    t(hybridEnabled ? 'settings.shortcuts.goPendingHybrid' : 'settings.shortcuts.goPending'),
                ),
                // Hybrid-only chords: listed only when hybrid mode is enabled.
                ...(hybridEnabled ? [
                    row(SHORTCUT.TOGGLE_HYBRID_INPUT, ['Alt', 'Shift', 'T'], t('settings.shortcuts.toggleHybridInput')),
                    row(SHORTCUT.TOGGLE_HYBRID, ['Alt', 'Shift', 'H'], t('settings.shortcuts.toggleHybrid')),
                ] : []),
                row(SHORTCUT.EMERGENCY_STOP, [tripleEscape], t('settings.shortcuts.emergencyStop')),
                row(SHORTCUT.HARD_KILL, ['Shift', tripleEscape], t('settings.shortcuts.hardKill')),
            ],
        },
        {
            id: 'layout',
            label: t('settings.shortcuts.groups.layout'),
            shortcuts: [
                row(SHORTCUT.MAXIMIZE, ['Alt', 'Shift', '↵'], t('settings.shortcuts.maximize')),
                row(SHORTCUT.MINIMIZE, ['Alt', 'Shift', 'Backspace'], t('settings.shortcuts.minimize')),
            ],
        },
        {
            id: 'composer',
            label: t('composer.input.label'),
            shortcuts: [
                row(SHORTCUT.SEND, [mod, '↵'], t('settings.shortcuts.send')),
                row(SHORTCUT.AGENT_SETTINGS, ['Alt', 'Shift', 'O'], t('settings.shortcuts.agentSettings')),
                row(SHORTCUT.INSERT_FILE, ['@'], t('settings.shortcuts.insertFile')),
                row(SHORTCUT.HISTORY_START, ['!'], t('settings.shortcuts.historyStart')),
                row(SHORTCUT.HISTORY_FIRST_LINE, ['PageUp'], t('settings.shortcuts.historyFirstLine')),
            ],
        },
        {
            id: 'pending',
            label: t('settings.shortcuts.groups.pending'),
            shortcuts: [
                row(SHORTCUT.SUBMIT_PENDING, [mod, '↵'], t('settings.shortcuts.submitPending')),
            ],
        },
        {
            id: 'projectTabs',
            label: t('settings.shortcuts.groups.projectTabs'),
            shortcuts: [
                row(SHORTCUT.PROJECT_TABS_JUMP, ['Alt', 'Shift', '1–5'], t('settings.shortcuts.jumpProjectTab')),
                row(SHORTCUT.PROJECT_TABS_STEP, ['Alt', 'Shift', '←/→'], t('settings.shortcuts.previousNextTab')),
                row(SHORTCUT.PROJECT_TABS_LAST, ['Alt', 'Shift', '↑/↓'], t('settings.shortcuts.lastTab')),
            ],
        },
        {
            id: 'terminalTabs',
            label: t('settings.shortcuts.groups.terminalTabs'),
            shortcuts: [
                row(SHORTCUT.TERMINAL_TABS_JUMP, ['Alt', 'Ctrl', 'Shift', '1–9'], t('settings.shortcuts.jumpTerminalTab')),
                row(SHORTCUT.TERMINAL_TABS_STEP, ['Alt', 'Ctrl', 'Shift', '←/→'], t('settings.shortcuts.previousNextTerminal')),
                row(SHORTCUT.TERMINAL_TABS_LAST, ['Alt', 'Ctrl', 'Shift', '↑/↓'], t('settings.shortcuts.lastTerminal')),
            ],
        },
        {
            id: 'workflowTabs',
            label: t('settings.shortcuts.groups.workflowTabs'),
            shortcuts: [
                row(SHORTCUT.WORKFLOW_TABS_JUMP, ['Alt', 'Ctrl', 'Shift', '1–9'], t('settings.shortcuts.jumpWorkflowTab')),
                row(SHORTCUT.WORKFLOW_TABS_STEP, ['Alt', 'Ctrl', 'Shift', '←/→'], t('settings.shortcuts.previousNextWorkflow')),
                row(SHORTCUT.WORKFLOW_TABS_LAST, ['Alt', 'Ctrl', 'Shift', '↑/↓'], t('settings.shortcuts.lastWorkflow')),
            ],
        },
        {
            id: 'search',
            label: t('settings.shortcuts.groups.search'),
            shortcuts: [
                row(SHORTCUT.FIND_SESSION, [mod, 'F'], t('settings.shortcuts.findSession')),
                row(SHORTCUT.NEXT_MATCH, ['F3'], t('settings.shortcuts.nextMatch')),
                row(SHORTCUT.PREVIOUS_MATCH, ['Shift', 'F3'], t('settings.shortcuts.previousMatch')),
            ],
        },
        {
            id: 'editor',
            label: t('settings.shortcuts.groups.editor'),
            shortcuts: [
                row(SHORTCUT.TOGGLE_EDIT, ['Alt', 'E'], t('settings.shortcuts.toggleEdit')),
            ],
        },
        {
            id: 'terminal',
            label: t('settings.sections.terminal'),
            shortcuts: [
                row(SHORTCUT.TERMINAL_COPY_INSTEAD_SIGNAL, ['Ctrl', 'C'], t('settings.shortcuts.copyInsteadSignal')),
                row(SHORTCUT.TERMINAL_COPY, ['Ctrl', 'Shift', 'C'], t('settings.shortcuts.copy')),
                row(SHORTCUT.TERMINAL_EOF, ['Ctrl', 'D'], t('settings.shortcuts.eof')),
            ],
        },
    ]
}
