/**
 * Codex thread-Goal tool names: `create_goal`, `update_goal`, `get_goal`.
 *
 * Since Codex 0.176 the three tools live in the `goals` namespace. A call is
 * stored with `namespace: "goals"` and `name: "create_goal"`, and `ToolUse.vue`
 * composes the displayed name `goals__create_goal`. Older rollouts carry the
 * bare name. Both forms must select the same goal card.
 *
 * `codex/toolHelpers.js` cannot be imported under Node (extensionless
 * imports, `.vue` components), so this rule lives in this standalone module
 * and the helper delegates.
 */

export const GOAL_TOOL_NAMESPACE = 'goals'

const GOAL_TOOL_NAMES = new Set(['create_goal', 'update_goal', 'get_goal'])

/**
 * The bare goal tool name (`create_goal`, …) for a goal tool, with or without
 * its `goals__` namespace, or `null` for any other tool.
 */
export function goalToolName(name) {
    if (typeof name !== 'string') return null
    const prefix = `${GOAL_TOOL_NAMESPACE}__`
    const bare = name.startsWith(prefix) ? name.slice(prefix.length) : name
    return GOAL_TOOL_NAMES.has(bare) ? bare : null
}
