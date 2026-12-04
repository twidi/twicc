import { test } from 'node:test'
import assert from 'node:assert/strict'
import * as placementUtils from './sidebarPlacement.js'
import { buildSessionTree } from './sessionTree.js'

const { mergeSidebarPlacement } = placementUtils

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

test('visible ancestor differs from configured direct parent', () => {
    const ancestor = { id: 'ancestor' }
    const filtered = { id: 'filtered', spawned_by: 'ancestor' }
    const source = { id: 'source', sidebar_parent_id: 'filtered' }
    const rows = new Map([ancestor, filtered, source].map(row => [row.id, row]))
    const lookup = id => rows.get(id)
    const tree = buildSessionTree([source, ancestor], { lookup })
    assert.equal(tree.nodes.get('source').parentId, 'ancestor')
    assert.equal(placementUtils.sidebarDropEligibility(source, ancestor, lookup), 'eligible')
    assert.equal(placementUtils.sidebarDropEligibility(source, filtered, lookup), 'same_parent')
})

test('dropping on the spawner can restore an overridden placement', () => {
    const spawner = { id: 'spawner' }
    const lookup = id => id === 'spawner' ? spawner : undefined
    for (const override of [{ sidebar_parent_id: 'spawner' }, { sidebar_parent_id: 'other' },
        { sidebar_tree_root: true }, { tree_detached: true }]) {
        assert.equal(placementUtils.sidebarDropEligibility({ id: 'source', spawned_by: 'spawner', ...override },
            spawner, lookup), 'eligible')
    }
    assert.equal(placementUtils.sidebarDropEligibility({ id: 'source', spawned_by: 'spawner' }, spawner, lookup), 'same_parent')
})

test('self, descendants, and known cyclic parent chains are rejected', () => {
    const source = { id: 'source' }
    const direct = { id: 'direct', sidebar_parent_id: 'source' }
    const descendant = { id: 'descendant', spawned_by: 'direct' }
    const cyclic = { id: 'cyclic', spawned_by: 'loop' }
    const loop = { id: 'loop', sidebar_parent_id: 'cyclic' }
    const spawner = { id: 'spawner', sidebar_parent_id: 'source' }
    const rows = new Map([source, direct, descendant, cyclic, loop, spawner].map(row => [row.id, row]))
    for (const target of [source, direct, descendant, cyclic]) {
        assert.equal(placementUtils.sidebarDropEligibility(source, target, id => rows.get(id)), 'cycle')
    }
    assert.equal(placementUtils.sidebarDropEligibility({ ...source, spawned_by: 'spawner', tree_detached: true },
        spawner, id => rows.get(id)), 'cycle')
})

test('an unknown ancestor defers validation to the server', () => {
    assert.equal(placementUtils.sidebarDropEligibility(
        { id: 'source' }, { id: 'target', sidebar_parent_id: 'unloaded' }, () => undefined,
    ), 'eligible')
})

test('only visible regular sessions can be sources and targets', () => {
    const source = { id: 'source' }
    const target = { id: 'target' }
    for (const flags of [{ draft: true }, { ephemeral: true }, { hidden: true }, { parent_session_id: 'root' }]) {
        assert.equal(placementUtils.sidebarDropEligibility({ ...source, ...flags }, target, () => undefined), 'invalid')
        assert.equal(placementUtils.sidebarDropEligibility(source, { ...target, ...flags }, () => undefined), 'invalid')
    }
    assert.equal(placementUtils.sidebarDropEligibility(source, null, () => undefined), 'invalid')
    assert.equal(placementUtils.sidebarDropEligibility(null, target, () => undefined), 'invalid')
})
