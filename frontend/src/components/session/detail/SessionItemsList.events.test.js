import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import * as Vue from 'vue'
import * as blocks from '../../../utils/chatBlocks.js'
import * as visibility from '../../../utils/contentVisibility.js'
import * as media from '../../../utils/attachmentStrip.js'
import { DISPLAY_MODE, SYNTHETIC_ITEM } from '../../../constants.js'
import { setParsedContent } from '../../../utils/parsedContent.js'
import { isTranscriptLoadCandidate } from '../../../utils/chatEvents/rows.js'
import { projectEventSegments, setEventSegmentExpanded } from '../../../utils/chatEvents/segments.js'
import { computeVisualItems } from '../../../utils/visualItems.js'
import { compileComponent, makeRenderer, descendants, flush } from '../../../../tests/helpers/scrollerComponentHarness.js'
import { authorRunKey, authorRunPosition } from '../../../utils/timeline/authorLabel.js'
function loadFunction(path, name, dependencies) {
    const source = readFileSync(new URL(path, import.meta.url), 'utf8').replace(/^import .*$/gm, '').replace(/export function /g, 'function ')
    return new Function(...Object.keys(dependencies), `${source}; return ${name}`)(...Object.values(dependencies))
}
const useChatNavigation = loadFunction('../../../composables/useChatNavigation.js', 'useChatNavigation', { computed: Vue.computed, ref: Vue.ref, ...blocks })
test('block navigation resolves keys through retained exit rows and events; default callers still work', async () => {
    for (const withDisplay of [true, false]) {
        const visualItems = Vue.ref([{ lineNum: 1, kind: 'user_message', isBlockStart: true }, { lineNum: 'event:7', isSessionEvent: true },
            { lineNum: 3, kind: 'assistant_message', isBlockStart: true }])
        const displayItems = Vue.ref([visualItems.value[0], { lineNum: 2 }, ...visualItems.value.slice(1)])
        const scrollerRef = Vue.ref({ positions: (withDisplay ? displayItems : visualItems).value.map((item, i) => ({ key: item.lineNum, top: i * 100 })),
            scrollTop: withDisplay ? 190 : 150, getScrollState: () => ({ scrollTop: withDisplay ? 190 : 150 }), isAtBottom: () => false, isAtTop: () => false })
        const jumps = []
        const nav = useChatNavigation({ scrollerRef, visualItems, ...(withDisplay ? { displayItems } : {}),
            scrollToItem: line => jumps.push(line), scrollToEdge: edge => jumps.push(edge) })
        await nav.goNextBlock(); assert.deepEqual(jumps, [3])
        await nav.goTop(); await nav.goBottom(); assert.deepEqual(jumps.slice(1), ['top', 'bottom'])
        assert.deepEqual(blocks.blockTargets(visualItems.value), [0, 2])
    }
})

test('text navigation jumps across tools and toggles with display mode', async () => {
    const kinds = ['user_message', 'assistant_message', 'event', 'assistant_message',
        'tool_use', 'assistant_message', 'user_message']
    const visualItems = Vue.ref(kinds.map((kind, index) => ({
        kind, lineNum: index, isSessionEvent: kind === 'event', isBlockStart: [0, 1, 6].includes(index),
    })))
    const textNavigation = Vue.ref(true)
    const scroller = Vue.reactive({
        positions: kinds.map((_, index) => ({ top: index * 100, height: 100 })),
        scrollTop: 0,
        getScrollState() { return { scrollTop: this.scrollTop } },
        isAtBottom() { return this.scrollTop === 600 },
    })
    const jumps = []
    const nav = useChatNavigation({ scrollerRef: Vue.ref(scroller), visualItems, textNavigation,
        scrollToItem(line) { jumps.push(line); scroller.scrollTop = line * 100 },
        scrollToEdge: () => assert.fail('text navigation should not jump to an edge'),
    })
    assert.equal(nav.canGoPrevText.value, false)
    await nav.goNextText()
    await nav.goPrevText()
    await nav.goNextText()
    await nav.goNextText()
    await nav.goNextText()
    assert.equal(nav.canGoNextText.value, false)
    await nav.goPrevText()
    await nav.goPrevText()
    assert.deepEqual(jumps, [1, 0, 1, 5, 6, 5, 1])
    textNavigation.value = false
    assert.equal(nav.canGoPrevText.value, false)
    assert.equal(nav.canGoNextText.value, false)
    await nav.goNextText()
    await nav.goNextBlock()
    assert.deepEqual(jumps.slice(-2), [1, 6])
})

