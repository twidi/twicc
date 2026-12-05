// Parse a data document (JSON, JSONC, JSON5, YAML, TOML) into the data shown by
// JsonViewer and the comments of its nodes. Parsers are loaded on demand.
// XML is not turned into data: it keeps its own tree, see utils/xmlTree.js.
//
// Comments are attached by position. Each parser lists the "anchors" of the
// document (one per node: its path and source range) and its comments; the
// placement rules are then the same for every format.

import { childPath, ROOT_PATH } from './jsonPath.js'
import { parseXml, XmlTooComplexError } from './xmlTree.js'

// Bounds for YAML, whose aliases can expand a tiny file into an enormous tree.
const MAX_NODES = 500_000
const MAX_DEPTH = 100

export class TooComplexError extends Error {}

const FORMATS = { json: 'json', jsonc: 'jsonc', json5: 'json5', yaml: 'yaml', yml: 'yaml', toml: 'toml',
    xml: 'xml', xsd: 'xml', xsl: 'xml', xslt: 'xml', rss: 'xml', atom: 'xml', plist: 'xml', csproj: 'xml' }

export function dataFormatOf(filePath) {
    return FORMATS[filePath?.split('.').pop().toLowerCase()] ?? null
}

/**
 * @param {Array<{path: string, start: number, end: number, bracketed?: boolean}>} anchors
 *   in document order, a node before its children
 * @param {Array<{start: number, end: number}>} comments
 * @returns {Map<string, {before: string[], inline: string[], after: string[]}>}
 *   `before`: own-line comments above the node; `inline`: on its line;
 *   `after`: left at the end of a container, below its last child
 */
export function attachComments(text, anchors, comments) {
    const result = new Map()
    if (!comments.length) return result

    const lineStarts = [0]
    for (let i = text.indexOf('\n'); i !== -1; i = text.indexOf('\n', i + 1)) lineStarts.push(i + 1)
    const lineOf = (offset) => {
        let low = 0
        let high = lineStarts.length - 1
        while (low < high) {
            const middle = (low + high + 1) >> 1
            if (lineStarts[middle] <= offset) low = middle
            else high = middle - 1
        }
        return low
    }

    // The nodes ending and starting on each line.
    const endingOn = new Map()
    const startingOn = new Map()
    for (const anchor of anchors) {
        const endLine = lineOf(Math.max(anchor.start, anchor.end - 1))
        const ending = endingOn.get(endLine) ?? []
        ending.push(anchor)
        endingOn.set(endLine, ending)
        const startLine = lineOf(anchor.start)
        const starting = startingOn.get(startLine) ?? []
        starting.push(anchor)
        startingOn.set(startLine, starting)
    }
    const byStart = [...anchors].sort((a, b) => a.start - b.start) // stable: parents first
    const bracketed = byStart.filter(anchor => anchor.bracketed)

    function add(path, slot, comment) {
        if (!result.has(path)) result.set(path, { before: [], inline: [], after: [] })
        result.get(path)[slot].push(commentText(text.slice(comment.start, comment.end)))
    }

    let next = 0
    for (const comment of [...comments].sort((a, b) => a.start - b.start)) {
        const line = lineOf(comment.start)
        const alone = text.slice(lineStarts[line], comment.start).trim() === ''
        if (!alone) {
            // The node ending last before the comment: in `"a": {"b": 1} // x` that
            // is "a". Block formats make a node and its ancestors end together: the
            // deepest one (listed last) is the one written on this line.
            let ended = null
            for (const anchor of endingOn.get(line) ?? []) {
                if (anchor.end <= comment.start && (!ended || anchor.end >= ended.end)) ended = anchor
            }
            // Otherwise a node opened on this line and still running (`"a": { // x`).
            const opened = (startingOn.get(line) ?? [])
                .filter(anchor => anchor.start < comment.start && anchor.end >= comment.end)
                .at(-1)
            const target = ended ?? opened
            if (target) {
                add(target.path, 'inline', comment)
                continue
            }
        }
        while (next < byStart.length && byStart[next].start < comment.end) next++
        const following = byStart[next]
        // Innermost bracketed container around the comment.
        let container = null
        for (const anchor of bracketed) {
            if (anchor.start >= comment.start) break
            if (anchor.end >= comment.end) container = anchor
        }
        if (following && (!container || following.start < container.end)) add(following.path, 'before', comment)
        else add(container?.path ?? ROOT_PATH, 'after', comment)
    }
    return result
}

