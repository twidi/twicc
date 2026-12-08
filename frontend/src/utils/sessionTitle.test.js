import test from 'node:test'
import { localUiMessage, resolveUiMessage } from '../i18n/uiMessages.js'
import assert from 'node:assert/strict'
import { createAppI18n } from '../i18n/index.js'
import { readFileSync } from 'node:fs'
import { reactive, watch, nextTick } from 'vue'
import { getSessionCutoffMs } from './sessions.js'
import { jsonValuesEqual } from './jsonValuesEqual.js'
import { recordedCostsFor, rowCosts } from './statisticsCosts.js'
import { noteRowRead, rowReadPredatesRemoval } from './rootRowsReread.js'
import { mergeSidebarPlacement } from './sidebarPlacement.js'

const title = await import('./sessionTitle.js').catch(() => ({}))
const enabled = { titleAutoApply: true, titleGenerationEnabled: true }
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const view = read('../views/SessionView.vue')
const dialog = read('../components/session/detail/SessionRenameDialog.vue')
const data = read('../stores/data.js')

test('shows the automatic hint only for automatic titles without a pending user title', () => {
    for (const [session, expected] of [
        [{ title_origin: 'auto' }, true],
        [{ title_origin: 'auto', has_pending_title: true }, false],
        [{ title_origin: 'user' }, false],
        [{ title_origin: '' }, false],
        [null, false],
    ]) {
        assert.equal(title.showAutomaticTitleHint?.(session), expected)
    }
})

test('builds a trimmed title PATCH without filtering unchanged text', () => {
    assert.deepEqual(title.buildSessionTitlePatch?.(' Current '), { title: 'Current' })
    assert.deepEqual(title.buildSessionTitlePatch?.('Current'), { title: 'Current' })
})

const draftTitle = read('../composables/draftTitleRequest.js')

// The draft is not passed: the handler reads only the settings.
function runNeedsTitle(_session, settings = enabled) {
    const calls = []
    const start = draftTitle.indexOf('export function handleDraftNeedsTitle(')
    const code = draftTitle.slice(start, draftTitle.indexOf('\n// ', start)).replace('export function', 'function')
    new Function('useSettingsStore', 'openDialog',
        `${code}; handleDraftNeedsTitle(() => openDialog({ showHint: true }))`)(
        () => ({ isTitleAutoApply: settings.titleAutoApply, isTitleGenerationEnabled: settings.titleGenerationEnabled }),
        options => calls.push(['dialog', options]),
    )
    return calls
}

test('real sessions and regular drafts leave automatic title generation to the backend', () => {
    assert.deepEqual(runNeedsTitle({ draft: false }), [])
    assert.deepEqual(runNeedsTitle({ draft: true }), [])
    assert.doesNotMatch(draftTitle, /requestTitleSuggestion/)
    // The session page and the home composer share this handler.
    assert.match(view, /handleDraftNeedsTitle\(\(\) => sessionHeaderRef\.value\?\.openRenameDialog\(\{ showHint: true \}\)\)/)
})

test('a draft opens the rename dialog with automatic titles off and returns with them on', () => {
    for (const setting of ['titleAutoApply', 'titleGenerationEnabled']) {
        assert.deepEqual(runNeedsTitle({ draft: true }, { ...enabled, [setting]: false }), [
            ['dialog', { showHint: true }],
        ])
    }
    // The backend titles the session once it exists: nothing to do in the browser.
    assert.deepEqual(runNeedsTitle({ draft: true }, enabled), [])
})

test('either disabled setting keeps the contextual rename dialog', () => {
    for (const setting of ['titleAutoApply', 'titleGenerationEnabled']) {
        assert.deepEqual(runNeedsTitle({ draft: false }, { ...enabled, [setting]: false }), [
            ['dialog', { showHint: true }],
        ])
    }
})

async function saveTitle(session, input) {
    const calls = []
    const code = dialog.slice(dialog.indexOf('async function handleSave()'), dialog.indexOf('// Expose methods'))
    const localTitle = { value: input }
    const errorMessage = { value: '' }
    await new Function('props', 'localTitle', 'isSaving', 'errorMessage', 'store', 'emit', 'close',
        'buildSessionTitlePatch', 'localUiMessage', `${code}; return handleSave()`)(
        { session }, localTitle, { value: false }, errorMessage,
        {
            renameSession: async (...args) => calls.push(['rename', ...args]),
            updateSession: value => calls.push(['local', value]),
            setDraftTitle: (...args) => calls.push(['draft', ...args]),
        },
        name => calls.push([name]), () => calls.push(['close']), title.buildSessionTitlePatch, localUiMessage,
    )
    return { calls, error: resolveUiMessage(errorMessage.value) }
}

