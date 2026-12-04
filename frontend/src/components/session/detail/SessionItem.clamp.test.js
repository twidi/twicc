// Source tests for the anchored-message clamp in SessionItem.vue (spec §B4 of
// docs/plans/2026-12-04-anchor-sent-message-design.md): the anchored user message is
// clamped to a max height, with a "Show more" control that emits expand-clamp.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./SessionItem.vue', import.meta.url), 'utf8')
const script = source.slice(source.indexOf('<script setup>'), source.indexOf('</script>'))
const template = source.slice(source.indexOf('<template>'), source.lastIndexOf('</template>'))
const style = source.slice(source.indexOf('<style')).replace(/\/\*[\s\S]*?\*\//g, '')
const norm = (s) => s.replace(/\s+/g, ' ').trim()

// Every clamp wrapper opening tag of the template, with its index.
function clampWrappers() {
    const found = []
    const re = /<div\b[^>]*class="user-message-body"[^>]*>/g
    let match
    while ((match = re.exec(template)) !== null) found.push({ tag: match[0], index: match.index })
    return found
}

// The index right after the `</div>` that closes the `<div` opened at `start`.
function closingIndex(start) {
    const re = /<div\b|<\/div>/g
    re.lastIndex = start
    let depth = 0
    let match
    while ((match = re.exec(template)) !== null) {
        depth += match[0] === '</div>' ? -1 : 1
        if (depth === 0) return re.lastIndex
    }
    return -1
}

test('the clamp wraps the message content, not the failed-send banner', () => {
    const wrappers = clampWrappers()
    assert.equal(wrappers.length, 2, 'one wrapper per provider branch')
    const banner = template.indexOf('<FailedSendBanner')
    assert.ok(banner > 0)
    for (const { index } of wrappers) {
        const end = closingIndex(index)
        assert.ok(end > 0 && end < banner, 'the wrapper closes before the failed-send banner')
        const inner = template.slice(index, end)
        assert.match(inner, /<(ClaudeCodeMessage|CodexMessage)\b/)
        assert.doesNotMatch(inner, /FailedSendBanner|MessageTimestamp/)
    }
})

test('the clamp height never hides the first line of text', () => {
    assert.equal(clampWrappers().length, 2)
    for (const { tag } of clampWrappers()) assert.ok(tag.includes(':style="clampActive ? clampStyle : null"'), tag)
    // max(clamp, floor): the floor is the bottom of the first text line (attachments above it
    // included), or one line of the wrapper when the message has no text.
    const style = script.match(/const clampStyle = computed\(\(\) => \(\{([\s\S]*?)\}\)\)/)
    assert.ok(style, 'the clampStyle computed')
    assert.ok(style[1].includes("'--anchored-clamp-budget': `${props.clampMaxHeight}px`"), style[1])
    // The measure: the first rendered text node of the message text, its line height.
    const measure = script.match(/function measureClampLines\(el, overflowing\) \{([\s\S]*?)\n\}/)
    assert.ok(measure, 'measureClampLines')
    // Every text block in order, until one yields a rendered line.
    assert.match(measure[1], /for \(const text of el\.querySelectorAll\('\.text-content'\)\)/)
    assert.match(measure[1], /createTreeWalker\(/)
    assert.match(measure[1], /getClientRects\(\)/)
    assert.match(measure[1], /lineHeight/)
    assert.match(measure[1], /center = rect\.top \+ rect\.height \/ 2 - bounds\.top/)
    // Re-measured by the existing observers (images load, the text renders), reset without clamp.
    assert.match(script, /textFloorPx\.value = firstLineBottom/)
    assert.match(script, /textFloorPx\.value = null/)
    // The fade never starts above the floor.
    assert.ok(style[1].includes("'--anchored-clamp-floor': textFloorPx.value === null ? null : `${textFloorPx.value}px`"), style[1])
})

test('the bubble budget includes padding, borders and the Show more footer', () => {
    assert.match(norm(style), /max-height: max\( calc\(var\(--anchored-clamp-budget\) - 2 \* var\(--user-card-border-width\) - 1\.5 \* var\(--card-spacing\) - 1lh - var\(--anchored-clamp-gap\)\), var\(--anchored-clamp-floor, 1lh\) \);/)
})

test('the floor is measured in a frame, never inside the resize observer, and the frame is cancelled', () => {
    const observer = script.match(/new ResizeObserver\(\(\) => \{([\s\S]*?)\n    \}\)\n/)
    assert.ok(observer, 'the resize observer callback')
    // The callback only schedules one frame at a time; the frame measures.
    assert.match(observer[1], /^\s*if \(clampMeasureFrame !== null\) return\s*clampMeasureFrame = requestAnimationFrame\(\(\) => \{/)
    assert.match(observer[1], /requestAnimationFrame\(\(\) => \{[\s\S]*measureClampLines\(el, overflowing\)/)
    const stop = script.match(/function stopClampObserver\(\) \{([\s\S]*?)\n\}/)
    assert.match(stop[1], /cancelAnimationFrame\(clampMeasureFrame\)/)
})

test('Show more emits expand-clamp and uses the i18n key', () => {
    assert.match(script, /clampMaxHeight: \{ type: Number, default: null \}/)
    assert.match(script, /defineEmits\(\[[^\]]*'expand-clamp'[^\]]*\]\)/)
    assert.match(script, /const showClampMore = computed\(\(\) => clampActive\.value && isOverflowing\.value\)/)
    // A real button styled as text: no wa-button chrome.
    assert.doesNotMatch(template, /<wa-button\b[^>]*anchored-clamp-more/)
    const button = template.match(/<button type="button" class="anchored-clamp-more" @click="expandClamp">([\s\S]*?)<\/button>/)
    assert.ok(button, 'the show-more button')
    assert.ok(button[1].includes('session.anchoredMessage.showMore'))
    assert.match(button[1], /<wa-icon name="chevron-down" aria-hidden="true">/)
})

test('Show more preserves the height when removing the footer could shrink the bubble', () => {
    const expand = script.match(/async function expandClamp\(event\) \{([\s\S]*?)\n\}/)
    assert.ok(expand, 'expandClamp')
    assert.match(norm(expand[1]), /if \(body\.scrollHeight - body\.clientHeight <= footerSpace \+ 1\) \{ expandedMinHeight\.value = rootEl\.value\.getBoundingClientRect\(\)\.height \}.*emit\('expand-clamp'\)/)
    assert.ok(template.includes(':style="expandedMinHeight === null ? null : { minHeight: `${expandedMinHeight}px` }"'))
})

test('after Show more, the focus moves to the message, not to the page', () => {
    const expand = script.match(/async function expandClamp\(event\) \{([\s\S]*?)\n\}/)
    assert.ok(expand, 'expandClamp')
    assert.match(norm(expand[1]), /holdsExpandFocus\.value = true emit\('expand-clamp'\) await nextTick\(\) rootEl\.value\?\.focus\(\{ preventScroll: true \}\)$/)
    // The root is focusable only while it holds that focus.
    const root = template.match(/<div ref="rootEl" class="session-item"[^>]*>/)
    assert.ok(root, 'the focusable root')
    assert.ok(root[0].includes(':tabindex="holdsExpandFocus ? -1 : undefined"'))
    assert.ok(root[0].includes('@focusout.self="holdsExpandFocus = false"'))
})

test('Show more and the time share one footer line, after the failed-send banner', () => {
    const footer = template.match(/<div v-if="showClampMore" class="anchored-clamp-footer">([\s\S]*?)<\/div>/)
    assert.ok(footer, 'the footer line')
    const inner = norm(footer[1])
    assert.match(inner, /^<button type="button" class="anchored-clamp-more"/)
    assert.match(inner, /<MessageTimestamp v-if="showTimestamp" :timestamp="content\.timestamp" \/>$/)
    // Without "Show more", the timestamp renders as before: the item's last child.
    const at = template.indexOf(footer[0])
    const rest = norm(template.slice(at + footer[0].length))
    assert.match(rest, /^(<!--[^>]*-->\s*)?<MessageTimestamp v-else-if="showTimestamp" :timestamp="content\.timestamp" \/> <\/template>/)
    for (const { index } of clampWrappers()) assert.ok(index < at)
    assert.ok(template.indexOf('<FailedSendBanner') < at)
})

test('Show more uses the message text style and its icon stays out of the line layout', () => {
    const n = norm(style)
    const line = n.match(/\.session-items \.session-item \.anchored-clamp-footer \{([^}]*)\}/)
    assert.ok(line, 'the footer rule')
    assert.match(line[1], /display: flex;/)
    assert.match(line[1], /align-items: baseline;/)
    const more = n.match(/\.session-items \.session-item \.anchored-clamp-more \{([^}]*)\}/)
    assert.ok(more, 'the show-more rule')
    assert.match(more[1], /padding: 0;/)
    // A taller tap target, without moving the line.
    assert.match(more[1], /padding-block: 0\.375rem; margin-block: -0\.375rem;/)
    assert.match(more[1], /border: 0;/)
    assert.match(more[1], /background: none;/)
    assert.match(more[1], /font: inherit;/)
    assert.match(more[1], /color: var\(--markdown-text-color, inherit\);/)
    assert.match(n, /\.anchored-clamp-more wa-icon \{ position: absolute;/)
})

test('the row after a clamped message footer keeps the gap it has after a timestamp', () => {
    assert.match(norm(style), /\.virtual-scroller-item:has\( > \.session-item > :is\(\.message-timestamp, \.anchored-clamp-footer\):last-child\) \+ \.virtual-scroller-item/)
})

test('only an active clamp applies the styles and observes overflow', () => {
    for (const { tag } of clampWrappers()) {
        assert.ok(tag.includes(":class=\"{ 'anchored-clamp': clampActive, 'is-overflowing': showClampMore }\""), tag)
    }
    assert.match(script, /const clampActive = computed\(\(\) => props\.clampMaxHeight !== null\)/)
    assert.match(script, /watch\(\[clampEl, clampActive\], \(\[el, active\]\) => \{\s*stopClampObserver\(\)/)
    assert.match(script, /if \(!el \|\| !active\) return/)
    assert.match(script, /new ResizeObserver\(/)
    assert.match(script, /onBeforeUnmount\(/)
    assert.match(script, /\.disconnect\(\)/)
    assert.match(script, /scrollHeight > [\w.]+clientHeight \+ 1/)
})

test('both providers keep the same user message renderer when the clamp is removed', () => {
    for (const { tag } of clampWrappers()) {
        assert.match(tag, /v-if="kind === 'user_message'"/)
    }
    // Assistant and streaming rows still render outside the wrapper.
    assert.match(template, /<ClaudeCodeMessage\b[^>]*v-else-if="kind === 'assistant_message'"[^>]*role="assistant"/)
    assert.match(template, /<CodexMessage\b[^>]*v-else-if="kind === 'assistant_message'"[^>]*kind="assistant_message"/)
    const [first, second] = clampWrappers()
    const claudeInner = template.slice(first.index, closingIndex(first.index))
    assert.match(claudeInner, /<ClaudeCodeMessage\b[^>]*role="user"/)
    const codexInner = template.slice(second.index, closingIndex(second.index))
    assert.match(codexInner, /<CodexMessage\b[^>]*kind="user_message"/)
})

test('the stable body keeps spacing between parts and hides when empty', () => {
    assert.match(norm(style), /\.user-message-body > \*:not\(:last-child\) \{ margin-bottom: var\(--wa-space-s\); \}/)
    assert.match(norm(style), /\.user-message-body:empty \{ display: none; \}/)
})

test('the clamp clips and fades only when it cuts the message', () => {
    // A short anchored message keeps its markdown toolbar (outside the bubble): no clipping,
    // no mask on the plain wrapper.
    const n = norm(style)
    for (const rule of n.match(/[^{}]*\.anchored-clamp(?!-more)[^{}]*\{[^}]*\}/g)) {
        if (!rule.includes('.is-overflowing')) assert.doesNotMatch(rule, /overflow|mask/, rule)
    }
    const fade = n.match(/\.session-items \.session-item \.anchored-clamp\.is-overflowing \{([^}]*)\}/)
    assert.ok(fade, 'the overflowing rule')
    // clip, not hidden: not a scroll container, so focus / find-in-page cannot scroll it.
    assert.match(fade[1], /overflow: clip;/)
    // The fade never starts above the guaranteed first line of text.
    assert.match(fade[1], /#000 max\(var\(--anchored-clamp-fade-start, calc\(100% - 1lh\)\), var\(--anchored-clamp-floor, 0px\)\)/)
    assert.match(fade[1], /transparent var\(--anchored-clamp-cut\)/)
    assert.match(n, /margin-bottom: calc\(var\(--anchored-clamp-gap\) - var\(--anchored-clamp-trailing-space, 0px\)\)/)
})

test('children added to the clamp wrapper later are observed too', () => {
    assert.match(script, /new MutationObserver\(/)
    assert.match(script, /\.observe\(el, \{ childList: true \}\)/)
    assert.match(script, /addedNodes/)
    assert.match(script, /clampChildObserver\?\.disconnect\(\)/)
})
