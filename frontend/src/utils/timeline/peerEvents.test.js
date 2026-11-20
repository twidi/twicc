import assert from 'node:assert/strict'
import test from 'node:test'

import { describeEvent } from './describeEvent.js'
import { PEER_KINDS } from './peerEvents.js'

const TIME = { locale: 'en-GB', timeZone: 'UTC' }
let nextId = 1
const event = (kind, data, fields = {}) => ({
    id: nextId++, kind, data, actor: 'external', via: 'peer', precision: 'exact', occurred_at: '2026-11-20T10:00:00.000000Z',
    session_id: null, project_id: null, reason: '', ...fields,
})
const describe = (kind, data, fields) => describeEvent(event(kind, data, fields), { sessions: {}, time: TIME })
const text = (vm) => vm.parts.map((part) => part.text).join('')

const relation = (fields = {}) => ({ peer_id: 'pe1', base_url: 'https://alice.example', label: 'Alice', claimed: false, direction: 'received', reconnect: false, ...fields })
const message = (fields = {}) => ({
    peer_id: 'pe1', message_pk: 42, message_id: 'm-1', direction: 'in', title: '', peer_label: 'Alice', peer_claimed: false,
    status: null, redelivery: false, old_project_id: null, new_project_id: null, ...fields,
})
const manager = { type: 'peers-manager', peerId: 'pe1' }
const inbox = { type: 'peer-message', messageId: 42 }

// [kind, data, row fields, expected text, icon, severity, action]
const PEER_KIND_CASES = [
    ['peer_request.received', relation(), {}, 'Pairing request from Alice', 'handshake', 'neutral', manager],
    ['peer_request.received', relation({ reconnect: true }), {}, 'Alice asks to reconnect', 'handshake', 'neutral', manager],
    ['peer_request.sent', relation({ direction: 'sent' }), { actor: 'user', via: null }, 'Pairing request sent to Alice', 'handshake', 'neutral', manager],
    ['peer_request.sent', relation({ direction: 'sent', reconnect: true }), { actor: 'user', via: null }, 'Reconnection request sent to Alice', 'handshake', 'neutral', manager],
    ['peer_request.verified', relation(), {}, 'Alice entered the verification code', 'key', 'neutral', manager],
    ['peer_request.refused', relation(), { actor: 'user', via: null }, 'Pairing request from Alice refused', 'xmark', 'neutral', manager],
    ['peer_request.refused', relation({ reconnect: true }), { actor: 'user', via: null, reason: 'revoked' }, 'Reconnection request from Alice refused', 'xmark', 'neutral', manager],
    ['peer_request.cancelled', relation({ reconnect: true }), { reason: 'withdrawn' }, 'Alice withdrew the reconnection request', 'xmark', 'neutral', manager],
    ['peer_request.cancelled', relation({ direction: 'sent' }), { actor: 'user', via: null, reason: 'deleted' }, 'Pairing request to Alice removed', 'trash', 'neutral', manager],
    ['peer_request.cancelled', relation(), { actor: 'user', via: null, reason: 'deleted' }, 'Pairing request from Alice removed', 'trash', 'neutral', manager],
    ['peer_request.cancelled', relation({ direction: 'sent', reconnect: true }), { actor: 'user', via: null, reason: 'reconnect_cancelled' }, 'Reconnection request to Alice cancelled', 'xmark', 'neutral', manager],
    ['peer_request.cancelled', relation({ direction: 'sent', reconnect: true }), { actor: 'user', via: null, reason: 'revoked' }, 'Reconnection request to Alice cancelled', 'xmark', 'neutral', manager],
    ['peer_request.cancelled', relation(), { actor: 'user', via: null, reason: 'local_address_changed' }, 'Request with Alice cancelled: your peer address changed', 'xmark', 'neutral', manager],
    ['peer_request.cancelled', relation(), { actor: 'user', via: null, reason: 'local_address_disabled' }, 'Request with Alice cancelled: your peer address was disabled', 'xmark', 'neutral', manager],
    ['peer.accepted', relation(), {}, 'Alice accepted the pairing', 'handshake', 'neutral', manager],
    ['peer.accepted', relation(), { actor: 'user', via: null }, 'Pairing with Alice accepted', 'handshake', 'neutral', manager],
    ['peer.revoked', relation(), { actor: 'user', via: null }, 'Relationship with Alice revoked', 'ban', 'neutral', manager],
    ['peer.broken', relation(), { actor: 'agent', via: null, reason: 'remote_credential_rejected' }, 'Relationship with Alice broken: Alice rejected our credentials', 'link-slash', 'warning', manager],
    ['peer.broken', relation(), { actor: 'user', via: null, reason: 'local_address_changed' }, 'Relationship with Alice broken: your peer address changed', 'link-slash', 'warning', manager],
    ['peer.broken', relation(), { actor: 'user', via: null, reason: 'local_address_disabled' }, 'Relationship with Alice broken: your peer address was disabled', 'link-slash', 'warning', manager],
    ['peer.renamed', { peer_id: 'pe1', old: 'Alice', new: 'Bob' }, { actor: 'user', via: null }, 'Peer Alice renamed Bob', 'pen', 'neutral', manager],
    ['peer.renamed', { peer_id: 'pe1', old: '', new: 'Bob' }, { actor: 'user', via: null }, 'Peer named Bob', 'pen', 'neutral', manager],
    ['peer.renamed', { peer_id: 'pe1', old: 'Alice', new: '' }, { actor: 'user', via: null }, 'Name of peer Alice removed', 'pen', 'neutral', manager],
    ['peer_message.received', message(), {}, 'Message from Alice', 'envelope', 'neutral', inbox],
    ['peer_message.delivered', message(), { actor: 'user', via: null }, 'Message from Alice delivered', 'share', 'neutral', inbox],
    ['peer_message.done', message(), { actor: 'user', via: null }, 'Message from Alice marked done', 'check', 'neutral', inbox],
    ['peer_message.refused', message(), { actor: 'user', via: null }, 'Message from Alice refused', 'xmark', 'neutral', inbox],
    ['peer_message.session_linked', message(), { actor: 'user', via: null }, 'Message from Alice linked to its session', 'link', 'neutral', inbox],
    ['peer_message.project_changed', message({ new_project_id: 'p2' }), { actor: 'user', via: null }, 'Project set on the message from Alice', 'folder', 'neutral', inbox],
    ['peer_message.project_changed', message({ old_project_id: 'p2' }), { actor: 'user', via: null }, 'Project removed from the message from Alice', 'folder', 'neutral', inbox],
    ['peer_message.project_changed', message({ direction: 'out', new_project_id: 'p2' }), { actor: 'user', via: null }, 'Project set on the message to Alice', 'folder', 'neutral', inbox],
    ['peer_message.project_changed', message({ direction: 'out', old_project_id: 'p2' }), { actor: 'user', via: null }, 'Project removed from the message to Alice', 'folder', 'neutral', inbox],
    ['peer_message.sent', message({ direction: 'out' }), { actor: 'user', via: null }, 'Message sent to Alice', 'paper-plane', 'neutral', inbox],
    ['peer_message.failed', message({ direction: 'out' }), { actor: 'user', via: null }, 'Message to Alice could not be sent', 'triangle-exclamation', 'danger', inbox],
    ['peer_message.resolved', message({ direction: 'out', status: 'delivered' }), {}, 'Alice delivered your message', 'envelope-open', 'neutral', inbox],
    ['peer_message.resolved', message({ direction: 'out', status: 'done' }), {}, 'Alice marked your message done', 'envelope-open', 'neutral', inbox],
    ['peer_message.resolved', message({ direction: 'out', status: 'refused' }), {}, 'Alice refused your message', 'envelope-open', 'neutral', inbox],
]

