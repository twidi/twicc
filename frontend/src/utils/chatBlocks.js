// frontend/src/utils/chatBlocks.js

import { SYNTHETIC_ITEM } from '../constants.js'
import { getParsedContent } from './parsedContent.js'

/**
 * Block navigation over a transcript's visual items.
 *
 * A "block" is one run of consecutive user messages, or the whole assistant
 * turn that follows it (messages, tool calls, collapsed groups). The store
 * already flags the first visual item of each run with `isBlockStart` — the
 * same flag the CSS uses to draw the card's top border, so what these helpers
 * jump to is exactly what the reader sees as one card.
 *
 * Targets are compared by SCROLL POSITION, never by anchor index. Landing on a
 * block is only ever approximate: the scroller places items from estimated
 * heights, then corrects as they measure, so the viewport routinely settles a
 * few pixels short of the block it just jumped to. By index, that reads as
 * "still in the previous block" and the next press re-targets the same block —
 * the click that appears to do nothing. In pixels, with a tolerance, a block
 * that starts within a hair of the viewport top counts as reached.
 *
 * Pure math: the caller owns the scroller and the items array.
 */

/**
 * How close a block's start must be to the viewport top to count as reached.
 * Wide enough to swallow the scroller's settling error, small enough that a
 * block genuinely below the fold is never skipped.
 */
export const BLOCK_REACHED_TOLERANCE_PX = 24
export const TEXT_BLOCK_REACHED_TOLERANCE_PX = 8

/**
 * Indices to scroll to, one per block, in document order.
 *
 * A day separator sits just *before* the block start it introduces (it is
 * inserted after the flags are computed, so it carries no `isBlockStart`).
 * Targeting the separator rather than the block start keeps the date visible
 * once the block is pinned to the top of the viewport.
 *
 * @param {Array} visualItems
 * @returns {number[]} Ascending indices into `visualItems`.
 */
export function blockTargets(visualItems) {
    const targets = []
    if (!visualItems) return targets
    for (let i = 0; i < visualItems.length; i++) {
        if (!visualItems[i]?.isBlockStart) continue
        targets.push(i > 0 && visualItems[i - 1]?.isDaySeparator ? i - 1 : i)
    }
    return targets
}

/** A Claude content row can carry tools, reasoning, or both. */
export function isTextNavigationToolRow(item) {
    if (item.kind === 'tool_use') return true
    if (item.kind !== 'content_items') return false
    const parsed = getParsedContent(item)
    if (!parsed) return true
    const content = parsed.message?.content
    return Array.isArray(content) && content.some(block => /(?:^|_)tool_(?:use|result)$/.test(block?.type))
}

function isAssistantTextRow(item, kind = item.kind) {
    if (kind !== 'assistant_message') return false
    const synthetic = item.syntheticKind
    if (!synthetic || synthetic === SYNTHETIC_ITEM.EPHEMERAL_RESULT.kind) return true
    return synthetic === SYNTHETIC_ITEM.STREAMING_BLOCK.kind
        && (item.streamBlockType ?? getParsedContent(item)?.message?.content?.[0]?.type) === 'text'
}

function endsAssistantTextBlock(item) {
    return item.hasToolSuffix || item.hasToolGroup || isTextNavigationToolRow(item)
}

/**
 * Starts of adjacent user or assistant text blocks. Non-text notifications do not
 * affect adjacency, but tool groups split consecutive assistant text.
 */
export function textBlockTargets(items) {
    const targets = []
    let side = null
    for (let index = 0; index < items.length; index++) {
        const item = items[index]
        if (!item || item.isSessionEvent || item.isDaySeparator) continue
        let nextSide = null
        if (item.kind === 'user_message') nextSide = 'user'
        else if (isAssistantTextRow(item)) nextSide = 'assistant'

        if (side === 'assistant' && item.hasToolPrefix) side = null
        if (nextSide) {
            if (nextSide !== side) targets.push(index)
            side = nextSide
        }
        if (side === 'assistant' && endsAssistantTextBlock(item)) side = null
    }
    return targets
}

// Key by the published raw list. Unloading or replacing it also releases its index.
export const visualTurnIndex = new WeakMap()

