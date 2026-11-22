import { test } from 'node:test'
import assert from 'node:assert/strict'
import { nextTick, ref, watch } from 'vue'
import { useAndroidShareFlow } from './useAndroidShareFlow.js'
import { HANDLED_SHARES_KEY, isShareHandled, shareAcceptToken } from '../utils/androidShare.js'
import { formatSharedTextBlock } from '../utils/sharedTextBlock.js'
import { localUiError } from '../i18n/uiMessages.js'

const ID_A = 'aaaaaaaa-0000-4000-8000-000000000001'
const ID_B = 'bbbbbbbb-0000-4000-8000-000000000002'

function memoryStorage(initial = {}) {
    const values = new Map(Object.entries(initial))
    return {
        getItem: key => values.has(key) ? values.get(key) : null,
        setItem: (key, value) => { values.set(key, String(value)) },
    }
}

function deferred() {
    let resolve, reject
    const promise = new Promise((res, rej) => { resolve = res; reject = rej })
    return { promise, resolve, reject }
}

/** A stand-in for the hidden `<input type="file">`: `click()` only records the call. */
function fakeInput() {
    const listeners = {}
    return {
        value: 'stale',
        accept: '',
        files: [],
        clicks: 0,
        addEventListener(type, listener) { (listeners[type] ??= []).push(listener) },
        click() { this.clicks += 1 },
        fire(type, files) {
            if (files !== undefined) this.files = files
            for (const listener of listeners[type] ?? []) listener({ type, target: this })
        },
    }
}

function file(name) {
    return { name }
}

function shareOf(id, { files = [{ name: 'a.png', size: 10 }], hasText = false } = {}) {
    return { id, files, hasText }
}

const settle = () => new Promise(resolve => setTimeout(resolve, 0))

function setup({
    share = shareOf(ID_A),
    ready = true,
    storage = memoryStorage(),
    texts = {},
    sessions = { s1: { id: 's1', project_id: 'p1' } },
    trust = { state: true },
    provider = 'claude',
    attach = null,
    completeFailures = 0,
    completeHold = null,
    previews = null,
    previewTiming = undefined,
} = {}) {
    // Fake object URLs: `blob:test/<n>`, in creation order.
    const created = []
    const revoked = []
    const objectUrls = {
        create(blob) {
            created.push(blob)
            return `blob:test/${created.length}`
        },
        revoke(url) { revoked.push(url) },
    }
    const log = []
    const shareRef = ref(share)
    const readyRef = ref(ready)
    const client = {
        async request(command, args) {
            log.push([command, args.shareId, command === 'share.complete' ? isShareHandled(storage, args.shareId) : undefined])
            if (command === 'share.text') {
                const answer = texts[args.shareId]
                if (answer instanceof Error) throw answer
                if (answer?.promise) return { text: await answer.promise }
                return { text: answer ?? '' }
            }
            if (command === 'share.preview') {
                log.push(['preview', args.shareId, args.index])
                const answer = previews ? previews(args.shareId, args.index) : { status: 'none' }
                if (answer instanceof Error) throw answer
                return answer?.promise ? await answer.promise : answer
            }
            if (command === 'share.complete' && completeHold) await completeHold.promise
            if (command === 'share.complete' && completeFailures > 0) {
                completeFailures -= 1
                throw new Error('bridge timeout')
            }
            return null
        },
    }
    let draftCount = 0
    const store = {
        getSession: id => sessions[id] || null,
        createDraftSession(projectId, state, chosen) {
            const id = `draft-${++draftCount}`
            log.push(['createDraft', projectId, state, chosen])
            return id
        },
        deleteDraftSession(id, options) { log.push(['deleteDraft', id, options]) },
        async releaseAttachments(refs) { log.push(['release', refs]) },
        async appendDraftMessage(id, text) { log.push(['append', id, text]) },
    }
    let attachCount = 0
    async function attachFile(sessionId, picked) {
        log.push(['attach', sessionId, picked.name])
        if (attach) return attach(sessionId, picked)
        attachCount += 1
        return { record: { bucket: `bucket-${sessionId}`, id: `rec-${attachCount}`, name: picked.name } }
    }
    const flow = useAndroidShareFlow({
        share: shareRef,
        ready: readyRef,
        client,
        storage,
        attachFile,
        store,
        ensureTrust: async (projectId) => {
            log.push(['trust', projectId])
            return trust?.promise ? trust.promise : trust
        },
        providerFor: projectId => { log.push(['provider', projectId]); return provider },
        navigate: target => log.push(['navigate', target]),
        previewTiming,
        objectUrls,
    })
    const input = fakeInput()
    flow.bindInput(input)
    const commands = name => log.filter(entry => entry[0] === name)
    return { flow, shareRef, readyRef, storage, input, log, commands, created, revoked }
}

async function openOnSession(options) {
    const ctx = setup(options)
    await settle()
    ctx.flow.target.sessionId = 's1'
    return ctx
}

test('opens only when the app is ready', async () => {
    const { flow, readyRef, shareRef, commands } = setup({ ready: false, share: shareOf(ID_A, { hasText: true }), texts: { [ID_A]: 'hi' } })
    assert.equal(flow.open.value, false)
    assert.equal(commands('share.text').length, 0, 'the text loads on open only')
    readyRef.value = true
    await nextTick()
    assert.equal(flow.open.value, true)
    await settle()
    assert.equal(flow.text.value, 'hi')
    shareRef.value = null
    await nextTick()
    assert.equal(flow.open.value, false)
    assert.equal(commands('share.cancel').length, 0)
})

test('pending handled id is completed, not reopened', async () => {
    const storage = memoryStorage({ [HANDLED_SHARES_KEY]: JSON.stringify([ID_A]) })
    const { flow, commands } = setup({ storage, share: shareOf(ID_A, { hasText: true }) })
    await settle()
    assert.equal(flow.open.value, false)
    assert.deepEqual(commands('share.complete').map(entry => entry[1]), [ID_A])
    assert.equal(commands('share.text').length, 0)
})

