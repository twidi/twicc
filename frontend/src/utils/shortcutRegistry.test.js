import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
    SHORTCUT,
    SHORTCUT_ROWS,
    buildShortcutGroups,
    commandActivationShortcutId,
    isGoPendingChord,
    isShortcutIdDisabled,
    tabShortcutId,
} from './shortcutRegistry.js'

const ctx = () => ({ t: k => k, mod: 'Ctrl', backquoteKeyLabel: '`' })
const allRows = groups => groups.flatMap(g => g.shortcuts)

test('tabShortcutId: project direct only accepts digits 1-5', () => {
    assert.equal(tabShortcutId('project', { type: 'direct', index: 6 }), null)
    assert.equal(tabShortcutId('project', { type: 'direct', index: 0 }), null)
    assert.equal(tabShortcutId('project', { type: 'direct', index: 5 }), 'projectTabsJump')
})

test('tabShortcutId: session direct accepts index 0 (digit 0)', () => {
    assert.equal(tabShortcutId('session', { type: 'direct', index: 0 }), 'sessionTabsJump')
})

test('tabShortcutId: every family x action maps to the detector map id', () => {
    const suffix = { direct: 'Jump', prev: 'Step', next: 'Step', 'last-visited': 'Last' }
    for (const family of ['session', 'project', 'terminal', 'workflow']) {
        for (const type of Object.keys(suffix)) {
            const action = type === 'direct' ? { type, index: 1 } : { type }
            assert.equal(tabShortcutId(family, action), `${family}Tabs${suffix[type]}`)
        }
    }
})

test('isGoPendingChord', () => {
    const base = { key: 'PageUp', code: 'PageUp', altKey: true, shiftKey: true, ctrlKey: false, metaKey: false }
    assert.equal(isGoPendingChord(base), true)
    assert.equal(isGoPendingChord({ ...base, key: 'x', code: 'PageDown' }), true)
    assert.equal(isGoPendingChord({ ...base, key: 'PageDown', code: '' }), true)
    assert.equal(isGoPendingChord({ ...base, ctrlKey: true }), false)
    assert.equal(isGoPendingChord({ ...base, metaKey: true }), false)
    assert.equal(isGoPendingChord({ ...base, shiftKey: false }), false)
    assert.equal(isGoPendingChord({ ...base, key: 'ArrowUp', code: 'ArrowUp' }), false)
})

test('commandActivationShortcutId and isShortcutIdDisabled', () => {
    assert.equal(commandActivationShortcutId('/'), 'commandActivation:/')
    assert.equal(isShortcutIdDisabled(['a', 'b'], 'b'), true)
    assert.equal(isShortcutIdDisabled(['a'], 'b'), false)
})

test('buildShortcutGroups: unique ids, all known, only terminalEof is not toggleable', () => {
    const rows = allRows(buildShortcutGroups(ctx()))
    const ids = rows.map(r => r.id)
    assert.equal(new Set(ids).size, ids.length)
    const known = new Set(Object.values(SHORTCUT))
    for (const id of ids) assert.ok(known.has(id), id)
    for (const r of rows) assert.equal(r.toggleable, r.id !== 'terminalEof', r.id)
    assert.equal(rows.find(r => r.id === 'terminalEof').toggleable, false)
})

test('buildShortcutGroups: group ids are the stable list', () => {
    assert.deepEqual(
        buildShortcutGroups(ctx()).map(g => g.id),
        ['global', 'sessionTabs', 'sessionChat', 'layout', 'composer', 'pending',
            'projectTabs', 'terminalTabs', 'workflowTabs', 'search', 'editor', 'terminal'],
    )
})

test('buildShortcutGroups: goPending has one description and no row is hybrid', () => {
    const rows = allRows(buildShortcutGroups(ctx()))
    assert.equal(rows.find(r => r.id === 'goPending').description, 'settings.shortcuts.goPending')
    assert.ok(!rows.some(r => r.id.includes('Hybrid')), 'no hybrid shortcut row')
    assert.ok(!Object.values(SHORTCUT).some(id => id.includes('Hybrid')), 'no hybrid shortcut id')
})

test('SHORTCUT_ROWS matches SHORTCUT: every id once, toggleable except terminalEof', () => {
    const ids = SHORTCUT_ROWS.map(r => r.id)
    assert.deepEqual([...ids].sort(), Object.values(SHORTCUT).sort())
    for (const r of SHORTCUT_ROWS) assert.equal(r.toggleable, r.id !== 'terminalEof')
})
