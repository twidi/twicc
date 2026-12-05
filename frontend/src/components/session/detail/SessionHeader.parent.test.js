import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed, effectScope, nextTick, reactive, watch } from 'vue'
import { sessionRouteLocation } from '../../../utils/sessionRoute.js'
import { getSessionDisplayName } from '../../../utils/sessionTitle.js'
import { isBlocking, treeParentId } from '../../../utils/sessionTree.js'

const source = readFileSync(new URL('./SessionHeader.vue', import.meta.url), 'utf8')

test('the header follows the direct parent and loads it even outside the current project', async t => {
    const setup = source.match(/const parentSessionId = computed\([^]*?(?=\n\/\/ Annotations block)/)?.[0]
    assert.ok(setup, 'the header resolves its parent')
    const props = reactive({ sessionId: 'child', mode: 'session' })
    const rows = reactive({
        child: { id: 'child', spawned_by: 'spawner' },
        spawner: { id: 'spawner', project_id: 'p1' },
    })
    const requests = []
    let resolveParent
    const store = {
        getSession: id => rows[id],
        loadSessionById(id) {
            requests.push(id)
            return new Promise(resolve => { resolveParent = resolve })
                .then(row => { rows[id] = row })
        },
    }
    const scope = effectScope()
    t.after(() => scope.stop())
    const { parentSession, parentSessionLocation } = scope.run(() => runInNewContext(
        `${setup}\n;({ parentSession, parentSessionLocation })`, {
            computed, watch, props, store, treeParentId, isBlocking, sessionRouteLocation, getSessionDisplayName,
            session: computed(() => rows[props.sessionId]),
            route: { name: 'projects-session', params: { projectId: 'p1' }, query: { workspace: 'w' } },
            useProjectMark: () => ({}),
        },
    ))
    assert.equal(parentSession.value.id, 'spawner')
    assert.deepEqual(requests, [])

    rows.child.sidebar_parent_id = 'manual'
    rows.child.tree_detached = true
    await nextTick()
    assert.deepEqual(requests, ['manual'])
    assert.equal(parentSession.value, null)
    resolveParent({ id: 'manual', project_id: 'p2' })
    await nextTick()
    assert.equal(parentSession.value.id, 'manual')
    assert.equal(parentSessionLocation.value.params.sessionId, 'manual')
    assert.equal(parentSessionLocation.value.params.projectId, 'p2')
    assert.equal(parentSessionLocation.value.query.workspace, 'w')

    rows.manual.hidden = true
    assert.equal(parentSession.value, null)
    rows.child.sidebar_parent_id = null
    assert.equal(parentSession.value, null, 'detached sessions have no parent row')
    rows.child.tree_detached = false
    props.mode = 'subagent'
    assert.equal(parentSession.value, null, 'subagent headers do not show this link')
})

test('the parent link uses the session project mark and scrollable title in the collapsible header', () => {
    const panel = source.indexOf('<div class="session-collapsible-rows"')
    const actions = source.indexOf('<div v-if="mode === \'session\'" ref="actionsRef"')
    const markup = source.slice(panel, actions)
    assert.match(markup, /<router-link\s+v-if="parentSession"[^>]*:to="parentSessionLocation"/)
    assert.match(markup, /<ProjectMark[^>]*:icon-url="parentProjectIcon"[^>]*:color="parentProjectColor"/)
    assert.match(markup, /<wa-icon v-if="parentProject\?\.worktree_of"[^>]*name="code-branch"/)
    assert.match(markup, /<ScrollableText[^>]*:text="parentSessionTitle"/)
    assert.match(markup, /<AppTooltip[^>]*>\{\{ parentSessionTitle \}\}<\/AppTooltip>/)
})