test('click is synchronous', async () => {
    const { flow, input } = await openOnSession()
    flow.confirm(input)
    assert.equal(input.clicks, 1)
    assert.equal(input.value, '')
    assert.equal(input.accept, shareAcceptToken(ID_A))
    assert.equal(flow.phase.value, 'files')
})

test('existing session attaches every file then completes', async () => {
    const { flow, input, log, storage } = await openOnSession({
        share: shareOf(ID_A, { files: [{ name: 'a.png', size: 1 }, { name: 'b.pdf', size: 2 }] }),
    })
    flow.confirm(input)
    input.fire('change', [file('a.png'), file('b.pdf')])
    assert.equal(flow.phase.value, 'attaching')
    await settle()
    assert.deepEqual(log.filter(entry => entry[0] !== 'share.text'), [
        ['attach', 's1', 'a.png'],
        ['attach', 's1', 'b.pdf'],
        ['share.complete', ID_A, true],
        ['navigate', { id: 's1', project_id: 'p1' }],
    ])
    assert.equal(isShareHandled(storage, ID_A), true)
    assert.equal(flow.open.value, false)
    assert.equal(flow.phase.value, 'idle')
    assert.equal(flow.error.value, null)
})

test('cancel event ends the attempt and keeps the dialog', async () => {
    const { flow, input, commands } = await openOnSession()
    flow.confirm(input)
    input.fire('cancel')
    await settle()
    assert.equal(flow.error.value?.key, 'android.shareDialog.errors.noFiles')
    assert.equal(flow.phase.value, 'idle')
    assert.equal(flow.open.value, true)
    assert.equal(commands('share.cancel').length, 0)
    assert.equal(commands('attach').length, 0)

    // An empty list is the same failure; a new confirm clears the old error.
    flow.confirm(input)
    assert.equal(flow.error.value, null)
    assert.equal(input.clicks, 2)
    input.fire('change', [])
    await settle()
    assert.equal(flow.error.value?.key, 'android.shareDialog.errors.noFiles')
    assert.equal(flow.phase.value, 'idle')
    assert.equal(commands('share.complete').length, 0)
})

test('trust back out drops the files', async () => {
    const { flow, input, log, commands } = setup({ trust: false })
    await settle()
    flow.mode.value = 'new'
    flow.target.projectId = 'p2'
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    assert.deepEqual(log, [['provider', 'p2'], ['trust', 'p2']])
    assert.equal(commands('createDraft').length, 0)
    assert.equal(flow.error.value, null)
    assert.equal(flow.phase.value, 'idle')
    assert.equal(flow.open.value, true)
})

function failSecond() {
    let count = 0
    return (sessionId, picked) => {
        count += 1
        return count === 2
            ? { error: new Error('disk full') }
            : { record: { bucket: 'staging', id: `rec-${picked.name}`, extra: true } }
    }
}

test('one failed file rolls back the attempt', async (t) => {
    const twoFiles = shareOf(ID_A, { files: [{ name: 'a', size: 1 }, { name: 'b', size: 1 }, { name: 'c', size: 1 }] })
    const files = [file('a'), file('b'), file('c')]

    await t.test('existing session releases the added records only', async () => {
        const { flow, input, log, storage, commands } = await openOnSession({ share: twoFiles, attach: failSecond() })
        flow.confirm(input)
        input.fire('change', files)
        await settle()
        assert.deepEqual(log.slice(-3), [
            ['attach', 's1', 'a'],
            ['attach', 's1', 'b'],
            ['release', [{ bucket: 'staging', id: 'rec-a' }]],
        ])
        assert.equal(commands('deleteDraft').length, 0)
        assert.equal(commands('share.complete').length, 0)
        assert.equal(commands('navigate').length, 0)
        assert.equal(isShareHandled(storage, ID_A), false)
        assert.equal(flow.error.value?.key, 'android.shareDialog.errors.attachFailed')
        assert.equal(flow.phase.value, 'idle')
        assert.equal(flow.open.value, true)
    })

    await t.test('a new draft is dropped whole', async () => {
        const { flow, input, log, commands } = setup({ share: twoFiles, attach: failSecond(), trust: { state: null } })
        await settle()
        flow.mode.value = 'new'
        flow.target.projectId = 'p2'
        flow.confirm(input)
        input.fire('change', files)
        await settle()
        assert.deepEqual(log.slice(-6), [
            ['provider', 'p2'],
            ['trust', 'p2'],
            ['createDraft', 'p2', null, 'claude'],
            ['attach', 'draft-1', 'a'],
            ['attach', 'draft-1', 'b'],
            ['deleteDraft', 'draft-1', { releaseAttachments: true }],
        ])
        assert.equal(commands('release').length, 0)
        assert.equal(commands('share.complete').length, 0)
        assert.equal(flow.error.value?.key, 'android.shareDialog.errors.attachFailed')
        assert.equal(flow.open.value, true)
    })

    await t.test('a picked draft is never deleted', async () => {
        const sessions = { d1: { id: 'd1', project_id: 'p3', draft: true } }
        const { flow, input, log, commands } = setup({ share: twoFiles, attach: failSecond(), sessions })
        await settle()
        flow.target.sessionId = 'd1'
        flow.confirm(input)
        input.fire('change', files)
        await settle()
        assert.deepEqual(log.at(-1), ['release', [{ bucket: 'staging', id: 'rec-a' }]])
        assert.equal(commands('deleteDraft').length, 0)
        assert.equal(flow.error.value?.key, 'android.shareDialog.errors.attachFailed')
    })

    await t.test('a thrown attach rolls back too', async () => {
        const { flow, input, commands } = await openOnSession({
            share: twoFiles,
            attach: (sessionId, picked) => {
                if (picked.name === 'b') throw new Error('boom')
                return { record: { bucket: 'staging', id: 'rec-a' } }
            },
        })
        flow.confirm(input)
        input.fire('change', files)
        await settle()
        assert.deepEqual(commands('release'), [['release', [{ bucket: 'staging', id: 'rec-a' }]]])
        assert.equal(flow.error.value?.key, 'android.shareDialog.errors.attachFailed')
        assert.equal(flow.phase.value, 'idle')
    })
})

