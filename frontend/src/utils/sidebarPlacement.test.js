import { test } from 'node:test'
import assert from 'node:assert/strict'
import { mergeSidebarPlacement } from './sidebarPlacement.js'

const placement = {
    sidebar_parent_id: 'a', sidebar_tree_root: false, tree_detached: false, tree_placement_revision: 4,
}

test('older row preserves placement but applies unrelated fields', () => {
    const previous = { ...placement, id: 's', title: 'Old title' }
    const older = {
        id: 's', title: 'New title', sidebar_parent_id: 'b', sidebar_tree_root: true,
        tree_detached: true, tree_placement_revision: 3,
    }
    const patch = mergeSidebarPlacement(previous, older)
    assert.deepEqual(patch, { id: 's', title: 'New title' })
    assert.deepEqual({ ...previous, ...patch }, { ...placement, id: 's', title: 'New title' })
    assert.equal(older.tree_placement_revision, 3)
})

test('revision zero is versioned and rejects an unversioned placement', () => {
    const previous = { ...placement, tree_placement_revision: 0 }
    assert.deepEqual(mergeSidebarPlacement(previous, { tree_detached: true, title: 'New title' }),
        { title: 'New title' })
    assert.deepEqual(mergeSidebarPlacement(placement, { ...previous, title: 'Revision zero' }),
        { title: 'Revision zero' })
})

test('equal and newer revisions can clear a manual parent', () => {
    for (const tree_placement_revision of [4, 5]) {
        const incoming = {
            sidebar_parent_id: null, sidebar_tree_root: true, tree_detached: false, tree_placement_revision,
        }
        assert.deepEqual(mergeSidebarPlacement(placement, incoming), incoming)
    }
})

test('rows without a prior revision accept legacy and versioned placement', () => {
    assert.deepEqual(mergeSidebarPlacement(undefined, placement), placement)
    const legacy = { tree_detached: true }
    assert.deepEqual(mergeSidebarPlacement({}, legacy), legacy)
    assert.deepEqual(mergeSidebarPlacement(legacy, placement), placement)
})
