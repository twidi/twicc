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

function coversUserMessage(ending, user) {
    const refs = ending.data?.message_refs ?? []
    const keys = messageKeys(user)
    if (refs.some(ref => keys.includes(refKey(ref)))) return true
    // Codex can send a client ref in the boundary and only the native turn
    // id on the persisted user message. The turn id is also on its output refs.
    const data = getParsedContent(user)
    const turnId = completedItem(data)?.type === 'UserMessage' && data.payload?.turn_id
    return !!turnId && refs.some(ref => ref.kind === 'codex_item' && ref.turn_id === turnId)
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
    if (lastRef) {
        const lastKey = refKey(lastRef)
        const ready = messageKeys(user).includes(lastKey)
            || sourceRows.findLast(row => (row?.line_num ?? row?.lineNum) > user.lineNum && messageKeys(row).includes(lastKey))
        if (!ready) return null
    }
    const turn = []
    for (let index = start + 1; index < rows.length; index++) {
        const row = rows[index]
        if (row.isSessionEvent || row.isDaySeparator || row.lineNum < 0) continue
        const time = normalizeChatTimestamp(row.timestamp)
        if (time !== null && time > endedAt) break
        if (row.kind === 'user_message' && !coversUserMessage(ending, row)) break
        turn.push(row)
    }
    const index = textBlockTargets(turn).findLast(at => turn[at].kind === 'assistant_message')
    return turn[index]?.lineNum ?? null
}

export function getTurnEndRevealDecision({ scrollTop, scrollHeight, clientHeight }, userTop, textTop) {
    const viewportBottom = scrollTop + clientHeight
    if (userTop >= viewportBottom || textTop < viewportBottom) return { action: 'none' }
    return { action: 'scroll', top: Math.min(textTop, scrollHeight - clientHeight) }
}
