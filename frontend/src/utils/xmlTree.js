// Turn a parsed XML document into the plain tree XmlViewer renders. It keeps
// what the file says (node order, attributes, comments, mixed content) and drops
// the syntax: XmlViewer shows `name: value` lines, without tags.
//
// The parser is the browser's DOMParser; `toXmlTree` only reads DOM node
// properties, so it also runs under plain `node --test`.

const ELEMENT = 1
const TEXT = 3
const CDATA = 4
const PROCESSING_INSTRUCTION = 7
const COMMENT = 8
const DOCTYPE = 10

const MAX_NODES = 500_000
const MAX_DEPTH = 100
// Mixed content longer than this is not gathered on one line.
const MIXED_LIMIT = 500

export class XmlTooComplexError extends Error {}

/** Remove the indentation shared by the lines after the first one. */
function dedent(text) {
    const [first, ...rest] = text.trim().split(/\r?\n/)
    const margins = rest.filter(line => line.trim()).map(line => line.length - line.trimStart().length)
    const margin = margins.length ? Math.min(...margins) : 0
    return [first, ...rest.map(line => line.slice(margin))].join('\n')
}

const isTextNode = node => node.nodeType === TEXT || node.nodeType === CDATA
const hasWords = node => isTextNode(node) && node.nodeValue.trim() !== ''

/**
 * Whether the content of an element reads as a sentence: text and elements
 * that are themselves text, empty, or such a sentence. A comment or a block of
 * elements keeps one line per node.
 */
function isSentence(element, depth = 0) {
    if (depth > MAX_DEPTH) return false
    return Array.from(element.childNodes).every(child => {
        if (isTextNode(child)) return true
        if (child.nodeType !== ELEMENT) return false
        const nested = Array.from(child.childNodes)
        if (!nested.some(node => node.nodeType === ELEMENT)) return nested.every(isTextNode)
        return nested.some(hasWords) && isSentence(child, depth + 1)
    })
}

function describeTag(element) {
    const attributes = Array.from(element.attributes, ({ name, value }) => ` ${name}="${value}"`)
    return `${element.nodeName}${attributes.join('')}`
}

/**
 * The pieces of a mixed content, in reading order. `tag` describes the element
 * a piece belongs to; an empty element is a piece without text.
 */
function mixedSegments(element) {
    const segments = []
    function walk(node, tag) {
        for (const child of Array.from(node.childNodes)) {
            if (isTextNode(child)) {
                segments.push({ text: child.nodeValue.replace(/\s+/g, ' '), tag })
            } else if (child.childNodes.length) {
                walk(child, describeTag(child))
            } else {
                segments.push({ text: '', tag: describeTag(child) })
            }
        }
    }
    walk(element, null)
    if (segments.length) {
        segments[0].text = segments[0].text.trimStart()
        segments.at(-1).text = segments.at(-1).text.trimEnd()
    }
    return segments.filter(segment => segment.text || segment.tag)
}

function doctypeText({ name, publicId, systemId }) {
    const external = publicId
        ? ` PUBLIC "${publicId}"${systemId ? ` "${systemId}"` : ''}`
        : systemId ? ` SYSTEM "${systemId}"` : ''
    return `<!DOCTYPE ${name}${external}>`
}

/** The XML declaration is not a DOM node: read it from the source. */
function declarationOf(source) {
    return /^﻿?\s*(<\?xml\s[^>]*\?>)/.exec(source)?.[1] ?? null
}

/**
 * @returns {Array<object>} the top level nodes. Each has a unique `id` and a
 *   `type`: 'element', 'text', 'cdata', 'comment' or 'markup' (declaration,
 *   doctype, processing instruction). An element has a name, attributes and one
 *   of: `children`; `value` (its one-line text, `isCdata` for a CDATA);
 *   `segments` (its mixed content); nothing when empty.
 */
export function toXmlTree(document, source = '') {
    let count = 0

    function convert(node, id, depth) {
        if (++count > MAX_NODES || depth > MAX_DEPTH) throw new XmlTooComplexError()
        switch (node.nodeType) {
            case ELEMENT: {
                const element = {
                    id,
                    type: 'element',
                    name: node.nodeName,
                    attributes: Array.from(node.attributes, ({ name, value }) => [name, value]),
                    children: [],
                    value: null,
                    isCdata: false,
                    segments: null,
                }
                const childNodes = Array.from(node.childNodes)
                if (childNodes.some(hasWords) && childNodes.some(child => child.nodeType === ELEMENT)
                    && node.textContent.length <= MIXED_LIMIT && isSentence(node)) {
                    element.segments = mixedSegments(node)
                    return element
                }
                const children = convertChildren(node, id, depth + 1)
                const [only] = children
                if (children.length === 1 && (only.type === 'text' || only.type === 'cdata') && !only.text.includes('\n')) {
                    element.value = only.text
                    element.isCdata = only.type === 'cdata'
                } else {
                    element.children = children
                }
                return element
            }
            case TEXT:
                // Whitespace between tags is indentation, not content.
                return node.nodeValue.trim() ? { id, type: 'text', text: dedent(node.nodeValue) } : null
            case CDATA:
                return { id, type: 'cdata', text: dedent(node.nodeValue) }
            case COMMENT:
                return { id, type: 'comment', text: dedent(node.nodeValue) }
            case PROCESSING_INSTRUCTION:
                return { id, type: 'markup', text: `<?${node.target} ${node.data}?>` }
            case DOCTYPE:
                return { id, type: 'markup', text: doctypeText(node) }
            default:
                return null
        }
    }

    function convertChildren(parent, id, depth) {
        return Array.from(parent.childNodes, (child, i) => convert(child, `${id}/${i}`, depth)).filter(Boolean)
    }

    const nodes = convertChildren(document, '', 0)
    const declaration = declarationOf(source)
    // Some parsers also expose the declaration as a processing instruction.
    if (declaration && !nodes[0]?.text?.startsWith('<?xml ')) {
        nodes.unshift({ id: 'declaration', type: 'markup', text: declaration })
    }
    return nodes
}

/** DOMParser reports a syntax error as a `parsererror` element of the result. */
function parserErrorOf(document) {
    const root = document.documentElement
    const report = root?.localName === 'parsererror' && root.namespaceURI?.includes('mozilla.org')
        ? root
        : document.getElementsByTagNameNS('http://www.w3.org/1999/xhtml', 'parsererror')[0]
    if (!report) return null
    const text = report.textContent
    // Chromium wraps the message between a heading and a note about the rendering.
    const chromium = /error on (line[\s\S]*?)(?:\s*Below is a rendering|$)/.exec(text)
    return (chromium ? chromium[1] : text.split('\n').filter(Boolean).slice(0, 3).join(' ')).trim()
}

export function parseXml(source) {
    const text = source.replace(/^﻿/, '')
    if (!text.trim()) return []
    const document = new DOMParser().parseFromString(text, 'application/xml')
    const error = parserErrorOf(document)
    if (error !== null) throw new SyntaxError(error)
    return toXmlTree(document, text)
}
