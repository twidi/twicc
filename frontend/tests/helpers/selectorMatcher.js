// A small CSS selector engine for the plain-object trees of scrollerComponentHarness.js
// (nodes: { type, props, children, parent }), so component tests can compare the elements an
// old `:has()` selector selects with the elements its class-based replacement selects (the
// harness has no DOM, hence no browser selector engine).
// Supports: type, `*`, `.class`, `[attr]`, `[attr="value"]`, `:first-child`, `:last-child`,
// `:only-child`, `:nth-child(<n> | n + <n>)`, `:not(list)`, `:is(list)`, `:where(list)`,
// `:has(relative list)`, and the combinators ` `, `>`, `+`, `~`. Anything else throws, so a test
// cannot silently ignore part of a selector.
import selectorParser from 'postcss-selector-parser'

const isElement = node => !!node && typeof node.type === 'string' && !node.type.startsWith('#') && node.type !== 'root'
const elementChildren = node => (node?.children ?? []).filter(isElement)
const parentElement = node => (isElement(node?.parent) ? node.parent : null)
const siblingsOf = node => (node.parent ? elementChildren(node.parent) : [node])
const descendantsOf = node => elementChildren(node).flatMap(child => [child, ...descendantsOf(child)])
const classesOf = node => String(node.props?.class ?? '').split(/\s+/).filter(Boolean)
function attrOf(node, name) {
    const value = node.props?.[name]
    return value == null || value === false ? null : String(value)
}

/** A complex selector as [{ combinator, compound }], left to right (the first combinator is the
 *  leading one of a relative selector, or null). */
function parts(selector) {
    const out = [{ combinator: null, compound: [] }]
    for (const node of selector.nodes) {
        if (node.type === 'comment') continue
        if (node.type === 'combinator') {
            const combinator = node.value.trim() || ' '
            if (out.length === 1 && !out[0].compound.length) out[0].combinator = combinator
            else out.push({ combinator, compound: [] })
        } else out.at(-1).compound.push(node)
    }
    return out
}

function matchesSimple(node, simple) {
    switch (simple.type) {
    case 'tag': return node.type === simple.value
    case 'universal': return true
    case 'class': return classesOf(node).includes(simple.value)
    case 'attribute': {
        const value = attrOf(node, simple.attribute)
        if (simple.operator == null) return value != null
        if (simple.operator === '=') return value === simple.value
        throw new Error(`unsupported attribute operator ${simple.operator}`)
    }
    case 'pseudo': {
        const siblings = siblingsOf(node)
        const position = siblings.indexOf(node) + 1
        switch (simple.value) {
        case ':first-child': return position === 1
        case ':last-child': return position === siblings.length
        case ':only-child': return siblings.length === 1
        case ':nth-child': {
            const arg = String(simple.nodes[0]).replace(/\s+/g, '')
            if (/^\d+$/.test(arg)) return position === Number(arg)
            const m = /^n\+(\d+)$/.exec(arg)
            if (m) return position >= Number(m[1])
            throw new Error(`unsupported :nth-child(${arg})`)
        }
        case ':not': return !simple.nodes.some(sel => matchesComplex(node, sel))
        case ':is': case ':where': return simple.nodes.some(sel => matchesComplex(node, sel))
        case ':has': return simple.nodes.some(sel => matchesRelative(node, sel))
        default: throw new Error(`unsupported pseudo-class ${simple.value}`)
        }
    }
    default: throw new Error(`unsupported selector part ${simple.type}`)
    }
}

const matchesCompound = (node, compound) => isElement(node) && compound.every(simple => matchesSimple(node, simple))

/** Elements reached from `node` going back over `combinator` (the elements it may follow). */
function backward(node, combinator) {
    if (combinator === '>') return [parentElement(node)].filter(Boolean)
    if (combinator === ' ') { const out = []; for (let p = parentElement(node); p; p = parentElement(p)) out.push(p); return out }
    const siblings = siblingsOf(node), index = siblings.indexOf(node)
    if (combinator === '+') return index > 0 ? [siblings[index - 1]] : []
    if (combinator === '~') return siblings.slice(0, index)
    throw new Error(`unsupported combinator ${combinator}`)
}

/** Right-to-left match of parts[0..index] ending on `node`; `accept(first)` checks the leftmost element. */
function matchBack(node, list, index, accept) {
    if (!matchesCompound(node, list[index].compound)) return false
    if (index === 0) return accept(node)
    return backward(node, list[index].combinator).some(prev => matchBack(prev, list, index - 1, accept))
}

function matchesComplex(node, selector) {
    const list = parts(selector)
    if (list[0].combinator) throw new Error('relative selector outside :has()')
    return matchBack(node, list, list.length - 1, () => true)
}

/** `anchor:has(<relative selector>)`. */
function matchesRelative(anchor, selector) {
    const list = parts(selector)
    const lead = list[0].combinator ?? ' '
    const siblings = siblingsOf(anchor), index = siblings.indexOf(anchor)
    const firsts = lead === '>' ? elementChildren(anchor)
        : lead === ' ' ? descendantsOf(anchor)
            : lead === '+' ? siblings.slice(index + 1, index + 2)
                : siblings.slice(index + 1)
    const firstSet = new Set(firsts)
    const pool = new Set(firsts.flatMap(first => [first, ...descendantsOf(first)]))
    return [...pool].some(node => matchBack(node, list, list.length - 1, first => firstSet.has(first)))
}

/** Every element of `root`'s tree (root included) that matches the selector list. */
export function querySelectorAll(root, selectorText) {
    const list = selectorParser().astSync(selectorText).nodes
    return [root, ...descendantsOf(root)].filter(node => isElement(node) && list.some(sel => matchesComplex(node, sel)))
}

/** Short, stable identifiers of nodes (their path from the tree root), for assertions: never
 *  compare the nodes themselves (a failing deepEqual on these object graphs builds a huge diff). */
export function nodeIds(nodes) {
    return nodes.map(node => {
        const path = []
        for (let n = node; n && n.parent; n = n.parent) {
            const siblings = elementChildren(n.parent)
            const classes = classesOf(n).slice(0, 2).join('.')
            path.unshift(`${n.type}${classes ? '.' + classes : ''}[${siblings.indexOf(n)}]`)
        }
        return path.join('>')
    })
}

/** Assert two node lists are the same, comparing ids only, with a bounded failure message. */
export function assertSameNodes(actual, expected, context = '') {
    const a = nodeIds(actual), e = nodeIds(expected)
    if (a.length === e.length && a.every((id, i) => id === e[i])) return
    const onlyActual = a.filter(id => !e.includes(id)).slice(0, 5)
    const onlyExpected = e.filter(id => !a.includes(id)).slice(0, 5)
    throw new Error(`${String(context).slice(0, 600)}\n  actual ${a.length}, expected ${e.length}`
        + `\n  only in actual: ${onlyActual.join(' | ').slice(0, 800)}\n  only in expected: ${onlyExpected.join(' | ').slice(0, 800)}`)
}
