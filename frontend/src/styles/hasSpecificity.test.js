import test from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import selectorParser from 'postcss-selector-parser'
import { cssOf, flatRules } from '../../tests/helpers/cssSelectors.js'

// Block C replaced `:has()` rules by state classes (the chat rows: utils/chatRowClasses.test.js).
// This test reads the rules that use the state classes in the REAL source CSS, rebuilds the former
// selector of each (each state class replaced by the :has() it stands for), checks that these are
// exactly the former rules, and that each new selector has the former specificity (a state class
// is repeated when the :has() argument weighed more than one class), so the cascade is unchanged.

const SRC = fileURLToPath(new URL('..', import.meta.url))
const FILES = ['views/ProjectView.vue', 'styles/sidebar-rows.css', 'styles/depth.css', 'components/app/SearchOverlay.vue', 'components/session/detail/SessionItem.vue']
const STATE = /sidebar-toggle-checked|list-has-items|footer-divider--usage|button-group--accent|item-details--summary-button|glide-ink--|detail-toggle-wrapper--comments|\.session-item\.json-view/

// [as written now, the former text it stands for], applied in this order.
const MEANING = [
    [':not(.sidebar-toggle-checked.sidebar-toggle-checked)', ':has(.sidebar-toggle-checkbox:not(:checked))'],
    ['.sidebar-toggle-checked.sidebar-toggle-checked', ':has(.sidebar-toggle-checkbox:checked)'],
    ['wa-divider.sidebar-list-divider--list-has-items.sidebar-list-divider--list-has-items', 'wa-divider:has(+ .sidebar-sessions[data-has-items="true"])'],
    ['div.sidebar-header.sidebar-header--list-has-items.sidebar-header--list-has-items', '.sidebar-header:has(+ wa-divider + .sidebar-sessions[data-has-items="true"])'],
    ['wa-divider.sidebar-footer-divider--usage.sidebar-footer-divider--usage', 'wa-divider:has(+ .sidebar-footer > .sidebar-footer-usage)'],
    ['.sidebar-row-list > .glide-ink.glide-ink--arriving', '.sidebar-row-list:has(> .list-arriving) > .glide-ink'],
    ['.sidebar-row-list > .glide-ink.glide-ink--selected-active.glide-ink--selected-active', '.sidebar-row-list:has(.sidebar-row-wrapper--selected .sidebar-row--active) > .glide-ink'],
    ['wa-button-group.button-group--accent', "wa-button-group:has(> wa-button[appearance='accent'])"],
    ['.search-results[data-glide-ready] > .glide-ink.glide-ink--visited.glide-ink--visited.glide-ink--visited', '.search-results[data-glide-ready]:has(> .search-result-card.selected.visited) > .glide-ink'],
    ['.detail-toggle-wrapper--comments', ':has(.detail-toggle-comments)'],
    [':not(.item-details--summary-button)', ':not(:has(.items-details-summary-right wa-button))'],
    ['.item-details--summary-button', ':has(.items-details-summary-right > wa-button)'],
    [':not(.session-item.json-view:first-child)', ':not(:has(+.session-item > .json-view:first-child))'],
]
const former = selector => { let out = selector; for (const [now, before] of MEANING) out = out.replaceAll(now, before); assert.doesNotMatch(out, STATE, selector); return out }