test('up reaches the user bubble even when the assistant landing overlaps its bottom margin', async () => {
    const visualItems = Vue.ref([
        { lineNum: 1, kind: 'user_message' },
        { lineNum: 2, kind: 'assistant_message' },
    ])
    const scrollerRef = Vue.ref({
        $el: {}, positions: [{ top: 0, height: 140 }, { top: 140, height: 100 }],
        scrollTop: 140 - 20, isAtBottom: () => false,
    })
    const jumps = []
    const createNavigation = loadFunction('../../../composables/useChatNavigation.js', 'useChatNavigation', {
        computed: Vue.computed, ref: Vue.ref, getComputedStyle: () => ({ scrollPaddingTop: '20px' }), ...blocks,
    })
    const nav = createNavigation({ visualItems, scrollerRef, textNavigation: Vue.ref(true),
        scrollToItem(line, offset) {
            jumps.push(line)
            scrollerRef.value.scrollTop = scrollerRef.value.positions[line - 1].top - offset
        },
        scrollToEdge: () => assert.fail('expected a text jump'),
    })
    assert.equal(nav.canGoPrevText.value, true)
    await nav.goPrevText()
    assert.equal(nav.canGoPrevText.value, false)
    await nav.goNextText()
    assert.deepEqual(jumps, [1, 2])
})

