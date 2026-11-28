// Cost resolution for the Orchestration tab's agent tree, shared by the tree
// nodes and the toolbar total so both always agree.
//
// Two sources, in order: the agent's own ``Session`` row when it is loaded in
// the store (live, refreshed by ``session_updated`` and the statistics
// payload), else the ``metrics`` block carried by the ``/subagents/`` snapshot
// — a historical agent has no row.
//
// Two costs per agent: its own (``self_cost`` / ``selfCost``: its own items
// only) and its subtree (``total_cost`` / ``totalCost``). A launcher's total
// already includes every agent it launched, at every depth (the statistics
// compute accumulates descendants into each launcher), so the children are
// never added on top of it.
//
// ``dataStore`` is passed in rather than imported, to keep this module free of
// Pinia cycles (it is imported from components).

function readCost(dataStore, agentId, metrics, rowKey, metricsKey) {
    const row = dataStore?.getSession?.(agentId)
    if (row?.[rowKey] != null) return Number(row[rowKey])
    return metrics?.[metricsKey] != null ? Number(metrics[metricsKey]) : null
}

/** Own cost of one agent (its own items only), or null when no source knows it. */
export function agentOwnCost(dataStore, agentId, metrics) {
    return readCost(dataStore, agentId, metrics, 'self_cost', 'selfCost')
}

/**
 * Cost of a ``buildAgentTree`` node and everything it launched: its total.
 *
 * The total already covers the whole subtree. Only an agent no source gives a
 * total for falls back to the sum of its children's subtree costs. A subtree
 * no source knows anything about stays null rather than reading as a free run.
 */
export function agentSubtreeCost(dataStore, node) {
    const total = readCost(dataStore, node.id, node.entry?.metrics, 'total_cost', 'totalCost')
    if (total != null) return total
    let sum = null
    for (const child of node.children ?? []) {
        const childTotal = agentSubtreeCost(dataStore, child)
        if (childTotal != null) sum = (sum ?? 0) + childTotal
    }
    return sum
}

/** Sum of a whole forest (the root's children), for the toolbar total: each agent counted once. */
export function agentForestCost(dataStore, nodes) {
    let total = null
    for (const node of nodes ?? []) {
        const subtotal = agentSubtreeCost(dataStore, node)
        if (subtotal != null) total = (total ?? 0) + subtotal
    }
    return total
}

/**
 * Toolbar total of a root's agents view: the root row's ``subagents_cost``
 * when known — the backend's exact subtree sum of the root's agents, each
 * counted once. ``buildAgentTree`` anchors an agent whose owner chain does not
 * reach the root on the root itself, while an ancestor's total already includes
 * it: the forest sum would count it twice. The forest sum is the fallback only
 * when the root row gives no value (row not loaded, or no cost yet).
 */
export function agentToolbarCost(dataStore, rootId, nodes) {
    const row = dataStore?.getSession?.(rootId)
    if (row?.subagents_cost != null) return Number(row.subagents_cost)
    return agentForestCost(dataStore, nodes)
}
