import assert from 'node:assert/strict'
import test from 'node:test'
import { textFollowTop } from './assistantTextFollow.js'

test('reveal only the overflow and stop at the first line of the whole block', () => {
    const state = { scrollTop: 500, clientHeight: 400, scrollHeight: 3000 }
    assert.equal(textFollowTop(state, 650, 895), 500)
    assert.equal(textFollowTop(state, 650, 920), 520)
    assert.equal(textFollowTop(state, 650, 1150), 650)
    assert.equal(textFollowTop(state, 1100, 1150), 750)
    assert.equal(textFollowTop(state, 350, 1250), 500)
    assert.equal(textFollowTop(state, 350, 1250, true), 350)
})
