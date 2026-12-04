const PLACEMENT_FIELDS = ['sidebar_parent_id', 'sidebar_tree_root', 'tree_detached', 'tree_placement_revision']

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
