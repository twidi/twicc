// Drift guards for the disableable keyboard shortcuts. They scan the sources:
// a shortcut constant that no detector references, a detector that checks the
// gate after it already swallowed the event, or a Settings list that no longer
// comes from the registry, all fail here.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

import { SHORTCUT, SHORTCUT_ROWS, buildShortcutGroups } from './shortcutRegistry.js'

const SRC_DIR = fileURLToPath(new URL('..', import.meta.url))

function walk(dir) {
    const files = []
    for (const entry of readdirSync(dir, { withFileTypes: true })) {
        const path = join(dir, entry.name)
        if (entry.isDirectory()) files.push(...walk(path))
        else files.push(path)
    }
    return files
}

const sources = new Map(
    walk(SRC_DIR)
        .filter(path => /\.(js|vue)$/.test(path))
        .filter(path => !path.endsWith('.test.js') && !path.endsWith('shortcutRegistry.js'))
        .map(path => [relative(SRC_DIR, path), readFileSync(path, 'utf8')]),
)

function source(relPath) {
    const text = sources.get(relPath)
    assert.ok(text !== undefined, `source not found: ${relPath}`)
    return text
}

/** Source of the function `name`: up to the next top-level function or onMounted(. */
function functionSource(relPath, name) {
    const text = source(relPath)
    const start = text.search(new RegExp(`function ${name}\\(`))
    assert.notEqual(start, -1, `function ${name} not found in ${relPath}`)
    const rest = text.slice(start + 1)
    const end = rest.search(/\n(?:async )?function |\n\s*onMounted\(/)
    return end === -1 ? text.slice(start) : text.slice(start, start + 1 + end)
}

const ALL_TEXT = [...sources.values()]

test('the scan finds the sources', () => {
    assert.ok(sources.size > 100)
    assert.ok(sources.has('App.vue'))
})

test('every non-tab toggleable SHORTCUT constant is referenced by a detector', () => {
    for (const [name, id] of Object.entries(SHORTCUT)) {
        if (/_TABS_/.test(name) || id === SHORTCUT.TERMINAL_EOF) continue
        const re = new RegExp(`SHORTCUT\\.${name}\\b`)
        assert.ok(ALL_TEXT.some(text => re.test(text)), `SHORTCUT.${name} is not used by any source`)
    }
})

test('the 12 tab constants are gated through tabShortcutId in App.vue', () => {
    const tabNames = Object.keys(SHORTCUT).filter(name => /_TABS_/.test(name))
    assert.equal(tabNames.length, 12)
    assert.match(source('App.vue'), /tabShortcutId\(/)
})

test('every SHORTCUT.<NAME> token used in a source is a SHORTCUT key', () => {
    for (const [path, text] of sources) {
        for (const match of text.matchAll(/\bSHORTCUT\.([A-Z][A-Z0-9_]*)\b/g)) {
            assert.ok(match[1] in SHORTCUT, `${path}: SHORTCUT.${match[1]} is not a SHORTCUT key`)
        }
    }
})

test('buildShortcutGroups ids equal SHORTCUT_ROWS ids', () => {
    const groups = buildShortcutGroups({ t: k => k, mod: 'Ctrl', backquoteKeyLabel: '`', hybridEnabled: true })
    const ids = groups.flatMap(group => group.shortcuts.map(row => row.id))
    assert.equal(new Set(ids).size, ids.length, 'duplicate ids in the groups')
    assert.deepEqual([...new Set(ids)].sort(), SHORTCUT_ROWS.map(row => row.id).sort())
})

test('command activation ids come from the same helper on both sides', () => {
    assert.match(source('components/message/MessageInput.vue'), /commandActivationShortcutId\(/)
    assert.match(source('components/app/SettingsPopover.vue'), /commandActivationShortcutId\(/)
})

test('SettingsPopover no longer hardcodes the shortcut list', () => {
    assert.ok(!source('components/app/SettingsPopover.vue').includes("keys: ['Alt', 'Shift'"))
})

test('single-purpose handlers check the gate before swallowing the event', () => {
    const cases = [
        ['composables/usePendingRequestSubmitShortcut.js', 'handler', 'onShortcut('],
        ['components/session/detail/items/claude_code/PendingRequestBody.vue', 'onSubmitShortcut', 'preventDefault'],
        ['components/session/detail/items/codex/PendingRequestBody.vue', 'onSubmitShortcut', 'preventDefault'],
        ['components/message/MessageInput.vue', 'onAsyncQuestionKeydown', 'preventDefault'],
        ['components/session/detail/SessionItemsList.vue', 'handleSessionSearchKeydown', 'preventDefault'],
    ]
    for (const [path, name, effect] of cases) {
        const body = functionSource(path, name)
        const gate = body.indexOf('isShortcutEnabled(')
        const first = body.indexOf(effect)
        assert.notEqual(gate, -1, `${name} in ${path} has no gate`)
        assert.notEqual(first, -1, `${name} in ${path} has no ${effect}`)
        assert.ok(gate < first, `${name} in ${path}: gate must come before ${effect}`)
    }
})

test('every detector file calls isShortcutEnabled', () => {
    for (const path of [
        'App.vue',
        'components/message/MessageInput.vue',
        'composables/usePendingRequestSubmitShortcut.js',
        'components/session/detail/items/claude_code/PendingRequestBody.vue',
        'components/session/detail/items/codex/PendingRequestBody.vue',
        'components/session/detail/SessionItemsList.vue',
        'components/session/list/SessionSearchBar.vue',
        'composables/useTerminal.js',
    ]) {
        assert.match(source(path), /isShortcutEnabled\(/, `${path} has no isShortcutEnabled(`)
    }
})
