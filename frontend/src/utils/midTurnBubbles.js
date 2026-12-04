// frontend/src/utils/midTurnBubbles.js
// Pure helpers for mid-turn optimistic bubbles: a message the user sends while
// the agent works shows at once as a temporary bubble, until its real line
// arrives (docs/plans/2026-12-04-anchor-sent-message-design.md).

import { PROCESS_STATE, SYNTHETIC_ITEM } from '../constants.js'

const { baseLineNum: MID_TURN_FIRST_LINE_NUM, span: MID_TURN_SPAN } = SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE
const MID_TURN_LAST_LINE_NUM = MID_TURN_FIRST_LINE_NUM - (MID_TURN_SPAN - 1)

/** Delay before a bubble without a matching real line counts as an orphan. */
export const MID_TURN_ORPHAN_GRACE_MS = 5000

/** Failure code of a mid-turn bubble whose real line never came after its turn ended. */
export const MID_TURN_NOT_TAKEN_CODE = 'mid_turn_not_taken'

/**
 * True for the failed bubble of a mid-turn message the agent did not take
 * (code MID_TURN_NOT_TAKEN_CODE). An acknowledgement proves acceptance, not
 * that the message reached the conversation: only its real line heals it.
 * @param {{ code?: string }|null|undefined} failedSend
 * @returns {boolean}
 */
export function isUntakenMidTurnFailure(failedSend) {
    return failedSend?.code === MID_TURN_NOT_TAKEN_CODE
}

/**
 * Synthetic line number of the mid-turn bubble with send sequence `seq`.
 * Wraps inside -2001 ... -2998, so it never reaches the failed-send range (<= -3000).
 * @param {number} seq Send sequence, a non-negative integer.
 * @returns {number}
 */
export function midTurnLineNum(seq) {
    return MID_TURN_FIRST_LINE_NUM - (seq % MID_TURN_SPAN)
}

/**
 * True when `lineNum` is in the mid-turn bubble range (-2001 ... -2998).
 * @param {number} lineNum
 * @returns {boolean}
 */
export function isMidTurnLineNum(lineNum) {
    return lineNum <= MID_TURN_FIRST_LINE_NUM && lineNum >= MID_TURN_LAST_LINE_NUM
}

/**
 * True for any optimistic user bubble: the idle one (-2000) or a mid-turn one.
 * @param {number} lineNum
 * @returns {boolean}
 */
export function isOptimisticUserLineNum(lineNum) {
    return lineNum === SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum || isMidTurnLineNum(lineNum)
}

/**
 * True when a sent message must show a mid-turn bubble: the agent works, and
 * the text is not a slash command.
 * @param {{ state: string|undefined, text: string|undefined }} params
 * @returns {boolean}
 */
export function showsMidTurnBubble({ state, text }) {
    return state === PROCESS_STATE.ASSISTANT_TURN && !(text ?? '').trimStart().startsWith('/')
}

/**
 * True when a matching real line may heal (remove) a failed bubble. A failed
 * bubble that came from a mid-turn bubble keeps its send point: only a line
 * after it is the sent message (spec §A5). An idle failed send has none.
 * @param {{ midTurnSendPoint?: number|null }} failedSend
 * @param {{ line_num?: number }} item A real line whose content matches the failed send.
 * @returns {boolean}
 */
export function failedSendHealsWith(failedSend, item) {
    if (failedSend.midTurnSendPoint == null) return true
    return item.line_num > failedSend.midTurnSendPoint
}

/**
 * True when `realText` carries `bubbleText` as whole lines: both trimmed, they
 * are equal, or `bubbleText` sits in `realText` with a line boundary (start or
 * end of string, or `\n`) on each side. An empty `bubbleText` never matches.
 * @param {string} realText
 * @param {string} bubbleText
 * @returns {boolean}
 */
export function carriesText(realText, bubbleText) {
    const real = (realText ?? '').trim()
    const wanted = (bubbleText ?? '').trim()
    if (!wanted) return false
    if (real === wanted) return true
    let index = real.indexOf(wanted)
    while (index !== -1) {
        const end = index + wanted.length
        const startsLine = index === 0 || real[index - 1] === '\n'
        const endsLine = end === real.length || real[end] === '\n'
        if (startsLine && endsLine) return true
        index = real.indexOf(wanted, index + 1)
    }
    return false
}

/**
 * Pair mid-turn bubbles with the real user lines that carry them.
 *
 * Candidates for a bubble: real `user_message` items after its send point.
 * Pass 1, in send order: each bubble takes the first unconsumed candidate with
 * its match key, and consumes it. Pass 2, for bubbles still unmatched: the
 * first candidate (consumed or not) whose text carries the bubble text, so one
 * merged real line can carry several bubbles.
 *
 * @param {{
 *   bubbles: Array<{ lineNum: number, sendPoint: number, matchKey: string, text: string }>,
 *   items: Array<{ line_num: number, kind: string }>,
 *   keyOf: (item: object) => string,
 *   textOf: (item: object) => string,
 * }} params
 * @returns {Array<{ bubbleLineNum: number, lineNum: number }>} One entry per matched bubble, in send order.
 */
export function matchMidTurnBubbles({ bubbles, items, keyOf, textOf }) {
    if (bubbles.length === 0) return []
    const userItems = items.filter(item => item.kind === 'user_message')
    const candidatesOf = (bubble) => userItems.filter(item => item.line_num > bubble.sendPoint)

    const matched = new Map()
    const consumed = new Set()
    for (const bubble of bubbles) {
        const hit = candidatesOf(bubble).find(item => !consumed.has(item) && keyOf(item) === bubble.matchKey)
        if (hit) {
            consumed.add(hit)
            matched.set(bubble, hit.line_num)
        }
    }
    for (const bubble of bubbles) {
        if (matched.has(bubble)) continue
        const hit = candidatesOf(bubble).find(item => carriesText(textOf(item), bubble.text))
        if (hit) matched.set(bubble, hit.line_num)
    }

    const result = []
    for (const bubble of bubbles) {
        if (matched.has(bubble)) result.push({ bubbleLineNum: bubble.lineNum, lineNum: matched.get(bubble) })
    }
    return result
}
