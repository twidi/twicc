/**
 * Pure helpers for Claude Code "Code Mode" cards (no Vue, no i18n).
 *
 * Design: ``docs/plans/2026-11-28-claude-code-mode-display-design.md`` §6.
 */
import { isExecChainRunning } from '../utils/execRunning.js'

export const REPL_TOOL_NAME = 'REPL'

/** Code Mode helpers persisted as tool cards, with the input key their summary shows. */
export const CODE_MODE_HELPER_SUMMARY_KEYS = { describeTool: 'name', searchTools: 'query' }

export const MONITOR_START_PREFIX = 'Monitor started'

/** First non-empty line of a REPL script: the summary when the model gave no description. */
export function firstCodeLine(code) {
    if (typeof code !== 'string') return null
    const line = code.split('\n').map((part) => part.trim()).find(Boolean)
    return line || null
}

/** The summary text of a REPL card: its description, else its first code line. */
export function replSummary(input) {
    return input?.description || firstCodeLine(input?.code)
}

const DISPATCH_ACK_RE = /^\(dispatched #\d+\)$/

/**
 * The REPL row to display: the last row carrying the script outcome
 * (``twiccRepl``); ``null`` while only the async dispatch ack is there (no
 * result yet); ``undefined`` (default display) for anything else, such as a
 * declined call or a session not recomputed yet.
 */
export function replOutcomeRow(resultData) {
    if (!Array.isArray(resultData) || resultData.length === 0) return undefined
    for (let index = resultData.length - 1; index >= 0; index--) {
        const row = resultData[index]
        if (row && typeof row === 'object' && row.twiccRepl && typeof row.twiccRepl === 'object') return row
    }
    const onlyAcks = resultData.every((row) => typeof row?.content === 'string' && DISPATCH_ACK_RE.test(row.content))
    return onlyAcks ? null : undefined
}

/** Whether a tool_use id belongs to a call made from a Code Mode script. */
export function isNestedToolId(toolId) {
    return typeof toolId === 'string' && (toolId.startsWith('repl_') || toolId.startsWith('toolu_cc_'))
}

/** Whether a REPL card still runs: same rule as Codex's code-mode chain, an error ends it. */
export function isReplRunning(options) {
    if (options?.toolState?.error) return false
    return isExecChainRunning({
        extra: options?.toolState?.extra,
        processState: options?.processState,
        backgroundShells: options?.backgroundShells,
    })
}

/** Whether a Monitor result row is its start acknowledgement (identified by shape, not position). */
export function isMonitorStartRow(block) {
    const content = block?.content
    if (typeof content === 'string') return content.startsWith(MONITOR_START_PREFIX)
    if (Array.isArray(content)) {
        const text = content.find((part) => part?.type === 'text' && typeof part.text === 'string')
        return !!text && text.text.startsWith(MONITOR_START_PREFIX)
    }
    return false
}