test('double chevrons land at the last assistant text block in either direction', async () => {
    const kinds = ['user_message', 'assistant_message', 'tool_use', 'assistant_message',
        'event', 'assistant_message', 'user_message', 'tool_use']
    const visualItems = Vue.ref(kinds.map((kind, index) => ({
        kind, lineNum: index, isSessionEvent: kind === 'event', isBlockStart: [0, 1, 6, 7].includes(index),
    })))
    const textNavigation = Vue.ref(true)
    const scrollerRef = Vue.ref({ scrollTop: 0, positions: kinds.map((_, index) => ({ top: index * 100 })),
        isAtBottom: () => false })
    const jumps = []
    const nav = useChatNavigation({ scrollerRef, visualItems, textNavigation,
        scrollToItem(line) { jumps.push(line); scrollerRef.value.scrollTop = line * 100 },
        scrollToEdge: () => assert.fail('expected a block jump'),
    })
    await nav.goNextToolbarBlock()
    await nav.goNextToolbarBlock()
    await nav.goNextToolbarBlock()
    await nav.goPrevToolbarBlock()
    await nav.goPrevToolbarBlock()
    await nav.goPrevToolbarBlock()
    assert.deepEqual(jumps, [3, 6, 7, 6, 3, 0])

    scrollerRef.value.scrollTop = 150
    await nav.goPrevToolbarBlock()
    assert.equal(jumps.at(-1), 0, 'up never jumps downward to the current assistant text')
    scrollerRef.value.scrollTop = 150
    await nav.goNextToolbarBlock()
    assert.equal(jumps.at(-1), 6, 'down still leaves the current assistant block')

    scrollerRef.value.scrollTop = 0
    await nav.goNextBlock()
    assert.equal(jumps.at(-1), 1, 'command palette retains the original landing')
    scrollerRef.value.scrollTop = 0
    textNavigation.value = false
    await nav.goNextToolbarBlock()
    assert.equal(jumps.at(-1), 1, 'conversation mode retains the original landing')
})
test('mapped internal controls use their segment expansion and comment scope', async t => {
    const toggled = [], stub = { render: () => null }
    const ContentList = compileComponent(new URL('./items/claude_code/ContentList.vue', import.meta.url), {
        '../../../../../inline-artifacts/rendering.js': { createInlineTextContext: () => null },
        '../../../../../stores/data': { useDataStore: () => ({ getEffectiveDisplayMode: () => DISPLAY_MODE.SIMPLIFIED,
            getInternalExpandedGroups: () => [], toggleEventSegment: (...args) => toggled.push(args) }) },
        '../../../../../stores/codeComments': { useCodeCommentsStore: () => ({ countBySession: () => 3, countBySource: () => 3,
            getCommentsBySession: () => [1, 8, 11].map(toolLineNum => ({ source: 'tool', subagentSessionId: '', toolLineNum })) }) },
        '../../../../../constants': { DISPLAY_MODE }, '../../../../../utils/attachmentStrip': media,
        '../../../../../utils/contentVisibility': visibility, '../../GroupToggle.vue': { props: ['expanded', 'commentsCount'],
            setup: (props, { emit }) => () => Vue.h('button', { expanded: props.expanded, count: props.commentsCount, onClick: () => emit('toggle') }) },
        '../../ToolCount.vue': stub, '../TextContent.vue': stub, '../../../../media/AttachmentStrip.vue': stub, '../ToolUseContent.vue': stub,
        './ThinkingContent.vue': stub, '../UnknownEntry.vue': stub,
    })
    const { renderer, root } = makeRenderer()
    const app = renderer.createApp(ContentList, { items: [{ type: 'tool_use', name: 'Read' }, { type: 'text', text: 'done' }, { type: 'tool_use', name: 'Read' }],
        role: 'assistant', projectId: 'p', sessionId: 's', lineNum: 8, groupTail: 12, suffixExpanded: false,
        suffixSegmentRange: { head: 8, tail: 9 }, eventInternalControls: { 0: { segmentKey: 'tools:1:8', expanded: true, range: { head: 8, tail: 8 } } } })
    app.mount(root); t.after(() => app.unmount()); await flush()
    const buttons = descendants(root, n => n.type === 'button')
    assert.equal(buttons.length, 2); assert.equal(buttons[0].props.expanded, true)
    assert.deepEqual(buttons.map(n => n.props.count), [1, 1])
    buttons[0].props.onClick(); assert.deepEqual(toggled, [['s', 'tools:1:8']])
})
const listSource = readFileSync(new URL('./SessionItemsList.vue', import.meta.url), 'utf8')
const scrollSource = listSource.slice(listSource.indexOf('async function scrollToLineNum('), listSource.indexOf('\n}', listSource.indexOf('async function scrollToLineNum(')) + 2)
test('source search reveals an already-visible collapsed segment head without opening its sibling', async () => {
    const items = Array.from({ length: 20 }, (_, i) => ({ line_num: i + 2, display_level: 2, group_head: 2, group_tail: 21,
        kind: 'content_items', content: '{"message":{"role":"assistant","content":[{"type":"thinking","thinking":"work"}]}}' }))
    let projection = projectEventSegments({ items, boundaries: [{ beforeLine: 12 }] })
    const rows = Vue.ref(computeVisualItems(projection.items, DISPLAY_MODE.SIMPLIFIED, projection.expandedHeads))
    const store = { localState: { sessionEventSegments: { s: projection.segments } },
        getEffectiveDisplayMode: () => DISPLAY_MODE.SIMPLIFIED,
        expandGroup: (_, head) => { store.localState.sessionEventSegments.s = setEventSegmentExpanded(store.localState.sessionEventSegments.s, head, true) },
        recomputeVisualItems: () => {
            projection = projectEventSegments({ items, boundaries: [{ beforeLine: 12 }], previous: store.localState.sessionEventSegments.s })
            store.localState.sessionEventSegments.s = projection.segments
            rows.value = computeVisualItems(projection.items, DISPLAY_MODE.SIMPLIFIED, projection.expandedHeads)
        }, loadSessionItemsRanges: () => assert.fail('all content is loaded') }
    const dependencies = { visualItems: rows, items: Vue.ref(items), scrollerRef: Vue.ref({ scrollToKey: async () => true }),
        props: { sessionId: 's' }, store, noteScrollIntent: () => {}, DISPLAY_MODE, nextTick: Vue.nextTick, LOAD_BUFFER: 1,
        isTranscriptLoadCandidate, lineNumsToRanges: lines => lines, scrollToFirstHighlight: () => {} }
    const scroll = new Function(...Object.keys(dependencies), `let scrollToLineNumGeneration=0; ${scrollSource}; return scrollToLineNum`)(...Object.values(dependencies))
    assert.equal(await scroll(12, { highlight: false, revealTarget: false }), true)
    assert.deepEqual(store.localState.sessionEventSegments.s.map(segment => segment.expanded), [false, false], 'toolbar navigation keeps controls closed')
    assert.equal(await scroll(12, { highlight: false }), true)
    assert.deepEqual(store.localState.sessionEventSegments.s.map(segment => segment.expanded), [false, true])
    assert.equal(rows.value.find(row => row.lineNum === 12).isExpanded, true)
})
test('external event-segment comment scope excludes the synthetic streaming tail', () => {
    const items = [2, 3, -1000].map(line_num => ({ line_num, display_level: 2, group_head: 2, group_tail: -1000 }))
    const projection = projectEventSegments({ items, boundaries: [{ beforeLine: 2 }] })
    const row = computeVisualItems(projection.items, DISPLAY_MODE.SIMPLIFIED, projection.expandedHeads)[0]
    const countSource = listSource.slice(listSource.indexOf('function groupCommentsCount('), listSource.indexOf('\n}', listSource.indexOf('function groupCommentsCount(')) + 2)
    const memoSource = listSource.slice(listSource.indexOf('function rowMemo('), listSource.indexOf('\n}', listSource.indexOf('function rowMemo(')) + 2)
    const deps = { eventRunEdges: Vue.ref(new Map()), commentedToolLineNums: Vue.ref(new Set([3, 8])), props: {}, blockCommentsCount: () => 0,
        groupReveal: { isHeadLeaving: () => false, headLeaveClass: () => null, headLeaveStyle: () => null },
        userMessageClamp: { budgetFor: () => null, isExpanded: () => false } }
    const memo = new Function(...Object.keys(deps), `${countSource}; ${memoSource}; return rowMemo`)(...Object.values(deps))
    assert.deepEqual(row.segmentRange, { head: 2, tail: 3 })
    assert.equal(memo(row)[4], 1)
})
test('runs of events: first and last rows of each run, broken by any other row; author runs inside a band', () => {
    const source = listSource.slice(listSource.indexOf('const eventRunEdges = computed('), listSource.indexOf('\n})', listSource.indexOf('const eventRunEdges = computed(')) + 3)
    const by = ref => ({ actor: 'agent', via: 'mcp_internal', actor_ref: ref, precision: 'exact' })
    const ev = (n, author = {}) => ({ lineNum: `event:${n}`, isSessionEvent: true, event: { kind: 'archived.started', ...author } })
    const displayItems = Vue.ref([ev(1, by('a')), ev(2, by('a')), ev(3, by('b')), { lineNum: 5 }, ev(4, by('a')),
        { lineNum: 'daysep', isDaySeparator: true }, ev(5), ev(6, by('a')), ev(7, by('a')), ev(8, by('a'))])
    const edges = new Function('computed', 'displayItems', 'isSessionEvent', 'authorRunKey', 'authorRunPosition', `${source}; return eventRunEdges`)(
        Vue.computed, displayItems, item => item?.isSessionEvent === true, authorRunKey, authorRunPosition)
    assert.deepEqual([...edges.value].map(([key, v]) => `${key}:${v.first ? 'f' : ''}${v.last ? 'l' : ''}:${v.authorRun}`),
        ['event:1:f:first', 'event:2::last', 'event:3:l:single', 'event:4:fl:single', 'event:5:f:null',
            'event:6::first', 'event:7::middle', 'event:8:l:last'])
})
test('source search opens only its projected segment; string keys bypass transcript preload', async () => {
    const rows = Vue.ref([{ lineNum: 'event:7', isSessionEvent: true }, { lineNum: 5, content: null }]), expanded = [], loaded = [], jumps = []
    const dependencies = { visualItems: rows, items: Vue.ref([]), scrollerRef: Vue.ref({ scrollToKey: async key => { jumps.push(key); return true } }),
        props: { sessionId: 's' }, store: { localState: { sessionEventSegments: { s: [{ head: 2, members: [2, 3] }, { head: 6, members: [6, 7] }] } },
            getEffectiveDisplayMode: () => DISPLAY_MODE.SIMPLIFIED, expandGroup: (_, head) => expanded.push(head),
            recomputeVisualItems: () => { rows.value = [...rows.value, { lineNum: 7, content: '{}' }] }, loadSessionItemsRanges: async (...args) => loaded.push(args) },
        noteScrollIntent: () => {}, DISPLAY_MODE, nextTick: Vue.nextTick, LOAD_BUFFER: 1, isTranscriptLoadCandidate, lineNumsToRanges: lines => lines, scrollToFirstHighlight: () => {} }
    const scroll = new Function(...Object.keys(dependencies), `let scrollToLineNumGeneration=0; ${scrollSource}; return scrollToLineNum`)(...Object.values(dependencies))
    assert.equal(await scroll('event:7', { highlight: false }), true); assert.deepEqual(loaded, [])
    assert.equal(await scroll(7, { highlight: false }), true); assert.deepEqual(expanded, [6]); assert.deepEqual(jumps, ['event:7', 7])
})
test('a concurrent toggle never animates or retains an event row', async t => {
    const { useGroupReveal } = await import('../../../composables/useGroupReveal.js')
    const { useListExit } = await import('../../../composables/useListExit.js')
    const rows = Vue.shallowRef([{ lineNum: 1 }]), scope = Vue.effectScope()
    t.after(() => scope.stop())
    const event = { lineNum: 'event:7', isSessionEvent: true }, tool = { lineNum: 2 }
    let reveal, exits
    scope.run(() => {
        reveal = useGroupReveal({ items: rows, getKey: item => item.lineNum, isMember: item => !item.isSessionEvent })
        exits = useListExit({ items: rows, getKey: item => item.lineNum, isEligible: item => !item.isSessionEvent && reveal.isCollapsing(),
            scopeKey: () => 's', getVisibleRange: () => ({ start: 0, end: 4 }), getHeight: () => 30 })
    })
    reveal.noteToggle(1, true, 30); rows.value = [...rows.value, event, tool]; await flush()
    assert.equal(reveal.itemClass(event), null); assert.equal(reveal.itemStyle(event), null)
    assert.equal(reveal.itemStyle(tool)['--group-count'], 2)
    reveal.noteToggle(1, false, 30); rows.value = [rows.value[0]]; await flush()
    assert.equal(exits.displayItems.value.some(item => item.lineNum === 'event:7'), false)
    assert.equal(exits.displayItems.value.some(item => item.lineNum === 2), true)
})
test('event-only edge navigation uses the host edges and has no block targets', async () => {
    const rows = Vue.ref([{ lineNum: 'event:1', isSessionEvent: true }, { lineNum: 'event:2', isSessionEvent: true }]), edges = []
    const nav = useChatNavigation({ visualItems: rows, scrollerRef: Vue.ref({ positions: [], isAtBottom: () => false, isAtTop: () => false }),
        scrollToItem: () => assert.fail('event is not a conversation block'), scrollToEdge: edge => edges.push(edge) })
    await nav.goNextBlock(); await nav.goTop(); await nav.goBottom(); assert.deepEqual(edges, ['top', 'bottom'])
})

