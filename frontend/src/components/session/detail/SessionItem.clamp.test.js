// Source tests for the anchored-message clamp in SessionItem.vue (spec §B4 of
// docs/plans/2026-12-04-anchor-sent-message-design.md): the anchored user message is
// clamped to a frozen max height, with a "Show more" control that emits expand-clamp.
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
    const re = /<div\b[^>]*class="anchored-clamp"[^>]*>/g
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

test('the clamp height has a one-line floor', () => {
    assert.equal(clampWrappers().length, 2)
    for (const { tag } of clampWrappers()) {
        assert.ok(tag.includes(':style="{ maxHeight: `max(${clampMaxHeight}px, 1lh)` }"'), tag)
    }
})

test('Show more emits expand-clamp and uses the i18n key', () => {
    assert.match(script, /clampMaxHeight: \{ type: Number, default: null \}/)
    assert.match(script, /defineEmits\(\[[^\]]*'expand-clamp'[^\]]*\]\)/)
    const button = template.match(/<wa-button\b[^>]*class="anchored-clamp-more"[^>]*>[\s\S]*?<\/wa-button>/)
    assert.ok(button, 'the show-more button')
    assert.ok(button[0].includes("emit('expand-clamp')"))
    assert.ok(button[0].includes('session.anchoredMessage.showMore'))
    assert.ok(button[0].includes('clampMaxHeight !== null && isOverflowing'))
    // Right after the wrappers, before the failed-send banner and the timestamp.
    const at = template.indexOf(button[0])
    for (const { index } of clampWrappers()) assert.ok(index < at)
    assert.ok(at < template.indexOf('<FailedSendBanner'))
    assert.ok(at < template.indexOf('<MessageTimestamp'))
})

test('the clamp exists only when clampMaxHeight is set', () => {
    for (const { tag } of clampWrappers()) {
        assert.match(tag, /v-if="kind === 'user_message' && clampMaxHeight !== null"/)
    }
    // The overflow observer only runs while clamped, and stops on unmount.
    assert.match(script, /new ResizeObserver\(/)
    assert.match(script, /onBeforeUnmount\(/)
    assert.match(script, /\.disconnect\(\)/)
    assert.match(script, /scrollHeight > [\w.]+clientHeight \+ 1/)
})

test('the clamp wrapper is rendered only for user messages, in both provider branches', () => {
    // The unclamped renderer chain keeps every kind, so a user message without a clamp and
    // every assistant / working / streaming row stay direct children of .session-item.
    const claude = template.match(/<ClaudeCodeMessage\b[^>]*v-else-if="kind === 'user_message' \|\| kind === 'assistant_message'"/)
    assert.ok(claude, 'the Claude unclamped renderer')
    const codex = template.match(/<CodexMessage\b[^>]*v-else-if="kind === 'user_message' \|\| kind === 'assistant_message'"/)
    assert.ok(codex, 'the Codex unclamped renderer')
    // The clamped renderers render the user role only.
    const [first, second] = clampWrappers()
    const claudeInner = template.slice(first.index, closingIndex(first.index))
    assert.match(claudeInner, /<ClaudeCodeMessage\b[^>]*role="user"/)
    const codexInner = template.slice(second.index, closingIndex(second.index))
    assert.match(codexInner, /<CodexMessage\b[^>]*kind="user_message"/)
})

test('children inside the clamp wrapper keep the bubble spacing', () => {
    assert.match(norm(style), /\.anchored-clamp > \*:not\(:last-child\) \{ margin-bottom: var\(--wa-space-s\); \}/)
    for (const { tag } of clampWrappers()) assert.ok(tag.includes(":class=\"{ 'is-overflowing': isOverflowing }\""), tag)
})

test('the clamp clips and fades only when it cuts the message', () => {
    // A short anchored message keeps its markdown toolbar (outside the bubble): no clipping,
    // no mask on the plain wrapper.
    const n = norm(style)
    assert.doesNotMatch(n, /\.anchored-clamp(:not\(\.is-overflowing\))? \{/)
    for (const rule of n.match(/[^{}]*\.anchored-clamp(?!-more)[^{}]*\{[^}]*\}/g)) {
        if (!rule.includes('.is-overflowing')) assert.doesNotMatch(rule, /overflow|mask/, rule)
    }
    const fade = n.match(/\.session-items \.session-item \.anchored-clamp\.is-overflowing \{([^}]*)\}/)
    assert.ok(fade, 'the overflowing rule')
    // clip, not hidden: not a scroll container, so focus / find-in-page cannot scroll it.
    assert.match(fade[1], /overflow: clip;/)
    assert.match(fade[1], /mask-image: linear-gradient\(/)
})

test('children added to the clamp wrapper later are observed too', () => {
    assert.match(script, /new MutationObserver\(/)
    assert.match(script, /\.observe\(el, \{ childList: true \}\)/)
    assert.match(script, /addedNodes/)
    assert.match(script, /clampChildObserver\?\.disconnect\(\)/)
})
