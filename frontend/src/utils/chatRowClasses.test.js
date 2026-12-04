import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import * as Vue from 'vue'
import { virtualScroller, makeRenderer, flush } from '../../tests/helpers/scrollerComponentHarness.js'
import { querySelectorAll, assertSameNodes } from '../../tests/helpers/selectorMatcher.js'
import { cssOf, flatRules } from '../../tests/helpers/cssSelectors.js'
import { fileURLToPath } from 'node:url'
import { hasContent, getParsedContent, setParsedContent } from './parsedContent.js'
import { chatRowClasses, chatRowShape } from './chatRowClasses.js'

// The chat row classes replace :has() tests on the rows of SessionItemsList / ShareItemsList.
// These tests render the REAL row slot template of both lists (read from their .vue files) in
// the real VirtualScroller, with child stubs that render the same root element as the real
// children (pinned below), and check that every former `:has()` selector and its class-based
// replacement select the same elements, over every row kind, state and neighbour.

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')

/** The inner template of the VirtualScroller default slot of a list component. */
function rowSlot(source, opening) {
    const start = source.indexOf(opening)
    assert.ok(start >= 0, opening)
    let depth = 0, index = start
    const tag = /<template\b|<\/template>/g
    tag.lastIndex = start
    for (let m; (m = tag.exec(source));) {
        depth += m[0] === '</template>' ? -1 : 1
        if (depth === 0) { index = m.index; break }
    }
    return source.slice(start + opening.length, index)
}

const LIVE_SLOT = rowSlot(read('../components/session/detail/SessionItemsList.vue'), '<template #default="{ item, index }">')
const SHARE_SLOT = rowSlot(read('../share-session/ShareItemsList.vue'), '<template #default="{ item }">')

// Stubs: the same root element and classes as the real components.
const stubs = {
    DaySeparator: { props: ['label', 'dayKey'], template: '<div class="day-separator"><span class="day-separator-line"></span></div>' },
    SessionEventNotice: { props: ['event', 'context', 'first', 'last', 'authorRun'],
        template: '<div class="session-event-notice" :class="{ \'session-event-notice--first\': first, \'session-event-notice--last\': last }"><div class="session-event-band"></div></div>' },
    GroupToggle: { props: ['expanded', 'itemCount', 'commentsCount'], template: '<button type="button" class="group-toggle" :aria-expanded="expanded"><span class="group-toggle-line"></span></button>' },
    SessionItem: { props: ['kind', 'content', 'syntheticKind', 'publicationIdentity', 'projectId', 'sessionId', 'parentSessionId', 'lineNum',
        'externallyGrouped', 'groupHead', 'groupTail', 'prefixSegmentRange', 'suffixSegmentRange', 'eventInternalControls', 'prefixExpanded',
        'suffixExpanded', 'detailToggleFor', 'blockCommentsCount', 'isBlockStart', 'isBlockEnd', 'isLiveTimestampAnchor'],
    template: '<div class="session-item" :data-kind="kind"><div></div></div>' },
}

test('the stubs render the root element of the real row components', () => {
    const root = path => read(path).match(/<template>\s*(?:<!--[\s\S]*?-->\s*)*(<[^>]+>)/)[1]
    assert.match(root('../components/session/detail/items/DaySeparator.vue'), /^<div class="day-separator"/)
    assert.match(root('../components/session/detail/SessionEventNotice.vue'), /^<div class="session-event-notice" :class="\{ 'session-event-notice--first': first, 'session-event-notice--last': last \}"/)
    assert.match(root('../components/session/detail/GroupToggle.vue'), /^<button type="button" class="group-toggle" :aria-expanded="expanded"/)
    assert.match(root('../components/session/detail/SessionItem.vue'), /^<div\b[^>]*\bclass="session-item" [^>]*:data-kind="kind"/)
    for (const path of ['../components/session/detail/items/DaySeparator.vue', '../components/session/detail/SessionEventNotice.vue',
        '../components/session/detail/GroupToggle.vue', '../components/session/detail/SessionItem.vue']) {
        assert.doesNotMatch(root(path), /\bv-(if|else|show|for)\b/, `${path}: single unconditional root`)
    }
})

