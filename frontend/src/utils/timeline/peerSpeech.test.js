import assert from 'node:assert/strict'
import test from 'node:test'

import { INTRO_CONTEXT, announcementParts, contextSession, isPeerSpeechRow, peerSpeechSentence } from './peerSpeech.js'

// The parity test (tests/test_timeline_peer_speech_sync.py) runs the full case table on both readers. These cases
// pin the main rules on the web side alone.

const row = (kind, data = {}, fields = {}) => ({
    kind, actor: 'external', via: 'peer', reason: '', session_id: null, project_id: null, data, ...fields,
})
const facts = { peer_name: 'Alice', settled: false, request_heard: false }

test('a user-authored send is not read; an agent send is', () => {
    const userSend = row('peer_message.sent', { direction: 'out', title: 'Q' }, { actor: 'user', via: 'cli' })
    const agentSend = row('peer_message.sent', { direction: 'out', title: 'Q' }, { actor: 'agent', via: null })
    assert.equal(isPeerSpeechRow(userSend), false)
    assert.equal(peerSpeechSentence(userSend, facts), null)
    assert.equal(isPeerSpeechRow(agentSend), true)
    assert.deepEqual(peerSpeechSentence(agentSend, facts), { key: 'sentByAgent', slots: { peer: 'Alice', title: 'Q' } })
})

test('a received row never reads its own title', () => {
    const received = row('peer_message.received', { direction: 'in', title: 'Their subject' })
    assert.deepEqual(peerSpeechSentence(received, facts), { key: 'received', slots: { peer: 'Alice' } })
})

test('the introduction is said once per context (spec §6 example)', () => {
    const projectRow = row('peer_message.received', { direction: 'in' }, { project_id: 'p' })
    const instanceRow = row('peer.accepted')
    const first = { project: 'p', session: contextSession(projectRow, { sessionHidden: false }) }
    assert.equal(first.session, INTRO_CONTEXT)
    assert.deepEqual(announcementParts(null, first), ['project', 'intro'])
    const second = { project: null, session: contextSession(instanceRow, { sessionHidden: false }) }
    assert.deepEqual(announcementParts(first, second), ['intro'])
    assert.deepEqual(announcementParts(second, second), [])
})
