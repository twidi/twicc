/**
 * Pure aggregation of a Claude Code ``Monitor`` call's result rows (no Vue, no i18n).
 */
import { isMonitorStartRow } from './codeMode.js'

export function aggregateMonitorOutput(toolId, options) {
    // ``options.resultsArray`` is the already-fetched tool_result payload list
    // for this tool_use (see ToolUseContent.vue's ``aggregatedExecOutput``
    // computed). The backend returns one entry per ToolResultLink, in
    // tool_result_line_num ASC order, with the tool_result block unwrapped
    // (see ``claude_code/helpers.py:get_tool_results``). We use this directly
    // instead of going back through the session items store, which only
    // carries the visible window of items and would yield placeholders for
    // Monitor chunks outside that window.
    const results = options?.resultsArray
    if (!Array.isArray(results) || results.length === 0) return null

    const bodies = []
    let isTerminated = false
    for (let idx = 0; idx < results.length; idx++) {
        const block = results[idx]
        if (!block || block.type !== 'tool_result') continue
        // The "Monitor started …" acknowledgement is not user-facing (the
        // backend only used it to map taskId → tool_use_id). It is skipped
        // by its shape, not its position: rows are ordered by line, and a
        // Code Mode result can land before its call (design doc 2026-11-28 §5.5).
        if (isMonitorStartRow(block)) continue
        // The terminal chunk carries twiccMonitorTerminal (mirror of the
        // top-level flag the backend uses for compute_link_extra). Its
        // status string stays out of the concatenated body (isTerminated is
        // enough for the renderer), but not the stream's last event, which
        // the CLI can send with the terminal instead of as its own tick.
        if (block.twiccMonitorTerminal === true) {
            isTerminated = true
            if (typeof block.twiccMonitorEvent === 'string' && block.twiccMonitorEvent) {
                bodies.push(block.twiccMonitorEvent)
            }
            continue
        }
        // A call rejected before it started (``<tool_use_error>…``): its error
        // is already the card's callout, and no event will ever come.
        if (block.is_error === true) {
            isTerminated = true
            continue
        }
        const body = typeof block.content === 'string' ? block.content : ''
        if (body) bodies.push(body)
    }
    return {
        aggregatedOutput: bodies.join('\n'),
        isTerminated,
    }
}
