// settings.js uses extensionless imports, so Node tests scan its source.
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

test('the schema defaults disabledShortcuts to an empty list', () => {
    assert.match(blockBetween('export const SETTINGS_SCHEMA = {', '\n}\n'), /^ {4}disabledShortcuts: \[\],?$/m)
})

test('the validator accepts only arrays of strings', () => {
    const block = blockBetween('const SETTINGS_VALIDATORS = {', '\n}\n')
    const match = block.match(/^ {4}disabledShortcuts: (.+),?$/m)
    assert.ok(match, 'disabledShortcuts validator not found')
    const validate = new Function(`return (${match[1].replace(/,$/, '')})`)()
    assert.equal(validate([]), true)
    assert.equal(validate(['palette']), true)
    assert.equal(validate('palette'), false)
    assert.equal(validate([1]), false)
    assert.equal(validate(null), false)
})

test('the setting is persisted locally but never synced to the backend', async () => {
    assert.match(blockBetween('const dict = {', 'for (const provider of getRegisteredProviders())'), /^ {12}disabledShortcuts:/m)
    const { SYNCED_SETTINGS_KEYS } = await import('../constants.js')
    assert.equal(SYNCED_SETTINGS_KEYS.has('disabledShortcuts'), false)
})

test('setShortcutDisabled assigns a new array (the default is shared)', () => {
    const start = source.indexOf('setShortcutDisabled(')
    assert.notEqual(start, -1, 'action not found')
    const body = source.slice(start, source.indexOf('\n        },', start))
    assert.doesNotMatch(body, /\.push\(|\.splice\(/)
})
