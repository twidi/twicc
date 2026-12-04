import test from 'node:test'
import assert from 'node:assert/strict'
import { getUserMessageClampScrollTop } from './userMessageClamp.js'

test('opening or closing keeps the visible text at its current screen offset', () => {
    assert.equal(getUserMessageClampScrollTop({
        previousBodyTop: -40, previousBubbleBottom: 500, bodyTop: 1000, retainedEnd: 150, retainedLineTop: 125,
    }), 1040)
})

test('closing a message from inside the hidden text reveals the last retained line', () => {
    assert.equal(getUserMessageClampScrollTop({
        previousBodyTop: -400, previousBubbleBottom: 140, bodyTop: 1000, retainedEnd: 150, retainedLineTop: 125,
    }), 1125)
})

test('a viewport already below the toggled message keeps its offset from the following rows', () => {
    assert.equal(getUserMessageClampScrollTop({
        previousBodyTop: -600, previousBubbleBottom: -100, bodyTop: 1000, bubbleBottom: 1200,
        retainedEnd: 150, retainedLineTop: 125,
    }), 1300)
})

test('closing preserves the following text when it was visible below the hidden passage', () => {
    assert.equal(getUserMessageClampScrollTop({
        previousBodyTop: -400, previousBubbleBottom: 140, bodyTop: 1000,
        retainedEnd: 150, retainedLineTop: 125, previousFollowingTop: 160, followingTop: 1190,
    }), 1030)
})