test('text only skips the input', async () => {
    const { flow, input, log } = await openOnSession({
        share: shareOf(ID_A, { files: [], hasText: true }),
        texts: { [ID_A]: 'just text' },
    })
    assert.equal(flow.textLoaded.value, true)
    flow.confirm(input)
    assert.equal(input.clicks, 0)
    assert.equal(input.value, 'stale')
    assert.equal(flow.phase.value, 'attaching')
    await settle()
    assert.deepEqual(log.slice(1), [
        ['append', 's1', formatSharedTextBlock('just text')],
        ['share.complete', ID_A, true],
        ['navigate', { id: 's1', project_id: 'p1' }],
    ])
    assert.equal(flow.open.value, false)
})

test('a stray input event during a text-only attempt is ignored', async () => {
    const { flow, input, commands } = await openOnSession({
        share: shareOf(ID_A, { files: [], hasText: true }),
        texts: { [ID_A]: 'just text' },
    })
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    input.fire('cancel')
    await settle()
    assert.equal(commands('attach').length, 0)
    assert.equal(flow.error.value, null)
    assert.deepEqual(commands('share.complete').map(entry => entry[1]), [ID_A])
})

test('text is appended as a shared text block', async () => {
    const { flow, input, log, commands } = await openOnSession({
        share: shareOf(ID_A, { hasText: true }),
        texts: { [ID_A]: 'Title\nhttps://example.com' },
    })
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    assert.deepEqual(log.slice(1, 3), [
        ['attach', 's1', 'a.png'],
        ['append', 's1', formatSharedTextBlock('Title\nhttps://example.com')],
    ])
    assert.equal(commands('share.complete').length, 1)

    // Without inline text, nothing is appended (never an empty box).
    const other = await openOnSession()
    other.flow.confirm(other.input)
    other.input.fire('change', [file('a.png')])
    await settle()
    assert.equal(other.commands('append').length, 0)
    assert.equal(other.commands('share.complete').length, 1)
})

test('text load failure shows its message', async () => {
    const failure = localUiError('android.share.errors.unknownShare')
    const { flow, input, commands } = await openOnSession({
        share: shareOf(ID_A, { hasText: true }),
        texts: { [ID_A]: failure },
    })
    assert.deepEqual(flow.textError.value, failure.uiMessage)
    assert.equal(flow.textLoaded.value, false)
    assert.equal(flow.canAttach.value, false)
    flow.confirm(input)
    assert.equal(input.clicks, 0, 'Attach stays disabled')
    flow.cancel()
    assert.deepEqual(commands('share.cancel').map(entry => entry[1]), [ID_A])
    assert.equal(flow.open.value, false)
})

test('a plain text load failure keeps its text', async () => {
    const { flow } = await openOnSession({
        share: shareOf(ID_A, { hasText: true }),
        texts: { [ID_A]: new Error('Native said no.') },
    })
    assert.equal(flow.textError.value, 'Native said no.')
    assert.equal(flow.canAttach.value, false)
})

test('a text load failure then a retry that succeeds enables Attach', async () => {
    const texts = { [ID_A]: new Error('bridge timeout') }
    const { flow, input, commands } = await openOnSession({ share: shareOf(ID_A, { hasText: true }), texts })
    assert.equal(flow.textError.value, 'bridge timeout')
    assert.equal(flow.canAttach.value, false)
    const held = deferred()
    texts[ID_A] = held
    flow.retryText()
    assert.equal(flow.textError.value, null, 'the retry clears the error while it loads')
    flow.retryText()
    assert.equal(commands('share.text').length, 2, 'a retry in flight is not sent twice')
    held.resolve('shared text')
    await settle()
    assert.equal(flow.text.value, 'shared text')
    assert.equal(flow.textError.value, null)
    assert.equal(flow.canAttach.value, true)
    flow.retryText()
    assert.equal(commands('share.text').length, 2, 'a loaded text is not asked again')
    flow.confirm(input)
    assert.equal(input.clicks, 1)
})

test('a text load failure is retried on the next look at the same share', async () => {
    const texts = { [ID_A]: new Error('bridge timeout') }
    const { flow, shareRef, readyRef, commands } = await openOnSession({ share: shareOf(ID_A, { hasText: true }), texts })
    assert.equal(commands('share.text').length, 1)
    shareRef.value = shareOf(ID_A, { hasText: true })
    await settle()
    assert.equal(commands('share.text').length, 2, 'a same-id re-emit retries')
    assert.equal(flow.textError.value, 'bridge timeout')
    readyRef.value = false
    await settle()
    texts[ID_A] = 'shared text'
    readyRef.value = true
    await settle()
    assert.equal(commands('share.text').length, 3, 'a ready toggle retries')
    assert.equal(flow.textError.value, null)
    assert.equal(flow.canAttach.value, true)
    assert.equal(flow.target.sessionId, 's1', 'a retry keeps the target')
    shareRef.value = shareOf(ID_A, { hasText: true })
    await settle()
    assert.equal(commands('share.text').length, 3, 'a loaded text is not asked again')
})

test('a failed text load of a cancelled share is not retried', async () => {
    const texts = { [ID_A]: new Error('bridge timeout') }
    const { flow, shareRef, commands } = await openOnSession({ share: shareOf(ID_A, { hasText: true }), texts })
    flow.cancel()
    shareRef.value = shareOf(ID_A, { hasText: true })
    await settle()
    flow.retryText()
    assert.equal(commands('share.text').length, 1)
    assert.equal(flow.open.value, false)
})

test('handled id is written before complete', async () => {
    const { flow, input, commands } = await openOnSession()
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    assert.deepEqual(commands('share.complete'), [['share.complete', ID_A, true]])
})

