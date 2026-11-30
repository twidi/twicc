import test from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse } from '@vue/compiler-sfc'
import postcss from 'postcss'

// Guard: no selector may put a :has() in a NON-subject compound while its
// subject compound has no class and no id, like
// `.group:has(+ wa-divider) > :last-child`. Chrome cannot target the
// invalidation of such a rule: every DOM childList mutation anywhere in the
// document then restyles the whole document (measured ~100 ms per mutation on a
// long session page, where Vue mutates the DOM every second). A class on the
// subject (`.group-before-divider > :last-child`) fixes it; `[attr]`,
// `:not(x)` or `:where()` do not (measured). Set a class from the template.

const SRC = fileURLToPath(new URL('..', import.meta.url))

function sourceFiles(dir) {
    const out = []
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const path = join(dir, entry.name)
        if (entry.isDirectory()) out.push(...sourceFiles(path))
        else if (/\.(vue|css)$/.test(entry.name)) out.push(path)
    }
    return out
}

/** The CSS of a file: its <style> blocks for a .vue, the whole file for a .css. */
function styleBlocks(path) {
    const source = readFileSync(path, 'utf8')
    if (!path.endsWith('.vue')) return [source]
    return parse(source, { filename: path }).descriptor.styles.map(style => style.content)
}

/** Split a selector at its top-level combinators: the list of compounds. */
function compounds(selector) {
    const parts = ['']
    let depth = 0
    let quote = null
    for (const char of selector.trim()) {
        if (quote) {
            parts[parts.length - 1] += char
            if (char === quote) quote = null
            continue
        }
        if (char === '"' || char === "'") quote = char
        else if (char === '(' || char === '[') depth++
        else if (char === ')' || char === ']') depth--
        if (depth === 0 && /[\s>+~]/.test(char)) {
            if (parts[parts.length - 1] !== '') parts.push('')
            continue
        }
        parts[parts.length - 1] += char
    }
    if (parts[parts.length - 1] === '') parts.pop()
    return parts
}

/**
 * The text of a compound outside quoted strings, `[...]` attribute selectors and
 * every `(...)` argument: what is left belongs to the compound itself.
 */
function ownText(compound) {
    let out = ''
    let depth = 0
    let quote = null
    for (const char of compound) {
        if (quote) {
            if (char === quote) quote = null
        } else if (char === '"' || char === "'") quote = char
        else if (char === '(' || char === '[') depth++
        else if (char === ')' || char === ']') depth--
        else if (depth === 0) out += char
    }
    return out
}

/**
 * Whether a compound carries a class or an id of its own. A `.` or `#` inside a
 * string, an attribute selector, or the argument of :is()/:where()/:not()/:has()
 * does not count.
 */
