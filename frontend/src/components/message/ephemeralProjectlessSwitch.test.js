// The composer offers the ephemeral switch on a new projectless draft (case A of
// docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.5), and never
// on a projectless draft that joins an existing folder ("Implement in a new
// session" of a Codex plan, scenario 28). Before the send, the tooltip and the
// explainer say that the folder is deleted when the run ends (scenario 59).
// MessageInput.vue is not mountable under node --test: source slices.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse } from '@vue/compiler-sfc'

const { descriptor } = parse(readFileSync(new URL('./MessageInput.vue', import.meta.url), 'utf8'))
const template = descriptor.template.content
const script = descriptor.scriptSetup.content
const norm = (text) => text.replace(/\s+/g, ' ').trim()

/** The opening tag of the first element that carries `marker`. */
function openingTag(marker) {
    const at = template.indexOf(marker)
    assert.ok(at >= 0, `missing ${marker}`)
    const start = template.lastIndexOf('<', at)
    return norm(template.slice(start, template.indexOf('>', at) + 1))
}

test('a projectless draft that joins a folder is the only projectless draft without the switch', () => {
    assert.match(norm(script), /const joinsFolder = computed\(\(\) => isProjectless\.value && !!session\.value\?\.projectless_folder\)/)
    const button = openingTag(':id="ephemeralButtonId"')
    assert.match(button, /^<wa-button v-if="isDraft && !joinsFolder"/)
    const tooltip = openingTag(':for="ephemeralButtonId"')
    assert.match(tooltip, /^<AppTooltip v-if="isDraft && !joinsFolder"/)
    // The old rule (no switch on any projectless draft) is gone.
    assert.doesNotMatch(template, /isDraft && !isProjectless/)
})

test('the tooltip of a projectless draft says that its folder is deleted', () => {
    const tooltipStart = template.indexOf(':for="ephemeralButtonId"')
    const tooltip = template.slice(tooltipStart, template.indexOf('</AppTooltip>', tooltipStart))
    assert.match(tooltip, /\{\{ ephemeralTooltip \}\}/)
    const start = script.indexOf('const ephemeralTooltip = computed(')
    assert.ok(start >= 0, 'missing ephemeralTooltip')
    const body = norm(script.slice(start, script.indexOf('\n})', start)))
    assert.match(body, /if \(isProjectless\.value\) return session\.value\?\.ephemeral \? t\('composer\.ephemeral\.projectlessEnabledTooltip'\) : t\('composer\.ephemeral\.projectlessStartTooltip'\)/)
    assert.match(body, /return session\.value\?\.ephemeral \? t\('composer\.ephemeral\.enabledTooltip'\) : t\('composer\.ephemeral\.startTooltip'\)/)
})

test('the explainer of a projectless draft says that its folder is deleted', () => {
    const start = template.indexOf('ref="ephemeralDialogRef"')
    const dialog = template.slice(start, template.indexOf('</wa-dialog>', start))
    assert.match(dialog, /<p v-if="isProjectless">\{\{ \$t\('composer\.ephemeral\.projectlessFolderHint'\) \}\}<\/p>/)
    // The shared paragraphs stay for every draft.
    for (const key of ['transcriptHint', 'localStorageHint', 'integrationsHint']) {
        assert.match(dialog, new RegExp(`<p>\\{\\{ \\$t\\('composer\\.ephemeral\\.${key}'\\) \\}\\}</p>`), key)
    }
})