// The former rules (before block C, as in commit 23ebc7163; nesting resolved). The former pair of
// header rules `:has(… > wa-button)::part(header) { padding-block }` and `:has(… wa-button)::part(header)
// { padding-right }` is now one rule: same element, same specificity, disjoint declarations, and the
// two conditions were the same (every summary button is a direct child: hasStateClasses.test.js).
const FORMER = [
    'views/ProjectView.vue | .sidebar > wa-divider:has(+ .sidebar-sessions[data-has-items="true"])',
    'views/ProjectView.vue | .sidebar-header:has(+ wa-divider + .sidebar-sessions[data-has-items="true"])',
    'views/ProjectView.vue | .sidebar > wa-divider:has(+ .sidebar-footer > .sidebar-footer-usage)',
    'views/ProjectView.vue | .project-view-wrapper:has(.sidebar-toggle-checkbox:not(:checked)) .project-view::part(start)',
    'views/ProjectView.vue | .project-view-wrapper:has(.sidebar-toggle-checkbox:checked) .project-view',
    'views/ProjectView.vue | :is(.project-view-wrapper:has(.sidebar-toggle-checkbox:checked) .project-view)::part(divider)',
    'views/ProjectView.vue | .project-view-wrapper[data-rail-when-closed="hidden"]:has(.sidebar-toggle-checkbox:checked)',
    'views/ProjectView.vue | .project-view-wrapper[data-rail-when-closed="hidden"]:has(.sidebar-toggle-checkbox:checked) .sidebar-rail',
    'views/ProjectView.vue | .project-view-wrapper[data-rail-when-closed="hidden"]:has(.sidebar-toggle-checkbox:checked) .sidebar-toggle',
    'views/ProjectView.vue | .project-view-wrapper[data-rail-when-closed="hidden"]:has(.sidebar-toggle-checkbox:not(:checked))',
    'views/ProjectView.vue | .project-view-wrapper[data-rail-when-closed="hidden"]:has(.sidebar-toggle-checkbox:not(:checked)) .sidebar-rail',
    'views/ProjectView.vue | .project-view-wrapper[data-rail-when-closed="hidden"]:has(.sidebar-toggle-checkbox:not(:checked)) .sidebar-toggle',
    'views/ProjectView.vue | :is(.project-view-wrapper:has(.sidebar-toggle-checkbox:checked)) .sidebar',
    'views/ProjectView.vue | :is(.project-view-wrapper:has(.sidebar-toggle-checkbox:checked)) .sidebar-backdrop',
    'views/ProjectView.vue | :is(.project-view-wrapper:has(.sidebar-toggle-checkbox:checked)) .sidebar-backdrop::before',
    'views/ProjectView.vue | :root.reduce-motion .project-view-wrapper:has(.sidebar-toggle-checkbox:checked) .sidebar',
    'styles/sidebar-rows.css | .sidebar-row-list:has(> .list-arriving) > .glide-ink',
    'styles/sidebar-rows.css | .sidebar-row-list:has(.sidebar-row-wrapper--selected .sidebar-row--active) > .glide-ink',
    'styles/depth.css | :where(wa-button-group:has(> wa-button[appearance=\'accent\']))::part(base)',
    'components/app/SearchOverlay.vue | .search-results[data-glide-ready]:has(> .search-result-card.selected.visited) > .glide-ink',
    'components/session/detail/SessionItem.vue | :is(.detail-toggle-wrapper):has(.detail-toggle-comments)',
    'components/session/detail/SessionItem.vue | :is(:is(wa-details.item-details):has(.items-details-summary-right > wa-button))::part(header)',
    'components/session/detail/SessionItem.vue | :is(:is(wa-details.item-details):not(:has(.items-details-summary-right wa-button))) .items-details-summary-left',
    'components/session/detail/SessionItem.vue | :is(:is(wa-details.item-details):has(.items-details-summary-right > wa-button)) .items-details-summary',
    'components/session/detail/SessionItem.vue | :is(:is(wa-details.item-details):has(.items-details-summary-right > wa-button)) .items-details-summary-left',
    'components/session/detail/SessionItem.vue | .group-toggle[aria-expanded="true"]:not(:has(+.session-item > .json-view:first-child))'
]

const CURRENT = FILES.flatMap(file => flatRules(cssOf(join(SRC, file)))
    .filter(rule => Object.keys(rule.decls).length && STATE.test(rule.selector))
    .map(rule => ({ file, selector: rule.selector })))

/** Specificity [ids, classes, types] of one complex selector. */
function specificity(selector) {
    const total = [0, 0, 0]
    const add = s => { for (let i = 0; i < 3; i++) total[i] += s[i] }
    const max = list => list.nodes.map(specificity).reduce((a, b) => (compare(a, b) >= 0 ? a : b), [0, 0, 0])
    selector.each(node => {
        if (node.type === 'id') add([1, 0, 0])
        else if (node.type === 'class' || node.type === 'attribute') add([0, 1, 0])
        else if (node.type === 'tag') add([0, 0, 1])
        else if (node.type === 'pseudo') {
            if (node.value.startsWith('::')) add([0, 0, 1])
            else if (node.value === ':where') { /* 0 */ }
            else if ([':is', ':not', ':has'].includes(node.value)) add(max(node))
            else add([0, 1, 0])
        }
    })
    return total
}
const compare = (a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]
const of = text => { const list = selectorParser().astSync(text); assert.equal(list.nodes.length, 1, text); return specificity(list.nodes[0]) }

