// Every text of the ephemeral projectless sessions exists in the five catalogs:
// the interface texts and the backend refusal messages
// (docs/plans/2026-12-06-projectless-ephemeral-sessions-design.md §4.5 and §4.7).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const CATALOGS = ['en', 'fr', 'de', 'es', 'pt-BR']
const catalog = (locale) => JSON.parse(readFileSync(new URL(`./locales/${locale}.json`, import.meta.url), 'utf8'))

const KEYS = [
    // Interface.
    'composer.ephemeral.projectlessStartTooltip',
    'composer.ephemeral.projectlessEnabledTooltip',
    'composer.ephemeral.projectlessFolderHint',
    'session.ephemeral.projectlessFolderNotice',
    'settings.projectless.trustByDefault.hint',
    // Backend refusals.
    'backend.sessions.ephemeral_join_unsupported',
    'backend.sessions.projectless_folder_temporary',
    'backend.sessions.ephemeral_option_unsupported',
    'backend.sessions.ephemeral_project_unregistered',
    'backend.ephemeral.unsupported_provider',
    'backend.ephemeral.permission_mode',
    'backend.ephemeral.question_widget',
]

for (const locale of CATALOGS) {
    test(`${locale}: the ephemeral projectless texts exist`, () => {
        const messages = catalog(locale)
        for (const key of KEYS) {
            assert.equal(typeof messages[key], 'string', `${locale}: ${key}`)
            assert.ok(messages[key].trim(), `${locale}: ${key}`)
        }
        // A projectless session can be ephemeral now: the old refusal is gone.
        assert.equal(Object.hasOwn(messages, 'backend.sessions.projectless_ephemeral'), false, locale)
    })
}
