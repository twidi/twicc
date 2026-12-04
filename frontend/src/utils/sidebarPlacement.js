import { isBlocking, treeParentId } from './sessionTree.js'

const PLACEMENT_FIELDS = ['sidebar_parent_id', 'sidebar_tree_root', 'tree_detached', 'tree_placement_revision']

/** A response from a former project can still carry a newer sidebar placement. */
export function applyNewerSidebarPlacement(current, incoming) {
    if (incoming.tree_placement_revision == null
        || incoming.tree_placement_revision <= (current.tree_placement_revision ?? -1)) return
    for (const field of PLACEMENT_FIELDS) {
        if (Object.hasOwn(incoming, field)) current[field] = incoming[field]
    }
}

export function isSidebarGroupingSession(session) {
    return !!session?.id && !isBlocking(session)
}

/**
 * Check the configured placement, including ancestors that the list filters out.
 * The server checks any parts of the graph that this client has not loaded.
 * @returns {'eligible' | 'same_parent' | 'cycle' | 'invalid'}
 */
export function sidebarDropEligibility(source, target, lookup) {
    if (!isSidebarGroupingSession(source) || !isSidebarGroupingSession(target)) return 'invalid'

    const seen = new Set([source.id])
    let current = target
    while (current) {
        if (seen.has(current.id)) return 'cycle'
        seen.add(current.id)
        const parentId = treeParentId(current)
        current = parentId ? lookup(parentId) : null
    }

    const restoresSpawner = target.id === source.spawned_by
        && (source.sidebar_parent_id != null || source.sidebar_tree_root || source.tree_detached)
    if (!restoresSpawner && treeParentId(source) === target.id) return 'same_parent'
    return 'eligible'
}

/**
 * Keep the four placement fields from the newest row when the store applies a patch.
 * The incoming row can still supply unrelated fields even when its placement is stale.
 */
export function mergeSidebarPlacement(previous, incoming) {
    const previousRevision = previous?.tree_placement_revision
    const incomingRevision = incoming.tree_placement_revision
    if (previousRevision == null || (incomingRevision != null && incomingRevision >= previousRevision)) {
        return incoming
    }

    const patch = { ...incoming }
    for (const field of PLACEMENT_FIELDS) delete patch[field]
    return patch
}