test('real Save validates the unchanged automatic title through renameSession', async () => {
    assert.deepEqual(await saveTitle({ id: 's', project_id: 'p', title: 'Current', title_origin: 'auto' }, ' Current '), {
        calls: [['rename', 'p', 's', 'Current'], ['saved'], ['close']], error: '',
    })
    assert.match(dialog, /buildSessionTitlePatch\(/)
})

test('draft Save persists only locally', async () => {
    const session = { id: 's', draft: true }
    assert.deepEqual(await saveTitle(session, ' Local '), {
        calls: [['local', { ...session, title: 'Local' }], ['draft', 's', 'Local'], ['saved'], ['close']], error: '',
    })
})

test('invalid title inputs never save', async () => {
    assert.deepEqual(await saveTitle({ id: 's' }, ' '), { calls: [], error: 'Title cannot be empty' })
    assert.deepEqual(await saveTitle({ id: 's' }, 'x'.repeat(201)), { calls: [], error: 'Title must be 200 characters or less' })
})

test('renameSession sends a real PATCH even when the current title is unchanged', async () => {
    const start = data.indexOf('        async renameSession(')
    const code = data.slice(start, data.indexOf('        /**', start))
    const updateStart = data.indexOf('        updateSession(')
    const updateCode = data.slice(updateStart, data.indexOf('        /**', updateStart))
    const requests = []
    const actions = new Function('apiFetch', 'getSessionCutoffMs', 'markAgentIdle', 'jsonValuesEqual', 'recordedCostsFor', 'rowCosts',
        'noteRowRead', 'rowReadPredatesRemoval', 'mergeSidebarPlacement', `return { ${code} ${updateCode} }`)(async (url, options) => {
        requests.push([url, options.method, JSON.parse(options.body)])
        return { ok: true, json: async () => ({ title: 'Current', title_origin: 'user' }) }
    }, getSessionCutoffMs, () => {}, jsonValuesEqual, recordedCostsFor, rowCosts, noteRowRead, rowReadPredatesRemoval, mergeSidebarPlacement)
    const store = { ...actions, sessions: { s: { title: 'Current', title_origin: 'auto' } },
        localState: { agentRunStates: {}, sessions: {} }, $patch(apply) { apply(this) },
        _hydrateSessionLayoutFromPersisted() {}, tryFinalizePendingBinding() {}, _tryLinkPeerDelivery() {}, _noteSessionEntered() {},
    }
    await store.renameSession('p', 's', 'Current')
    assert.deepEqual(requests, [['/api/projects/p/sessions/s/', 'PATCH', { title: 'Current' }]])
    assert.equal(store.sessions.s.title_origin, 'user')
})

test('server title and origin updates preserve the text typed in the dialog', async () => {
    const props = reactive({ session: { id: 's', title: 'Automatic', title_origin: 'auto' } })
    const localTitle = { value: '' }
    const start = dialog.indexOf('// Sync form values when session changes')
    const code = dialog.slice(start, dialog.indexOf('// Watch for suggestion response', start))
    let stop
    new Function('props', 'localTitle', 'watch', code)(props, localTitle, (...args) => { stop = watch(...args) })
    localTitle.value = 'Typed title'
    Object.assign(props.session, { title: 'Server title', title_origin: 'user', has_pending_title: true })
    await nextTick()
    assert.equal(localTitle.value, 'Typed title')
    stop()
})

test('dialog hint and settings label use the required automatic-title copy', () => {
    assert.match(dialog, /showAutomaticTitleHint\(props\.session\)/)
    assert.match(dialog, /v-if="[^"]*utomaticTitle[^"]*" class="context-hint"/)
    assert.match(dialog, /<p v-if="automaticTitleHint" class="context-hint">\s*\{\{ \$t\('session\.rename\.automaticHint'\) \}\}\s*<\/p>/)
    const { t } = createAppI18n().global
    assert.equal(t('session.rename.automaticHint'), 'This title is automatic. Save to validate it and stop automatic updates.')
    assert.equal(t('settings.titles.automaticTitles'), 'Title new sessions automatically')
    assert.equal(t('settings.titles.automaticUpdates'), 'Keep automatic titles up to date')
    assert.match(read('../components/app/SettingsPopover.vue'), /:checked="titleAutoUpdate"[\s\S]*?>\{\{ \$t\('settings\.titles\.automaticUpdates'\) \}\}<\/wa-switch>/)
    assert.match(read('../components/app/SettingsPopover.vue'), /:checked="titleAutoApply"[\s\S]*?>\{\{ \$t\('settings\.titles\.automaticTitles'\) \}\}<\/wa-switch>/)
    const start = dialog.indexOf('function close()')
    const close = dialog.slice(start, dialog.indexOf('/**', start))
    assert.doesNotMatch(close, /store\.|localTitle\.value\s*=/)
})