test('each list passes the options that mirror its own row slot', () => {
    assert.match(LIVE_SLOT, /<SessionItem\s+v-if="item\.isExpanded \|\| groupReveal\.isHeadLeaving\(item\.lineNum\)"/)
    assert.match(read('../components/session/detail/SessionItemsList.vue'),
        /const chatRowOptions = \{ events: true, headShown: item => item\.isExpanded \|\| groupReveal\.isHeadLeaving\(item\.lineNum\) \}/)
    assert.match(LIVE_SLOT, /<SessionEventNotice\s+v-else-if="item\.isSessionEvent"/)
    assert.match(SHARE_SLOT, /<SessionItem v-if="item\.isExpanded"/)
    assert.doesNotMatch(SHARE_SLOT, /SessionEventNotice/)
    assert.match(read('../share-session/ShareItemsList.vue'), /const chatRowOptions = \{ events: false, headShown: item => item\.isExpanded \}/)
    assert.match(read('../share-session/ShareItemsList.vue'), /:item-class="rowClass"/)
})

const R = '.session-items .virtual-scroller-item'
const U = '.session-item[data-kind="user_message"]'
// Each state class (as written in the CSS, repeated to keep the specificity) and the `:has()` it
// stands for: the definition of the replacement.
export const ROW_CLASS_MEANING = [
    [':not(.chat-row--user.chat-row--user)', `:not(:has(${U}))`],
    ['.chat-row--user.chat-row--user', `:has(${U})`],
    ['.chat-row--next-user.chat-row--next-user.chat-row--next-user', `:has(+ .virtual-scroller-item ${U})`],
    ['.chat-row--next-toggle-first.chat-row--next-toggle-first.chat-row--next-toggle-first', ':has(+ .virtual-scroller-item > .group-toggle:first-child)'],
    ['.chat-row--next-day.chat-row--next-day', ':has(+ .virtual-scroller-item .day-separator)'],
    ['.chat-row--toggle-last.chat-row--toggle-last', ':has(> .group-toggle:last-child)'],
    ['.chat-row--last', ':not(:has(+ .virtual-scroller-item))'],
    ['.chat-row--day', ':has(.day-separator)'],
    ['.chat-row--notice', ':has(.session-event-notice)'],
]
/** The former selector of a rule: each state class replaced by the :has() it stands for. */
export function formerRowSelector(selector) {
    let out = selector
    for (const [state, has] of ROW_CLASS_MEANING) out = out.replaceAll(state, has)
    assert.doesNotMatch(out, /chat-row--/, `unknown row class in ${selector}`)
    return out
}

// The rules of the REAL CSS that use the row classes (as the browser resolves nesting).
const ROW_RULES = ['../components/session/detail/SessionItem.vue', '../components/session/detail/SessionEventNotice.vue']
    .flatMap(path => flatRules(cssOf(fileURLToPath(new URL(path, import.meta.url)))))
    .filter(rule => rule.selector.includes('chat-row--') && Object.keys(rule.decls).length)

// [former :has() selector, replacement] pairs: each state class alone (also the `> .day-separator`
// form some former rules used), then every rule of the real CSS that uses them.
const PAIRS = [
    ...ROW_CLASS_MEANING.map(([state, has]) => [`${R}${has}`, `${R}${state}`]),
    [`${R}:has(> .day-separator)`, `${R}.chat-row--day`],
    [`${R}:has(> .group-toggle:first-child)`, `${R}.chat-row--toggle-first`],
    ...ROW_RULES.map(rule => [formerRowSelector(rule.selector), rule.selector]),
]