test('new share during attempt', async () => {
    const { flow, input, shareRef, log, commands } = await openOnSession({
        share: shareOf(ID_A, { hasText: true }),
        texts: { [ID_A]: 'old text', [ID_B]: 'new text' },
    })
    flow.confirm(input)
    shareRef.value = shareOf(ID_B, { hasText: true, files: [{ name: 'new.png', size: 3 }] })
    await settle()
    assert.equal(flow.open.value, true)
    input.fire('change', [file('a.png')])
    await settle()
    assert.deepEqual(commands('append'), [['append', 's1', formatSharedTextBlock('old text')]])
    assert.deepEqual(commands('share.complete').map(entry => entry[1]), [ID_A])
    assert.equal(commands('navigate').length, 1)
    assert.equal(log.some(entry => entry[0] === 'share.cancel'), false)
    assert.equal(flow.open.value, true)
    assert.equal(flow.phase.value, 'idle')
    assert.equal(flow.text.value, 'new text')
    assert.equal(flow.canAttach.value, true)
})

test('new share during the file wait ends the attempt, then shows the new share', async () => {
    const { flow, input, shareRef, commands } = await openOnSession()
    flow.confirm(input)
    shareRef.value = shareOf(ID_B, { files: [{ name: 'new.png', size: 3 }] })
    await nextTick()
    assert.equal(flow.displayedShare.value.id, ID_A, 'the attempt keeps its own share displayed')
    // The native side answers the old token with null: a `cancel` event.
    input.fire('cancel')
    await settle()
    assert.equal(flow.displayedShare.value.id, ID_B)
    assert.equal(flow.error.value?.key, 'android.shareDialog.errors.previousShareFailed',
        'the old share is not lost without a word')
    assert.equal(flow.phase.value, 'idle')
    assert.equal(flow.open.value, true)
    assert.equal(commands('share.complete').length, 0)
    flow.confirm(input)
    assert.equal(input.accept, shareAcceptToken(ID_B))
    assert.equal(flow.error.value, null, 'a new attempt clears it')
})

test('a previous-share failure stays until a new attempt or a close', async () => {
    const ID_C = 'cccccccc-0000-4000-8000-000000000003'
    const { flow, input, shareRef, commands } = await openOnSession({
        share: shareOf(ID_A, { files: [{ name: 'a', size: 1 }, { name: 'b', size: 1 }] }),
        attach: failSecond(),
    })
    flow.confirm(input)
    input.fire('change', [file('a'), file('b')])
    shareRef.value = shareOf(ID_B)
    await settle()
    assert.equal(flow.displayedShare.value.id, ID_B)
    assert.equal(flow.error.value?.key, 'android.shareDialog.errors.previousShareFailed')
    // A third share while idle keeps it.
    shareRef.value = shareOf(ID_C)
    await nextTick()
    assert.equal(flow.displayedShare.value.id, ID_C)
    assert.equal(flow.error.value?.key, 'android.shareDialog.errors.previousShareFailed')
    flow.cancel()
    assert.equal(flow.error.value, null, 'a close clears it')
    assert.deepEqual(commands('share.cancel').map(entry => entry[1]), [ID_C])
})

test('a trust back-out after a newer share arrived names the previous share', async () => {
    const trust = deferred()
    const { flow, input, shareRef, commands } = setup({ trust })
    await settle()
    flow.mode.value = 'new'
    flow.target.projectId = 'p2'
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    assert.equal(commands('trust').length, 1, 'the trust dialog is open')
    shareRef.value = shareOf(ID_B)
    await settle()
    assert.equal(flow.displayedShare.value.id, ID_A, 'the attempt keeps its share displayed')
    trust.resolve(false)
    await settle()
    assert.equal(flow.phase.value, 'idle')
    assert.equal(flow.displayedShare.value.id, ID_B)
    assert.equal(flow.error.value?.key, 'android.shareDialog.errors.previousShareFailed')
    assert.equal(commands('createDraft').length, 0)
    assert.equal(flow.open.value, true)
})

test('a success after a newer share arrived shows no error', async () => {
    const { flow, input, shareRef } = await openOnSession()
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    shareRef.value = shareOf(ID_B)
    await settle()
    assert.equal(flow.displayedShare.value.id, ID_B)
    assert.equal(flow.error.value, null)
})

test('a failure with no newer share keeps its own error', async () => {
    const { flow, input } = await openOnSession()
    flow.confirm(input)
    input.fire('cancel')
    await settle()
    assert.equal(flow.error.value?.key, 'android.shareDialog.errors.noFiles')
})

test('the displayed share stays the attempt share until the attempt ends', async () => {
    const pendingAttach = deferred()
    const { flow, input, shareRef, readyRef } = await openOnSession({
        share: shareOf(ID_A, { hasText: true }),
        texts: { [ID_A]: 'old text', [ID_B]: 'new text' },
        attach: () => pendingAttach.promise,
    })
    const shareA = flow.displayedShare.value
    assert.equal(shareA.id, ID_A)
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    shareRef.value = shareOf(ID_B, { hasText: true })
    await settle()
    assert.equal(flow.displayedShare.value, shareA)
    assert.equal(flow.text.value, 'old text')
    assert.equal(flow.phase.value, 'attaching')
    // Readiness still applies to the frozen share.
    readyRef.value = false
    await nextTick()
    assert.equal(flow.open.value, false)
    readyRef.value = true
    await nextTick()
    assert.equal(flow.open.value, true)
    assert.equal(flow.displayedShare.value, shareA)
    pendingAttach.resolve({ record: { bucket: 'staging', id: 'r1' } })
    await settle()
    assert.equal(flow.displayedShare.value.id, ID_B)
    assert.equal(flow.text.value, 'new text')
    assert.equal(flow.open.value, true)
})

test('cancel during the file wait with a newer share cancels the displayed one and opens the newer', async () => {
    const { flow, input, shareRef, commands } = await openOnSession()
    flow.confirm(input)
    shareRef.value = shareOf(ID_B)
    await nextTick()
    flow.cancel()
    assert.deepEqual(commands('share.cancel').map(entry => entry[1]), [ID_A])
    assert.equal(flow.displayedShare.value.id, ID_B)
    assert.equal(flow.open.value, true)
    assert.equal(flow.phase.value, 'idle')
    assert.equal(flow.target.sessionId, null, 'the newer share opens fresh')
})

