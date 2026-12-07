// Settings → Projectless sessions: the intro, the help link, the synced trust
// switch, the device-local "All projects" switch, and no agent defaults. settings.js is not importable under node --test
// (extensionless imports), so its registration points are asserted on the
// source text; constants.js and the catalogs are imported for real.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { parse } from '@vue/compiler-sfc'
import { SYNCED_SETTINGS_KEYS } from '../../constants.js'
import { createAppI18n, loadLocaleMessages } from '../../i18n/index.js'

await loadLocaleMessages('fr')

const settingsSource = readFileSync(new URL('../../stores/settings.js', import.meta.url), 'utf8')
const { descriptor } = parse(readFileSync(new URL('./ProjectlessSettings.vue', import.meta.url), 'utf8'))
const template = descriptor.template.content
const script = descriptor.scriptSetup.content
const CATALOGS = ['en', 'fr', 'de', 'es', 'pt-BR']

test('projectlessInAllProjects is a device-local boolean, default true; the trust stays synced', () => {
    assert.equal(SYNCED_SETTINGS_KEYS.has('projectlessInAllProjects'), false)
    assert.ok(SYNCED_SETTINGS_KEYS.has('projectlessTrustByDefault'))
    // Local schema default (synced keys use a null placeholder).
    assert.match(settingsSource, /\n    projectlessInAllProjects: true,/)
    assert.doesNotMatch(settingsSource, /projectlessInAllProjects: null,/)
    assert.match(settingsSource, /projectlessInAllProjects: \(v\) => typeof v === 'boolean'/)
    // Persisted in localStorage like the other local list options.
    assert.match(settingsSource, /projectlessInAllProjects: store\.projectlessInAllProjects,/)
    assert.match(settingsSource, /isProjectlessInAllProjects: \(state\) => state\.projectlessInAllProjects,/)
    assert.match(settingsSource, /setProjectlessInAllProjects\(included\)/)
})

test('the section has a heading with the projectless help link, then the intro', () => {
    assert.match(template, /<div class="settings-section-heading">[\s\S]*<HelpFeatureLink help-key="projectless" :label="\$t\('help\.projectless'\)" \/>/)
    assert.ok(template.indexOf('settings-section-heading') < template.indexOf("settings.projectless.intro"))
    const en = createAppI18n('en').global
    assert.equal(en.t('help.projectless'), 'About projectless sessions')
    assert.equal(en.t('settings.sections.projectless'), 'Projectless sessions')
    assert.ok(en.t('settings.projectless.intro').startsWith('A projectless session starts without choosing a project.'))
    const fr = createAppI18n('fr').global
    assert.equal(fr.t('help.projectless'), 'À propos des sessions hors projet')
    assert.equal(fr.t('settings.sections.projectless'), 'Sessions hors projet')
    assert.ok(fr.t('settings.projectless.intro').startsWith('Une session hors projet démarre sans choisir de projet.'))
})

