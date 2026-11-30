import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse } from '@vue/compiler-sfc'

// Template drift guard for `.settings-before-divider` (SettingsPopover.vue CSS).
// The class replaces `:is(.setting-group, .settings-switches):has(+ wa-divider)`
// (a :has() before a class-less subject restyles the whole document on every DOM
// mutation). So the template must set it on exactly the groups whose next
// rendered element sibling is a <wa-divider>, and on no other element.
//
// The check reads the template AST and lists the possible next element siblings
// of each group: an element with `v-if` may be absent (unless the group renders
// under the same condition), a `v-for` may render nothing, a <template> is
// transparent, and the first iteration of a `<template v-for="(x, i) in …">`
// renders its `v-if="i === 0"` children. Components count as non-dividers. A
// group whose candidates mix dividers and other elements is an unsupported
// pattern: extend this guard rather than guess.

const MARK = 'settings-before-divider'
const FILES = [
    './SettingsPopover.vue',
    './ProviderSettingsSection.vue',
    './NotificationSettings.vue',
    '../mcp/McpSettings.vue',
]
const ELEMENT = 1
const ATTRIBUTE = 6
const DIRECTIVE = 7

const elements = children => children.filter(child => child.type === ELEMENT)
const directive = (node, name) => node.props.find(p => p.type === DIRECTIVE && p.name === name)
const condition = node => directive(node, 'if')?.exp?.content.trim() ?? null
const isTemplate = node => node.tag === 'template'
const isDivider = node => node.tag === 'wa-divider'
const staticClasses = node =>
    (node.props.find(p => p.type === ATTRIBUTE && p.name === 'class')?.value?.content ?? '').split(/\s+/).filter(Boolean)
const boundClass = node =>
    node.props.find(p => p.type === DIRECTIVE && p.name === 'bind' && p.arg?.content === 'class')?.exp?.content ?? ''

/** The index variable of a `v-for="(item, index) in list"`, or null. */
function loopIndex(node) {
    const match = /^\s*\(\s*[^,()]+,\s*(\w+)\s*\)\s+(?:in|of)\s/.exec(directive(node, 'for')?.exp?.content ?? '')
    return match ? match[1] : null
}

/** Whether the element may not render: v-for (may be empty), v-else(-if), or a v-if not known to hold. */
function isOptional(node, truths) {
    if (directive(node, 'for') || directive(node, 'else-if') || directive(node, 'else')) return true
    const cond = condition(node)
    return cond !== null && !truths.has(cond)
}

/** The truths inside a <template>: its own v-if, and `index === 0` for the first iteration of a v-for. */
function truthsInside(template, truths) {
    const inner = new Set(truths)
    if (condition(template)) inner.add(condition(template))
    const index = loopIndex(template)
    if (index) inner.add(`${index} === 0`)
    return inner
}

/** Scan a sibling list from `start`: the possible next elements, and whether one of them is certain. */
function scan(list, start, truths) {
    const candidates = []
    for (let j = start; j < list.length; j++) {
        const node = list[j]
        const optional = isOptional(node, truths)
        if (isTemplate(node)) {
            const inner = scan(elements(node.children), 0, truthsInside(node, truths))
            candidates.push(...inner.candidates)
            if (inner.certain && !optional) return { candidates, certain: true }
            continue
        }
        candidates.push(node)
        if (!optional) return { candidates, certain: true }
    }
    return { candidates, certain: false }
}

/**
 * The possible next element siblings after the element at the end of `frames`.
 * A frame is `{ list, index }`; consecutive frames go through <template> elements,
 * which do not end the sibling chain. The end of a real parent ends it.
 */
function nextSiblings(frames, truths) {
    const candidates = []
    for (let level = frames.length - 1; level >= 0; level--) {
        const { list, index } = frames[level]
        const found = scan(list, index + 1, truths)
        candidates.push(...found.candidates)
        if (found.certain) return { candidates, certain: true }
        if (level > 0) {
            const template = frames[level - 1].list[frames[level - 1].index]
            // The next iteration of a v-for template starts with its own first elements.
            if (directive(template, 'for')) candidates.push(...scan(elements(template.children), 0, truths).candidates)
        }
    }
    return { candidates, certain: false }
}