test('navigation visibility needs only the two scroller edges', () => {
    const top = Vue.ref(0)
    const bottom = Vue.ref(true)
    const visualItems = Vue.computed(() => assert.fail('visibility read the transcript'))
    const nav = useChatNavigation({
        visualItems, scrollerRef: Vue.shallowRef({
            isAtTop: tolerance => top.value <= tolerance, isAtBottom: () => bottom.value,
        }),
    })
    for (const [offset, nearBottom, visible] of [[4, true, false], [0, false, true], [5, true, true]]) {
        top.value = offset
        bottom.value = nearBottom
        assert.equal(nav.hasNavigation.value, visible)
    }
})

test('button states reuse their bounds across scrolls, including overlapping adjusted tops', () => {
    let reads = 0
    const rows = Array.from({ length: 1000 }, (_, i) => ({
        lineNum: i, kind: i % 2 ? 'assistant_message' : 'user_message', isBlockStart: true,
    }))
    const positions = rows.map((_, i) => ({ get top() { reads++; return i * 10 } }))
    const top = Vue.ref(0)
    const createNavigation = loadFunction('../../../composables/useChatNavigation.js', 'useChatNavigation', {
        computed: Vue.computed, ref: Vue.ref, getComputedStyle: () => ({ scrollPaddingTop: '50px' }), ...blocks,
    })
    const nav = createNavigation({ visualItems: Vue.shallowRef(rows), textNavigation: Vue.ref(true),
        scrollerRef: Vue.shallowRef({ $el: {}, positions, get scrollTop() { return top.value }, isAtBottom: () => false }) })
    function states(offset) {
        top.value = offset
        return [nav.canGoNext.value, nav.canGoNextText.value, nav.canGoPrev.value, nav.canGoPrevText.value]
    }
    // The penultimate user row is the lowest destination at 9980. The assistant lands at 9940.
    assert.deepEqual(states(9955), [true, true, true, true])
    reads = 0
    assert.deepEqual(states(9956), [false, true, true, true])
    assert.deepEqual(states(9972), [false, false, true, true])
    assert.equal(reads, 0, "scrolls with unchanged geometry reuse all four bounds")
})

