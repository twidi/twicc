// frontend/src/utils/containerMarker.test.js
//
// Run with:  node --test src/utils/containerMarker.test.js   (from the frontend dir)

import test from 'node:test'
import assert from 'node:assert/strict'

import { makeContainerMarker } from './containerMarker.js'

test('marker is three colons for plain text', () => {
    assert.equal(makeContainerMarker('just some text\nwith: a colon'), ':::')
    assert.equal(makeContainerMarker(), ':::')
    assert.equal(makeContainerMarker('', null, undefined), ':::')
})

test('marker is one longer than the longest colon run', () => {
    assert.equal(makeContainerMarker('a\n:::\nb'), '::::')
    assert.equal(makeContainerMarker('a\n   :::: x\nb', 'c\n::::: y'), '::::::')
    // A colon run that does not open its line, or sits behind 4+ spaces of
    // indent (an indented code block), cannot close a container.
    assert.equal(makeContainerMarker('text ::::: inline\n    ::::::'), ':::')
})
