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

test('the composer chip summary uses the compact parts, the permission glyph with its label as the tooltip', () => {
    const summary = readFileSync(new URL('../components/message/AgentSettingsSummary.vue', import.meta.url), 'utf8')
    assert.match(summary, /getSummaryParts\(props\.settings\.summaryState\.value, \{ compact: true \}\)/)
    assert.match(summary, /<PermissionModeIcon v-else-if="item\.kind === 'permission'" :icon="item\.part\.permissionIcon"/)
    assert.match(summary, /kind: 'permission', part, label: part\.text/)
    assert.match(summary, /<AppTooltip v-if="item\.label" :for="iconId\(item\.key\)">\{\{ item\.label \}\}<\/AppTooltip>/)
})

// The drop order of relayout(), run on a fake measure copy: the method body is
// read from the source and given stand-ins for the refs and the DOM.
function loadRelayout(widths, gap) {
    const summary = readFileSync(new URL('../components/message/AgentSettingsSummary.vue', import.meta.url), 'utf8')
    const start = summary.indexOf('function relayout() {')
    const body = summary.slice(summary.indexOf('{', start) + 1, summary.indexOf('\n}\n', start))
    const box = width => ({ getBoundingClientRect: () => ({ width }) })
    const measure = {
        querySelector: selector => box(widths[selector.match(/"(\w+)"/)[1]]),
        querySelectorAll: () => widths.tail.map(box),
    }
    const state = { rootRef: { value: {} }, measureRef: { value: measure }, showProvider: { value: true }, modelInitialOnly: { value: false }, tailCount: { value: Infinity }, props: { availableWidth: null } }
    const run = new Function('state', 'getComputedStyle', `with (state) { ${body} }`)
    return (availableWidth) => {
        state.props.availableWidth = availableWidth
        run(state, () => ({ columnGap: `${gap}px` }))
        return { provider: state.showProvider.value, initial: state.modelInitialOnly.value, tail: state.tailCount.value }
    }
}

test('the composer chip summary gives space back in order: provider icon, model name, then the settings icons from the last', () => {
    // provider 14, model 46 (first letter 8, shortest cut name 20), effort 20,
    // permission 19, chevron 15, gaps 4.
    const relayout = loadRelayout({ provider: 14, model: 46, first: 8, ellipsis: 20, tail: [20, 19, 15] }, 4)
    const all = Infinity
    assert.deepEqual(relayout(null), { provider: true, initial: false, tail: all }, 'no width given: everything shows')
    // Each boundary: the exact width plus the half-pixel margin keeps the item.
    assert.deepEqual(relayout(130.5), { provider: true, initial: false, tail: all }, 'room for everything')
    assert.deepEqual(relayout(130), { provider: false, initial: false, tail: all }, 'the provider icon goes first')
    assert.deepEqual(relayout(86.5), { provider: false, initial: false, tail: all }, 'the model name shrinks down to its shortest cut form')
    assert.deepEqual(relayout(86), { provider: false, initial: true, tail: all }, 'then to its first letter alone')
    assert.deepEqual(relayout(74.5), { provider: false, initial: true, tail: all })
    assert.deepEqual(relayout(74), { provider: false, initial: true, tail: 2 }, 'then the chevron goes')
    assert.deepEqual(relayout(55.5), { provider: false, initial: true, tail: 2 })
    assert.deepEqual(relayout(55), { provider: false, initial: true, tail: 1 }, 'then the permission')
    assert.deepEqual(relayout(32.5), { provider: false, initial: true, tail: 1 })
    assert.deepEqual(relayout(32), { provider: false, initial: true, tail: 0 }, 'then the effort: the first letter alone')
    assert.deepEqual(relayout(200), { provider: true, initial: false, tail: all }, 'everything comes back with the room')
})

test('the composer chip summary removes the items that go and keeps the model at its first letter then', () => {
    const summary = readFileSync(new URL('../components/message/AgentSettingsSummary.vue', import.meta.url), 'utf8')
    assert.match(summary, /<ProviderIcon v-if="modelPart && showProvider"/)
    assert.match(summary, /v-for="item in visibleTail"/)
    assert.match(summary, /<span v-if="!modelInitialOnly" class="summary-model-rest">/)
    const input = readFileSync(new URL('../components/message/MessageInput.vue', import.meta.url), 'utf8')
    assert.match(input, /<AgentSettingsSummary :session="session" :settings="settings" :available-width="settingsSummaryWidth" :mark-pending="!isDraft" \/>/)
})

test('the composer chip summary marks only the changes not applied yet, never in a draft', () => {
    const summary = readFileSync(new URL('../components/message/AgentSettingsSummary.vue', import.meta.url), 'utf8')
    assert.match(summary, /markPending: \{ type: Boolean, default: true \}/)
    // Pending: the selection differs from the session's active value, not from the defaults.
    assert.match(summary, /if \(!props\.markPending \|\| !field\) return false/)
    assert.match(summary, /return SELECTED_REFS\[field\]\.value !== ACTIVE_REFS\[field\]\.value/)
    assert.doesNotMatch(summary, /\.forced\b/, 'the "differs from the defaults" mark is not used here')
    assert.match(summary, /'setting-pending': isPending\('selected_model'\)/)
    assert.match(summary, /'setting-pending': item\.pending/)
    for (const field of ['effort', 'permission_mode', 'part.field']) {
        assert.ok(summary.includes(`pending: isPending(${field.includes('.') ? field : `'${field}'`})`), field)
    }
})