test('the 18 peer kinds', () => {
    assert.equal(PEER_KINDS.size, 18)
    assert.deepEqual([...new Set(PEER_KIND_CASES.map(([kind]) => kind))].sort(), [...PEER_KINDS].sort())
})

for (const [kind, data, fields, expected, icon, severity, action] of PEER_KIND_CASES) {
    test(`${kind} ${fields.reason ?? ''} ${expected}: wording, icon, severity and action`, () => {
        const vm = describe(kind, data, fields)
        assert.equal(text(vm), expected)
        assert.equal(vm.icon, icon)
        assert.equal(vm.severity, severity)
        assert.deepEqual(vm.action, action)
    })
}

test('the peer label is a value part, the prose is text', () => {
    const vm = describe('peer.broken', relation(), { reason: 'remote_credential_rejected' })
    assert.deepEqual(vm.parts.filter((part) => part.type === 'value').map((part) => part.text), ['Alice', 'Alice'])
})

test('falls back to the address, then to "a peer"', () => {
    const byAddress = describe('peer_request.sent', relation({ label: null, direction: 'sent' }), { actor: 'user', via: null })
    assert.equal(text(byAddress), 'Pairing request sent to https://alice.example')
    // The address is the label: it is not repeated as a tag.
    assert.deepEqual(byAddress.tags, [])
    const unnamed = describe('peer.accepted', { peer_id: 'pe1', label: null, claimed: false })
    assert.equal(text(unnamed), 'a peer accepted the pairing')
    const message = describe('peer_message.received', { peer_id: 'pe1', message_pk: 3, peer_label: null })
    assert.equal(text(message), 'Message from a peer')
})

test('a request row shows the address as a tag', () => {
    assert.deepEqual(describe('peer_request.received', relation()).tags, ['https://alice.example'])
    // Only request rows carry an address.
    assert.deepEqual(describe('peer.accepted', relation()).tags, [])
})