test('two switches: only the synced trust switch has the cloud icon, the section title has none', () => {
    assert.equal(template.match(/<wa-switch/g).length, 2)
    assert.equal(template.match(/<wa-icon name="cloud"/g).length, 1)
    assert.match(template, /trustByDefault\.label'\) \}\} <wa-icon name="cloud"/)
    assert.match(template, /<h3 class="settings-section-title">\{\{ \$t\('settings\.sections\.projectless'\) \}\}<\/h3>/)
    assert.match(script, /settingsStore\.setProjectlessTrustByDefault\(event\.target\.checked\)/)
    assert.match(script, /settingsStore\.setProjectlessInAllProjects\(event\.target\.checked\)/)
})

test('the trust hint starts with the shared trust description', () => {
    assert.match(template, /\{\{ \$t\('session\.projectless\.trustDescription'\) \}\} \{\{ \$t\('settings\.projectless\.trustByDefault\.hint'\) \}\}/)
    const en = createAppI18n('en').global
    assert.equal(en.t('session.projectless.trustDescription'), 'When you trust a session, Claude Code and Codex load the configuration found in its files (settings, hooks, MCP servers…) and every permission mode is allowed. If not, this configuration is ignored and the modes without guardrails are blocked.')
    assert.equal(en.t('settings.projectless.trustByDefault.label'), 'Trust new projectless sessions')
    const fr = createAppI18n('fr').global
    assert.equal(fr.t('settings.projectless.trustByDefault.label'), 'Faire confiance aux nouvelles sessions hors projet')
    assert.equal(fr.t('session.projectless.trustDescription'), "Quand vous faites confiance à une session, Claude Code et Codex chargent la configuration présente dans ses fichiers (paramètres, hooks, serveurs MCP…) et tous les modes d'autorisation sont permis. Sinon, cette configuration est ignorée et les modes sans garde-fou sont bloqués.")
    // Only a temporary folder follows the global setting: a running ephemeral run in a
    // new folder reads it too; an ephemeral run in an existing folder follows that folder.
    assert.equal(en.t('settings.projectless.trustByDefault.hint'), 'Applies to new sessions, and to running ephemeral sessions that work in a new folder. For an existing session, use Trust… in the session menu.')
    assert.equal(fr.t('settings.projectless.trustByDefault.hint'), "S'applique aux nouvelles sessions et aux sessions éphémères en cours dans un nouveau dossier. Pour une session existante, utilisez Confiance… dans le menu de la session.")
    assert.equal(en.t('settings.projectless.inAllProjects.label'), 'Include projectless sessions in "All projects"')
})

test('no agent defaults block', () => {
    assert.doesNotMatch(descriptor.source, /ProjectAgentDefaultsSection|agentDefaults|apiFetch/)
})

test('the projectless settings texts never speak of a folder, except the ephemeral case of the trust hint, in any catalog', async () => {
    for (const locale of CATALOGS) {
        await loadLocaleMessages(locale)
        const i18n = createAppI18n(locale).global
        const keys = ['settings.projectless.intro', 'settings.projectless.trustByDefault.label',
            'settings.projectless.trustByDefault.hint', 'settings.projectless.inAllProjects.label',
            'settings.projectless.inAllProjects.hint', 'session.projectless.trust', 'session.projectless.trustTitle',
            'session.projectless.trustSwitch', 'session.projectless.trustDescription',
            'session.projectless.trustLoadFailed', 'session.projectless.trustSaveFailed']
        for (const key of keys) {
            assert.ok(i18n.te(key, locale), `${locale}: ${key}`)
            if (key === 'settings.projectless.trustByDefault.hint') {
                // The trust hint names the new folder of an ephemeral run on purpose: the
                // global setting decides the trust of that temporary folder. Only there:
                // one folder word, after the ephemeral word.
                const text = i18n.t(key)
                const folders = [...text.matchAll(/folder|dossier|ordner|carpeta|pasta/gi)]
                assert.equal(folders.length, 1, `${locale}: ${key}`)
                const ephemeral = text.search(/ephemeral|éphémère|flüchtig|efímer|efêmer/i)
                assert.ok(ephemeral >= 0 && ephemeral < folders[0].index, `${locale}: ${key}`)
            } else {
                assert.doesNotMatch(i18n.t(key), /folder|dossier|ordner|carpeta|pasta/i, `${locale}: ${key}`)
            }
            // Trust vocabulary, never a verb meaning "approve".
            assert.doesNotMatch(i18n.t(key), /approv|approu|aprob|aprova|genehmig/i, `${locale}: ${key}`)
        }
        assert.equal(i18n.te('settings.projectless.agentDefaults.title', locale), false)
        assert.equal(i18n.te('session.projectless.folderTrustSessions', locale), false)
        for (const removed of ['session.projectless.noFolderYet', 'session.move.copy.from', 'project.projectless.pathPrefixTooltip']) {
            assert.equal(i18n.te(removed, locale), false, `${locale}: ${removed}`)
        }
    }
})
