import test from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse } from '@vue/compiler-sfc'

// Template drift guard for `.setting-after-label` (SettingsPopover.vue CSS).
// The class replaces `.settings-sections .setting-group > label ~ :not(label)`:
// a class-less compound after a `~` made Chrome restyle the following siblings'
// subtrees on every element insertion or removal in the middle of <body> or of a
// big container (~73 ms instead of ~20 ms per Notivue toast). So the template
// must set it on exactly the element children of a `.setting-group` that come
// after its label and are not labels themselves, and on no other element.
// A segmented control can supply its accessible label internally and use a
// .setting-group-label span for the visible label.
//
// The check reads every SFC template. A <template> without a slot is transparent
// (its children are children of the group). A label that may not render (v-if,
// v-else, v-for, or inside a conditional or looping <template>) and a looping
// <template> that holds a label are unsupported patterns: extend this guard
// rather than guess. The CSS only applies inside `.settings-sections`, so the
// class is inert on a group rendered elsewhere.

const MARK = 'setting-after-label'
const SRC = fileURLToPath(new URL('../..', import.meta.url))
const ELEMENT = 1
const ATTRIBUTE = 6
const DIRECTIVE = 7

const directive = (node, name) => node.props.find(p => p.type === DIRECTIVE && p.name === name)
const staticClasses = node =>
    (node.props.find(p => p.type === ATTRIBUTE && p.name === 'class')?.value?.content ?? '').split(/\s+/).filter(Boolean)
const boundClass = node =>
    node.props.find(p => p.type === DIRECTIVE && p.name === 'bind' && p.arg?.content === 'class')?.exp?.content ?? ''
const isSlotTemplate = node =>
    node.props.some(p => (p.type === ATTRIBUTE && p.name === 'slot') || (p.type === DIRECTIVE && p.name === 'slot'))
const isTransparent = node => node.tag === 'template' && !isSlotTemplate(node)
const mayNotRender = node => ['if', 'else-if', 'else', 'for'].some(name => directive(node, name))
const isGroup = node => staticClasses(node).includes('setting-group') || /['"]setting-group['"]/.test(boundClass(node))
const isLabel = node => node.tag === 'label' || staticClasses(node).includes('setting-group-label')
const isMarked = node => staticClasses(node).includes(MARK) || boundClass(node).includes(MARK)

/**
 * The element children of `node` as the DOM gets them: transparent <template>s
 * flattened. Each entry tells whether a <template> around it may not render and
 * whether one loops.
 */
function renderedChildren(node, conditional = false, looping = false) {
    const out = []
    for (const child of node.children ?? []) {
        if (child.type !== ELEMENT) continue
        if (isTransparent(child)) {
            out.push(...renderedChildren(child, conditional || mayNotRender(child), looping || Boolean(directive(child, 'for'))))
        } else {
            out.push({ node: child, conditional, looping })
        }
    }
    return out
}

/** The violations of the `.setting-after-label` rule in one SFC source. */
function violations(source, label) {
    const found = []
    const groupChildren = new Set()
    const where = node => `${label}:${node.loc.start.line} <${node.tag} class="${staticClasses(node).join(' ')}">`
    const visit = node => {
        for (const child of node.children ?? []) {
            if (child.type !== ELEMENT) continue
            if (isGroup(child)) {
                let afterLabel = false
                for (const entry of renderedChildren(child)) {
                    groupChildren.add(entry.node)
                    if (isLabel(entry.node)) {
                        if (mayNotRender(entry.node) || entry.conditional || entry.looping) {
                            found.push(`${where(entry.node)}: a label that may not render, or repeats, is an unsupported pattern, extend this guard`)
                        }
                        afterLabel = true
                        continue
                    }
                    if (afterLabel && !staticClasses(entry.node).includes(MARK)) {
                        found.push(`${where(entry.node)}: follows the group's label, needs class ${MARK}`)
                    } else if (!afterLabel && isMarked(entry.node)) {
                        found.push(`${where(entry.node)}: carries ${MARK} but no label precedes it`)
                    }
                }
            }
            visit(child)
        }
    }
    const template = parse(source).descriptor.template
    if (!template) return found
    visit(template.ast)
    const strays = node => {
        for (const child of node.children ?? []) {
            if (child.type !== ELEMENT) continue
            if (isMarked(child) && !groupChildren.has(child)) found.push(`${where(child)}: carries ${MARK} outside a .setting-group`)
            strays(child)
        }
    }
    strays(template.ast)
    return found
}

function vueFiles(dir) {
    return readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
        const path = join(dir, entry.name)
        if (entry.isDirectory()) return vueFiles(path)
        return entry.name.endsWith('.vue') ? [path] : []
    })
}

