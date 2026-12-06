// Source contract: the palette offers the projectless project through explicit
// rows only, never through the project lists, and hides the project-only
// commands on it. `initStaticCommands` cannot run without the stores, so these
// tests match the source text (like staticCommands.displayToggles.test.js).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const source = readFileSync(new URL('./staticCommands.js', import.meta.url), 'utf8')

function commandBlock(id) {
    const start = source.indexOf(`id: '${id}'`)
    assert.notEqual(start, -1, `${id} is missing`)
    return source.slice(start, source.indexOf('\n        },', start))
}

/** The `when` guard of a command: from `when:` to the next command property. */
function whenGuard(id) {
    const block = commandBlock(id)
    const start = block.indexOf('when:')
    assert.notEqual(start, -1, `${id} has no when guard`)
    const end = block.slice(start + 1).search(/\n {12}(?:action|items|target|toggled):/)
    return end === -1 ? block.slice(start) : block.slice(start, start + 1 + end)
}

function functionBody(name) {
    const start = source.search(new RegExp(`\\n    (?:async )?function ${name}\\(`))
    assert.notEqual(start, -1, `${name} is missing`)
    return source.slice(start, source.indexOf('\n    }', start))
}

test('the helpers come from utils/projectLists.js', () => {
    assert.match(source, /import \{[^}]*\bpaletteProjects\b[^}]*\bsessionTargetProjects\b[^}]*\} from '\.\.\/utils\/projectLists(?:\.js)?'/)
})

test('pickerEntries lists the projects through paletteProjects', () => {
    assert.match(functionBody('pickerEntries'), /paletteProjects\(data\.getProjects\)/)
})

test('the archive pickers read the projects through paletteProjects', () => {
    for (const id of ['ui.archive-project-pick', 'ui.unarchive-project-pick']) {
        const block = commandBlock(id)
        assert.doesNotMatch(block.replace(/paletteProjects\(data\.getProjects\)/g, ''), /data\.getProjects/, id)
        assert.match(block, /paletteProjects\(data\.getProjects\)/, id)
    }
})

test('nav.project and create.session-in add one explicit projectless row', () => {
    for (const id of ['nav.project', 'create.session-in']) {
        assert.match(commandBlock(id), /projectlessPickerEntry\(/, id)
    }
    assert.match(functionBody('projectlessPickerEntry'), /PROJECTLESS_PROJECT_ID/)
})

test('the projectless row names the group to go to it, one session to create one', () => {
    // nav.project goes to the group page: "Projectless sessions".
    assert.match(commandBlock('nav.project'), /activityMap,\s*'project\.projectless\.sessions',\s*\)/)
    // create.session-in creates one session: "Projectless session".
    assert.match(commandBlock('create.session-in'),
        /projectlessPickerEntry\(createIn\(PROJECTLESS_PROJECT_ID\), activityMap, 'project\.projectless\.session'\)/)
    assert.match(functionBody('projectlessPickerEntry'), /label: i18n\.global\.t\(labelKey\)/)
})

test('create.session-projectless creates a projectless draft from anywhere', () => {
    const block = commandBlock('create.session-projectless')
    assert.match(block, /labelKey: 'navigation\.commands\.newProjectlessSession'/)
    assert.match(block, /category: 'creation'/)
    assert.match(block, /action: \(\) => createSessionIn\(PROJECTLESS_PROJECT_ID\)/)
    // Always available: no route-project condition.
    assert.doesNotMatch(block, /when:/)
    // No keyboard shortcut.
    assert.doesNotMatch(block, /shortcut/i)
    // The same creation path as create.session-in: trust gate, draft, route in the current frame.
    const create = functionBody('createSessionIn')
    assert.match(create, /const gate = await ensureProjectTrust\(projectId\)\s*if \(!gate\) return/)
    assert.match(create, /data\.createDraftSession\(projectId, gate\.state\)/)
    assert.match(create, /router\.push\(sessionRouteLocation\(\{ id: sessionId, project_id: projectId \}, route\)\)/)
    assert.match(commandBlock('create.session-in'), /const createIn = projectId => \(\) => createSessionIn\(projectId\)/)
})

test('the session creation pickers use sessionTargetProjects', () => {
    assert.match(commandBlock('create.session-in'), /sessionTargetProjects\(pickerEntries\(\)\)/)
    const worktree = commandBlock('create.session-in-new-worktree')
    assert.equal(worktree.match(/sessionTargetProjects\(pickerEntries\(\)\)/g)?.length, 2)
})

test('create.session is hidden when the route project is not a session target', () => {
    assert.match(whenGuard('create.session'), /data\.isSessionTargetProject\(/)
})

test('the current-project edit and archive commands are hidden on the projectless project', () => {
    for (const id of ['ui.edit-project', 'ui.archive-project', 'ui.unarchive-project']) {
        assert.match(whenGuard(id), /isProjectlessProjectId\(routeProjectId\(\)\)/, id)
    }
})

test('the files, git and terminal tabs are hidden on the projectless project page', () => {
    for (const id of ['nav.project-tab.files', 'nav.project-tab.terminal']) {
        assert.match(whenGuard(id), /isProjectlessProjectId\(routeProjectId\(\)\)/, id)
    }
    // The git guard reads the route project once, into `projectId`.
    assert.match(whenGuard('nav.project-tab.git'), /const projectId = routeProjectId\(\)[^]*isProjectlessProjectId\(projectId\)/)
    for (const id of ['nav.project-tab.timeline', 'nav.project-tab.stats']) {
        assert.doesNotMatch(whenGuard(id), /isProjectlessProjectId/, id)
    }
})
