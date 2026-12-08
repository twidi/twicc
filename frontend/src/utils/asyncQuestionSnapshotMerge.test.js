import assert from 'node:assert/strict'
import { i18n } from '../i18n/index.js'
import { it } from 'node:test'
import { readFileSync } from 'node:fs'
import * as questions from './asyncQuestions.js'
import { createAsyncQuestionActions } from './asyncQuestionState.js'
import { createSendFailureActions } from './sendFailureActions.js'
import { updateInflightSend } from './inflightStorage.js'
import { SYNTHETIC_ITEM } from '../constants.js'

const B2 = { item_id: 'q2', status: 'ready', questions: [{ index: 0, title: 'Pick?', options: ['Yes'] }] }
const B1 = { item_id: 'q1', status: 'ready', questions: [{ index: 0, title: 'Choose?', options: ['Yes'] }] }
const R1 = { status: 'sent', request_id: 'external' }
const A1 = [{ item_id: 'q1', index: 0, kind: 'option', value: 'Yes' }]
const draftQ1 = () => ({ choices: { q1: { 0: { kind: 'option', value: 'Yes' } } }, sourceBatches: { q1: B1 }, recoveredIds: [] })
const questionSend = (extra = {}) => ({ sessionId: 's', projectId: 'p', text: 'Answers', rawText: '', sentAt: 1,
    status: 'dispatched', asyncQuestions: { revision: 1, batch_ids: ['q1'], answers: A1 }, ...extra })

/** A fake IndexedDB database over a Map: one object store, requests answer in a microtask. */
function fakeDb(records) {
    return {
        transaction(name, mode) {
            assert.equal(mode, 'readwrite')
            const tx = {}
            tx.objectStore = () => ({
                get(key) {
                    const request = {}
                    queueMicrotask(() => { request.result = structuredClone(records.get(key)); request.onsuccess?.() })
                    return request
                },
                put(value, key) { records.set(key, structuredClone(value)); return {} },
            })
            setTimeout(() => tx.oncomplete?.(), 0)
            return tx
        },
    }
}

// Run the real store actions: Node cannot load the store's extensionless browser imports.
const dataSource = readFileSync(new URL('../stores/data.js', import.meta.url), 'utf8')
function storeActions(deps, names) {
    deps = { i18n, SYNTHETIC_ITEM, ...deps }
    const source = names.map(name => {
        let start = dataSource.indexOf(`        ${name}(`)
        if (start < 0) start = dataSource.indexOf(`        async ${name}(`)
        assert.ok(start >= 0, `Missing production action ${name}`)
        let end = dataSource.indexOf('\n        /**', start)
        if (end < 0) end = dataSource.length
        return dataSource.slice(start, end)
    }).join('\n')
    return new Function(...Object.keys(deps), `return {${source}}`)(...Object.values(deps))
}

/**
 * One page: the async-question actions, the send registry and the real store actions
 * that mark and rebuild sends, over `records` (the IndexedDB in-flight store).
 */
function page(records, { fetchCalls = [], reconcileStatus = 'uncertain', loadSnapshot } = {}) {
    const inflightSends = new Map()
    const acknowledged = []
    const owner = { sessions: { s: { provider: 'codex', project_id: 'p', type: 'session' } }, processStates: {},
        localState: { asyncQuestionSnapshots: {}, asyncQuestionDrafts: {}, asyncQuestionNotices: {}, draftMessages: {},
            draftAppendSignals: {}, failedSends: {}, draftAliases: {} } }
    const fetch = async (url, options) => {
        fetchCalls.push(url)
        const body = url.endsWith('/reconcile/')
            ? { requests: Object.fromEntries(JSON.parse(options.body).request_ids.map(id => [id, reconcileStatus])), snapshot: { resolutions: {} } }
            : loadSnapshot || { revision: 1, batches: [], resolutions: {}, widget_enabled: true }
        return { ok: true, json: async () => body }
    }
    Object.assign(owner, createAsyncQuestionActions({
        fetch, recover: async () => {}, saveMessage: async () => {}, cancelDraftSave() {},
        // Same shape as the store's `pendingSends`: copies of the registry and the failed bubbles.
        pendingSends: (sessionId, store) => {
            const result = Object.fromEntries([...inflightSends].filter(([, entry]) => entry.sessionId === sessionId))
            for (const [id, entry] of Object.entries(store.localState.failedSends[sessionId] || {})) {
                result[id] = { ...entry, status: entry.code === 'send_uncertain' ? 'uncertain' : 'rejected' }
            }
            return result
        },
    }))
    const deleteInflightSend = async id => { records.delete(id) }
    Object.assign(owner, createSendFailureActions(inflightSends, { deleteInflight: deleteInflightSend }))
    owner.isEphemeralDiscarded = () => false
    owner.auditAllLoadedInflightSends = () => {}
    owner.recomputeVisualItems = () => {}
    owner._removeMidTurnMessage = () => null
    owner._followSendAnchor = () => {}
    owner._materializeFailedSendItem = send => ({ failedSend: send })
    owner.removeFailedSend = (sessionId, id) => { delete owner.localState.failedSends[sessionId]?.[id] }
    owner.getFailedSend = (sessionId, id) => owner.localState.failedSends[sessionId]?.[id]
    Object.assign(owner, storeActions({
        inflightSends, deleteInflightSend, retainsAsyncQuestionSend: questions.retainsAsyncQuestionSend,
        INFLIGHT_SEND_TTL_MS: 10, isLaunchedEphemeral: () => false, PROCESS_STATE: { STARTING: 'starting' },
        getAllInflightSends: async () => Object.fromEntries([...records].map(([id, entry]) => [id, structuredClone(entry)])),
        saveInflightSend: async (id, entry) => { records.set(id, structuredClone(entry)) },
        updateInflightSend: (id, patch) => updateInflightSend(id, patch, async () => fakeDb(records)),
    }, ['hydrateInflightSends', '_applySendFailure', 'markReconciledUncertain']))
    owner.acknowledgeInflightSend = async (sessionId, id) => { acknowledged.push(id) }
    return { owner, inflightSends, acknowledged, fetchCalls }
}