test('new share while idle', async () => {
    const pendingText = deferred()
    const { flow, input, shareRef, commands } = await openOnSession({
        share: shareOf(ID_A, { hasText: true }),
        texts: { [ID_A]: 'old text', [ID_B]: pendingText },
    })
    assert.equal(flow.canAttach.value, true)
    flow.error.value = { type: 'local-ui-message', key: 'android.shareDialog.errors.noFiles', params: {} }
    shareRef.value = shareOf(ID_B, { files: [], hasText: true })
    await nextTick()
    assert.equal(flow.open.value, true)
    assert.equal(flow.target.sessionId, 's1', 'the target is kept')
    assert.equal(flow.text.value, '')
    assert.equal(flow.error.value, null)
    assert.equal(flow.canAttach.value, false)
    flow.confirm(input)
    assert.equal(flow.phase.value, 'idle', 'Attach is disabled until the new text is loaded')
    pendingText.resolve('new text')
    await settle()
    assert.equal(flow.canAttach.value, true)
    flow.confirm(input)
    await settle()
    assert.deepEqual(commands('append'), [['append', 's1', formatSharedTextBlock('new text')]])
    assert.deepEqual(commands('share.complete').map(entry => entry[1]), [ID_B])
})

test('a text that lands after a newer share is ignored', async () => {
    const oldText = deferred()
    const { flow, shareRef } = await openOnSession({
        share: shareOf(ID_A, { hasText: true }),
        texts: { [ID_A]: oldText, [ID_B]: 'new text' },
    })
    shareRef.value = shareOf(ID_B, { hasText: true })
    await settle()
    oldText.resolve('old text')
    await settle()
    assert.equal(flow.text.value, 'new text')
})

test('a refreshed share object with the same id changes nothing', async () => {
    const { flow, shareRef, commands } = await openOnSession({
        share: shareOf(ID_A, { hasText: true }),
        texts: { [ID_A]: 'text' },
    })
    shareRef.value = shareOf(ID_A, { hasText: true })
    await settle()
    assert.equal(commands('share.text').length, 1)
    assert.equal(flow.target.sessionId, 's1')
    assert.equal(flow.open.value, true)
})

test('cancel during the file wait closes and cancels', async () => {
    const { flow, input, commands } = await openOnSession()
    flow.confirm(input)
    assert.equal(flow.onHide().prevent, false, 'Cancel is enabled during the file wait')
    assert.deepEqual(commands('share.cancel').map(entry => entry[1]), [ID_A])
    assert.equal(flow.open.value, false)
    assert.equal(flow.phase.value, 'idle')

    const other = await openOnSession()
    other.flow.confirm(other.input)
    other.flow.cancel()
    assert.deepEqual(other.commands('share.cancel').map(entry => entry[1]), [ID_A])
    assert.equal(other.flow.open.value, false)
    assert.equal(other.flow.phase.value, 'idle')
})

test('cancel while idle sends share.cancel and closes', async () => {
    const { flow, shareRef, commands } = await openOnSession()
    flow.cancel()
    assert.deepEqual(commands('share.cancel').map(entry => entry[1]), [ID_A])
    assert.equal(flow.open.value, false)
    // The menu still reports the id until its next refresh: the dialog stays closed.
    shareRef.value = shareOf(ID_A)
    await settle()
    assert.equal(flow.open.value, false)
    assert.equal(commands('share.complete').length, 0)
})

test('a user close while idle is a cancel', async () => {
    const { flow, commands } = await openOnSession()
    assert.deepEqual(flow.onHide(), { prevent: false })
    assert.deepEqual(commands('share.cancel').map(entry => entry[1]), [ID_A])
    assert.equal(flow.open.value, false)
})

test('cancel is ignored while attaching', async () => {
    const pendingAttach = deferred()
    const { flow, input, commands } = await openOnSession({ attach: () => pendingAttach.promise })
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    assert.equal(flow.phase.value, 'attaching')
    assert.deepEqual(flow.onHide(), { prevent: true })
    flow.cancel()
    assert.equal(commands('share.cancel').length, 0)
    assert.equal(flow.open.value, true)
    pendingAttach.resolve({ record: { bucket: 'staging', id: 'r1' } })
    await settle()
    assert.deepEqual(commands('share.complete').map(entry => entry[1]), [ID_A])
})

test('a late change after cancel is ignored', async (t) => {
    await t.test('after cancel()', async () => {
        const { flow, input, commands } = await openOnSession()
        flow.confirm(input)
        flow.cancel()
        input.fire('change', [file('a.png')])
        await settle()
        assert.equal(commands('attach').length, 0)
        assert.equal(commands('share.complete').length, 0)
        assert.equal(flow.phase.value, 'idle')
        assert.equal(flow.error.value, null)
    })
    await t.test('after a user close during the file wait', async () => {
        const { flow, input, commands } = await openOnSession()
        flow.confirm(input)
        flow.onHide()
        input.fire('change', [file('a.png')])
        input.fire('cancel')
        await settle()
        assert.equal(commands('attach').length, 0)
        assert.equal(commands('share.complete').length, 0)
        assert.equal(flow.error.value, null)
    })
})

test('success with a newer share keeps the dialog open on it', async () => {
    const { flow, input, shareRef, commands } = await openOnSession({ texts: { [ID_B]: 'b' } })
    const openValues = []
    watch(flow.open, value => openValues.push(value), { flush: 'sync' })
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    shareRef.value = shareOf(ID_B, { hasText: true })
    await settle()
    assert.deepEqual(commands('share.complete').map(entry => entry[1]), [ID_A])
    assert.deepEqual(commands('navigate'), [['navigate', { id: 's1', project_id: 'p1' }]])
    assert.deepEqual(openValues, [], 'the dialog never closes')
    assert.equal(flow.open.value, true)
    assert.equal(flow.phase.value, 'idle')
    assert.equal(flow.text.value, 'b')
    assert.equal(flow.onHide().prevent, false)
    assert.deepEqual(commands('share.cancel').map(entry => entry[1]), [ID_B])
})

