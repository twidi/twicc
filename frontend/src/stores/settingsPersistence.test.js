// settings.js uses extensionless imports, so Node tests scan its source.
// Guard: every persisted setting must be written to localStorage by
// collectAllSyncedSettings(). A setting missing there is silently reset on
// reload (it happened with notifPeerSound / notifPeerBrowser).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./settings.js', import.meta.url), 'utf8')

function blockBetween(startMarker, endMarker) {
    const start = source.indexOf(startMarker)
    assert.notEqual(start, -1, `marker not found: ${startMarker}`)
    const end = source.indexOf(endMarker, start)
    assert.notEqual(end, -1, `marker not found: ${endMarker}`)
    return source.slice(start, end)
}

const schemaKeys = [...blockBetween('export const SETTINGS_SCHEMA = {', '\n}\n')
    .matchAll(/^    ([A-Za-z][A-Za-z0-9]*):/gm)].map(m => m[1])
const collectBlock = blockBetween('const dict = {', '        for (const provider of getRegisteredProviders())')
const collectedKeys = new Set([...collectBlock.matchAll(/^            ([A-Za-z][A-Za-z0-9]*):/gm)].map(m => m[1]))

test('the scan finds the schema and the collected settings', () => {
    assert.ok(schemaKeys.length > 50)
    assert.ok(collectedKeys.has('notifUserTurnBrowser'))
})

// Backend-owned settings, deliberately absent from localStorage: the backend
// (bootstrap or settings.json) is their only source of truth.
const NOT_PERSISTED_LOCALLY = new Set(['disabledProviders', 'notifyOnExtraUsageStart'])

test('every schema setting is persisted by collectAllSyncedSettings()', () => {
    const missing = schemaKeys.filter(key => !collectedKeys.has(key) && !NOT_PERSISTED_LOCALLY.has(key))
    assert.deepEqual(missing, [])
})

test('anchored chat scrolling defaults to on independently of the old saved default', () => {
    assert.match(source, /^    anchoredChatScroll: true,$/m)
    assert.ok(!schemaKeys.includes('anchorSentMessage'), 'ignore the old opt-in on upgrade')
    assert.ok(!collectedKeys.has('anchorSentMessage'), 'remove the old key on rewrite')
    assert.match(collectBlock, /anchoredChatScroll: store\.anchoredChatScroll,/, 'persist the new choice')
})

test('per-device peer notification settings persist locally without server sync', async () => {
    const { SYNCED_SETTINGS_KEYS } = await import('../constants.js')
    for (const key of ['notifPeerSound', 'notifPeerBrowser']) {
        assert.ok(collectedKeys.has(key), `${key} must be persisted`)
        assert.equal(SYNCED_SETTINGS_KEYS.has(key), false, `${key} must stay per-device`)
    }
})

test('the retired ephemeral explainer flag leaves the schema and its stored copy is dropped', async () => {
    const { SYNCED_SETTINGS_KEYS } = await import('../constants.js')
    assert.equal(SYNCED_SETTINGS_KEYS.has('ephemeralExplainerSeen'), false, 'no longer synced')
    assert.ok(!schemaKeys.includes('ephemeralExplainerSeen'), 'ignored when loaded from localStorage')
    assert.ok(!collectedKeys.has('ephemeralExplainerSeen'), 'removed from localStorage on rewrite')
    assert.doesNotMatch(source, /ephemeralExplainerSeen|EphemeralExplainerSeen/, 'no reader, validator or action left')
    // The existing mechanism: a stored key that no setting collects any more
    // marks localStorage dirty, so it is rewritten without that key at load.
    assert.match(source, /parsedKeys\.some\(key => !expectedKeys\.has\(key\)\)/)
})

test('the retired hybrid mode settings leave the schema and their stored copies are dropped', async () => {
    const { SYNCED_SETTINGS_KEYS } = await import('../constants.js')
    for (const key of ['claudeHybridExplainerSeen', 'claudeHybridDefault']) {
        assert.equal(SYNCED_SETTINGS_KEYS.has(key), false, `${key} is no longer synced`)
        assert.ok(!schemaKeys.includes(key), `${key} is ignored when loaded from localStorage`)
        assert.ok(!collectedKeys.has(key), `${key} is removed from localStorage on rewrite`)
    }
    assert.doesNotMatch(source, /claudeHybrid|ClaudeHybrid/, 'no reader, validator, action or bootstrap flag left')
    // The existing mechanism: a stored key that no setting collects any more
    // marks localStorage dirty, so it is rewritten without that key at load.
    assert.match(source, /parsedKeys\.some\(key => !expectedKeys\.has\(key\)\)/)
})