const reconciles = fetchCalls => fetchCalls.filter(url => url.endsWith('/reconcile/')).length

it('a reconcile answer as first snapshot leaves batches as an empty list', async () => {
    const { owner } = page(new Map())
    await owner.applyAsyncQuestionSnapshot('s', { resolutions: { q1: R1 } })
    assert.deepEqual(owner.localState.asyncQuestionSnapshots.s, { revision: 0, batches: [], widget_enabled: true, resolutions: { q1: R1 } })
})

it('a resolution with a lower revision is still merged', async () => {
    const { owner } = page(new Map())
    await owner.applyAsyncQuestionSnapshot('s', { revision: 9, batches: [B2], resolutions: {}, widget_enabled: true })
    await owner.applyAsyncQuestionSnapshot('s', { revision: 3, batches: [], resolutions: { q1: R1 }, widget_enabled: false })
    assert.deepEqual(owner.localState.asyncQuestionSnapshots.s, { revision: 9, batches: [B2], widget_enabled: true, resolutions: { q1: R1 } })
})

it('a reconcile answer keeps stored batches, revision and widget flag', async () => {
    const { owner } = page(new Map())
    await owner.applyAsyncQuestionSnapshot('s', { revision: 9, batches: [B2], resolutions: {}, widget_enabled: false })
    await owner.applyAsyncQuestionSnapshot('s', { resolutions: { q1: R1 } })
    assert.deepEqual(owner.localState.asyncQuestionSnapshots.s, { revision: 9, batches: [B2], widget_enabled: false, resolutions: { q1: R1 } })
})

it('a newer revision replaces batches and widget flag and keeps earlier resolutions', async () => {
    const { owner } = page(new Map())
    await owner.applyAsyncQuestionSnapshot('s', { revision: 3, batches: [B1], resolutions: { q0: R1 }, widget_enabled: true })
    await owner.applyAsyncQuestionSnapshot('s', { revision: 4, batches: [B2], resolutions: { q1: R1 }, widget_enabled: false })
    assert.deepEqual(owner.localState.asyncQuestionSnapshots.s, { revision: 4, batches: [B2], widget_enabled: false, resolutions: { q0: R1, q1: R1 } })
})

it('the draft source batches follow the merged snapshot', async () => {
    const { owner } = page(new Map())
    owner.localState.asyncQuestionDrafts.s = draftQ1()
    const changed = { ...B1, questions: [{ index: 0, title: 'Changed?', options: ['Yes'] }] }
    await owner.applyAsyncQuestionSnapshot('s', { revision: 5, batches: [changed], resolutions: {}, widget_enabled: true })
    assert.deepEqual(owner.localState.asyncQuestionDrafts.s.sourceBatches.q1, changed)
    await owner.applyAsyncQuestionSnapshot('s', { revision: 2, batches: [B1], resolutions: {}, widget_enabled: true })
    assert.deepEqual(owner.localState.asyncQuestionDrafts.s.sourceBatches.q1, changed)
})

it('load sends the ids of drafts and pending sends', async () => {
    const records = new Map([['r1', questionSend({ asyncQuestions: { revision: 1, batch_ids: ['q1', 'q2'], answers: [] } })]])
    const { owner, fetchCalls } = page(records)
    await owner.hydrateInflightSends()
    owner.localState.asyncQuestionDrafts.s = draftQ1()
    await owner.loadAsyncQuestions('p', 's')
    assert.equal(fetchCalls[0], '/api/projects/p/sessions/s/async-questions/?item_ids=q1&item_ids=q2')
})