test('no active provider shows errors.noProvider', async () => {
    const { flow, input, commands } = setup({ provider: null })
    await settle()
    flow.mode.value = 'new'
    flow.target.projectId = 'p2'
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    assert.equal(flow.error.value?.key, 'android.shareDialog.errors.noProvider')
    assert.equal(commands('trust').length, 0)
    assert.equal(commands('createDraft').length, 0)
    assert.equal(commands('attach').length, 0)
    assert.equal(flow.phase.value, 'idle')
    assert.equal(flow.open.value, true)
})

test('connecting hides the dialog without cancelling', async () => {
    const { flow, readyRef, commands } = await openOnSession()
    readyRef.value = false
    await nextTick()
    assert.equal(flow.open.value, false)
    assert.equal(commands('share.cancel').length, 0)
    readyRef.value = true
    await nextTick()
    assert.equal(flow.open.value, true)
    assert.equal(flow.target.sessionId, 's1', 'a ready toggle keeps the target')

    const pendingAttach = deferred()
    const held = await openOnSession({ attach: () => pendingAttach.promise })
    held.flow.confirm(held.input)
    held.input.fire('change', [file('a.png')])
    await settle()
    held.readyRef.value = false
    await nextTick()
    assert.equal(held.flow.open.value, false)
    assert.equal(held.flow.phase.value, 'attaching')
    assert.deepEqual(held.flow.onHide(), { prevent: false }, 'the hide made by the flow is not prevented')
    held.readyRef.value = true
    await nextTick()
    assert.equal(held.flow.open.value, true)
    assert.equal(held.flow.phase.value, 'attaching')
    assert.deepEqual(held.flow.onHide(), { prevent: true })
    held.flow.confirm(held.input)
    assert.equal(held.input.clicks, 1)
    pendingAttach.resolve({ record: { bucket: 'staging', id: 'r1' } })
    await settle()
    assert.equal(held.flow.phase.value, 'idle')
    assert.equal(held.flow.open.value, false)
    assert.deepEqual(held.commands('share.complete').map(entry => entry[1]), [ID_A])
    assert.equal(held.commands('share.cancel').length, 0)
})

test('an attempt that ends while hidden stays closed when it succeeded', async () => {
    const pendingAttach = deferred()
    const { flow, input, readyRef, commands } = await openOnSession({ attach: () => pendingAttach.promise })
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    readyRef.value = false
    await nextTick()
    pendingAttach.resolve({ record: { bucket: 'staging', id: 'r1' } })
    await settle()
    readyRef.value = true
    await settle()
    assert.equal(flow.open.value, false)
    // Still reported pending: its complete is sent again, nothing is attached again.
    assert.deepEqual(commands('share.complete').map(entry => entry[1]), [ID_A, ID_A])
    assert.equal(commands('attach').length, 1)
})

test('a failed complete is sent again while the handled id stays pending', async () => {
    const { flow, input, readyRef, commands } = await openOnSession({ completeFailures: 1 })
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    assert.equal(flow.open.value, false)
    assert.deepEqual(commands('share.complete').map(entry => entry[1]), [ID_A])
    readyRef.value = false
    await nextTick()
    readyRef.value = true
    await settle()
    assert.deepEqual(commands('share.complete').map(entry => entry[1]), [ID_A, ID_A])
    assert.equal(flow.open.value, false)
    assert.equal(commands('attach').length, 1)
})

test('an in-flight complete is not sent twice', async () => {
    const completeHold = deferred()
    const { flow, input, readyRef, commands } = await openOnSession({ completeHold })
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    assert.equal(commands('share.complete').length, 1, 'the success does not send it twice')
    readyRef.value = false
    await nextTick()
    readyRef.value = true
    await nextTick()
    assert.equal(commands('share.complete').length, 1, 'still in flight')
    completeHold.resolve()
    await settle()
    readyRef.value = false
    await nextTick()
    readyRef.value = true
    await nextTick()
    assert.equal(commands('share.complete').length, 2, 'settled: sent again while the id stays pending')
})

test('a share attached in this page is never attached twice without storage', async (t) => {
    const throwingStorage = {
        getItem: () => null,
        setItem: () => { throw new Error('QuotaExceededError') },
    }
    for (const [name, storage] of [['storage null', null], ['setItem throws', throwingStorage]]) {
        await t.test(name, async () => {
            const completeHold = deferred()
            const { flow, input, readyRef, commands } = await openOnSession({
                storage,
                share: shareOf(ID_A, { hasText: true }),
                texts: { [ID_A]: 'text' },
                completeHold,
            })
            flow.confirm(input)
            input.fire('change', [file('a.png')])
            await settle()
            assert.equal(flow.open.value, false)
            assert.equal(flow.canAttach.value, false)
            flow.confirm(input)
            readyRef.value = false
            await nextTick()
            readyRef.value = true
            await nextTick()
            assert.equal(flow.open.value, false, 'the attached share does not reopen')
            flow.confirm(input)
            completeHold.resolve()
            await settle()
            assert.equal(commands('append').length, 1)
            assert.equal(commands('attach').length, 1)
            assert.equal(input.clicks, 1)
            // Still pending natively: its complete is sent again, nothing else.
            readyRef.value = false
            await nextTick()
            readyRef.value = true
            await settle()
            assert.equal(flow.open.value, false)
            assert.equal(commands('share.complete').length, 2)
        })
    }
})

test('a close during the file wait with a newer share leaves the flow open for the after-hide reopen', async () => {
    const { flow, input, shareRef } = await openOnSession()
    flow.confirm(input)
    shareRef.value = shareOf(ID_B)
    await nextTick()
    assert.deepEqual(flow.onHide(), { prevent: false })
    assert.equal(flow.open.value, true, 'the newer share opens in the same tick')
    assert.equal(flow.displayedShare.value.id, ID_B)
})

test('onAfterHide shows the dialog again only after its update completes', async () => {
    const { flow } = await openOnSession()
    const update = deferred()
    const dialog = { open: false, updateComplete: update.promise }
    const done = flow.onAfterHide(dialog)
    await nextTick()
    assert.equal(dialog.open, false, 'not set inside the update that closed it')
    update.resolve(true)
    await done
    assert.equal(dialog.open, true)

    flow.cancel()
    const closed = { open: false, updateComplete: Promise.resolve(true) }
    await flow.onAfterHide(closed)
    assert.equal(closed.open, false, 'a dialog the flow closed stays closed')
    await flow.onAfterHide(null)
})

