import { textBlockRanges } from './chatBlocks.js'

/** Only text shown after this tab's latest send can take the reading position. */
export function latestAssistantBlock(rows, userLine) {
    const user = rows.findLastIndex(row => row.kind === 'user_message')
    if (user < 0 || rows[user].lineNum !== userLine) return null
    const block = textBlockRanges(rows, user + 1).at(-1)
    if (!block) return null
    return { first: rows[block.first], last: rows[block.last] }
}

/** Reveal the trailing text, stopping as soon as the first line reaches the top. */
export function textFollowTop({ scrollTop, scrollHeight, clientHeight }, firstTop, lastBottom, reopen = false) {
    const target = Math.min(firstTop, lastBottom - clientHeight, scrollHeight - clientHeight)
    if (reopen && firstTop < scrollTop) return Math.max(0, Math.min(firstTop, scrollHeight - clientHeight))
    return Math.max(scrollTop, target)
}
