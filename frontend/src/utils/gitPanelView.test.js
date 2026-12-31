import test from 'node:test'
import assert from 'node:assert/strict'

import { GIT_PANEL_VIEW, gitPanelView } from './gitPanelView.js'

const base = { started: true, loading: false, error: null, routeIssue: false, hasCommits: true }

test('a repository with commits shows the panel content', () => {
    assert.equal(gitPanelView(base), GIT_PANEL_VIEW.CONTENT)
})

test('a repository with no commit yet still shows the panel content', () => {
    // The uncommitted changes exist without any commit: same panel.
    assert.equal(gitPanelView({ ...base, hasCommits: false }), GIT_PANEL_VIEW.CONTENT)
})

test('a route issue without commits shows only the issue', () => {
    assert.equal(gitPanelView({ ...base, hasCommits: false, routeIssue: true }), GIT_PANEL_VIEW.ROUTE_ISSUE)
    assert.equal(gitPanelView({ ...base, routeIssue: true }), GIT_PANEL_VIEW.CONTENT)
})

test('loading and error win, and nothing shows before the first activation', () => {
    assert.equal(gitPanelView({ ...base, loading: true }), GIT_PANEL_VIEW.LOADING)
    assert.equal(gitPanelView({ ...base, error: 'x' }), GIT_PANEL_VIEW.ERROR)
    assert.equal(gitPanelView({ ...base, started: false }), GIT_PANEL_VIEW.NONE)
})