test('freshOpens counts only the fresh openings', async () => {
    const { flow, readyRef, shareRef } = await openOnSession()
    assert.equal(flow.freshOpens.value, 1)
    readyRef.value = false
    await nextTick()
    readyRef.value = true
    await nextTick()
    assert.equal(flow.freshOpens.value, 1, 'a ready toggle is not a fresh opening')
    shareRef.value = shareOf(ID_B)
    await nextTick()
    assert.equal(flow.freshOpens.value, 1, 'a new share while open keeps the pickers')
    flow.cancel()
    shareRef.value = shareOf('cccccccc-0000-4000-8000-000000000003')
    await nextTick()
    assert.equal(flow.open.value, true)
    assert.equal(flow.freshOpens.value, 2)
})

test('a close made by the flow is not a cancel', async () => {
    const { flow, input, commands } = await openOnSession()
    flow.confirm(input)
    input.fire('change', [file('a.png')])
    await settle()
    assert.equal(flow.open.value, false)
    assert.deepEqual(flow.onHide(), { prevent: false })
    assert.equal(commands('share.cancel').length, 0)

    const other = await openOnSession()
    other.readyRef.value = false
    await nextTick()
    assert.deepEqual(other.flow.onHide(), { prevent: false })
    assert.equal(other.commands('share.cancel').length, 0)
    other.readyRef.value = true
    await nextTick()
    assert.equal(other.flow.open.value, true)
})

test('a fresh share after a close starts with an empty target', async () => {
    const { flow, shareRef } = await openOnSession()
    flow.mode.value = 'new'
    flow.target.projectId = 'p2'
    flow.cancel()
    shareRef.value = shareOf(ID_B)
    await nextTick()
    assert.equal(flow.open.value, true)
    assert.equal(flow.mode.value, 'existing')
    assert.deepEqual({ ...flow.target }, { sessionId: null, projectId: null })
})

test('canAttach needs a target for the chosen mode', async () => {
    const { flow } = setup()
    await settle()
    assert.equal(flow.canAttach.value, false)
    flow.target.sessionId = 's1'
    assert.equal(flow.canAttach.value, true)
    flow.mode.value = 'new'
    assert.equal(flow.canAttach.value, false)
    flow.target.projectId = 'p2'
    assert.equal(flow.canAttach.value, true)
})

// Previews (spec 6.11).

// Three bytes, 0x00 0x01 0x02: `AAEC` in base64.
const JPEG = 'data:image/jpeg;base64,AAEC'
const PNG = 'data:image/png;base64,iVBO'
const READY_JPEG = { status: 'ready', dataUrl: JPEG }
const IMAGE_SHARE_FILES = [
    { name: 'a.jpg', size: 1, mimeType: 'image/jpeg' },
    { name: 'b.pdf', size: 2, mimeType: 'application/pdf' },
    { name: 'c.png', size: 3, mimeType: 'image/png' },
]

function images(count) {
    return Array.from({ length: count }, (_, index) => ({ name: `${index}.jpg`, size: 1, mimeType: 'image/jpeg' }))
}

/** A fake clock: `delay` records the wait and moves the clock forward; a request costs `requestMs`. */
function fakeTiming() {
    const timing = { time: 0, delays: [] }
    timing.now = () => timing.time
    timing.delay = async (ms) => {
        timing.delays.push(ms)
        timing.time += ms
    }
    return timing
}

test('previews load for the image files only, one request at a time, as object URLs', async () => {
    const answers = { 0: deferred(), 2: deferred() }
    const { flow, commands, created } = setup({
        share: shareOf(ID_A, { files: IMAGE_SHARE_FILES }),
        previews: (_id, index) => answers[index],
    })
    await settle()
    assert.deepEqual(commands('preview'), [['preview', ID_A, 0]], 'the second image waits for the first answer')
    answers[0].resolve(READY_JPEG)
    await settle()
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/1' })
    assert.deepEqual(commands('preview'), [['preview', ID_A, 0], ['preview', ID_A, 2]], 'the pdf gets no request')
    answers[2].resolve({ status: 'ready', dataUrl: PNG })
    await settle()
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/1', 2: 'blob:test/2' })
    assert.equal(commands('preview').length, 2)
    // Each data URL is converted once to a Blob of its own type and bytes.
    assert.deepEqual(created.map(blob => blob.type), ['image/jpeg', 'image/png'])
    assert.deepEqual([...new Uint8Array(await created[0].arrayBuffer())], [0, 1, 2])
})

test('a share without an image file asks no preview', async () => {
    // An older APK sends no mimeType at all: the page then asks nothing.
    const { commands } = setup({ share: shareOf(ID_A, { files: [{ name: 'a.png', size: 1 }, { name: 'b.jpg', mimeType: null }] }) })
    await settle()
    assert.equal(commands('preview').length, 0)
})

test('only the first 20 image files get a preview', async () => {
    const files = [...images(10), { name: 'doc.pdf', size: 1, mimeType: 'application/pdf' }, ...images(15)]
    const { flow, commands } = setup({ share: shareOf(ID_A, { files }), previews: () => READY_JPEG })
    await settle()
    const asked = commands('preview').map(entry => entry[2])
    assert.equal(asked.length, 20)
    assert.deepEqual(asked, [...Array.from({ length: 10 }, (_, i) => i), ...Array.from({ length: 10 }, (_, i) => i + 11)])
    assert.equal(Object.keys(flow.previews.value).length, 20)
})

test('a pending preview is asked again after 300 ms', async () => {
    const timing = fakeTiming()
    let calls = 0
    const { flow, commands } = setup({
        share: shareOf(ID_A, { files: [IMAGE_SHARE_FILES[0]] }),
        previews: () => (++calls < 3 ? { status: 'pending' } : READY_JPEG),
        previewTiming: timing,
    })
    await settle()
    assert.equal(commands('preview').length, 3)
    assert.deepEqual(timing.delays, [300, 300])
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/1' })
})