test('marks a claimed label with a tag', () => {
    assert.deepEqual(describe('peer_request.received', relation({ claimed: true })).tags, ['claimed name', 'https://alice.example'])
    assert.deepEqual(describe('peer.revoked', relation({ claimed: true }), { actor: 'user', via: null }).tags, ['claimed name'])
    assert.deepEqual(describe('peer_message.received', message({ peer_claimed: true })).tags, ['claimed name'])
    // No label: nothing is claimed.
    assert.deepEqual(describe('peer.revoked', relation({ label: null, claimed: true }), { actor: 'user', via: null }).tags, [])
})

test('a redelivery has its tag', () => {
    assert.deepEqual(describe('peer_message.delivered', message({ redelivery: true }), { actor: 'user', via: null }).tags, ['redelivered'])
})

test('appends the title, truncated', () => {
    const vm = describe('peer_message.received', message({ title: 'Deploy notes' }))
    assert.equal(text(vm), 'Message from Alice: Deploy notes')
    assert.deepEqual(vm.parts.at(-1), { type: 'value', text: 'Deploy notes' })
    const long = 'x'.repeat(120)
    const cut = describe('peer_message.sent', message({ direction: 'out', title: long }), { actor: 'user', via: null })
    assert.equal(cut.parts.at(-1).text.length, 80)
    assert.ok(cut.parts.at(-1).text.endsWith('…'))
    assert.ok(cut.tooltip.split('\n').includes(long), 'the full title is in the tooltip')
    // A short title stays out of the tooltip.
    assert.ok(!vm.tooltip.split('\n').includes('Deploy notes'))
})

test('cuts a long peer label like a title, with the full label in the tooltip', () => {
    // A claimed name comes from an unauthenticated request and can be 255 characters long.
    const long = `${'A'.repeat(200)}-claimed`
    const cases = [
        ['peer_request.received', relation({ label: long, claimed: true }), {}],
        ['peer.broken', relation({ label: long }), { reason: 'local_address_changed' }],
        ['peer_message.received', message({ peer_label: long, peer_claimed: true }), {}],
    ]
    for (const [kind, data, fields] of cases) {
        const vm = describe(kind, data, fields)
        const label = vm.parts.find((part) => part.type === 'value')
        assert.equal(label.text.length, 80, kind)
        assert.ok(label.text.endsWith('…'), kind)
        assert.ok(!text(vm).includes(long), kind)
        assert.ok(vm.tooltip.split('\n').includes(long), `${kind}: the full label is in the tooltip`)
    }
    // A label used as the address (no stored label) is cut too.
    const address = `https://${'a'.repeat(120)}.example`
    const byAddress = describe('peer_request.received', relation({ label: null, base_url: address }))
    assert.equal(byAddress.parts.find((part) => part.type === 'value').text.length, 80)
    assert.ok(byAddress.tooltip.split('\n').includes(address))
    // A long label and a long title: both are cut, both full texts are in the tooltip.
    const title = 't'.repeat(120)
    const both = describe('peer_message.received', message({ peer_label: long, title }))
    assert.ok(both.tooltip.split('\n').includes(long))
    assert.ok(both.tooltip.split('\n').includes(title))
    // A short label stays whole and out of the tooltip.
    const short = describe('peer.revoked', relation(), { actor: 'user', via: null })
    assert.equal(text(short), 'Relationship with Alice revoked')
    assert.ok(!short.tooltip.split('\n').includes('Alice'))
})

test('a data string never becomes message syntax', () => {
    const vm = describe('peer_message.received', message({ peer_label: '{label} @:x <b>', title: '{title} | %' }))
    assert.equal(text(vm), 'Message from {label} @:x <b>: {title} | %')
})

test('a malformed payload still gives a row', () => {
    for (const kind of PEER_KINDS) {
        const vm = describe(kind, {}, { reason: 'something-new' })
        assert.ok(text(vm).length > 0, kind)
        assert.ok(vm.icon, kind)
        if (kind.startsWith('peer_message.')) assert.deepEqual(vm.action, { type: 'peer-message', messageId: null }, kind)
        else assert.deepEqual(vm.action, { type: 'peers-manager', peerId: null }, kind)
    }
    assert.equal(text(describe('peer_request.received', {})), 'Pairing request from a peer')
    assert.equal(text(describe('peer.broken', {}, { reason: 'other' })), 'Relationship with a peer broken')
    assert.equal(text(describe('peer_request.cancelled', {}, { reason: 'other' })), 'Request with a peer cancelled')
    assert.equal(text(describe('peer.renamed', {})), 'Peer renamed')
    assert.equal(text(describe('peer_message.resolved', {})), 'a peer updated the status of your message')
    // A non-string id is no id.
    assert.deepEqual(describe('peer.revoked', { peer_id: 12 }).action, { type: 'peers-manager', peerId: null })
    assert.deepEqual(describe('peer_message.done', { message_pk: '42' }).action, { type: 'peer-message', messageId: null })
})