test('resizing updates button bounds without revisiting the transcript or retained exit keys', async () => {
    for (const withExit of [false, true]) {
        let historyReads = 0
        const rows = Array.from({ length: 1000 }, (_, i) => ({
            get lineNum() { if (i === 500) historyReads++; return i },
            get kind() { if (i === 500) historyReads++; return i % 2 ? 'assistant_message' : 'user_message' },
            isBlockStart: true,
        }))
        const visualItems = Vue.shallowRef(rows)
        const displayItems = Vue.shallowRef(withExit ? [{ lineNum: 'exit' }, ...rows] : rows)
        const positions = displayItems.value.map((_, i) => ({ top: i * 100 }))
        const lastTop = positions.at(-1).top
        const scroller = Vue.shallowReactive({ positions, scrollTop: lastTop, isAtBottom: () => false })
        const jumps = []
        const nav = useChatNavigation({ visualItems, displayItems, scrollerRef: Vue.shallowRef(scroller),
            textNavigation: Vue.ref(true), scrollToItem: line => jumps.push(line) })
        const states = () => [nav.canGoPrev.value, nav.canGoPrevText.value, nav.canGoNext.value, nav.canGoNextText.value]
        assert.deepEqual(states(), [true, true, false, false])
        historyReads = 0
        scroller.positions = [...positions.slice(0, -1), { top: lastTop + 50 }]
        assert.deepEqual(states(), [true, true, true, true])
        assert.equal(historyReads, 0)
        await nav.goNextToolbarBlock()
        assert.deepEqual(jumps, [999])
        scroller.positions = positions.slice(0, -1)
        assert.deepEqual(states(), [true, true, false, false])
        await nav.goNextText()
        assert.deepEqual(jumps, [999])
    }
})

