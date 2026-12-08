// Anchor mode wiring (docs/plans/2026-12-04-anchor-sent-message-design.md §B2-§B5): a source
// drift test. Each follow-the-bottom path has an exact gated form; every placement at the
// bottom goes through the send anchor; the scroller receives the tail and the follow switch.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { ref } from 'vue'

const source = readFileSync(new URL('./SessionItemsList.vue', import.meta.url), 'utf8')

/** The body of the function `name` (from its declaration to the first line `}` at column 0). */
function functionSource(name) {
    const start = source.search(new RegExp(`\\n(async )?function ${name}\\(`))
    assert.ok(start >= 0, `function ${name} exists`)
    const end = source.indexOf('\n}', start + 1)
    return source.slice(start, end + 2)
}

/** The source from `marker` to the first `endMarker` after it (included). */
function blockFrom(marker, endMarker) {
    const start = source.indexOf(marker)
    assert.ok(start >= 0, marker)
    const end = source.indexOf(endMarker, start)
    assert.ok(end > start, endMarker)
    return source.slice(start, end + endMarker.length)
}

const FOLLOW_GATES = [
    // Session watcher, same session (a session-object replacement)
    'if (!followsBottom() || (!isAutoScrollingToBottom.value && !scroller.isAtBottom())) return',
    // Length watcher
    'const shouldAutoScroll = followsBottom() && (isAutoScrollingToBottom.value || scroller.isAtBottom())',
    // requestScrollToBottomIfNeeded
    'if (followsBottom() && (isAutoScrollingToBottom.value || scroller.isAtBottom()))',
    // executePendingLoad
    'const wasAtBottom = followsBottom() && owner.scroller.isAtBottom()',
    // onDeactivated
    'wasNearBottomAtDeactivation = scroller ? followsBottom() && scroller.isAtBottom() : false',
    // Streaming swap hook
    'if (followsBottom() && scroller.isAtBottom()) return',
]

test('each follow gate has its exact anchor-mode form', () => {
    for (const gate of FOLLOW_GATES) {
        assert.equal(source.split(gate).length - 1, 1, `exactly one: ${gate}`)
    }
    const others = source.split('\n').filter(line => line.includes('isAtBottom()')
        && !FOLLOW_GATES.some(gate => line.includes(gate)) && !line.includes('isAtBottom: () =>'))
    assert.deepEqual(others, [], 'no other follow path reads isAtBottom()')
    const footer = blockFrom('provideFooterMotion({', '\n})')
    assert.match(footer, /isAtBottom: \(\) =>/)
    assert.match(footer, /pinEnabled:/, 'the footer pin reads isAtBottom only when pinEnabled')
})

test('anchor mode and its helpers have their exact forms', () => {
    assert.ok(source.includes('const anchorMode = computed(() => settingsStore.isAnchorSentMessageEnabled && !props.parentSessionId)'))
    assert.ok(source.includes('const followsBottom = () => !anchorMode.value'))
    assert.ok(source.includes("useSendAnchor({ sessionId: toRef(props, 'sessionId'), enabled: anchorMode, scrollerRef, store })"))
})

test('the footer pin is off in anchor mode', () => {
    const footer = blockFrom('provideFooterMotion({', '\n})')
    const pin = footer.split('\n').find(line => line.includes('pinEnabled:'))
    assert.ok(pin.includes('!anchorMode.value'), pin)
})