/** Call `visit(node, frames, truths)` for every element of a template AST. */
function walk(children, frames, truths, visit) {
    const list = elements(children)
    list.forEach((node, index) => {
        const nodeFrames = [...frames, { list, index }]
        visit(node, nodeFrames, truths)
        if (isTemplate(node)) walk(node.children, nodeFrames, truthsInside(node, truths), visit)
        else walk(node.children, [], condition(node) ? new Set([...truths, condition(node)]) : truths, visit)
    })
}

/** The violations of the `.settings-before-divider` rule in one SFC source. */
function violations(source, label) {
    const found = []
    walk(parse(source).descriptor.template.ast.children, [], new Set(), (node, frames, truths) => {
        const classes = staticClasses(node)
        const bound = boundClass(node)
        const isGroup = classes.includes('setting-group') || classes.includes('settings-switches')
        const marked = classes.includes(MARK) || bound.includes(MARK)
        if (!isGroup && !marked) return
        const where = `${label}:${node.loc.start.line} <${node.tag} class="${classes.join(' ')}">`
        const own = condition(node) ? new Set([...truths, condition(node)]) : truths
        // For a v-for group, the siblings after the LAST iteration (earlier ones are followed by a group).
        const next = nextSiblings(frames, own)
        const before = next.certain && next.candidates.length > 0 && next.candidates.every(isDivider)
        const notBefore = next.candidates.every(candidate => !isDivider(candidate))
        if (!before && !notBefore) {
            found.push(`${where}: unsupported pattern (may or may not precede a divider), extend this guard`)
        } else if (directive(node, 'for')) {
            const index = loopIndex(node)
            const lastOnly = index && bound.includes(`'${MARK}'`)
                && new RegExp(`\\b${index}\\s*===\\s*[\\w.]+\\.length\\s*-\\s*1\\b`).test(bound)
            if (classes.includes(MARK)) found.push(`${where}: v-for rows must not all carry ${MARK}`)
            else if (before && !lastOnly) found.push(`${where}: the last row precedes a divider, bind ${MARK} to it`)
            else if (!before && marked) found.push(`${where}: carries ${MARK} without a following divider`)
        } else if (before && !classes.includes(MARK)) {
            found.push(`${where}: precedes a divider, needs class ${MARK}`)
        } else if (!before && marked) {
            found.push(`${where}: carries ${MARK} without a following divider`)
        }
    })
    return found
}

const sfc = template => `<template>\n${template}\n</template>\n`

test('the analyzer handles conditions, templates and loops', () => {
    const ok = sfc(`<section>
        <div v-if="a" class="setting-group ${MARK}"></div>
        <wa-divider v-if="a"></wa-divider>
        <template v-if="b"><div class="setting-group ${MARK}"></div><wa-divider></wa-divider></template>
        <div class="setting-group ${MARK}"></div>
        <template v-for="(p, idx) in list" :key="p"><wa-divider v-if="idx === 0"></wa-divider><div class="block"></div></template>
        <wa-divider></wa-divider>
        <div v-for="(row, i) in rows" class="setting-group" :class="{ '${MARK}': i === rows.length - 1 }"></div>
        <wa-divider></wa-divider>
        <div class="setting-group"></div>
        <Child />
        <div class="setting-group"></div>
    </section>`)
    assert.deepEqual(violations(ok, 'ok'), [])
    assert.equal(violations(sfc(`<section><div class="setting-group"></div><wa-divider></wa-divider></section>`), 'x').length, 1)
    assert.equal(violations(sfc(`<section><div class="setting-group ${MARK}"></div><div></div></section>`), 'x').length, 1)
    assert.equal(violations(sfc(`<section><div class="setting-group ${MARK}"></div></section>`), 'x').length, 1)
    // A divider under another condition may be absent: unsupported, not guessed.
    assert.match(violations(sfc(`<section><div class="setting-group"></div><wa-divider v-if="c"></wa-divider><div></div></section>`), 'x')[0],
        /unsupported/)
    assert.equal(violations(sfc(`<section><div v-for="r in rows" class="setting-group ${MARK}"></div><wa-divider></wa-divider></section>`), 'x').length, 1)
    assert.equal(violations(sfc(`<section><div v-for="(r, i) in rows" class="setting-group"></div><wa-divider></wa-divider></section>`), 'x').length, 1)
})

test('every Settings group before a divider carries settings-before-divider, and only those', () => {
    const found = FILES.flatMap(path => violations(readFileSync(new URL(path, import.meta.url), 'utf8'), path))
    assert.deepEqual(found, [])
})