test('20 s without progress ends the previews', async () => {
    const timing = fakeTiming()
    const { flow, commands } = setup({
        share: shareOf(ID_A, { files: images(3) }),
        previews: (_id, index) => (index === 1 ? { status: 'pending' } : READY_JPEG),
        previewTiming: timing,
    })
    await settle()
    await settle()
    const second = commands('preview').filter(entry => entry[2] === 1)
    // Asked at 0, 300, …, 20 100 ms after the last progress: the first pending answer at 20 s or later ends it.
    assert.equal(second.length, Math.ceil(20000 / 300) + 1)
    assert.ok(timing.delays.every(ms => ms === 300))
    assert.deepEqual(commands('preview').filter(entry => entry[2] === 2), [], 'a give-up ends the loop')
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/1' })
    assert.equal(flow.error.value, null)
})

test('each answer that is not pending restarts the 20 s', async () => {
    const timing = fakeTiming()
    // Each image is pending for 15 s, then ready: 30 s in total, never 20 s without progress.
    const readyAt = { 0: 15_000, 1: 30_000 }
    const { flow } = setup({
        share: shareOf(ID_A, { files: images(2) }),
        previews: (_id, index) => (timing.time >= readyAt[index] ? READY_JPEG : { status: 'pending' }),
        previewTiming: timing,
    })
    await settle()
    await settle()
    assert.deepEqual(Object.keys(flow.previews.value), ['0', '1'])
})

test('a none preview is not asked again', async () => {
    const { flow, commands } = setup({
        share: shareOf(ID_A, { files: [IMAGE_SHARE_FILES[0]] }),
        previews: () => ({ status: 'none' }),
    })
    await settle()
    assert.equal(commands('preview').length, 1)
    assert.deepEqual(flow.previews.value, {})
})

test('a bridge timeout skips that image and goes on', async () => {
    const { flow, commands } = setup({
        share: shareOf(ID_A, { files: IMAGE_SHARE_FILES }),
        previews: (_id, index) => (index === 0 ? localUiError('common.android.errors.unreachable') : { status: 'ready', dataUrl: PNG }),
    })
    await settle()
    assert.deepEqual(commands('preview').map(entry => entry[2]), [0, 2])
    assert.deepEqual(flow.previews.value, { 2: 'blob:test/1' })
    assert.equal(flow.error.value, null)
})

test('a bridge without share.preview or an ended share stops the previews silently', async () => {
    // A 0.5.36 APK answers actionFailed to the unknown command; a bridge without
    // the share family answers updateApp; an ended share answers unknownShare.
    for (const key of [
        'common.android.errors.actionFailed', 'android.share.errors.updateApp',
        'android.share.errors.unknownShare', 'common.android.errors.closed',
    ]) {
        const { flow, commands } = setup({
            share: shareOf(ID_A, { files: IMAGE_SHARE_FILES, hasText: true }),
            texts: { [ID_A]: 'hello' },
            previews: () => localUiError(key),
        })
        await settle()
        assert.equal(commands('preview').length, 1, `${key}: the other image is not asked`)
        assert.deepEqual(flow.previews.value, {}, key)
        assert.equal(flow.open.value, true, key)
        assert.equal(flow.error.value, null, key)
        assert.equal(flow.textError.value, null, key)
        assert.equal(flow.text.value, 'hello', key)
    }
})

test('previews belong to one share: reset and revoked on a change, late answers ignored', async () => {
    const late = deferred()
    const { flow, shareRef, commands, created, revoked } = setup({
        share: shareOf(ID_A, { files: images(2) }),
        previews: (id, index) => (id === ID_A ? (index === 0 ? READY_JPEG : late) : { status: 'ready', dataUrl: PNG }),
    })
    await settle()
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/1' })
    assert.deepEqual(commands('preview'), [['preview', ID_A, 0], ['preview', ID_A, 1]])
    shareRef.value = shareOf(ID_B, { files: [IMAGE_SHARE_FILES[0]] })
    await nextTick()
    assert.deepEqual(flow.previews.value, {})
    assert.deepEqual(revoked, ['blob:test/1'], 'the old share URLs are revoked')
    await settle()
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/2' })
    late.resolve(READY_JPEG)
    await settle()
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/2' }, 'the old share answer is dropped')
    assert.equal(created.length, 2, 'and never converted')
    assert.deepEqual(commands('preview').map(entry => entry[1]), [ID_A, ID_A, ID_B])
})

test('dispose revokes every preview and stops the requests', async () => {
    const hold = deferred()
    const { flow, commands, created, revoked } = setup({
        share: shareOf(ID_A, { files: images(3) }),
        previews: (_id, index) => (index === 0 ? READY_JPEG : hold),
    })
    await settle()
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/1' })
    flow.dispose()
    assert.deepEqual(revoked, ['blob:test/1'])
    assert.deepEqual(flow.previews.value, {})
    hold.resolve(READY_JPEG)
    await settle()
    assert.equal(created.length, 1)
    assert.equal(commands('preview').length, 2)
})

test('previews load only while the dialog is open, and resume on reopen', async () => {
    const hold = deferred()
    const { flow, readyRef, commands } = setup({
        ready: false,
        share: shareOf(ID_A, { files: IMAGE_SHARE_FILES }),
        previews: (_id, index) => (index === 0 ? hold : { status: 'ready', dataUrl: PNG }),
    })
    await settle()
    assert.equal(commands('preview').length, 0, 'no preview while hidden')
    readyRef.value = true
    await settle()
    assert.deepEqual(commands('preview'), [['preview', ID_A, 0]])
    readyRef.value = false
    await nextTick()
    hold.resolve(READY_JPEG)
    await settle()
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/1' }, 'an answer for the same share is kept')
    assert.equal(commands('preview').length, 1, 'the next image waits for the reopen')
    readyRef.value = true
    await settle()
    assert.deepEqual(commands('preview').map(entry => entry[2]), [0, 2], 'a loaded preview is not asked again')
    assert.deepEqual(flow.previews.value, { 0: 'blob:test/1', 2: 'blob:test/2' })
})
