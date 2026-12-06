// The projectless project has three names (see getProjectGroupName in stores/data.js):
// - short "Projectless" where the label is an attribute of one session;
// - long "Projectless sessions" where the label names the group of these sessions;
// - singular "Projectless session" where the user creates one.
// These tests match the SFC sources (scalar assertions only).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed } from 'vue'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
const catalog = (locale) => JSON.parse(read(`../../i18n/locales/${locale}.json`))

test('the catalogs hold the three names in every locale', () => {
    const expected = {
        en: ['Projectless', 'Projectless sessions', 'Projectless session'],
        fr: ['Hors projet', 'Sessions hors projet', 'Session hors projet'],
    }
    for (const [locale, [name, sessions, session]] of Object.entries(expected)) {
        const messages = catalog(locale)
        assert.equal(messages['project.projectless.name'], name)
        assert.equal(messages['project.projectless.sessions'], sessions)
        assert.equal(messages['project.projectless.session'], session)
    }
    for (const locale of ['de', 'es', 'pt-BR']) {
        const messages = catalog(locale)
        for (const key of ['project.projectless.name', 'project.projectless.sessions', 'project.projectless.session',
            'navigation.commands.newProjectlessSession']) {
            assert.equal(typeof messages[key], 'string', `${locale} ${key}`)
        }
    }
    assert.equal(catalog('fr')['navigation.commands.newProjectlessSession'], 'Nouvelle session hors projet')
})

test('the home shows the projectless block before the workspaces, not in the project list', () => {
    // The home is made of modules: the default (classic) home lists the projectless
    // module before the workspaces, and the workspaces before the projects.
    const official = read('../../homes/officialHomes.js')
    const classic = official.slice(official.indexOf('id: DEFAULT_HOME_ID'), official.indexOf("id: 'overview'"))
    const order = ['projectless', 'workspaces', 'projects'].map((type) => classic.indexOf(`type: '${type}'`))
    assert.ok(order.every((index) => index > 0), 'the classic home has the three modules')
    assert.deepEqual([...order].sort((a, b) => a - b), order, 'projectless, then workspaces, then projects')
    assert.match(read('../home/modules/ProjectlessModule.vue'), /<ProjectlessHomeSection @select="handleSelect" \/>/)

    const list = read('./ProjectList.vue')
    assert.doesNotMatch(list, /projectless/i)

    const section = read('./ProjectlessHomeSection.vue')
    // No block title outside the card: the card names the group itself.
    assert.doesNotMatch(section, /section-header|section-label|HelpIconButton|\$t\(/)
    assert.match(read('./ProjectCard.vue'), /<ProjectBadge :project-id="project\.id" group class="project-title" \/>/)
    assert.match(section, /<div v-if="projectlessProject">/)
    assert.match(section, /<ProjectCard :project="projectlessProject" @select="emit\('select', \$event\)" \/>/)
})

test('the home block shows only once the projectless project holds a session', () => {
    const section = read('./ProjectlessHomeSection.vue')
    const code = section.match(/const projectlessProject = computed\([^]*?\n\}\)\n/)?.[0]
    assert.ok(code)
    const store = { projectlessProject: null }
    const run = () => runInNewContext(`${code}; projectlessProject`, { computed, store }).value
    assert.equal(run(), null)
    store.projectlessProject = { id: 'projectless', sessions_count: 0 }
    assert.equal(run(), null)
    store.projectlessProject = { id: 'projectless', sessions_count: 2 }
    assert.equal(run()?.id, 'projectless')
})

test('a group badge reads the group name; any other badge the display name', () => {
    const badge = read('./ProjectBadge.vue')
    assert.match(badge, /return props\.group \? store\.getProjectGroupName\(props\.projectId\) : store\.getProjectDisplayName\(props\.projectId\)/)
})

test('the places that name the group use the long name', () => {
    const group = [
        ['./ProjectCard.vue', /<ProjectBadge :project-id="project\.id" group class="project-title" \/>/],
        ['./ProjectDetailHeader.vue', /<ProjectBadge :project-id="projectId" parent-link group class="detail-title" \/>/],
        ['./ProjectDetailHeader.vue', /return store\.getProjectGroupName\(props\.projectId\)/],
        ['./ProjectDetailNavList.vue', /<ProjectBadge :project-id="item\.id"[^>]* group /],
        ['../../views/ProjectView.vue', /class="project-selector-label"><ProjectBadge [^>]* group \/>/],
        ['../sidebar/BulkArchiveConfirmDialog.vue', /<ProjectBadge v-if="scope\.type === 'project'" :project-id="scope\.id" group \/>/],
        ['../../stores/timelineSpeech.js', /: dataStore\.getProjectGroupName\(pageId\)/],
        ['../../stores/timelineSpeech.js', /: dataStore\.getProjectGroupName\(store\.activePageId\)/],
    ]
    for (const [path, pattern] of group) assert.match(read(path), pattern, path)
    const options = read('./ProjectSelectOptions.vue')
    assert.equal(options.match(/store\.getProjectGroupName\(PROJECTLESS_PROJECT_ID\)/g)?.length, 2)
    assert.doesNotMatch(options, /getProjectDisplayName\(PROJECTLESS_PROJECT_ID\)/)
})

test('the places that show one session keep the short name', () => {
    for (const path of ['../session/detail/SessionHeader.vue', '../session/list/SessionListItem.vue',
        '../session/SessionMoveDialog.vue', '../timeline/TimelineEventRow.vue', '../app/SearchOverlay.vue',
        '../artifacts/ArtifactBookmarkList.vue', '../artifacts/ArtifactBookmarkTree.vue', '../terminal/TerminalPanel.vue']) {
        const source = read(path)
        assert.doesNotMatch(source, /getProjectGroupName|<ProjectBadge [^>]*\bgroup\b/, path)
    }
})

test('the New session menu creates a "Projectless session"', () => {
    const picker = read('./NewSessionProjectPicker.vue')
    assert.match(picker, /<ProjectMark :icon-url="PROJECTLESS_ICON_SRC" \/>\s*\{\{ \$t\('project\.projectless\.session'\) \}\}/)
    assert.doesNotMatch(picker, /project\.projectless\.name/)
})
