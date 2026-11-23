// settings.js uses extensionless imports, so Node tests check its registration
// points in the source. The sync key set is imported directly.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { SYNCED_SETTINGS_KEYS } from '../constants.js'

const source = readFileSync(new URL('./settings.js', import.meta.url), 'utf8')

test('approval timeout keys are synced with the backend', () => {
    assert.equal(SYNCED_SETTINGS_KEYS.has('approvalTimeoutAction'), true)
    assert.equal(SYNCED_SETTINGS_KEYS.has('approvalTimeoutSeconds'), true)
})

test('approval timeout state starts empty so the backend default applies', () => {
    assert.match(source, /approvalTimeoutAction: null,/)
    assert.match(source, /approvalTimeoutSeconds: null,/)
})

test('approval timeout validators use the shared predicates', () => {
    assert.match(source, /approvalTimeoutAction: isApprovalTimeoutAction,/)
    assert.match(source, /approvalTimeoutSeconds: isApprovalTimeoutSeconds,/)
})

test('approval timeout has getters and validated setters', () => {
    assert.match(source, /getApprovalTimeoutAction: \(state\) =>/)
    assert.match(source, /getApprovalTimeoutSeconds: \(state\) =>/)
    assert.match(source, /setApprovalTimeoutAction\(value\) \{\s*if \(SETTINGS_VALIDATORS\.approvalTimeoutAction\(value\)\) \{\s*this\.approvalTimeoutAction = value/)
    assert.match(source, /setApprovalTimeoutSeconds\(value\) \{\s*if \(SETTINGS_VALIDATORS\.approvalTimeoutSeconds\(value\)\) \{\s*this\.approvalTimeoutSeconds = value/)
})

test('approval timeout values are persisted locally', () => {
    assert.match(source, /approvalTimeoutAction: store\.approvalTimeoutAction,/)
    assert.match(source, /approvalTimeoutSeconds: store\.approvalTimeoutSeconds,/)
})