test('placements go through placeAtBottomOrAnchor', () => {
    for (const name of ['onScrollerBecameVisible', 'handleRetry', 'onComputeCompleted']) {
        const body = functionSource(name)
        assert.match(body, /placeAtBottomOrAnchor\(/, name)
        assert.doesNotMatch(body, /scrollToBottomUntilStable\(/, name)
    }
    const sessionWatcher = blockFrom('watch([() => props.sessionId, session', '}, { immediate: true })')
    assert.match(sessionWatcher, /await placeAtBottomOrAnchor\(\{ isInitial: isFirstLoad \}\)/)
    assert.doesNotMatch(sessionWatcher, /scrollToBottomUntilStable\(/)
})

test('placeAtBottomOrAnchor keeps a scrolled anchor, applies a live one, and falls back to the bottom', () => {
    const body = functionSource('placeAtBottomOrAnchor')
    assert.match(body, /sendAnchor\.isApplied\(\) && sendAnchor\.scrolledSinceApply\(\)/)
    assert.match(body, /await sendAnchor\.apply\(\)/)
    assert.match(body, /store\.endSendAnchor\(props\.sessionId\)/)
    assert.match(body, /pendingScrollToBottom = \{ isInitial: !!options\.isInitial \}/)
    assert.match(body, /await scrollToBottomUntilStable\(options\)/)
})

test('a send applies the anchor after stopping every bottom-follow operation', () => {
    const watcher = blockFrom('watch(() => sendAnchor.anchor.value?.seq,', '\n})')
    assert.match(watcher, /stopBottomFollowOperations\(\)[\s\S]*await placeAtBottomOrAnchor\(\)/)
    assert.match(functionSource('onUserScroll'), /stopBottomFollowOperations\(\)/)
    const stop = functionSource('stopBottomFollowOperations')
    for (const part of ['edgeScrollOperation.cancelled = true', 'isAutoScrollingToBottom.value = false',
        'pendingScrollToBottom = null', 'resolveStability()']) {
        assert.ok(stop.includes(part), part)
    }
})

test('a send made while the list is inactive is applied on return', () => {
    const body = functionSource('handlePostResume')
    assert.match(body, /followsBottom\(\)\s+&& itemCountAtDeactivation !== null/,
        'the setting turned on while inactive never follows the bottom on return')
    assert.match(body, /sendAnchor\.onResume\(\)/)
    assert.match(body, /anchorMode\.value && !sendAnchor\.isApplying\(\) && sendAnchor\.anchor\.value && !sendAnchor\.isApplied\(\)/)
    assert.match(body, /placeAtBottomOrAnchor\(\)/)
})

test('scroll events and rows changes reach the send anchor', () => {
    assert.match(functionSource('onGapScroll'), /sendAnchor\.onScroll\(\)/)
    assert.match(source, /const snapshot = sendAnchor\.captureRows\(previous\)/)
    assert.match(source, /sendAnchor\.restoreRows\(snapshot, displayItems\.value\)/)
})

test('search navigation expands the matching message before scrolling', () => {
    assert.match(functionSource('handleSearchNavigate'), /userMessageClamp\.expandForSearch\(lineNum\)[\s\S]*scrollToLineNum\(lineNum\)/)
    assert.doesNotMatch(functionSource('scrollToLineNum'), /expandForSearch/)
})

test('the message row gets its own clamp and expansion state', () => {
    assert.ok(source.includes(':clamp-max-height="userMessageClamp.budgetFor(item)"'))
    assert.ok(source.includes(':clamp-expanded="userMessageClamp.isExpanded(item.lineNum)"'))
    assert.ok(source.includes('@toggle-clamp="userMessageClamp.toggle(item.lineNum, $event)"'))
    assert.match(functionSource('rowMemo'), /userMessageClamp\.budgetFor\(item\)/)
    assert.match(functionSource('rowMemo'), /userMessageClamp\.isExpanded\(item\.lineNum\)/)
})

test('the VirtualScroller receives the tail and the follow switch', () => {
    // The Ref itself: a tail change re-renders the scroller's tail element only, never this list.
    assert.ok(source.includes(':tail-height="keyboardScroll.tailHeight"'))
    assert.ok(source.includes(':tail-content-below="keyboardScroll.tailContentBelow"'))
    const template = source.slice(source.indexOf('<template>'))
    assert.doesNotMatch(template, /tailHeight\.value/, 'the list render never reads the tail value')
    assert.ok(source.includes(':follow-bottom="!anchorMode"'))
})

test('the event transaction is skipped in anchor mode', () => {
    const transaction = blockFrom('// Event structural scroll transaction.', '// End event structural scroll transaction.')
    const watcherStart = transaction.indexOf('watch(displayItems, (next, previous) => {')
    assert.ok(watcherStart >= 0)
    const firstLine = transaction.slice(watcherStart).split('\n')[1].trim()
    assert.equal(firstLine, 'if (anchorMode.value) return')
})

test('unmount keeps an optimistic main-chat anchor until the store can confirm its row', () => {
    const cleanup = blockFrom('onBeforeUnmount(() => {\n    if (!props.parentSessionId', '\n})')
    assert.match(cleanup, /if \(!props\.parentSessionId && !isOptimisticUserLineNum\(sendAnchor\.anchor\.value\?\.rowLineNum\)\)/)
    assert.match(cleanup, /store\.endSendAnchor\(props\.sessionId\)/)
})

test('the streaming swap restore keeps the anchor applied in anchor mode', () => {
    const hook = blockFrom("if (name !== '_retireStreamingBlocks') return", '\n})')
    assert.ok(hook.includes('if (anchorMode.value) sendAnchor.writeKeepingApplied(() => scroller.setScrollTop(saved))'))
    assert.equal(hook.split('setScrollTop(').length - 1, 2, 'no other write in the swap restore')
})

// placeAtBottomOrAnchor, run from the real source with fakes.
function placement({ anchor = { seq: 1 }, applied = false, scrolled = false, applying = false, result = true, during } = {}) {
    const calls = []
    const anchorRef = ref(anchor)
    const sendAnchor = {
        anchor: anchorRef,
        isApplying: () => applying,
        isApplied: () => applied,
        scrolledSinceApply: () => scrolled,
        apply: async () => { calls.push('apply'); during?.(anchorRef); return result },
    }
    const deps = {
        sendAnchor, isInitialScrolling: ref(true), props: { sessionId: 's' },
        assistantTextFollow: { onLayout: () => calls.push('check assistant text') },
        store: { endSendAnchor: id => { calls.push(`end ${id}`); anchorRef.value = null } },
        scrollToBottomUntilStable: async options => calls.push(['bottom', options]),
    }
    const api = new Function(...Object.keys(deps), `let pendingScrollToBottom = null
        ${functionSource('placeAtBottomOrAnchor')}
        return { place: placeAtBottomOrAnchor, pending: () => pendingScrollToBottom }`)(...Object.values(deps))
    return { ...api, calls, isInitialScrolling: deps.isInitialScrolling }
}

test('placeAtBottomOrAnchor: no anchor places at the bottom', async () => {
    const v = placement({ anchor: null })
    await v.place({ isInitial: true })
    assert.deepEqual(v.calls, [['bottom', { isInitial: true }]])
})

test('placeAtBottomOrAnchor: an apply in flight owns the placement and the reveal', async () => {
    const v = placement({ applying: true, applied: true, scrolled: true })
    await v.place({ isInitial: true })
    assert.deepEqual(v.calls, [])
    assert.equal(v.isInitialScrolling.value, true)
})

test('placeAtBottomOrAnchor: an anchor scrolled away from stays put and ends the reveal', async () => {
    const v = placement({ applied: true, scrolled: true })
    await v.place({ isInitial: true })
    assert.deepEqual(v.calls, [])
    assert.equal(v.isInitialScrolling.value, false)
})

test('placeAtBottomOrAnchor: an applied anchor ends the reveal', async () => {
    const v = placement({ result: true })
    await v.place()
    assert.deepEqual(v.calls, ['apply', 'check assistant text'])
    assert.equal(v.isInitialScrolling.value, false)
})

test('placeAtBottomOrAnchor: a hidden panel defers the placement and keeps the anchor', async () => {
    const v = placement({ result: 'hidden' })
    v.isInitialScrolling.value = false
    await v.place({ isInitial: true })
    assert.deepEqual(v.calls, ['apply'])
    assert.deepEqual(v.pending(), { isInitial: true })
    assert.equal(v.isInitialScrolling.value, true, 'the list stays hidden until the anchor applies')
})

test('placeAtBottomOrAnchor: a missing row ends the anchor, then places at the bottom', async () => {
    const v = placement({ result: 'missing' })
    await v.place({ isInitial: true })
    assert.deepEqual(v.calls, ['apply', 'end s', ['bottom', { isInitial: true }]])
})

test('placeAtBottomOrAnchor: a superseded apply leaves the newer anchor alone', async () => {
    const v = placement({ result: 'missing', during: anchor => { anchor.value = { seq: 2 } } })
    await v.place()
    assert.deepEqual(v.calls, ['apply'], 'neither ends the new anchor nor scrolls')
})

test('the anchor-mode rows watcher skips a recompute that keeps the same row keys', () => {
    assert.ok(source.includes('if (!anchorMode.value || sameRowKeys(previous, next)) return'))
    const sameRowKeys = new Function(`${functionSource('sameRowKeys')}; return sameRowKeys`)()
    const rows = keys => keys.map(lineNum => ({ lineNum }))
    assert.equal(sameRowKeys(rows([1, 2, -2001]), rows([1, 2, -2001])), true)
    assert.equal(sameRowKeys(rows([1, 2, -2001]), rows([1, 2, 3])), false)
    assert.equal(sameRowKeys(rows([1, 2]), rows([1, 2, 3])), false)
    assert.equal(sameRowKeys(undefined, rows([1])), false)
})
