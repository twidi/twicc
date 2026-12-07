// The projectless project is, for the user, the group of the sessions without a
// project. It has one name everywhere, "Projectless sessions" (getProjectDisplayName
// in stores/data.js), and the singular "Projectless session" where the user
// creates one. These tests match the SFC sources (scalar assertions only).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { computed } from 'vue'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
const catalog = (locale) => JSON.parse(read(`../../i18n/locales/${locale}.json`))

test('the catalogs hold the two names in every locale, and no short name', () => {
    const expected = {
        en: ['Projectless sessions', 'Projectless session'],
        fr: ['Sessions hors projet', 'Session hors projet'],
    }
    for (const [locale, [sessions, session]] of Object.entries(expected)) {
        const messages = catalog(locale)
        assert.equal(messages['project.projectless.sessions'], sessions)
        assert.equal(messages['project.projectless.session'], session)
    }
    for (const locale of ['en', 'fr', 'de', 'es', 'pt-BR']) {
        const messages = catalog(locale)
        assert.equal(messages['project.projectless.name'], undefined, locale)
        for (const key of ['project.projectless.sessions', 'project.projectless.session',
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

    const list = read('../home/modules/ProjectsModule.vue')
    assert.doesNotMatch(list, /projectless/i)

    const module = read('../home/modules/ProjectlessModule.vue')
    // No block title outside the tile: the tile names the group itself.
    assert.doesNotMatch(module, /HomeModuleHeader|HelpIconButton|\$t\(/)
    assert.match(read('../home/HomeProjectTile.vue'), /<ProjectBadge :project-id="projectId" :trust="false" class="home-tile-name" \/>/)
    assert.match(module, /<HomeProjectTile v-if="projectlessProject" :project-id="projectlessProject\.id" @select="handleSelect" \/>/)
})

test('the home block shows only once the projectless project holds a session', () => {
    const section = read('../home/modules/ProjectlessModule.vue')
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

test('a badge always reads the display name: no group variant', () => {
    const badge = read('./ProjectBadge.vue')
    assert.match(badge, /return store\.getProjectDisplayName\(props\.projectId\)\n\}\)/)
    assert.doesNotMatch(badge, /getProjectGroupName|\bgroup: \{/)
})

test('no place asks for a separate group name', () => {
    for (const path of ['./ProjectCard.vue', './ProjectDetailHeader.vue', './ProjectDetailNavList.vue',
        './ProjectSelectOptions.vue', '../../views/ProjectView.vue', '../sidebar/BulkArchiveConfirmDialog.vue',
        '../home/HomeProjectTile.vue', '../../stores/timelineSpeech.js', '../../stores/data.js',
        '../session/detail/SessionHeader.vue', '../session/list/SessionListItem.vue']) {
        const source = read(path)
        assert.doesNotMatch(source, /getProjectGroupName|<ProjectBadge [^>]*\bgroup\b/, path)
    }
    const options = read('./ProjectSelectOptions.vue')
    assert.equal(options.match(/store\.getProjectDisplayName\(PROJECTLESS_PROJECT_ID\)/g)?.length, 2)
})

test('the New session menu creates a "Projectless session"', () => {
    const picker = read('./NewSessionProjectPicker.vue')
    assert.match(picker, /<ProjectMark :icon-url="PROJECTLESS_ICON_SRC" \/>\s*\{\{ \$t\('project\.projectless\.session'\) \}\}/)
    assert.doesNotMatch(picker, /project\.projectless\.name/)
})
