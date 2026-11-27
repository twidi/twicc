import test from 'node:test'
import assert from 'node:assert/strict'

import { buildSessionPickerRows, selectedRowSession } from './sessionPickerRows.js'
import { isReplyTargetPickerEligible } from './peerReplyTarget.js'

const NOW_MS = Date.UTC(2026, 10, 22, 12, 0, 0)
const HOUR = 3600
const DAY = 24 * HOUR
const nowS = NOW_MS / 1000
const labels = { pinned: 'Pinned', active: 'Active' }

function session(id, overrides = {}) {
    return {
        id,
        title: id,
        project_id: 'project-live',
        parent_session_id: null,
        hidden: false,
        draft: false,
        archived: false,
        pinned: false,
        mtime: nowS - HOUR,
        ...overrides,
    }
}

// Newest first, like the sidebar order this util receives.
const byMtimeDesc = (a, b) => b.mtime - a.mtime

function build(natural, overrides = {}) {
    return buildSessionPickerRows({
        blocks: { natural },
        processStates: {},
        compareSessions: byMtimeDesc,
        isRowEligible: isReplyTargetPickerEligible,
        archivedProjectIds: new Set(),
        recoveryTarget: null,
        inScope: () => true,
        textFilter: '',
        labels,
        nowMs: NOW_MS,
        ...overrides,
    })
}

test('pinned then active then date buckets', () => {
    const rows = build(
        [
            session('pinned', { pinned: true, mtime: nowS - 40 * DAY }),
            session('running'),
            session('recent', { mtime: nowS - HOUR }),
            session('old', { mtime: nowS - 4 * DAY }),
        ],
        { processStates: { running: { state: 'assistant_turn' } } },
    )
    assert.deepEqual(rows.map(row => row.sectionKey), ['n-pinned', 'n-active', 'n-recent', 'n-3d'])
    assert.equal(rows[0].separator.label, 'Pinned')
    assert.equal(rows[1].separator.label, 'Active')
    assert.ok(rows[3].separator.label)
})

test('separator on the first visible row of each section', () => {
    const rows = build([
        session('a', { pinned: true }),
        session('b', { pinned: true }),
        session('c', { mtime: nowS - 4 * DAY }),
        session('d', { mtime: nowS - 5 * DAY }),
    ])
    assert.deepEqual(rows.map(row => row.separator !== null), [true, false, true, false])

    // The filter hides the first row of the pinned section: the separator
    // moves to the first VISIBLE one.
    const filtered = build(
        [session('alpha', { pinned: true }), session('beta', { pinned: true })],
        { textFilter: 'beta' },
    )
    assert.deepEqual(filtered.map(row => row.session.id), ['beta'])
    assert.equal(filtered[0].separator.label, 'Pinned')
})

test('filter uses matchQuery', () => {
    const natural = [
        session('s1', { title: 'Refactor the picker' }),
        session('s2', { title: 'Fix the parser' }),
        session('s3', { title: null }),
    ]
    // Fuzzy subsequence by default.
    assert.deepEqual(build(natural, { textFilter: 'rfpk' }).map(row => row.session.id), ['s1'])
    // A leading quote switches to a literal substring.
    assert.deepEqual(build(natural, { textFilter: '"the p' }).map(row => row.session.id), ['s1', 's2'])
    assert.deepEqual(build(natural, { textFilter: '"rfpk' }).map(row => row.session.id), [])
    // A title-less session matches on its id; surrounding blanks are ignored.
    assert.deepEqual(build(natural, { textFilter: '  s3 ' }).map(row => row.session.id), ['s3'])
})

test('rows drop sessions the row rule rejects', () => {
    const rows = build([
        session('kept'),
        session('draft', { draft: true }),
        session('archived', { archived: true }),
        session('in-archived-project', { project_id: 'gone' }),
    ], { archivedProjectIds: new Set(['gone']) })
    assert.deepEqual(rows.map(row => row.session.id), ['kept'])

    const custom = build([session('a'), session('b')], { isRowEligible: s => s.id === 'b' })
    assert.deepEqual(custom.map(row => row.session.id), ['b'])
})

test('recovery target inserted only when in scope and eligible', () => {
    const natural = [session('newer', { mtime: nowS - HOUR }), session('older', { mtime: nowS - 5 * DAY })]
    const target = session('target', { mtime: nowS - 2 * DAY })

    const inserted = build(natural, { recoveryTarget: target })
    assert.deepEqual(inserted.map(row => row.session.id), ['newer', 'target', 'older'])

    const outOfScope = build(natural, { recoveryTarget: target, inScope: s => s.id !== 'target' })
    assert.deepEqual(outOfScope.map(row => row.session.id), ['newer', 'older'])

    const ineligible = build(natural, { recoveryTarget: { ...target, archived: true } })
    assert.deepEqual(ineligible.map(row => row.session.id), ['newer', 'older'])

    // Already among the rows: never duplicated.
    const present = build([...natural, target].sort(byMtimeDesc), { recoveryTarget: target })
    assert.deepEqual(present.map(row => row.session.id), ['newer', 'target', 'older'])
})

test('a selection hidden by the filter has no selected session', () => {
    const natural = [session('alpha'), session('beta')]
    const all = build(natural)
    assert.equal(selectedRowSession(all, 'beta'), natural[1])
    const filtered = build(natural, { textFilter: 'alpha' })
    assert.equal(selectedRowSession(filtered, 'beta'), null)
    assert.equal(selectedRowSession(filtered, null), null)
    assert.equal(selectedRowSession([], 'alpha'), null)
})

// Tree mode.
function treeOptions(sessions, overrides = {}) {
    const byId = Object.fromEntries(sessions.map(s => [s.id, s]))
    return {
        lookup: id => byId[id] ?? null,
        isUnread: () => false,
        rootKey: null,
        isExpanded: () => false,
        selectedId: null,
        ...overrides,
    }
}

test('tree mode nests a child under its parent, collapsed by default', () => {
    const natural = [
        session('parent'),
        session('child', { spawned_by: 'parent', mtime: nowS - 2 * HOUR }),
    ]
    const rows = build(natural, { tree: treeOptions(natural) })
    assert.deepEqual(rows.map(row => row.session.id), ['parent'])
    assert.equal(rows[0].treeRow.hasChildren, true)
    assert.equal(rows[0].treeRow.expanded, false)
})

test('tree mode lists the children of an expanded parent', () => {
    const natural = [
        session('parent'),
        session('child', { spawned_by: 'parent', mtime: nowS - 2 * HOUR }),
    ]
    const rows = build(natural, { tree: treeOptions(natural, { isExpanded: id => id === 'parent' }) })
    assert.deepEqual(rows.map(row => row.session.id), ['parent', 'child'])
    assert.equal(rows[1].treeRow.depth, 1)
    assert.equal(rows[1].separator, null)
})

test('tree mode expands the ancestors of the selected session', () => {
    const natural = [
        session('parent'),
        session('child', { spawned_by: 'parent', mtime: nowS - 2 * HOUR }),
    ]
    const rows = build(natural, { tree: treeOptions(natural, { selectedId: 'child' }) })
    assert.deepEqual(rows.map(row => row.session.id), ['parent', 'child'])
})

test('an active filter gives flat rows even in tree mode', () => {
    const natural = [
        session('parent'),
        session('child', { spawned_by: 'parent', mtime: nowS - 2 * HOUR }),
    ]
    const rows = build(natural, { textFilter: 'child', tree: treeOptions(natural) })
    assert.deepEqual(rows.map(row => row.session.id), ['child'])
    assert.equal(rows[0].treeRow, null)
})