it('load sends at most 100 item ids', async () => {
    const { owner, fetchCalls } = page(new Map())
    owner.localState.asyncQuestionDrafts.s = { ...draftQ1(), choices: Object.fromEntries(Array.from({ length: 150 }, (_, i) => [`q${i}`, {}])) }
    await owner.loadAsyncQuestions('p', 's')
    const params = new URL(fetchCalls[0], 'http://x').searchParams.getAll('item_ids')
    assert.equal(params.length, 100)
    assert.deepEqual(params.slice(0, 2), ['q0', 'q1'])
})

it('load without drafts or sends sends no item ids', async () => {
    const { owner, fetchCalls } = page(new Map())
    await owner.loadAsyncQuestions('p', 's')
    assert.equal(fetchCalls[0], '/api/projects/p/sessions/s/async-questions/')
})

it('an uncertain send is reconciled once, across page loads', async () => {
    const savedInflight = new Map()
    const fetchCalls = []
    const first = page(savedInflight, { fetchCalls })
    // A live dispatched send: in the registry and in IndexedDB.
    first.inflightSends.set('r1', questionSend())
    savedInflight.set('r1', questionSend())
    await first.owner.reconcileAsyncQuestionSends('p', 's')
    await first.owner.reconcileAsyncQuestionSends('p', 's')
    assert.equal(reconciles(fetchCalls), 1)
    assert.equal(first.inflightSends.get('r1').reconciledUncertain, true)
    assert.equal(savedInflight.get('r1').reconciledUncertain, true) // persisted
    assert.equal(savedInflight.get('r1').status, 'dispatched') // the stored snapshot kept its shape
    const reloaded = page(savedInflight, { fetchCalls }) // a new page with the stored entries
    await reloaded.owner.hydrateInflightSends()
    await reloaded.owner.reconcileAsyncQuestionSends('p', 's')
    assert.equal(reconciles(fetchCalls), 1)
})

it('a failed-bubble uncertain send keeps its mark through hydration', async () => {
    const records = new Map([['r1', questionSend()]])
    const fetchCalls = []
    const store = page(records, { fetchCalls })
    await store.owner.hydrateInflightSends() // the dispatched question send becomes an uncertain bubble
    assert.equal(store.owner.localState.failedSends.s.r1.code, 'send_uncertain')
    await store.owner.reconcileAsyncQuestionSends('p', 's')
    assert.equal(reconciles(fetchCalls), 1)
    assert.equal(store.owner.localState.failedSends.s.r1.reconciledUncertain, true)
    assert.equal(records.get('r1').reconciledUncertain, true)
    assert.ok(records.get('r1').failed) // the stored snapshot kept its shape
    assert.equal(records.get('r1').status, 'dispatched')
    const reloaded = page(records, { fetchCalls })
    await reloaded.owner.hydrateInflightSends() // rebuilds the bubble from the stored snapshot
    assert.equal(reloaded.owner.localState.failedSends.s.r1.reconciledUncertain, true)
    await reloaded.owner.reconcileAsyncQuestionSends('p', 's')
    assert.equal(reconciles(fetchCalls), 1)
})

it('the mark never resurrects a snapshot that an acknowledgement deleted', async () => {
    const records = new Map()
    await updateInflightSend('r1', { reconciledUncertain: true }, async () => fakeDb(records))
    assert.equal(records.has('r1'), false)
    records.set('r2', questionSend())
    await updateInflightSend('r2', { reconciledUncertain: true }, async () => fakeDb(records))
    assert.deepEqual(records.get('r2'), { ...questionSend(), reconciledUncertain: true })
})

it('a stuck uncertain send is acknowledged by a later also_sent resolution', async () => {
    const records = new Map([['r1', questionSend({ reconciledUncertain: true })]])
    const { owner, acknowledged } = page(records)
    await owner.hydrateInflightSends()
    await owner.applyAsyncQuestionSnapshot('s', { revision: 6, batches: [],
        resolutions: { q1: { status: 'sent', request_id: 'r0', also_sent: ['r1'] } }, widget_enabled: true })
    assert.ok(acknowledged.includes('r1'))
})

it('a stuck uncertain send is still acknowledged by a later resolution', async () => {
    const records = new Map([['r1', questionSend({ reconciledUncertain: true })]])
    const { owner, acknowledged } = page(records)
    await owner.hydrateInflightSends()
    await owner.applyAsyncQuestionSnapshot('s', { revision: 5, batches: [], resolutions: { q1: { status: 'sent', request_id: 'r1' } }, widget_enabled: true })
    assert.ok(acknowledged.includes('r1'))
})

it('a send listed in also_sent is the own send and keeps its answers', () => {
    const result = questions.reconcileSend({ choices: draftQ1(), snapshot: { resolutions: { q1: { status: 'sent', request_id: 'r0', also_sent: ['r1'] } } },
        pendingSends: new Map([['r1', { status: 'dispatched', asyncQuestions: { batch_ids: ['q1'], answers: A1 } }]]) })
    assert.ok(result.acceptedRequestIds.includes('r1'))
    assert.equal(result.recoveredText, '')
    assert.deepEqual(result.choices.choices, {})
})
