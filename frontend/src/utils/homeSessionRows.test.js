import { test } from 'node:test'
import assert from 'node:assert/strict'
import { activeSessions, attentionSessions, needsAttention, pinnedSessions, recentSessions, RECENT_SESSIONS_LIMIT } from './homeSessionRows.js'

const LONG_AGO = 1_000_000

test('recent sessions: the newest ones, cut at the limit, kept in the given order', () => {
    // The given order is the sidebar's (pinned and active first): it is kept.
    const sessions = Array.from({ length: RECENT_SESSIONS_LIMIT + 3 }, (_, i) => ({ id: `s${i}`, mtime: i }))
    const kept = recentSessions(sessions).map(session => session.id)
    assert.equal(kept.length, RECENT_SESSIONS_LIMIT)
    assert.deepEqual(kept, sessions.slice(3).map(session => session.id))
    const shuffled = [sessions[1], sessions[12], sessions[0], sessions[11]]
    assert.deepEqual(recentSessions(shuffled, 2).map(session => session.id), ['s12', 's11'])
})

test('recent sessions: drafts are left out', () => {
    const sessions = [{ id: 'kept', mtime: 1 }, { id: 'draft', mtime: 9, draft: true }]
    assert.deepEqual(recentSessions(sessions).map(session => session.id), ['kept'])
})

// An unread session: content after the last view (see hasUnreadContent).
const unread = (extra = {}) => ({
    id: 'u', project_id: 'p', mtime: 2, last_viewed_at: new Date(LONG_AGO).toISOString(),
    last_new_content_at: new Date(LONG_AGO + 60_000).toISOString(), ...extra,
})

test('attention: a live process waiting for a response', () => {
    const session = { id: 's', project_id: 'p', mtime: 1 }
    const waiting = { state: 'user_turn', pending_requests: [{ id: 'r' }] }
    assert.equal(needsAttention(session, waiting), true)
    // An ephemeral session blocks too.
    assert.equal(needsAttention({ ...session, ephemeral: true }, waiting), true)
    // No request, a dead or a synthetic process: nothing waits.
    assert.equal(needsAttention(session, { state: 'assistant_turn', pending_requests: [] }), false)
    assert.equal(needsAttention(session, { ...waiting, state: 'dead' }), false)
    assert.equal(needsAttention(session, { ...waiting, synthetic: true }), false)
})

test('attention: a session with new content to read', () => {
    assert.equal(needsAttention(unread(), null), true)
    assert.equal(needsAttention(unread(), { state: 'user_turn' }), true)
    // While the assistant works, nothing is unread yet.
    assert.equal(needsAttention(unread(), { state: 'assistant_turn' }), false)
    // Read: the last view is after the content.
    assert.equal(needsAttention(unread({ last_viewed_at: new Date(LONG_AGO + 120_000).toISOString() }), null), false)
    // Muted sessions never read as unread.
    assert.equal(needsAttention(unread({ mute_on_user_turn: true }), null), false)
})

test('attention sessions: kept in the given order', () => {
    const quiet = { id: 'q', mtime: 5 }
    const sessions = [unread({ id: 'a' }), quiet, unread({ id: 'b' }), { id: 'w', mtime: 1 }]
    const processStates = { w: { state: 'user_turn', pending_requests: [{ id: 'r' }] } }
    assert.deepEqual(attentionSessions(sessions, processStates).map(session => session.id), ['a', 'b', 'w'])
})

test('active sessions: a live process, as the rail lists them, kept in the given order', () => {
    const cron = { state: 'user_turn', active_crons: [{ id: 'c', recurring: true }] }
    const sessions = [
        { id: 'idle-cron', mtime: 1 },
        { id: 'working', mtime: 2 },
        { id: 'none', mtime: 3 },
        { id: 'dead', mtime: 4 },
        { id: 'hidden', mtime: 5, hidden: true },
        { id: 'waiting', mtime: 6 },
    ]
    const processStates = {
        'idle-cron': cron,
        working: { state: 'assistant_turn' },
        dead: { state: 'dead' },
        hidden: { state: 'assistant_turn' },
        waiting: { ...cron, pending_requests: [{ id: 'r' }] },
    }
    assert.deepEqual(activeSessions(sessions, processStates).map(session => session.id), ['working', 'waiting'])
})

test('pinned sessions: kept in the given order', () => {
    const sessions = [{ id: 'a', pinned: true }, { id: 'b' }, { id: 'c', pinned: true }]
    assert.deepEqual(pinnedSessions(sessions).map(session => session.id), ['a', 'c'])
})
