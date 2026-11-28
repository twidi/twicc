// frontend/src/utils/statisticsCosts.js
//
// The costs pushed by `statistics_updated`, recorded per session with the time
// they were applied (design 2026-11-28-statistics-refresh-traffic, §4.2, §4.3).
//
// An HTTP read whose request started before a payload, and whose response lands
// after it, can carry older costs. `recordedCostsFor` gives the payload values
// back for such a response, so the caller writes them instead.
//
// No view reads these records: a plain module-level `Map`, not reactive state.
// One entry per session at most, so no expiry. No store import (pure module).

const recordedCosts = new Map()

/**
 * Record the costs of a `statistics_updated` payload, for every row (a session
 * in the store or not). The values keep the payload rule: 0 stays 0, null
 * stays null.
 * @param {Array<{id: string, self_cost: ?number, subagents_cost: ?number, total_cost: ?number}>} rows
 * @param {number} [now] - `performance.now()` time of the record.
 */
export function recordStatisticsCosts(rows, now = performance.now()) {
    for (const row of rows || []) {
        if (!row?.id) continue
        recordedCosts.set(row.id, {
            at: now,
            self_cost: row.self_cost ?? null,
            subagents_cost: row.subagents_cost ?? null,
            total_cost: row.total_cost ?? null,
        })
    }
}

/**
 * The recorded costs of a session when they were recorded after the request
 * started, else null.
 *
 * A tie counts as "after": browsers coarsen `performance.now()`, so equal times
 * do not tell the order. Keeping the payload is the safe side: the next payload
 * corrects a payload value written over a newer read, while nothing corrects an
 * older read kept over a payload.
 * @param {string} sessionId
 * @param {number} requestStartedAt - `performance.now()` time taken just before the request.
 * @returns {?{self_cost: ?number, subagents_cost: ?number, total_cost: ?number}}
 */
export function recordedCostsFor(sessionId, requestStartedAt) {
    const entry = recordedCosts.get(sessionId)
    if (!entry || entry.at < requestStartedAt) return null
    return { self_cost: entry.self_cost, subagents_cost: entry.subagents_cost, total_cost: entry.total_cost }
}

/**
 * The three cost fields of a session row, with the `serialize_session` rule
 * (`x ? x : null`: 0 shown as null).
 * @param {{self_cost: ?number, subagents_cost: ?number, total_cost: ?number}} values
 * @returns {{self_cost: ?number, subagents_cost: ?number, total_cost: ?number}}
 */
export function rowCosts(values) {
    return {
        self_cost: values.self_cost ? values.self_cost : null,
        subagents_cost: values.subagents_cost ? values.subagents_cost : null,
        total_cost: values.total_cost ? values.total_cost : null,
    }
}

/**
 * The three cost metrics of an agent snapshot entry, with the snapshot rule
 * (0 stays 0, null stays null).
 * @param {{self_cost: ?number, subagents_cost: ?number, total_cost: ?number}} values
 * @returns {{selfCost: ?number, subagentsCost: ?number, totalCost: ?number}}
 */
export function metricsCosts(values) {
    return {
        selfCost: values.self_cost ?? null,
        subagentsCost: values.subagents_cost ?? null,
        totalCost: values.total_cost ?? null,
    }
}

/** Forget every record (tests). */
export function resetStatisticsCosts() {
    recordedCosts.clear()
}
