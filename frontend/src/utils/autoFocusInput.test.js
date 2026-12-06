import test from 'node:test'
import assert from 'node:assert/strict'
import { autoFocusInput } from './autoFocusInput.js'

function fakeInput(value = 'hello') {
    const calls = []
    return {
        value,
        calls,
        focus() { calls.push('focus') },
        setSelectionRange(a, b) { calls.push(['range', a, b]) },
    }
}

test('focuses on a non-touch device', () => {
    const el = fakeInput()
    assert.equal(autoFocusInput(el, { isTouchDevice: false }), true)
    assert.deepEqual(el.calls, ['focus'])
})

test('does nothing on a touch device', () => {
    const el = fakeInput()
    assert.equal(autoFocusInput(el, { isTouchDevice: true }), false)
    assert.deepEqual(el.calls, [])
})

test('force focuses on a touch device', () => {
    const el = fakeInput()
    assert.equal(autoFocusInput(el, { isTouchDevice: true, force: true }), true)
    assert.deepEqual(el.calls, ['focus'])
})

test('cursorAtEnd moves the cursor after the text', () => {
    const el = fakeInput('abc')
    autoFocusInput(el, { isTouchDevice: false, cursorAtEnd: true })
    assert.deepEqual(el.calls, ['focus', ['range', 3, 3]])
})

test('tolerates a missing element', () => {
    assert.equal(autoFocusInput(null, { isTouchDevice: false }), false)
})
