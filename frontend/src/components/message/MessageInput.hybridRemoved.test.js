// The hybrid CLI mode is removed: the composer offers no hybrid control.
// MessageInput.vue is an SFC with extensionless imports, so the test scans its source.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./MessageInput.vue', import.meta.url), 'utf8')
const scriptEnd = source.indexOf('</script>')
const script = source.slice(0, scriptEnd)
const template = source.slice(scriptEnd)

function collapsedBarBlock() {
    const start = template.indexOf('<CollapsedBar')
    assert.notEqual(start, -1, 'the collapsed bar is still rendered')
    // Self-closing once it has no slot content; the closing tag otherwise.
    const closing = template.indexOf('</CollapsedBar>', start)
    const end = closing !== -1 ? closing : template.indexOf('/>', start)
    assert.notEqual(end, -1, 'the collapsed bar element ends')
    return template.slice(start, end)
}

test('the composer has no hybrid toggle button', () => {
    assert.doesNotMatch(source, /hybrid-toggle-button/)
})

test('the composer has no hybrid dialog', () => {
    assert.doesNotMatch(template, /<wa-dialog[^>]*class="hybrid-dialog"/)
    assert.doesNotMatch(source, /hybrid-dialog/)
})

test('the collapsed bar fills no trailing slot', () => {
    assert.doesNotMatch(collapsedBarBlock(), /#trailing/)
})

test('the hybrid availability gate and click handler are gone', () => {
    assert.doesNotMatch(script, /\bisHybridAvailable\b/)
    assert.doesNotMatch(source, /\bhandleHybridClick\b/)
})

test('defineExpose exposes no hybridToggle', () => {
    const expose = script.match(/defineExpose\(\{([^}]*)\}\)/)
    assert.ok(expose, 'defineExpose is found')
    assert.doesNotMatch(expose[1], /\bhybridToggle\b/)
    assert.doesNotMatch(script, /\bfunction hybridToggle\b/)
})

test('the composer takes no hybrid terminal props and emits no open-terminal', () => {
    assert.doesNotMatch(script, /\bterminalAttention\b/)
    assert.doesNotMatch(script, /\bterminalVisible\b/)
    assert.doesNotMatch(source, /open-terminal/)
})

test('the send path reads no hybrid state and sends no hybrid frame', () => {
    for (const name of ['isHybrid', 'isHybridCommitted', 'isHybridStaged', 'hasStagedHybrid', 'setStagedHybrid', 'switchToHybrid']) {
        assert.doesNotMatch(script, new RegExp(`\\b${name}\\b`), name)
    }
    assert.doesNotMatch(script, /set_session_hybrid/)
    assert.doesNotMatch(script, /switch_to_hybrid/)
})
