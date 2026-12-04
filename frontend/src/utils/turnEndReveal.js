import { DISPLAY_LEVEL } from '../constants.js'
import { completedItem } from '../providers/codex/canonical.js'
import { textBlockTargets } from './chatBlocks.js'
import { normalizeChatTimestamp } from './chatEvents/placement.js'
import { getParsedContent } from './parsedContent.js'

const refKey = ({ kind, native_id }) => `${kind}:${native_id}`

function messageKeys(row) {
    if (!row) return []
    const data = getParsedContent(row)
    if (!data) return []
    const item = completedItem(data)
    const identities = item
        ? [['codex_item', item.id], ['codex_client', item.client_id ?? item.clientId]]
        : [['claude_uuid', data.uuid], ['claude_uuid', data.twiccSourceUuid],
            ['claude_message', data.message?.id ?? data.message_id]]
    return identities.filter(([, id]) => id).map(([kind, id]) => refKey({ kind, native_id: id }))
}

/** Only source identities are needed to follow a local send across a tab reload. */
export function turnUserIdentity(row) {
    const lineNum = row?.lineNum ?? row?.line_num
    if (row?.kind !== 'user_message' || !(lineNum > 0)) return null
    const keys = messageKeys(row)
    if (!keys.length) return null
    const data = getParsedContent(row)
    const turnId = completedItem(data)?.type === 'UserMessage' ? data.payload.turn_id : null
    return { lineNum, keys, turnId: turnId ?? null }
}

function coversUserMessage(ending, user) {
    if (!user) return false
    const refs = ending.data?.message_refs ?? []
    if (refs.some(ref => user.keys.includes(refKey(ref)))) return true
    // A Codex boundary can have the client ref while the row only has the native turn id.
    return !!user.turnId && refs.some(ref => ref.kind === 'codex_item' && ref.turn_id === user.turnId)
}

/** Match the first logical end that includes this exact persisted user message. */
export function turnEndingForMessage(events, user, sessionId) {
    let result = null
    for (const event of events) {
        if (event.kind !== 'turn.ended' || event.session_id !== sessionId || !coversUserMessage(event, user)) continue
        if (!result || event.id < result.id) result = event
    }
    return result
}

/** Reuse the toolbar's text grouping within the finished transcript interval. */
export function turnEndTextTarget(rows, user, ending, sourceRows = rows) {
    if (!coversUserMessage(ending, user)) return null
    const start = rows.findLastIndex(row => row.lineNum === user.lineNum)
    const endedAt = normalizeChatTimestamp(ending.occurred_at)
    if (start < 0 || endedAt === null) return null

    const refs = ending.data?.message_refs ?? []
    // The logical end may reach the client before its last referenced message.
    // Use the ref as a readiness fence, not as the reveal destination.
    const lastRef = refs.findLast(ref => ref.kind !== 'codex_client')
    let requiredTextLine = null
    if (lastRef && !user.keys.includes(refKey(lastRef))) {
        const lastKey = refKey(lastRef)
        const last = sourceRows.findLast(row =>
            (row?.line_num ?? row?.lineNum) > user.lineNum && messageKeys(row).includes(lastKey))
        if (!last) return null
        if (last.kind === 'assistant_message' && last.display_level === DISPLAY_LEVEL.ALWAYS) {
            requiredTextLine = last.line_num ?? last.lineNum
        }
    }
    const turn = []
    for (let index = start + 1; index < rows.length; index++) {
        const row = rows[index]
        if (row.isSessionEvent || row.isDaySeparator || row.lineNum < 0) continue
        const time = normalizeChatTimestamp(row.timestamp)
        if (time !== null && time > endedAt && (requiredTextLine === null || row.lineNum > requiredTextLine)) break
        if (row.kind === 'user_message' && !coversUserMessage(ending, turnUserIdentity(row))) break
        turn.push(row)
    }
    // The source store and the display projection update separately. Do not
    // consume the reveal on earlier text while the final visible row is pending.
    if (requiredTextLine !== null && !turn.some(row => row.kind === 'assistant_message' && row.lineNum >= requiredTextLine)) return null
    const index = textBlockTargets(turn).findLast(at => turn[at].kind === 'assistant_message')
    return turn[index]?.lineNum ?? null
}

export function getTurnEndRevealDecision({ scrollTop, scrollHeight, clientHeight }, userTop, textTop) {
    const viewportBottom = scrollTop + clientHeight
    if (userTop >= viewportBottom || textTop < viewportBottom) return { action: 'none' }
    return { action: 'scroll', top: Math.min(textTop, scrollHeight - clientHeight) }
}