/** The comment as written, with the continuation lines of a block re-indented. */
function commentText(raw) {
    return raw
        .trimEnd()
        .split('\n')
        .map((line, i) => {
            const trimmed = line.trim()
            return i && trimmed.startsWith('*') ? ` ${trimmed}` : trimmed
        })
        .join('\n')
}

function located(error) {
    if (error?.lineNumber === undefined) return error
    return new Error(`${error.message} (${error.lineNumber}:${error.column + 1})`)
}

// --- JSON family ------------------------------------------------------------

async function parseJsonWithComments(text, syntax) {
    const { parseForESLint, getStaticJSONValue } = await import('jsonc-eslint-parser')
    let ast
    try {
        ast = parseForESLint(text, { jsonSyntax: syntax }).ast
    } catch (error) {
        throw located(error)
    }
    const root = ast.body[0].expression
    const anchors = []
    const walk = (node, path, start) => {
        const container = node.type === 'JSONObjectExpression' || node.type === 'JSONArrayExpression'
        anchors.push({ path, start, end: node.range[1], bracketed: container })
        if (node.type === 'JSONObjectExpression') {
            for (const property of node.properties) {
                const key = property.key.type === 'JSONIdentifier' ? property.key.name : String(property.key.value)
                walk(property.value, childPath(path, key), property.range[0])
            }
        } else if (node.type === 'JSONArrayExpression') {
            node.elements.forEach((element, i) => {
                if (element) walk(element, childPath(path, i), element.range[0])
            })
        }
    }
    walk(root, ROOT_PATH, root.range[0])
    return {
        data: getStaticJSONValue(ast),
        comments: attachComments(text, anchors, ast.comments.map(({ range }) => ({ start: range[0], end: range[1] }))),
    }
}

async function parseJson(text, format) {
    if (format !== 'json') return parseJsonWithComments(text, format === 'json5' ? 'JSON5' : 'JSONC')
    try {
        return { data: JSON.parse(text), comments: new Map() }
    } catch (error) {
        // Many `.json` files (tsconfig.json) are really JSONC. If this is not one
        // either, report the strict JSON error.
        try {
            return await parseJsonWithComments(text, 'JSONC')
        } catch {
            throw error
        }
    }
}

// --- YAML -------------------------------------------------------------------

async function parseYaml(text) {
    const { parseAllDocuments, Parser, isMap, isSeq, isScalar } = await import('yaml')
    const documents = Array.from(parseAllDocuments(text, {
        version: '1.2', merge: true, intAsBigInt: true, logLevel: 'error',
    }))
    for (const document of documents) {
        if (document.errors.length) throw new Error(document.errors[0].message)
    }

    const anchors = []
    const trimmedEnd = (start, end) => start + text.slice(start, end).trimEnd().length
    // Returns where the content of the node ends.
    const walk = (node, path, start) => {
        const anchor = { path, start, end: start, bracketed: !!node?.flow }
        if (path !== null) anchors.push(anchor)
        let end = start
        if (isMap(node)) {
            for (const pair of node.items) {
                const key = isScalar(pair.key) ? String(pair.key.value ?? '') : String(pair.key)
                // A merge key has no node of its own in the data.
                if (key === '<<' || !pair.key?.range) continue
                const childStart = pair.key.range[0]
                const child = pair.value?.range
                    ? walk(pair.value, childPath(path ?? ROOT_PATH, key), childStart)
                    : walk(null, childPath(path ?? ROOT_PATH, key), childStart)
                end = Math.max(end, child, pair.key.range[1])
            }
        } else if (isSeq(node)) {
            node.items.forEach((item, i) => {
                if (item?.range) end = Math.max(end, walk(item, childPath(path ?? ROOT_PATH, i), item.range[0]))
            })
        }
        if (node?.range && (node.flow || (!isMap(node) && !isSeq(node)))) {
            end = Math.max(end, trimmedEnd(node.range[0], node.range[1]))
        }
        anchor.end = Math.max(end, start + 1)
        return anchor.end
    }
    documents.forEach((document, i) => {
        const contents = document.contents
        if (!contents?.range) return
        if (documents.length > 1) walk(contents, childPath(ROOT_PATH, i), contents.range[0])
        // A flow root keeps its brackets; a block root has no line of its own.
        else walk(contents, contents.flow ? ROOT_PATH : null, contents.range[0])
    })

    const comments = []
    const collect = (token) => {
        if (!token || typeof token !== 'object') return
        if (token.type === 'comment') {
            comments.push({ start: token.offset, end: token.offset + token.source.length })
            return
        }
        for (const value of Object.values(token)) {
            if (Array.isArray(value)) value.forEach(collect)
            else if (value && typeof value === 'object') collect(value)
        }
    }
    for (const token of new Parser().parse(text)) collect(token)

    const values = documents.map(document => document.toJS({ maxAliasCount: 100 }))
    const budget = { nodes: MAX_NODES }
    const data = toDisplayable(values.length > 1 ? values : values[0] ?? null, budget, 0)
    return { data, comments: attachComments(text, anchors, comments) }
}