test('stream publications preserve text targets while content hydration can join two text ranges', () => {
    let classifications = 0
    const createNavigation = loadFunction('../../../composables/useChatNavigation.js', 'useChatNavigation', {
        computed: Vue.computed, ref: Vue.ref, ...blocks,
        textBlockTargets(items) { classifications++; return blocks.textBlockTargets(items) },
    })
    const visualItems = Vue.ref([
        { lineNum: 1, kind: 'assistant_message', isBlockStart: true },
        { lineNum: 2, kind: 'content_items' },
        { lineNum: -1, kind: 'assistant_message', syntheticKind: SYNTHETIC_ITEM.STREAMING_BLOCK.kind, streamBlockType: 'text' },
    ])
    const publish = text => setParsedContent(visualItems.value[2], { message: { content: [{ type: 'text', text }] } })
    publish('first')
    const nav = createNavigation({ visualItems, textNavigation: Vue.ref(true),
        scrollerRef: Vue.ref({ positions: [{ top: 0 }, { top: 100 }, { top: 200 }], scrollTop: 100, isAtBottom: () => false }) })
    assert.equal(nav.canGoNextText.value, true)
    assert.equal(nav.canGoPrev.value, false)
    publish('first and second')
    assert.equal(nav.canGoNextText.value, true)
    assert.equal(classifications, 1)
    setParsedContent(visualItems.value[1], { message: { content: [{ type: 'thinking' }] } })
    assert.equal(nav.canGoNextText.value, false)
    assert.equal(nav.canGoPrev.value, true)
})

