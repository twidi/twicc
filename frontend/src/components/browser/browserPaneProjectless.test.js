// The browser pane mounts no component in the test runner (Web Awesome,
// iframes): these checks read its source. Spec §4.6 of
// docs/plans/2026-12-05-projectless-sessions-design.md: saved browser URLs
// are hidden for the projectless project, not merely disabled.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./BrowserPane.vue', import.meta.url), 'utf8')

test('the save-URL control is hidden for the projectless project', () => {
    assert.match(source, /const showSaveControl = computed\(\(\) => !isProjectlessProjectId\(props\.projectId\)\)/)
    assert.match(source, /<wa-button\s+v-if="showSaveControl"\s+:id="`browser-save-\$\{instanceId\}`"/)
    assert.match(source, /<AppTooltip v-if="showSaveControl" :for="`browser-save-\$\{instanceId\}`">/)
})