// Copy the data, counting nodes: shared and self-referencing aliases included.
function toDisplayable(value, budget, depth) {
    if (--budget.nodes < 0 || depth > MAX_DEPTH) throw new TooComplexError()
    if (typeof value === 'bigint') {
        return Number.isSafeInteger(Number(value)) ? Number(value) : String(value)
    }
    if (Array.isArray(value)) return value.map(item => toDisplayable(item, budget, depth + 1))
    if (value !== null && typeof value === 'object') {
        return Object.fromEntries(
            Object.entries(value).map(([key, item]) => [key, toDisplayable(item, budget, depth + 1)]),
        )
    }
    return value
}

// --- TOML -------------------------------------------------------------------

async function parseToml(text) {
    const { parseTOML } = await import('toml-eslint-parser')
    let ast
    try {
        ast = parseTOML(text)
    } catch (error) {
        throw located(error)
    }

    const anchors = []
    const data = {}
    const keyName = key => key.type === 'TOMLBare' ? key.name : key.value

    // The object or array holding the last segment, created on the way.
    function holderOf(root, segments) {
        let current = root
        for (let i = 0; i < segments.length - 1; i++) {
            if (!Object.hasOwn(current, segments[i])) {
                define(current, segments[i], typeof segments[i + 1] === 'number' ? [] : {})
            }
            current = current[segments[i]]
        }
        return current
    }
    // defineProperty, so that a "__proto__" key stays a plain key.
    function define(target, key, value) {
        Object.defineProperty(target, key, { value, enumerable: true, writable: true, configurable: true })
    }
    const pathOf = (base, segments) => segments.reduce(childPath, base)

    function convert(node, path) {
        if (node.type === 'TOMLArray') {
            return node.elements.map((element, i) => {
                const itemPath = childPath(path, i)
                anchors.push({ path: itemPath, start: element.range[0], end: element.range[1], bracketed: isContainer(element) })
                return convert(element, itemPath)
            })
        }
        if (node.type === 'TOMLInlineTable') {
            const object = {}
            for (const entry of node.body) addEntry(entry, object, path)
            return object
        }
        // Dates stay as written; integers beyond JavaScript precision become text.
        if (node.kind === 'integer') return Number.isSafeInteger(node.value) ? node.value : node.number
        if (typeof node.datetime === 'string') return node.datetime
        return node.value
    }
    const isContainer = node => node.type === 'TOMLArray' || node.type === 'TOMLInlineTable'

    function addEntry(entry, target, basePath) {
        const segments = entry.key.keys.map(keyName)
        const path = pathOf(basePath, segments)
        anchors.push({ path, start: entry.range[0], end: entry.range[1], bracketed: isContainer(entry.value) })
        define(holderOf(target, segments), segments.at(-1), convert(entry.value, path))
    }

    for (const node of ast.body[0].body) {
        if (node.type === 'TOMLKeyValue') {
            addEntry(node, data, ROOT_PATH)
            continue
        }
        const segments = node.resolvedKey
        const path = pathOf(ROOT_PATH, segments)
        anchors.push({ path, start: node.range[0], end: node.range[1] })
        const holder = holderOf(data, segments)
        if (!Object.hasOwn(holder, segments.at(-1))) define(holder, segments.at(-1), {})
        for (const entry of node.body) addEntry(entry, holder[segments.at(-1)], path)
    }

    return {
        data,
        comments: attachComments(text, anchors, ast.comments.map(({ range }) => ({ start: range[0], end: range[1] }))),
    }
}

/**
 * @param {string} text
 * @param {'json'|'jsonc'|'json5'|'yaml'|'toml'} format
 * @returns {Promise<{data: *, comments: Map}>} rejects on an invalid document
 */
export function parseDataDocument(text, format) {
    const source = text.replace(/^﻿/, '')
    if (format === 'yaml') return parseYaml(source)
    if (format === 'toml') return parseToml(source)
    if (format === 'xml') return parseXmlDocument(source)
    return parseJson(source, format)
}

async function parseXmlDocument(source) {
    try {
        return { xml: parseXml(source) }
    } catch (error) {
        if (error instanceof XmlTooComplexError) throw new TooComplexError()
        throw error
    }
}
