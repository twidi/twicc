// frontend/src/utils/sharedTextBlock.test.js
//
// Run with:  node --test src/utils/sharedTextBlock.test.js   (from the frontend dir)
//
// The block is parsed back with markdown-it and the colon-block rule the
// renderer installs, so the assertions are about what the user sees.

import test from 'node:test'
import assert from 'node:assert/strict'
import MarkdownIt from 'markdown-it'

import { formatSharedTextBlock } from './sharedTextBlock.js'
import { installColonBlocks } from './markdownColonBlocks.js'

const md = MarkdownIt({ html: false, breaks: true })
installColonBlocks(md)

/** Root-level token types, as splitMarkdownBlocks would slice them. */
function rootTypes(source) {
    return md.parse(source, {}).filter(t => t.level === 0 && t.map).map(t => t.type)
}

/** Child block types directly inside the single container of `source`. */
function containerChildren(source) {
    const tokens = md.parse(source, {})
    const start = tokens.findIndex(t => t.type === 'container_open')
    const end = tokens.findLastIndex(t => t.type === 'container_close')
    return tokens.slice(start + 1, end).filter(t => t.level === 1 && t.nesting >= 0).map(t => t.type)
}

test('shared text renders as one md-container-shared box', () => {
    const out = formatSharedTextBlock('Page title\nhttps://example.com/article')
    assert.equal(out, '::: shared text\nPage title\nhttps://example.com/article\n:::')
    assert.deepEqual(rootTypes(out), ['container_open'])
    const html = md.render(out)
    assert.equal(html.match(/md-container md-container-shared/g).length, 1)
    assert.match(html, /Page title/)
    assert.match(html, /https:\/\/example\.com\/article/)
})

test('text containing ::: stays inside', () => {
    const text = 'before\n:::\n::: note inner\nafter'
    const out = formatSharedTextBlock(text)
    assert.match(out, /^:::: shared text\n/)
    assert.match(out, /\n::::$/)
    assert.deepEqual(rootTypes(out), ['container_open'])
    const html = md.render(out)
    assert.equal(html.match(/md-container-shared/g).length, 1)
    // Everything, the last line included, renders inside the shared box.
    const tokens = md.parse(out, {})
    const lastClose = tokens.findLastIndex(t => t.type === 'container_close')
    assert.equal(lastClose, tokens.length - 1)
    const afterInside = tokens.findIndex(t => t.type === 'inline' && t.content.includes('after'))
    assert.ok(afterInside > -1 && afterInside < lastClose)
})

test('body is not a blockquote', () => {
    const out = formatSharedTextBlock('a shared paragraph\n\nsecond paragraph')
    assert.deepEqual(containerChildren(out), ['paragraph_open', 'paragraph_open'])
    assert.doesNotMatch(md.render(out), /<blockquote>/)
})