function hasClassOrId(compound) {
    return /[.#]/.test(ownText(compound))
}

/** Split a selector list at its top-level commas. */
function splitList(list) {
    const parts = ['']
    let depth = 0
    let quote = null
    for (const char of list) {
        if (quote) {
            if (char === quote) quote = null
        } else if (char === '"' || char === "'") quote = char
        else if (char === '(' || char === '[') depth++
        else if (char === ')' || char === ']') depth--
        else if (char === ',' && depth === 0) {
            parts.push('')
            continue
        }
        parts[parts.length - 1] += char
    }
    return parts.map(part => part.trim()).filter(Boolean)
}

/**
 * The selectors in the arguments of the :is()/:where() found outside any other
 * parentheses (the arguments of :has()/:not() are not matched elements of their own).
 */
function forgivingArguments(selector) {
    const found = []
    let depth = 0
    let quote = null
    for (let i = 0; i < selector.length; i++) {
        const char = selector[i]
        if (quote) {
            if (char === quote) quote = null
        } else if (char === '"' || char === "'") quote = char
        else if (char === '(' || char === '[') depth++
        else if (char === ')' || char === ']') depth--
        else if (char === ':' && depth === 0) {
            const match = /^:(?:is|where)\(/.exec(selector.slice(i))
            if (!match) continue
            const open = i + match[0].length - 1
            let level = 0
            let close = open
            for (; close < selector.length; close++) {
                if (selector[close] === '(') level++
                else if (selector[close] === ')' && --level === 0) break
            }
            found.push(...splitList(selector.slice(open + 1, close)))
            i = close
        }
    }
    return found
}

/**
 * Whether a selector, or a selector inside one of its :is()/:where() arguments,
 * has a :has() outside its subject compound and a class-less, id-less subject.
 */
function isNonSubjectHasWithBareSubject(selector) {
    const list = compounds(selector)
    if (list.length >= 2) {
        const subject = list[list.length - 1]
        if (list.slice(0, -1).some(compound => compound.includes(':has(')) && !hasClassOrId(subject)) return true
    }
    return forgivingArguments(selector).some(isNonSubjectHasWithBareSubject)
}

/** The full selectors of a rule, with CSS nesting resolved against its parent rules. */
function fullSelectors(rule) {
    let parent = rule.parent
    while (parent && parent.type !== 'rule') parent = parent.parent
    if (!parent) return rule.selectors
    const out = []
    for (const outer of fullSelectors(parent)) {
        for (const inner of rule.selectors) {
            out.push(inner.includes('&') ? inner.replaceAll('&', outer) : `${outer} ${inner}`)
        }
    }
    return out
}

function offendingSelectors(css) {
    const found = []
    postcss.parse(css).walkRules(rule => {
        for (const selector of fullSelectors(rule)) {
            if (isNonSubjectHasWithBareSubject(selector)) found.push(selector)
        }
    })
    return found
}

test('the detector flags the costly shape and accepts the cheap ones', () => {
    assert.equal(isNonSubjectHasWithBareSubject('.a :is(.g, .s):has(+ wa-divider) > :last-child'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ wa-divider) > [class]:last-child'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ wa-divider) > :last-child:not(label)'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ wa-divider) > :where(:last-child)'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ wa-divider) > .item'), false)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ wa-divider)'), false)
    assert.equal(isNonSubjectHasWithBareSubject('.g > :not(label):has(+ .hint)'), false)
    assert.equal(isNonSubjectHasWithBareSubject('.g[data-x="a b"]:has(> .c) > .glide-ink'), false)
    // A `.` or `#` that is not a class or id of the subject compound itself.
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ d) > [data-x=".a"]'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ d) > [class~="x"]:last-child'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ d) > a[href="#top"]'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ d) > :is(.a, .b)'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ d) > :where(.a)'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ d) > :not(.a)'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ d) > span:has(.a)'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ d) > :is(.a, .b).c'), false)
    assert.equal(isNonSubjectHasWithBareSubject('.g:has(+ d) > [data-x].c'), false)
    // The costly shape inside an :is()/:where() argument.
    assert.equal(isNonSubjectHasWithBareSubject('.w :is(.g:has(+ d) > :last-child)'), true)
    assert.equal(isNonSubjectHasWithBareSubject(':where(.x, .g:has(+ d) > :last-child).k'), true)
    assert.equal(isNonSubjectHasWithBareSubject(':is(.a :is(.g:has(+ d) span)) .k'), true)
    assert.equal(isNonSubjectHasWithBareSubject('.w :is(.g:has(+ d) > .item)'), false)
    assert.equal(isNonSubjectHasWithBareSubject('.w :not(.g:has(+ d) > span)'), false)
    const nested = '.s :is(.g, .w):has(+ wa-divider) {\n  margin: 0;\n  > :last-child { margin: 0; }\n}'
    assert.deepEqual(offendingSelectors(nested), ['.s :is(.g, .w):has(+ wa-divider) > :last-child'])
    assert.deepEqual(offendingSelectors('.p:has(x) { &:hover { color: red } }'), [])
    assert.deepEqual(offendingSelectors('.p:has(x) { & span { color: red } }'), ['.p:has(x) span'])
})

test('no frontend style puts a :has() before a class-less subject', () => {
    const offenders = []
    for (const path of sourceFiles(SRC)) {
        for (const css of styleBlocks(path)) {
            if (!css.includes(':has(')) continue
            for (const selector of offendingSelectors(css)) offenders.push(`${relative(SRC, path)}: ${selector}`)
        }
    }
    assert.deepEqual(offenders, [])
})
