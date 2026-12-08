// The hybrid CLI mode is removed (spec §6.4): the agent-settings popover shows no hybrid text, even
// on a former hybrid session, and Claude's permission-mode help has no hybrid branch.
// Both files import Vue or the i18n runtime, so the test scans their sources.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const popover = readFileSync(new URL('./AgentSettingsPopover.vue', import.meta.url), 'utf8')
const claudeHelpers = readFileSync(new URL('../../providers/claude_code/helpers.js', import.meta.url), 'utf8')

test('the popover has no hybrid hint and passes no isHybrid context', () => {
    assert.doesNotMatch(popover, /\bhybridHint\b/)
    assert.doesNotMatch(popover, /hybrid-settings-note/)
    assert.doesNotMatch(popover, /\bisHybrid\b/)
})

test('the Claude permission-mode help has no isHybrid branch', () => {
    assert.doesNotMatch(claudeHelpers, /\bisHybrid\b/)
    assert.doesNotMatch(claudeHelpers, /\bhybridPermission\b/)
})
