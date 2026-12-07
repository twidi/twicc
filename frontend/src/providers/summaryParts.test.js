// BaseProviderHelpers.getSummaryParts, run on a fake provider: the helpers'
// modules use extensionless imports, which node cannot load, so the method is
// read from the source (as other component tests do).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./baseHelpers.js', import.meta.url), 'utf8')
const start = source.indexOf('    getSummaryParts(state')
const method = source.slice(start, source.indexOf('\n    /**', start))
const i18n = { global: { t: key => key } }
const FakeHelpers = new Function('i18n', `return class { ${method} }`)(i18n)

class Helpers extends FakeHelpers {
    supportsAgentSetting() { return true }
    getSummaryModelLabel(model) { return model }
    getSummaryModelSuffix() { return '[1m]' }
    isSummaryContextForced(state) { return state.selected.context_max != null }
    getEffortIconSrc(effort) { return `effort-${effort}.svg` }
    getChoiceDisplayLabel(_field, value) { return value }
    getChoiceLabel(_field, value) { return value }
    getChoiceIcon() { return { icon: 'shield', color: 'red' } }
}

const helpers = new Helpers()
const state = {
    selected: { context_max: null },
    defaults: { selected_model: 'Opus', effort: 'high', thinking_enabled: true, permission_mode: 'bypass', claude_in_chrome: true, fast_mode: true },
}

test('the full summary keeps the context size, thinking, the permission label and Chrome MCP', () => {
    const parts = helpers.getSummaryParts(state)
    assert.equal(parts[0].text, 'Opus[1m]')
    assert.deepEqual(parts.filter(part => part.field).map(part => part.field), ['thinking_enabled', 'fast_mode', 'claude_in_chrome'])
    assert.equal(parts.find(part => part.permissionIcon).iconOnly, false)
})

test('the compact summary (composer) drops the context size, thinking and Chrome MCP, and shows the permission as a glyph', () => {
    const parts = helpers.getSummaryParts(state, { compact: true })
    assert.equal(parts[0].text, 'Opus')
    assert.equal(parts[0].effortSrc, 'effort-high.svg')
    assert.deepEqual(parts.filter(part => part.field).map(part => part.field), ['fast_mode'])
    const permission = parts.find(part => part.permissionIcon)
    assert.equal(permission.iconOnly, true)
    assert.equal(permission.text, 'bypass', 'the label stays, for the tooltip')
})

test('a forced context size does not underline the compact model', () => {
    const forcedContext = { ...state, selected: { context_max: 200000 } }
    assert.equal(helpers.getSummaryParts(forcedContext)[0].forced, true)
    assert.equal(helpers.getSummaryParts(forcedContext, { compact: true })[0].forced, false)
})

test('the summary view shows a compact permission as its glyph, with its label as the tooltip', () => {
    const view = readFileSync(new URL('../components/message/AgentSettingsSummaryView.vue', import.meta.url), 'utf8')
    assert.match(view, /<AppTooltip v-if="part\.permissionIcon && part\.iconOnly" :for="iconId\(i\)">\{\{ part\.text \}\}<\/AppTooltip>\s*<span\s*v-else/)
    const summary = readFileSync(new URL('../components/message/AgentSettingsSummary.vue', import.meta.url), 'utf8')
    assert.match(summary, /getSummaryParts\(props\.settings\.summaryState\.value, \{ compact: true \}\)/)
    // No "·" separators in the composer's summary.
    assert.match(summary, /:separators="false"/)
    assert.match(view, /if \(!props\.separators \|\| !i\) return false/)
})
