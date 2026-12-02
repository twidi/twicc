import test from 'node:test'
import assert from 'node:assert/strict'
import { withBrowserTime } from './browserTime.js'

const message = {
    type: 'local-ui-message',
    key: 'backend.codex.retryAfterHttpError',
    params: { status: 429, time: '15:04', retry_at_ms: Date.UTC(2026, 11, 2, 14, 4) },
}

test('the retry time follows the browser time zone, not the server one', () => {
    const shown = withBrowserTime(message, 'en-GB', 'Asia/Tokyo')

    assert.equal(shown.params.time, '23:04')
    assert.equal(shown.params.status, 429)
    assert.equal(shown.key, message.key)
    // The descriptor on the wire stays untouched.
    assert.equal(message.params.time, '15:04')
})

test('a message without an instant is returned as is', () => {
    const plain = { type: 'local-ui-message', key: 'backend.codex.compacting', params: {} }

    assert.equal(withBrowserTime(plain, 'en'), plain)
    assert.equal(withBrowserTime('compacting', 'en'), 'compacting')
})
