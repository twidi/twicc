import test from 'node:test'
import assert from 'node:assert/strict'
import { linkToForward } from './linkClicks.js'

const DOC_URL = 'http://twicc/artifacts/4/index.html'

function el(localName, attrs = {}, nsAttrs = {}) {
    return {
        localName,
        getAttribute: name => (name in attrs ? attrs[name] : null),
        getAttributeNS: (_ns, name) => (name in nsAttrs ? nsAttrs[name] : null),
        hasAttribute: name => name in attrs,
    }
}

function doc({ baseTarget = null, frames = [] } = {}) {
    return {
        URL: DOC_URL,
        baseURI: DOC_URL,
        querySelector: selector => (selector === 'base[target]' && baseTarget != null ? el('base', { target: baseTarget }) : null),
        querySelectorAll: () => frames.map(name => el('iframe', { name })),
    }
}

function click(path, overrides = {}) {
    return { type: 'click', button: 0, isTrusted: true, defaultPrevented: false, composedPath: () => path, ...overrides }
}

const PR = 'https://github.com/twidi/twicc/pull/1'

test('a trusted click on an external link is forwarded', () => {
    const link = el('a', { href: PR, target: '_blank' })
    assert.equal(linkToForward(click([el('span'), link, el('body')]), doc()), PR)
    // Without a target too: the frame cannot show most external sites anyway.
    assert.equal(linkToForward(click([el('a', { href: PR })]), doc()), PR)
    assert.equal(linkToForward(click([el('area', { href: PR })]), doc()), PR)
})

test('untrusted, handled or non-primary clicks are left alone', () => {
    const path = [el('a', { href: PR, target: '_blank' })]
    assert.equal(linkToForward(click(path, { isTrusted: false }), doc()), null)
    assert.equal(linkToForward(click(path, { defaultPrevented: true }), doc()), null)
    assert.equal(linkToForward(click(path, { button: 2 }), doc()), null)
    assert.equal(linkToForward(click(path, { type: 'auxclick', button: 1 }), doc()), PR)
    assert.equal(linkToForward(click(path, { type: 'auxclick', button: 2 }), doc()), null)
})

test('only http(s) links to another origin are forwarded', () => {
    for (const href of ['mailto:a@b.c', 'javascript:alert(1)', 'data:text/html,x', 'ftp://x/']) {
        assert.equal(linkToForward(click([el('a', { href, target: '_blank' })]), doc()), null, href)
    }
    // Same origin (fragments, own pages, TwiCC URLs): default behavior.
    for (const href of ['#top', '#', 'other.html', '/artifacts/5/', 'http://twicc/x']) {
        assert.equal(linkToForward(click([el('a', { href, target: '_blank' })]), doc({ baseTarget: '_blank' })), null, href)
    }
})

test('download links and links aimed at an inner iframe are left alone', () => {
    assert.equal(linkToForward(click([el('a', { href: PR, download: '' })]), doc()), null)
    assert.equal(linkToForward(click([el('a', { href: PR, target: 'preview' })]), doc({ frames: ['preview'] })), null)
    assert.equal(linkToForward(click([el('a', { href: PR })]), doc({ baseTarget: 'preview', frames: ['preview'] })), null)
    // An unknown name opens a new tab like `_blank`.
    assert.equal(linkToForward(click([el('a', { href: PR, target: 'other' })]), doc({ frames: ['preview'] })), PR)
})

test('SVG xlink:href and clicks without a link', () => {
    assert.equal(linkToForward(click([el('a', {}, { href: PR })]), doc()), PR)
    assert.equal(linkToForward(click([el('div'), el('body')]), doc()), null)
    assert.equal(linkToForward(click([el('a', {})]), doc()), null)
})