test('the specificity calculator', () => {
    assert.deepEqual(of('.a:has(.b[c])'), [0, 3, 0])
    assert.deepEqual(of(':where(.a:has(b))::part(x)'), [0, 0, 1])
    assert.deepEqual(of('div.a:not(.b.c)'), [0, 3, 1])
    assert.deepEqual(of(':is(.a, #b) > i'), [1, 0, 1])
})

test('the rules with a state class in the source CSS are the former :has() rules, class for :has()', () => {
    assert.deepEqual(CURRENT.map(({ file, selector }) => `${file} | ${former(selector)}`), FORMER)
})

test('every state-class selector has the specificity of the former one, but for the summary-button ones', () => {
    const lowerByOneType = []
    for (const { selector } of CURRENT) {
        const before = of(former(selector)), after = of(selector)
        if (compare(before, after) === 0) continue
        assert.deepEqual(before.map((n, i) => n - after[i]), [0, 0, 1], selector)
        lowerByOneType.push(selector)
    }
    // The former `wa-button` inside the :has(). No other rule competes (next test).
    assert.equal(lowerByOneType.length, 4)
    for (const selector of lowerByOneType) assert.match(selector, /item-details--summary-button/)
})

test('no other rule sets the properties of the summary-button rules on their elements', () => {
    const files = dir => readdirSync(dir, { withFileTypes: true }).flatMap(e => (e.isDirectory() ? files(join(dir, e.name)) : /\.(vue|css)$/.test(e.name) ? [join(dir, e.name)] : []))
    const PROPS = /^(padding|padding-block(-start|-end)?|padding-top|padding-bottom|padding-right|padding-inline(-end)?|row-gap|gap|flex(-grow|-shrink|-basis)?|margin|margin-block(-start|-end)?|margin-top|margin-bottom)$/
    const found = []
    for (const path of files(SRC)) {
        for (const rule of flatRules(cssOf(path))) {
            const subject = rule.selector.split(/[\s>+~]+(?![^(]*\))/).at(-1)
            if (!/::part\(header\)$|\.items-details-summary(-left)?$|\.items-details-summary(-left)?[:[]/.test(subject)) continue
            const props = Object.keys(rule.decls).filter(prop => PROPS.test(prop))
            if (props.length) found.push(`${relative(SRC, path)} | ${rule.selector} | ${props.join(',')}`)
        }
    }
    assert.deepEqual(found, [
        // The summary-button rules themselves.
        'components/session/detail/SessionItem.vue | :is(:is(wa-details.item-details).item-details--summary-button)::part(header) | padding-block,padding-right',
        // `gap` on the LEFT block: the summary-button rules set row-gap on `.items-details-summary` and margin-block on the left block.
        'components/session/detail/SessionItem.vue | :is(wa-details.item-details) .items-details-summary-left | gap',
        'components/session/detail/SessionItem.vue | :is(:is(wa-details.item-details):not(.item-details--summary-button)) .items-details-summary-left | flex',
        'components/session/detail/SessionItem.vue | :is(:is(wa-details.item-details).item-details--summary-button) .items-details-summary | row-gap',
        'components/session/detail/SessionItem.vue | :is(:is(wa-details.item-details).item-details--summary-button) .items-details-summary-left | margin-block',
        // Scoped to WorkflowRunDetail's own `.wf-row` details, which are not item-details cards (below).
        'components/workflows/WorkflowRunDetail.vue | .wf-row::part(header) | padding-right',
        'components/workflows/WorkflowRunDetail.vue | .wf-row .items-details-summary | gap',
        'components/workflows/WorkflowRunDetail.vue | .wf-row .items-details-summary-left | flex,gap',
    ])
    const workflow = readFileSync(join(SRC, 'components/workflows/WorkflowRunDetail.vue'), 'utf8')
    assert.match(workflow, /<style scoped>/)
    assert.doesNotMatch(workflow.replace(/<style[\s\S]*?<\/style>/g, ''), /item-details\b(?!-)/)
    assert.doesNotMatch(workflow, /import (ToolUseContent|ThinkingContent|Reasoning|UnknownEntry|CompactSummary)/)
})
