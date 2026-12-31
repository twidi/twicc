/**
 * Which top-level view the Git panel shows.
 *
 * The panel content (header, uncommitted changes, diffs) does not depend on
 * commits: a repository whose branch has no commit yet still has uncommitted
 * changes to show. Only the git log overlay needs commits.
 */
export const GIT_PANEL_VIEW = Object.freeze({
    NONE: 'none',
    LOADING: 'loading',
    ERROR: 'error',
    ROUTE_ISSUE: 'route-issue',
    CONTENT: 'content',
})

/**
 * @param {object} state
 * @param {boolean} state.started - the panel was activated once
 * @param {boolean} state.loading - the first git-log fetch is running
 * @param {*} state.error - the first git-log fetch failed
 * @param {boolean} state.routeIssue - the route names a root/commit/file that is not there
 * @param {boolean} state.hasCommits - the git log has at least one commit
 * @returns {string} one of GIT_PANEL_VIEW
 */
export function gitPanelView({ started, loading, error, routeIssue, hasCommits }) {
    if (loading) return GIT_PANEL_VIEW.LOADING
    if (error) return GIT_PANEL_VIEW.ERROR
    // With commits, the content shows the route issue over itself.
    if (routeIssue && !hasCommits) return GIT_PANEL_VIEW.ROUTE_ISSUE
    if (!started) return GIT_PANEL_VIEW.NONE
    return GIT_PANEL_VIEW.CONTENT
}