const sfc = template => `<template>\n${template}\n</template>\n`

test('the analyzer handles labels, conditions and templates', () => {
    const ok = sfc(`<section>
        <div class="setting-group">
            <wa-switch></wa-switch>
            <label>L</label>
            <wa-select class="${MARK}"></wa-select>
            <span v-if="a" class="setting-group-hint ${MARK}"></span>
            <template v-if="b"><wa-callout class="${MARK}"></wa-callout></template>
            <Child class="${MARK}" />
            <label>Second</label>
            <p class="${MARK}"></p>
        </div>
        <div class="setting-group"><wa-button></wa-button><span></span></div>
        <div v-for="(row, i) in rows" class="setting-group" :class="{ x: i }"><label>R</label><span class="${MARK}"></span></div>
        <div class="other"><label>L</label><span></span></div>
        <div class="setting-group"><label>L</label><Child class="${MARK}"><template #slot><span></span></template></Child></div>
        <div class="setting-group"><span class="setting-group-label">L</span><Child class="${MARK}" /></div>
    </section>`)
    assert.deepEqual(violations(ok, 'ok'), [])
    // A child after the label without the class.
    assert.equal(violations(sfc(`<div class="setting-group"><label>L</label><span></span></div>`), 'x').length, 1)
    // Inside a transparent template, after the label.
    assert.equal(violations(sfc(`<div class="setting-group"><label>L</label><template v-if="a"><span></span></template></div>`), 'x').length, 1)
    // The class before the label, or outside a group.
    assert.equal(violations(sfc(`<div class="setting-group"><span class="${MARK}"></span><label>L</label></div>`), 'x').length, 1)
    assert.equal(violations(sfc(`<div class="other"><label>L</label><span class="${MARK}"></span></div>`), 'x').length, 1)
    assert.equal(violations(sfc(`<div class="setting-group"><label>L</label><div class="${MARK}"><span class="${MARK}"></span></div></div>`), 'x').length, 1)
    // A bound class is not enough: the indent does not depend on a condition.
    assert.equal(violations(sfc(`<div class="setting-group"><label>L</label><span :class="{ '${MARK}': a }"></span></div>`), 'x').length, 1)
    // A group recognised through a bound class.
    assert.equal(violations(sfc(`<div :class="['setting-group', x]"><label>L</label><span></span></div>`), 'x').length, 1)
    // A label that may not render, or that repeats: unsupported, not guessed.
    assert.match(violations(sfc(`<div class="setting-group"><label v-if="a">L</label><span class="${MARK}"></span></div>`), 'x')[0], /unsupported/)
    assert.match(violations(sfc(`<div class="setting-group"><template v-if="a"><label>L</label></template><span class="${MARK}"></span></div>`), 'x')[0], /unsupported/)
    assert.match(violations(sfc(`<div class="setting-group"><template v-for="x in xs"><label>L</label><span class="${MARK}"></span></template></div>`), 'x')[0], /unsupported/)
})

test('every element after a Settings group label carries setting-after-label, and only those', () => {
    const found = vueFiles(SRC).flatMap(path => violations(readFileSync(path, 'utf8'), relative(SRC, path)))
    assert.deepEqual(found, [])
})

test('every SFC template parses without errors', () => {
    // The class was added by a script: a parse error (a duplicated attribute) breaks the
    // build and the module in dev, while tests that only read the AST still pass.
    const broken = vueFiles(SRC).flatMap(path => parse(readFileSync(path, 'utf8')).errors
        .map(error => `${relative(SRC, path)}: ${error.message ?? error}`))
    assert.deepEqual(broken, [])
})