// The former row rules, as they were before block C (as in commit 23ebc7163, nesting resolved; the two
// `:has(> .day-separator)` are written `:has(.day-separator)`: a day separator is its row's only child).
const FORMER_ROW_SELECTORS = [
    ':is(.session-items) .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))',
    ':is(:is(.session-items) .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))) > .session-item',
    ':is(:is(.session-items) .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))) > .group-toggle',
    ':is(:is(:is(.session-items) .virtual-scroller-item:has(.session-item[data-kind="user_message"]), :is(.session-items) .virtual-scroller-item:has(.day-separator)) + .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))) .session-item.is-block-start',
    ':is(:is(:is(.session-items) .virtual-scroller-item:has(.session-item[data-kind="user_message"]), :is(.session-items) .virtual-scroller-item:has(.day-separator)) + .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))) .group-toggle.is-block-start',
    ':is(:is(:is(.session-items) .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))):not(:has(+ .virtual-scroller-item)), :is(:is(.session-items) .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))):has(+ .virtual-scroller-item .session-item[data-kind="user_message"]), :is(:is(.session-items) .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))):has(+ .virtual-scroller-item .day-separator)) .session-item.is-block-end',
    ':is(:is(:is(.session-items) .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))):not(:has(+ .virtual-scroller-item)), :is(:is(.session-items) .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))):has(+ .virtual-scroller-item .session-item[data-kind="user_message"]), :is(:is(.session-items) .virtual-scroller-item:not(:has(.session-item[data-kind="user_message"]))):has(+ .virtual-scroller-item .day-separator)) .group-toggle.is-block-end',
    ':is(:is(:is(.session-items) .virtual-scroller-item:has(.session-item[data-kind="user_message"])) + .virtual-scroller-item:has(.day-separator)) .day-separator',
    ':is(:is(:is(.session-items) .virtual-scroller-item:has(.day-separator)):has(+ .virtual-scroller-item .session-item[data-kind="user_message"])) .day-separator',
    '.session-items .virtual-scroller-item:has(> .group-toggle:last-child) + .virtual-scroller-item .session-event-notice--first',
    '.session-items .virtual-scroller-item:has(+ .virtual-scroller-item > .group-toggle:first-child) .session-event-notice--last',
    '.session-items .virtual-scroller-item:has(+ .virtual-scroller-item .session-item[data-kind="user_message"]) .session-event-notice--last',
    '.session-items .virtual-scroller-item:has(.session-event-notice) + .virtual-scroller-item .session-item[data-kind="user_message"]'
]

test('the row rules of the source CSS are the former rules, each state class standing for its :has()', () => {
    assert.deepEqual(ROW_RULES.map(rule => formerRowSelector(rule.selector)), FORMER_ROW_SELECTORS)
})

// Every row kind and state the slot templates branch on.
const KINDS = ['user_message', 'assistant_message', 'content_items', 'api_error']
function rowSpecs() {
    const specs = [{ isDaySeparator: true, dayLabel: 'Today', dayKey: 'd' }, { isSessionEvent: true, event: {} }]
    for (const kind of KINDS) {
        specs.push({ kind }) // placeholder: no content loaded
        specs.push({ kind, content: '{}' })
        specs.push({ kind, content: '{}', isGroupHead: true, isExpanded: false, groupSize: 2 })
        specs.push({ kind, content: '{}', isGroupHead: true, isExpanded: true, groupSize: 2 })
        specs.push({ kind, content: '{}', isGroupHead: true, isExpanded: false, groupSize: 2, leaving: true })
        specs.push({ kind, content: '{}', isBlockStart: true, isBlockEnd: true })
        specs.push({ kind, content: '{}', isGroupHead: true, isExpanded: false, groupSize: 2, isBlockStart: true, isBlockEnd: true })
    }
    // A day separator / event row that also carries other flags still renders only its branch.
    specs.push({ isDaySeparator: true, isSessionEvent: true, kind: 'user_message', content: '{}' })
    specs.push({ isSessionEvent: true, kind: 'user_message', content: '{}', isGroupHead: true })
    return specs
}

// SessionItemsList's real rowMemo (its `:item-memo`), bound to the fixture's state. ShareItemsList
// passes no item-memo in production, so its rows always re-render.
const LIVE_SOURCE = read('../components/session/detail/SessionItemsList.vue')
assert.match(LIVE_SOURCE, /:item-memo="rowMemo"/)
const ROW_MEMO_SOURCE = LIVE_SOURCE.slice(LIVE_SOURCE.indexOf('function rowMemo(item) {'), LIVE_SOURCE.indexOf('\n}', LIVE_SOURCE.indexOf('function rowMemo(item) {')) + 2)
const realRowMemo = (bindings) => new Function(...Object.keys(bindings), `${ROW_MEMO_SOURCE}; return rowMemo`)(...Object.values(bindings))