test('the toolbar reads button state only while disclosed by hover or click', async t => {
    const { useDisclosureToolbar } = await import('../../../composables/useDisclosureToolbar.js')
    const toolbar = compileComponent(new URL('./ChatNavToolbar.vue', import.meta.url), {
        '../../../composables/useDisclosureToolbar.js': { useDisclosureToolbar },
        '../../../../public/icons/chat-navigation.svg?raw': '<svg/>',
        '../../../../public/icons/chat-top.svg?raw': '<svg/>',
        '../../../../public/icons/chat-bottom.svg?raw': '<svg/>',
    })
    const oldDocument = globalThis.document
    globalThis.document = new EventTarget()
    t.after(() => {
        if (oldDocument === undefined) delete globalThis.document
        else globalThis.document = oldDocument
    })
    let reads = 0
    const available = Vue.ref(true)
    const navigation = {}
    for (const key of ['canGoTop', 'canGoPrev', 'canGoNext', 'canGoBottom', 'canGoPrevText', 'canGoNextText', 'textNavigation']) {
        navigation[key] = { get value() { reads++; return available.value } }
    }
    const { root, renderer } = makeRenderer()
    const app = renderer.createApp(toolbar, { navigation })
    app.mount(root)
    t.after(() => app.unmount())
    const bar = root.children[0]
    const trigger = bar.children[0]
    const buttons = () => descendants(root, node => node.type === 'wa-button')
    assert.equal(reads, 0)
    bar.props.onPointerenter({ pointerType: 'mouse' })
    await flush()
    assert.equal(buttons().length, 7)
    assert.equal(buttons()[1].props.disabled, false)
    bar.props.onPointerleave({ pointerType: 'mouse' })
    await flush()
    reads = 0
    available.value = false
    await flush()
    assert.equal(reads, 0)
    trigger.props.onClick()
    await flush()
    assert.equal(buttons().length, 5)
    assert.equal(buttons()[1].props.disabled, true)
})
