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
//
// Second guard, same file because it reads selectors the same way: no compound
// right after a `~` or `+` combinator may lack a class or id of its own, like
// `.group > label ~ :not(label)` or `.bar + *`. With such a rule, Chrome restyles
// the following siblings' subtrees when an element is inserted or removed before
// them: one Notivue toast (teleported into the middle of <body>) cost ~73 ms of
// style recalc instead of ~20 ms, a v-if at the top of the session view ~62 ms
// instead of ~16 ms. Set a class on the target from the template (or from the
// code that builds the DOM). The allow-list below holds the measured or
// justified exceptions.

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
 * Split a selector at its top-level combinators, keeping each one: a list of
 * `{ combinator, compound }`, where `combinator` is the combinator before the
 * compound (`null` for the first one, `' '` for a descendant combinator).
 */
function combinedCompounds(selector) {
    const parts = []
    let combinator = null
    let current = ''
    let depth = 0
    let quote = null
    const close = () => {
        if (current === '') return
        parts.push({ combinator: parts.length === 0 && combinator === ' ' ? null : combinator, compound: current })
        current = ''
        combinator = null
    }
    for (const char of selector.trim()) {
        if (quote) {
            current += char
            if (char === quote) quote = null
            continue
        }
        if (depth === 0 && /[\s>+~]/.test(char)) {
            close()
            // A `>`, `+` or `~` wins over the whitespace around it.
            if (char !== ' ' && !/\s/.test(char)) combinator = char
            else if (combinator === null) combinator = ' '
            continue
        }
        if (char === '"' || char === "'") quote = char
        else if (char === '(' || char === '[') depth++
        else if (char === ')' || char === ']') depth--
        current += char
    }
    close()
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
 * `pattern` widens the list of functional pseudo-classes (Vue's :deep(), …).
 */
function forgivingArguments(selector, pattern = /^:(?:is|where)\(/) {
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
            const match = pattern.exec(selector.slice(i))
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

// --- Second guard: a class-less compound after a sibling combinator ----------------------------

/** Comments out, whitespace collapsed. */
const normalize = selector => selector.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\s+/g, ' ').trim()

// Kept on purpose: `file: selector` (selector as written, normalized). Remove an entry when its
// rule goes away (the test fails on a stale entry).
const SIBLING_ALLOWED = new Set([
    // Scoped rules in small components: Vue adds the component's [data-v-…] attribute to the
    // target compound, so it only matches that component's own elements, and the component is
    // not a big container (a dialog body, a pane header, a terminal button).
    'components/app/ArchiveDescendantsDialog.vue: .dialog-content p + p',
    'components/app/StopProcessConfirmDialog.vue: .dialog-content p + p',
    'components/files/FilePane.vue: .file-path-header + wa-divider',
    'components/git/GitPanel.vue: .git-panel-header + wa-divider',
    'components/git/GitPanel.vue: .file-path-header + wa-divider',
    'components/terminal/AttachTerminalMenu.vue: .attach-terminal-trigger wa-icon + wa-icon',
    // Scoped too, in the chat (tool results): the key element before it has a class, and the
    // target carries the component's [data-v-…] attribute. The value after a key has no fixed tag.
    'components/json/JsonHumanView.vue: .jhv-block-key + *',
    // Joined runs of wa-details (global). Not replaced yet: it applies to every wa-details of the
    // app, including raw <wa-details> kept by the markdown sanitizer (no class to rely on), and a
    // class would raise the specificity from (0,0,2) to (0,1,2), so `padding-top: 0` would then
    // beat `wa-details.item-details` (0,1,1). It needs a computed-style check in a browser.
    'components/session/detail/SessionItem.vue: wa-details + wa-details',
    'components/session/detail/SessionItem.vue: wa-details + wa-details::part(base)',
])

/**
 * Whether a selector, or a selector inside one of its :is()/:where()/:deep()/:global()/:slotted()
 * arguments, has a compound without a class or id of its own right after a `~` or `+` combinator.
 */
function hasBareSiblingTarget(selector) {
    const bare = combinedCompounds(selector).some(({ combinator, compound }) =>
        (combinator === '~' || combinator === '+') && !hasClassOrId(compound))
    if (bare) return true
    return forgivingArguments(selector, /^:(?:is|where|deep|global|slotted)\(/).some(hasBareSiblingTarget)
}

function bareSiblingSelectors(css) {
    const found = []
    postcss.parse(css).walkRules(rule => {
        if (rule.parent?.type === 'atrule' && /keyframes$/i.test(rule.parent.name)) return
        for (const selector of fullSelectors(rule)) {
            if (hasBareSiblingTarget(selector)) found.push(normalize(selector))
        }
    })
    return found
}

test('the splitter keeps each combinator with the compound after it', () => {
    assert.deepEqual(combinedCompounds('.a .b>c + d~ .e'), [
        { combinator: null, compound: '.a' },
        { combinator: ' ', compound: '.b' },
        { combinator: '>', compound: 'c' },
        { combinator: '+', compound: 'd' },
        { combinator: '~', compound: '.e' },
    ])
    assert.deepEqual(combinedCompounds('  + .x:nth-child(2n + 1)[data-a="b ~ c"]'), [
        { combinator: '+', compound: '.x:nth-child(2n + 1)[data-a="b ~ c"]' },
    ])
    assert.deepEqual(combinedCompounds('.a\n    + .b'), [
        { combinator: null, compound: '.a' },
        { combinator: '+', compound: '.b' },
    ])
})

test('the sibling detector flags a class-less target and accepts a classed one', () => {
    // The costly shapes.
    assert.equal(hasBareSiblingTarget('.s .g > label ~ :not(label)'), true)
    assert.equal(hasBareSiblingTarget('.bar + *'), true)
    assert.equal(hasBareSiblingTarget('.x ~ div'), true)
    assert.equal(hasBareSiblingTarget('wa-details + wa-details::part(base)'), true)
    assert.equal(hasBareSiblingTarget('.a + [data-x]'), true)
    assert.equal(hasBareSiblingTarget('.a ~ :is(.b, .c)'), true)
    assert.equal(hasBareSiblingTarget('.a + :where(.b)'), true)
    assert.equal(hasBareSiblingTarget('.a + [class~="b"]'), true)
    // A bare compound after a sibling combinator, even when the subject further right has a class.
    assert.equal(hasBareSiblingTarget('.a ~ div .c'), true)
    // Inside :is()/:where()/:deep().
    assert.equal(hasBareSiblingTarget('.w :is(.a + span)'), true)
    assert.equal(hasBareSiblingTarget('.w :deep(.a ~ p)'), true)
    // Cheap shapes.
    assert.equal(hasBareSiblingTarget('.s .g > .setting-after-label'), false)
    assert.equal(hasBareSiblingTarget('.a + .b'), false)
    assert.equal(hasBareSiblingTarget('.a ~ #b'), false)
    assert.equal(hasBareSiblingTarget('div ~ span.b::part(base)'), false)
    assert.equal(hasBareSiblingTarget('.a > span .b'), false)
    assert.equal(hasBareSiblingTarget('.a:nth-child(2n + 1)'), false)
    assert.equal(hasBareSiblingTarget('[data-a="x + y"] .b'), false)
    // :has()/:not() arguments are another guard's business (hasGuard.test.js).
    assert.equal(hasBareSiblingTarget('.a:has(+ wa-divider)'), false)
    assert.equal(hasBareSiblingTarget('.a:not(p + p)'), false)
    // Nesting is resolved, and keyframe steps are not selectors.
    assert.deepEqual(bareSiblingSelectors('.g { > label ~ :not(label) { margin: 0 } & + .h { margin: 0 } }'), ['.g > label ~ :not(label)'])
    assert.deepEqual(bareSiblingSelectors('.k { & + & { margin: 0 } }'), [])
    assert.deepEqual(bareSiblingSelectors('wa-details { & + wa-details { padding: 0 } }'), ['wa-details + wa-details'])
    assert.deepEqual(bareSiblingSelectors('@keyframes k { from { opacity: 0 } to { opacity: 1 } }'), [])
})

test('no frontend style puts a class-less compound right after a ~ or + combinator', () => {
    const found = []
    for (const path of sourceFiles(SRC)) {
        for (const css of styleBlocks(path)) {
            if (!/[+~]/.test(css)) continue
            for (const selector of bareSiblingSelectors(css)) found.push(`${relative(SRC, path)}: ${selector}`)
        }
    }
    const unexpected = found.filter(entry => !SIBLING_ALLOWED.has(entry))
    assert.deepEqual(unexpected, [], `Set a class on the target from the template instead:\n${unexpected.join('\n')}`)
    const stale = [...SIBLING_ALLOWED].filter(entry => !found.includes(entry))
    assert.deepEqual(stale, [], 'Allow-list entries without a rule: remove them')
})