function mountList(t, slot, { events, buffer = 100000, memo = events }) {
    const { renderer, root } = makeRenderer(140)
    const rowStub = { setup(_, { slots }) { return () => Vue.h('div', { class: 'virtual-scroller-item' }, slots.default?.()) } }
    const VirtualScroller = virtualScroller({ './VirtualScrollerItem.vue': rowStub })
    const items = Vue.shallowRef([])
    const leaving = Vue.reactive(new Set())
    const groupReveal = { isHeadLeaving: lineNum => leaving.has(lineNum), headLeaveClass: () => null, headLeaveStyle: () => null }
    const options = events
        ? { events: true, headShown: item => item.isExpanded || groupReveal.isHeadLeaving(item.lineNum) }
        : { events: false, headShown: item => item.isExpanded }
    const counts = { itemClass: 0, itemMemo: 0 }
    // Anchor mode off: no row is clamped.
    const userMessageClamp = { budgetFor: () => null, isExpanded: () => false, toggle() {} }
    const rowClass = (item, neighbors) => { counts.itemClass++; return chatRowClasses(item, neighbors, options) }
    const bindings = { eventRunEdges: Vue.computed(() => new Map()), props: { projectId: 'p', sessionId: 's', parentSessionId: null },
        groupCommentsCount: () => 0, blockCommentsCount: () => 0, groupReveal, userMessageClamp }
    const liveMemo = realRowMemo(bindings)
    const rowMemo = memo ? item => { counts.itemMemo++; return liveMemo(item) } : null
    const List = {
        components: { VirtualScroller, ...stubs },
        setup: () => ({ items, rowClass, rowMemo, hasContent, getParsedContent, groupReveal,
            eventRunEdges: new Map(), eventContext: {}, MIN_ITEM_SIZE: 20, MIN_ITEM: 20, projectId: 'p', sessionId: 's', parentSessionId: null,
            groupCommentsCount: () => 0, blockCommentsCount: () => 0, toggleGroup: () => {}, buffer,
            userMessageClamp }),
        template: `<VirtualScroller class="session-items" :items="items" :item-key="item => item.lineNum" :item-class="rowClass" :item-memo="rowMemo" :buffer="buffer" :unload-buffer="buffer * 2">
            <template #default="{ item, index }">${slot}</template></VirtualScroller>`,
    }
    const app = renderer.createApp(List)
    app.config.compilerOptions.isCustomElement = tag => tag.startsWith('wa-')
    app.config.warnHandler = () => {}
    app.mount(root)
    t.after(() => app.unmount())
    return { root, leaving, counts, async show(specs) {
        leaving.clear()
        const list = specs.map((spec, i) => { const { leaving: isLeaving, parsed, ...rest } = spec; if (isLeaving) leaving.add(i + 1)
            const row = Vue.reactive({ lineNum: i + 1, ...rest }); if (parsed) setParsedContent(row, parsed); return row })
        items.value = list
        await flush()
        return list
    } }
}

const hits = new Map()
function assertSameSelections(root, context) {
    for (const [oldSelector, newSelector] of PAIRS) {
        const expected = querySelectorAll(root, oldSelector), actual = querySelectorAll(root, newSelector)
        assertSameNodes(actual, expected, `${context}\n  old: ${oldSelector}\n  new: ${newSelector}`)
        hits.set(oldSelector, (hits.get(oldSelector) ?? 0) + expected.length)
    }
}

// Deterministic pseudo-random sequences (mulberry32).
function random(seed) { return () => { seed |= 0; seed = (seed + 0x6D2B79F5) | 0; let x = Math.imul(seed ^ (seed >>> 15), 1 | seed); x = (x + Math.imul(x ^ (x >>> 7), 61 | x)) ^ x; return ((x ^ (x >>> 14)) >>> 0) / 4294967296 } }

