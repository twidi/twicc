// The callout of a running ephemeral projectless entry adds one line: the files of
// its folder are deleted when the run ends, unless another session uses the folder
// (docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.5, scenario 59).
// SessionItemsList.vue is not mountable under node --test: source slices.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse } from '@vue/compiler-sfc'

const { descriptor } = parse(readFileSync(new URL('./SessionItemsList.vue', import.meta.url), 'utf8'))
const template = descriptor.template.content
const script = descriptor.scriptSetup.content

test('the running callout of a projectless entry says that its folder files are deleted', () => {
    const start = template.indexOf('class="ephemeral-notice"')
    assert.ok(start >= 0, 'missing ephemeral callout')
    const callout = template.slice(start, template.indexOf('</wa-callout>', start))
    // The leading space separates it from the running text: Vue drops the whitespace between the spans.
    assert.match(callout, /<span v-if="isProjectlessSession\(session\) && session\.ephemeralPhase === 'running'"> \{\{ \$t\('session\.ephemeral\.projectlessFolderNotice'\) \}\}<\/span>/)
    assert.match(script, /import \{ isProjectlessSession \} from '\.\.\/\.\.\/\.\.\/utils\/projectless\.js'/)
})
