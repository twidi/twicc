import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
    HANDLED_SHARES_KEY, SHARE_TOKEN_PREFIX, cancelShare, completeShare, isShareHandled, markShareHandled,
    readShareText, shareAcceptToken,
} from './androidShare.js'

function memoryStorage(initial = {}) {
    const values = new Map(Object.entries(initial))
    return {
        getItem: key => values.has(key) ? values.get(key) : null,
        setItem: (key, value) => { values.set(key, String(value)) },
        values,
    }
}

test('token matches the native prefix', () => {
    assert.equal(SHARE_TOKEN_PREFIX, '.twicc-share-')
    const id = '0b9e6a52-3f4d-4c3b-9d7e-2a1f0c8e5d41'
    assert.equal(shareAcceptToken(id), `.twicc-share-${id}`)
})

test('handled set keeps the last 20', () => {
    const storage = memoryStorage()
    for (let index = 0; index < 25; index++) markShareHandled(storage, `id-${index}`)
    for (let index = 0; index < 5; index++) assert.equal(isShareHandled(storage, `id-${index}`), false)
    for (let index = 5; index < 25; index++) assert.equal(isShareHandled(storage, `id-${index}`), true)
    assert.equal(JSON.parse(storage.values.get(HANDLED_SHARES_KEY)).length, 20)
    // Marking an id again moves it to the newest position instead of duplicating it.
    markShareHandled(storage, 'id-5')
    markShareHandled(storage, 'id-25')
    assert.equal(isShareHandled(storage, 'id-5'), true)
    assert.equal(isShareHandled(storage, 'id-6'), false)
    assert.equal(JSON.parse(storage.values.get(HANDLED_SHARES_KEY)).length, 20)
})

test('handled set survives malformed storage', () => {
    for (const raw of ['not json', '{"a":1}', '42', 'null', '[1, null, {}]']) {
        const storage = memoryStorage({ [HANDLED_SHARES_KEY]: raw })
        assert.equal(isShareHandled(storage, 'a'), false, raw)
        markShareHandled(storage, 'a')
        assert.equal(isShareHandled(storage, 'a'), true, raw)
        assert.deepEqual(JSON.parse(storage.values.get(HANDLED_SHARES_KEY)), ['a'], raw)
    }
    const broken = { getItem() { throw new Error('denied') }, setItem() { throw new Error('denied') } }
    assert.equal(isShareHandled(broken, 'a'), false)
    assert.doesNotThrow(() => markShareHandled(broken, 'a'))
    assert.equal(isShareHandled(null, 'a'), false)
    assert.doesNotThrow(() => markShareHandled(null, 'a'))
})

test('handled set survives', () => {
    const storage = memoryStorage()
    markShareHandled(storage, 'first')
    markShareHandled(storage, 'second')
    const reloaded = memoryStorage({ [HANDLED_SHARES_KEY]: storage.values.get(HANDLED_SHARES_KEY) })
    assert.equal(isShareHandled(reloaded, 'first'), true)
    assert.equal(isShareHandled(reloaded, 'second'), true)
    assert.equal(isShareHandled(reloaded, 'third'), false)
})

test('share commands send the share id and read the text', async () => {
    const calls = []
    const client = { async request(command, args) {
        calls.push([command, args])
        return command === 'share.text' ? { text: 'hello' } : null
    } }
    assert.equal(await readShareText(client, 's1'), 'hello')
    assert.equal(await completeShare(client, 's1'), undefined)
    assert.equal(await cancelShare(client, 's1'), undefined)
    assert.deepEqual(calls, [
        ['share.text', { shareId: 's1' }], ['share.complete', { shareId: 's1' }], ['share.cancel', { shareId: 's1' }],
    ])
    const malformed = { async request() { return {} } }
    await assert.rejects(readShareText(malformed, 's1'), error => error.uiMessage?.key === 'common.android.errors.actionFailed')
})
