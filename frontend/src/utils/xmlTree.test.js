import test from 'node:test'
import assert from 'node:assert/strict'

import { toXmlTree, XmlTooComplexError } from './xmlTree.js'
import { dataFormatOf } from './dataTree.js'

// Just the DOM node properties toXmlTree reads.
const element = (nodeName, attributes = {}, ...childNodes) => ({
    nodeType: 1,
    nodeName,
    attributes: Object.entries(attributes).map(([name, value]) => ({ name, value })),
    childNodes,
    get textContent() {
        return childNodes.map(child => child.nodeType === 8 ? '' : child.textContent ?? child.nodeValue).join('')
    },
})
const text = nodeValue => ({ nodeType: 3, nodeValue })
const cdata = nodeValue => ({ nodeType: 4, nodeValue })
const comment = nodeValue => ({ nodeType: 8, nodeValue })
const documentOf = (...childNodes) => ({ childNodes })
const only = (...childNodes) => toXmlTree(documentOf(element('r', {}, ...childNodes)))[0]

test('XML extensions use the tree preview, SVG keeps its own', () => {
    for (const name of ['a.xml', 'a.XSD', 'a.xsl', 'a.xslt', 'a.rss', 'a.atom', 'a.plist', 'a.csproj']) {
        assert.equal(dataFormatOf(name), 'xml', name)
    }
    assert.equal(dataFormatOf('a.svg'), null)
})

test('keeps order, attributes, comments and CDATA', () => {
    const root = toXmlTree(documentOf(element('list', { id: '1', 'xml:lang': 'fr' },
        text('\n  '),
        element('b', {}, text('mot')),
        comment(' note '),
        cdata('a < b'),
        element('br'),
    )))[0]
    assert.deepEqual(root.attributes, [['id', '1'], ['xml:lang', 'fr']])
    assert.deepEqual(root.children.map(child => [child.type, child.name ?? child.text]), [
        ['element', 'b'],
        ['comment', 'note'],
        ['cdata', 'a < b'],
        ['element', 'br'],
    ])
    assert.equal(new Set(root.children.map(child => child.id)).size, 4)
})

test('a one-line text or CDATA is the value of its element', () => {
    const [short, long, code, lines, empty] = only(
        element('short', {}, text('  Dune ')),
        element('long', {}, text('x'.repeat(2000))),
        element('code', {}, cdata('<b>')),
        element('lines', {}, text('\n      first\n        second\n      third\n    ')),
        element('empty', {}, text('   ')),
    ).children
    assert.deepEqual([short.value, short.children, short.isCdata], ['Dune', [], false])
    assert.equal(long.value.length, 2000)
    assert.deepEqual([code.value, code.isCdata], ['<b>', true])
    assert.deepEqual([lines.value, lines.children[0].text], [null, 'first\n  second\nthird'])
    assert.deepEqual([empty.value, empty.children, empty.segments], [null, [], null])
})

test('mixed content becomes the pieces of one line', () => {
    const resume = only(
        text('\n  Un '),
        element('em', {}, text('désert')),
        text(',\n  des vers et une '),
        element('lien', { href: 'u' }, text('épice')),
        element('br'),
        text('\n'),
    )
    assert.deepEqual(resume.children, [])
    assert.deepEqual(resume.segments, [
        { text: 'Un ', tag: null },
        { text: 'désert', tag: 'em' },
        { text: ', des vers et une ', tag: null },
        { text: 'épice', tag: 'lien href="u"' },
        { text: '', tag: 'br' },
    ])
})

test('a comment, a block of elements or a long content keep one line per node', () => {
    const withComment = only(text('a'), element('b'), comment('c'))
    const withBlock = only(text('a'), element('ul', {}, element('li', {}, text('x'))))
    const long = only(text('a'.repeat(600)), element('b'))
    for (const node of [withComment, withBlock, long]) {
        assert.equal(node.segments, null)
        assert.equal(node.children.length > 1, true)
    }
})

test('declaration, doctype and processing instructions', () => {
    const nodes = toXmlTree(documentOf(
        { nodeType: 10, name: 'plist', publicId: '-//Apple//DTD PLIST 1.0//EN', systemId: 'http://x/p.dtd' },
        { nodeType: 7, target: 'xml-stylesheet', data: 'href="a.xsl"' },
        element('plist'),
    ), '<?xml version="1.0" encoding="UTF-8"?>\n<plist/>')
    assert.deepEqual(nodes.slice(0, 3).map(node => node.text), [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://x/p.dtd">',
        '<?xml-stylesheet href="a.xsl"?>',
    ])
})

test('a too deep document is refused', () => {
    let node = element('leaf')
    for (let i = 0; i < 150; i++) node = element('n', {}, node)
    assert.throws(() => toXmlTree(documentOf(node)), XmlTooComplexError)
})