for (const [name, slot, events] of [['SessionItemsList', LIVE_SLOT, true], ['ShareItemsList', SHARE_SLOT, false]]) {
    test(`${name}: every former row :has() and its class select the same elements (all row pairs)`, async t => {
        const list = mountList(t, slot, { events })
        const specs = rowSpecs()
        hits.clear()
        let matched = 0
        for (const a of specs) {
            for (const b of specs) {
                const rows = await list.show([a, b])
                assertSameSelections(list.root, `${name} pair ${JSON.stringify([a, b])}`)
                matched += rows.length
            }
        }
        assert.ok(matched > 0)
        // Not vacuous: every former selector selected something in these renders, except the two
        // notice rules that need a session event row (SessionItemsList only).
        const unmatched = PAIRS.map(([oldSelector]) => oldSelector).filter(oldSelector => !hits.get(oldSelector)
            && !(name === 'ShareItemsList' && oldSelector.includes('session-event-notice')))
        assert.deepEqual(unmatched, [])
    })

    test(`${name}: same selections over random sequences, and when a group head starts or stops leaving`, async t => {
        const list = mountList(t, slot, { events })
        const specs = rowSpecs()
        const next = random(name.length)
        for (let round = 0; round < 150; round++) {
            const sequence = Array.from({ length: 2 + Math.floor(next() * 7) }, () => specs[Math.floor(next() * specs.length)])
            const rows = await list.show(sequence)
            assertSameSelections(list.root, `${name} sequence ${JSON.stringify(sequence)}`)
            const head = rows.find(row => row.isGroupHead && !row.isExpanded)
            if (head && events) {
                list.leaving.add(head.lineNum); await flush()
                assertSameSelections(list.root, `${name} leaving ${head.lineNum} in ${JSON.stringify(sequence)}`)
                list.leaving.delete(head.lineNum); await flush()
                assertSameSelections(list.root, `${name} left ${head.lineNum} in ${JSON.stringify(sequence)}`)
            }
            if (head) {
                head.isExpanded = true; await flush()
                assertSameSelections(list.root, `${name} expanded ${head.lineNum} in ${JSON.stringify(sequence)}`)
            }
        }
    })

    test(`${name}: the last RENDERED row is the one without a next row (partial range)`, async t => {
        const list = mountList(t, slot, { events, buffer: 0 })
        const specs = rowSpecs()
        await list.show(Array.from({ length: 60 }, (_, i) => specs[i % specs.length]))
        const rows = querySelectorAll(list.root, '.virtual-scroller-item')
        assert.ok(rows.length > 0 && rows.length < 60, `a partial range is rendered (${rows.length} rows)`)
        assertSameSelections(list.root, `${name} partial range`)
    })
}

test('SessionItemsList: a streaming row (parsed content replaced every frame) does not re-render the scroller', async t => {
    const list = mountList(t, LIVE_SLOT, { events: true })
    const specs = Array.from({ length: 30 }, () => ({ kind: 'assistant_message', content: '{}' }))
    const rows = await list.show([...specs, { kind: 'assistant_message', syntheticKind: 'streaming-block', parsed: { text: '' } }])
    const streaming = rows.at(-1)
    list.counts.itemClass = 0; list.counts.itemMemo = 0
    for (let frame = 1; frame <= 10; frame++) { setParsedContent(streaming, { text: 'x'.repeat(frame) }); await flush() }
    assert.deepEqual({ ...list.counts }, { itemClass: 0, itemMemo: 0 })
    assertSameSelections(list.root, 'after the stream frames')
})

test('SessionItemsList: content that arrives later (placeholder, then a user message) updates the row and the one before', async t => {
    const list = mountList(t, LIVE_SLOT, { events: true })
    const rows = await list.show([{ kind: 'assistant_message', content: '{}' }, { kind: 'user_message' }, { kind: 'assistant_message', content: '{}' }])
    assertSameSelections(list.root, 'placeholder')
    assert.equal(querySelectorAll(list.root, '.virtual-scroller-item.chat-row--next-user').length, 0)
    setParsedContent(rows[1], { text: 'hello' })
    await flush()
    assertSameSelections(list.root, 'content arrived')
    assert.equal(querySelectorAll(list.root, '.virtual-scroller-item.chat-row--next-user').length, 1)
})

test('chatRowShape follows the branch order of the row slot', () => {
    const options = { events: true, headShown: item => item.isExpanded }
    assert.equal(chatRowShape(null, options), null)
    assert.deepEqual(chatRowShape({ isDaySeparator: true, isSessionEvent: true, kind: 'user_message', content: 'x' }, options),
        { day: true, notice: false, toggle: false, toggleLast: false, user: false })
    assert.deepEqual(chatRowShape({ isSessionEvent: true, kind: 'user_message', content: 'x' }, options),
        { day: false, notice: true, toggle: false, toggleLast: false, user: false })
    assert.deepEqual(chatRowShape({ isSessionEvent: true, kind: 'user_message', content: 'x' }, { ...options, events: false }),
        { day: false, notice: false, toggle: false, toggleLast: false, user: true })
    assert.deepEqual(chatRowShape({ kind: 'user_message' }, options), { day: false, notice: false, toggle: false, toggleLast: false, user: false })
    assert.deepEqual(chatRowShape({ isGroupHead: true, isExpanded: false, kind: 'user_message', content: 'x' }, options),
        { day: false, notice: false, toggle: true, toggleLast: true, user: false })
    assert.deepEqual(chatRowShape({ isGroupHead: true, isExpanded: true, kind: 'user_message', content: 'x' }, options),
        { day: false, notice: false, toggle: true, toggleLast: false, user: true })
})