// Live rows the anchored mode docks under the chat (SessionItemsList.vue). The store
// appends the background-work status after the flags, so it needs no entry here.
const DOCKED_LIVE_KINDS = new Set([
    SYNTHETIC_ITEM.STARTING_ASSISTANT_MESSAGE.kind,
    SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE.kind,
])

/**
 * Mark the bubble edges and locate the latest user and reply in the same pass.
 * With `dockedActivity`, the live row is not part of the transcript: the row before it
 * closes its block, and the live row stays a block of its own.
 */
export function markMessageBlocks(items, { dockedActivity = false } = {}) {
    let userLine = null
    let lastText = -1
    let next = null
    let nextIsUser = false
    for (let i = items.length - 1; i >= 0; i--) {
        const row = items[i]
        if (dockedActivity && DOCKED_LIVE_KINDS.has(row.syntheticKind)) {
            row.isBlockStart = false
            row.isBlockEnd = true
            continue
        }
        const kind = row.kind
        const isUser = kind === 'user_message'
        row.isBlockEnd = !next || nextIsUser !== isUser
        if (next) next.isBlockStart = row.isBlockEnd
        next = row
        nextIsUser = isUser

        if (userLine === null) {
            if (isUser) userLine = row.lineNum
            else if (lastText === -1 && isAssistantTextRow(row, kind)) lastText = i
        }
    }
    if (items.length) items[0].isBlockStart = true
    return { userLine, lastText, block: null }
}

/** Changes to bubble edges or timestamps leave the cached text bounds intact. */
export function sameTextBlockRole(previous, row) {
    if (previous.kind !== row.kind) return false
    if (row.isSessionEvent || row.isDaySeparator) return true
    return !!previous.hasToolPrefix === !!row.hasToolPrefix
        && !!endsAssistantTextBlock(previous) === !!endsAssistantTextBlock(row)
        && isAssistantTextRow(previous) === isAssistantTextRow(row)
}

/** Resolve the block on demand, starting at its last text even after a long run of tools. */
export function lastAssistantTextBlock(items, turn) {
    if (turn.lastText === -1) return null
    const known = turn.block
    if (known?.last === turn.lastText) return known
    let first = turn.lastText
    let boundary = first
    if (!items[first].hasToolPrefix) {
        for (let i = first - 1; i >= 0; i--) {
            const row = items[i]
            boundary = i
            if (row.isSessionEvent || row.isDaySeparator) continue
            if (row.kind === 'user_message' || endsAssistantTextBlock(row)) break
            // The previous endpoint still joins this text. Its start is already known.
            if (i === known?.last) {
                first = known.first
                boundary = known.boundary
                break
            }
            if (isAssistantTextRow(row)) first = i
            if (row.hasToolPrefix) break
        }
    }
    // A later projection may reuse these bounds if the inspected rows still match.
    turn.block = { boundary, first, last: turn.lastText }
    return turn.block
}

/**
 * The first block that starts below the current position.
 *
 * @param {number[]} targets - From `blockTargets`.
 * @param {(index: number) => number} topOf - Scroll offset of a target's first pixel.
 * @param {number} scrollTop - Current scroll position.
 * @param {number} [tolerance]
 * @returns {number|null} A target index, or null when no block follows.
 */
export function nextBlockTarget(targets, topOf, scrollTop, tolerance = BLOCK_REACHED_TOLERANCE_PX) {
    for (const target of targets) {
        if (topOf(target) > scrollTop + tolerance) return target
    }
    return null
}

/**
 * The last block that starts above the current position.
 *
 * Reading a long block and pressing "previous" first brings that block's own
 * start back to the top — its start is above the viewport, so it wins. Only
 * once aligned on it does the next press leave for the block before. This
 * mirrors how a media player's "previous track" restarts the current track,
 * and it falls out of the comparison rather than needing a separate flag.
 *
 * @param {number[]} targets - From `blockTargets`.
 * @param {(index: number) => number} topOf - Scroll offset of a target's first pixel.
 * @param {number} scrollTop - Current scroll position.
 * @param {number} [tolerance]
 * @returns {number|null} A target index, or null when nothing precedes.
 */
export function prevBlockTarget(targets, topOf, scrollTop, tolerance = BLOCK_REACHED_TOLERANCE_PX) {
    let found = null
    for (const target of targets) {
        if (topOf(target) >= scrollTop - tolerance) break
        found = target
    }
    return found
}
