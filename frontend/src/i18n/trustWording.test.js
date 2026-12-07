// Trust of a project or a session uses the trust vocabulary in every locale,
// never an approve verb. Approve stays for tool calls and requests only
// (docs/i18n-glossary.md, rows "approval / approve" and "trust").
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
const catalog = (locale) => JSON.parse(read(`./locales/${locale}.json`))

const APPROVE = {
    fr: /approuv|approbation/i,
    de: /genehmig|freigeb/i,
    es: /aprob/i,
    'pt-BR': /aprov(?!eit)/i,
}

const en = catalog('en')
// Keys whose English text talks about trust, plus the trust keys themselves.
const trustKeys = Object.keys(en).filter((key) => /trust/i.test(en[key]) || /(^|\.)(project\.trust|untrusted)/i.test(key))

test('the trust keys exist and include the project and session trust texts', () => {
    for (const key of ['project.trust.dialogTitle', 'project.trust.options.untrusted', 'commands.untrustedProject',
        'session.approval.untrustedMode', 'session.move.nativeTrust', 'tips.entries.projectTrust.title']) {
        assert.ok(trustKeys.includes(key), key)
    }
})

for (const [locale, approve] of Object.entries(APPROVE)) {
    test(`${locale}: trust texts never use an approve verb`, () => {
        const messages = catalog(locale)
        const offending = trustKeys.filter((key) => approve.test(messages[key] ?? ''))
        assert.deepEqual(offending, [])
        const tip = read(`../../public/tips/${locale}/project-trust.md`)
        assert.doesNotMatch(tip, approve)
    })
}

test('fr: trust uses "faire confiance", "de confiance" and "sans confiance"', () => {
    const fr = catalog('fr')
    assert.equal(fr['project.trust.accept'], 'Faire confiance')
    assert.equal(fr['project.trust.decline'], 'Ne pas faire confiance')
    assert.equal(fr['project.trust.resolved.trusted'], 'de confiance')
    assert.equal(fr['project.trust.resolved.untrusted'], 'sans confiance')
    assert.equal(fr['project.trust.untrustedLabel'], 'Projet sans confiance')
    for (const key of trustKeys) assert.doesNotMatch(fr[key] ?? '', /fiable/i, key)
})

test('trust descriptions explain the project configuration and the blocked modes, not file access', () => {
    const fileAccess = {
        en: /read, edit and run/i,
        fr: /lire, modifier et exécuter/i,
        de: /lesen, bearbeiten und ausführen/i,
        es: /leer, editar y ejecutar/i,
        'pt-BR': /ler, editar e executar/i,
    }
    for (const [locale, claim] of Object.entries(fileAccess)) {
        const messages = catalog(locale)
        for (const key of ['project.trust.description', 'session.projectless.trustDescription']) {
            assert.doesNotMatch(messages[key], claim, `${locale} ${key}`)
            assert.match(messages[key], /MCP/, `${locale} ${key}`)
        }
        // The project description names the real label of Claude's no-guardrail mode, and YOLO.
        assert.ok(messages['project.trust.description'].includes(messages['agentSettings.permission.bypass']), locale)
        assert.ok(messages['project.trust.description'].includes('YOLO'), locale)
        const help = read(`../../public/help/${locale === 'en' ? '' : `${locale}/`}projectless.md`)
        assert.doesNotMatch(help, claim, `${locale} help`)
        assert.ok(help.includes(`**${messages['agentSettings.permission.bypass']}**`), `${locale} help`)
    }
})

test('the trust dialog confirms with the trust verb, not the field label', () => {
    const dialog = read('../components/project/ProjectTrustDialog.vue')
    assert.match(dialog, /name="shield"><\/wa-icon>\s*\{\{ \$t\('project\.trust\.accept'\) \}\}/)
    assert.doesNotMatch(dialog, /project\.trust\.label/)
})

/** The body of the `### <heading>` section of a help page, up to the next heading. */
function helpSection(help, heading) {
    const start = help.indexOf(`\n### ${heading}\n`)
    assert.ok(start >= 0, `missing section ${heading}`)
    const end = help.indexOf('\n### ', start + 1)
    return help.slice(start, end < 0 ? undefined : end)
}

test('projectless help pages describe ephemeral folders', () => {
    const en = read('../../public/help/projectless.md')
    assert.ok(helpSection(en, 'Its files').includes('An ephemeral projectless session also works in a new folder.'))
    assert.ok(helpSection(en, 'Trust').includes('A change applies to new sessions, and also to a running ephemeral projectless session that works in a new folder.'))
    assert.ok(!en.includes('A change applies to new sessions only.'))
    // One mention in the files section and one in the trust section, with the word
    // of composer.ephemeral.startTooltip.
    const pages = {
        fr: { word: 'éphémère', files: 'Ses fichiers', trust: 'Confiance' },
        de: { word: 'flüchtig', files: 'Ihre Dateien', trust: 'Vertrauen' },
        es: { word: 'efímera', files: 'Sus archivos', trust: 'Confianza' },
        'pt-BR': { word: 'efêmera', files: 'Seus arquivos', trust: 'Confiança' },
    }
    for (const [locale, { word, files, trust }] of Object.entries(pages)) {
        assert.ok(catalog(locale)['composer.ephemeral.startTooltip'].toLowerCase().includes(word), `${locale} catalog`)
        const help = read(`../../public/help/${locale}/projectless.md`)
        assert.ok(helpSection(help, files).includes(word), `${locale} files section`)
        assert.ok(helpSection(help, trust).includes(word), `${locale} trust section`)
    }
})
