import test from 'node:test'
import assert from 'node:assert/strict'
import { artifactBaseDir, createBrokerHost, getSessionGrantsForBookmark, getSessionLinkDecisionsForBookmark } from './host.js'

// The broker host keeps module-level maps (grants, shared decisions, session
// denials): every test uses its own consentKey and documentUrl.

const PROXY = '/api/artifact-proxy/'
const fetchLog = []
let preflightHold = null
// The kind the preflight resolves (a test that changes it restores it).
let preflightKind = 'public'

globalThis.location = { origin: 'http://twicc' }
globalThis.fetch = async (url, init = {}) => {
    const response = body => ({
        status: 200, statusText: 'OK', headers: new Map(),
        json: async () => body, arrayBuffer: async () => new ArrayBuffer(0),
    })
    if (url === PROXY) {
        const body = JSON.parse(init.body)
        fetchLog.push({ proxy: body.mode, url: body.request.url })
        if (body.mode === 'preflight') {
            if (preflightHold) await preflightHold
            return response({ target: { ip: '1.2.3.4', kind: preflightKind } })
        }
        return response({ status: 200, headers: {} })
    }
    fetchLog.push({ direct: url, method: init.method, headers: init.headers })
    return response(null)
}

/** A `showPrompt` spy. Each call waits for `calls[i].resolve(decision)`. With
 * `honourAbort`, an aborted signal resolves 'dismiss' like the real binding. */
function promptSpy({ honourAbort = true } = {}) {
    const calls = []
    const showPrompt = (target, { signal } = {}) => new Promise(resolve => {
        calls.push({ target, signal, resolve })
        if (honourAbort) signal?.addEventListener('abort', () => resolve('dismiss'))
    })
    showPrompt.calls = calls
    return showPrompt
}

function makeHost({ documentUrl, consentKey, showPrompt = promptSpy(), inArtifactsRoot = true,
    bookmarkId = null, persistAllow, allowedHosts = {}, deniedHosts = {} }) {
    const denied = []
    const host = createBrokerHost({
        documentUrl, consentKey, showPrompt, inArtifactsRoot, persistAllow,
        getBookmarkId: () => bookmarkId,
        getAllowedHosts: () => allowedHosts,
        getDeniedHosts: () => deniedHosts,
        onDenied: (url, kind) => denied.push([url, kind]),
    })
    return { host, showPrompt, denied }
}

async function waitFor(condition) {
    for (let i = 0; i < 200; i++) {
        if (condition()) return
        await new Promise(resolve => setImmediate(resolve))
    }
    throw new Error('waitFor: condition never met')
}

function track(promise) {
    const state = { settled: false, value: undefined, error: undefined }
    state.promise = promise.then(
        value => { state.settled = true; state.value = value },
        error => { state.settled = true; state.error = error },
    )
    return state
}

const get = url => ({ url, method: 'GET', headers: {} })

test('a widget document uses its artifact directory', () => {
    assert.equal(artifactBaseDir('http://twicc/artifacts/4/twicc_widgets/s.html'), 'http://twicc/artifacts/4/')
    assert.equal(artifactBaseDir('http://twicc/artifacts/4/index.html'), 'http://twicc/artifacts/4/')
})

test('a widget reads the artifact files and writes data/ without a prompt', async () => {
    const { host, showPrompt } = makeHost({
        documentUrl: 'http://twicc/artifacts/4/twicc_widgets/s.html', consentKey: 'bookmark:4',
    })
    fetchLog.length = 0
    await host.proxyFetch(get('http://twicc/artifacts/4/app.js'))
    await host.proxyFetch({ url: 'http://twicc/artifacts/4/twicc_widgets/data/x.json', method: 'PUT',
        headers: { 'x-twicc-artifact-doc': '/forged' }, body_base64: btoa('{}') })
    assert.equal(showPrompt.calls.length, 0)
    assert.deepEqual(fetchLog.map(entry => entry.direct), [
        'http://twicc/artifacts/4/app.js', 'http://twicc/artifacts/4/twicc_widgets/data/x.json'])
    assert.equal(fetchLog[1].headers['x-twicc-artifact-doc'], '/artifacts/4/twicc_widgets/s.html')
})

test('hosts with the same consentKey share one decision per host', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/10/index.html', consentKey: 'bookmark:10' })
    const b = makeHost({ documentUrl: 'http://twicc/artifacts/10/twicc_widgets/b.html', consentKey: 'bookmark:10' })
    const ra = track(a.host.proxyFetch(get('https://api.example/x')))
    const rb = track(b.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1 && b.showPrompt.calls.length === 1)
    b.showPrompt.calls[0].resolve('session')
    await Promise.all([ra.promise, rb.promise])
    assert.equal(ra.error, undefined)
    assert.equal(rb.error, undefined)
    assert.equal(ra.value.status, 200)
    assert.equal(rb.value.status, 200)
    assert.equal(a.showPrompt.calls[0].signal.aborted, true)
    assert.equal(a.showPrompt.calls.length, 1)
    assert.equal(b.showPrompt.calls.length, 1)
})

test('a dismissed participant does not settle the others', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/11/index.html', consentKey: 'bookmark:11' })
    const b = makeHost({ documentUrl: 'http://twicc/artifacts/11/twicc_widgets/b.html', consentKey: 'bookmark:11' })
    const ra = track(a.host.proxyFetch(get('https://api.example/x')))
    const rb = track(b.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1 && b.showPrompt.calls.length === 1)
    a.showPrompt.calls[0].resolve('dismiss')
    await ra.promise
    assert.match(ra.error.message, /denied by user/)
    assert.equal(b.showPrompt.calls[0].signal.aborted, false)
    assert.equal(rb.settled, false)
    b.showPrompt.calls[0].resolve('session')
    await rb.promise
    assert.equal(rb.error, undefined)
    assert.equal(rb.value.status, 200)
    assert.deepEqual(a.denied, [])
    assert.deepEqual(b.denied, [])
})

test('a joiner still gets a prompt when the first prompt is never answered', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/12/index.html', consentKey: 'bookmark:12',
        showPrompt: promptSpy({ honourAbort: false }) })
    const b = makeHost({ documentUrl: 'http://twicc/artifacts/12/twicc_widgets/b.html', consentKey: 'bookmark:12' })
    const ra = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1)
    const rb = track(b.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => b.showPrompt.calls.length === 1)
    b.showPrompt.calls[0].resolve('session')
    await Promise.all([ra.promise, rb.promise])
    assert.equal(ra.error, undefined)
    assert.equal(rb.error, undefined)
    assert.equal(a.showPrompt.calls[0].signal.aborted, true)
})

test('a session grant covers every document of the bookmark', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/13/index.html', consentKey: 'bookmark:13' })
    const b = makeHost({ documentUrl: 'http://twicc/artifacts/13/twicc_widgets/b.html', consentKey: 'bookmark:13' })
    const ra = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1)
    a.showPrompt.calls[0].resolve('session')
    await ra.promise
    assert.equal(ra.error, undefined)
    const res = await b.host.proxyFetch(get('https://api.example/y'))
    assert.equal(res.status, 200)
    assert.equal(b.showPrompt.calls.length, 0)
})

test('deny is remembered for the bookmark until reload, once recorded', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/14/index.html', consentKey: 'bookmark:14' })
    const b = makeHost({ documentUrl: 'http://twicc/artifacts/14/twicc_widgets/b.html', consentKey: 'bookmark:14' })
    const ra = track(a.host.proxyFetch(get('https://api.example/x')))
    const rb = track(b.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1 && b.showPrompt.calls.length === 1)
    a.showPrompt.calls[0].resolve('deny')
    await Promise.all([ra.promise, rb.promise])
    assert.match(ra.error.message, /denied by user/)
    assert.match(rb.error.message, /denied by user/)
    assert.equal(a.denied.length + b.denied.length, 1)
    assert.equal(b.showPrompt.calls[0].signal.aborted, true)
    // Refused before the preflight: no proxy round trip at all.
    fetchLog.length = 0
    await assert.rejects(a.host.proxyFetch(get('https://api.example/again')), /denied by user/)
    await assert.rejects(b.host.proxyFetch(get('https://api.example/again')), /denied by user/)
    assert.equal(fetchLog.filter(entry => entry.proxy === 'preflight').length, 0)
    assert.equal(a.showPrompt.calls.length, 1)
    assert.equal(b.showPrompt.calls.length, 1)
    assert.equal(a.denied.length + b.denied.length, 1)
})

test('a persisted allow after a prompt deny lets the next request pass', async () => {
    // Live allowlist: the bookmark dialog adds the host after the prompt Deny.
    const allowedHosts = {}
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/24/index.html', consentKey: 'bookmark:24', allowedHosts })
    const r1 = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1)
    a.showPrompt.calls[0].resolve('deny')
    await r1.promise
    assert.match(r1.error.message, /denied by user/)
    allowedHosts['https://api.example:443'] = { kind: 'public' }
    const res = await a.host.proxyFetch(get('https://api.example/y'))
    assert.equal(res.status, 200)
    assert.equal(a.showPrompt.calls.length, 1)
})

test('dismiss neither records nor remembers', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/15/index.html', consentKey: 'bookmark:15' })
    const r1 = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1)
    a.showPrompt.calls[0].resolve('dismiss')
    await r1.promise
    assert.match(r1.error.message, /denied by user/)
    assert.deepEqual(a.denied, [])
    const r2 = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 2)
    a.showPrompt.calls[1].resolve('session')
    await r2.promise
    assert.equal(r2.error, undefined)
})

test('without consentKey a deny re-asks as today', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/16/index.html' })
    const r1 = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1)
    a.showPrompt.calls[0].resolve('deny')
    await r1.promise
    assert.match(r1.error.message, /denied by user/)
    assert.equal(a.denied.length, 1)
    const r2 = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 2)
    a.showPrompt.calls[1].resolve('session')
    await r2.promise
    assert.equal(r2.error, undefined)
})

test('an unknown decision grants nothing', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/17/index.html', consentKey: 'bookmark:17' })
    const r1 = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1)
    a.showPrompt.calls[0].resolve('allow')
    await r1.promise
    assert.match(r1.error.message, /denied by user/)
    assert.deepEqual(a.denied, [])
})

test('a dismissed data-write prompt grants nothing', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/files/18/page.html', inArtifactsRoot: false })
    const put = () => a.host.proxyFetch({ url: 'http://twicc/files/18/data/x.json', method: 'PUT', headers: {} })
    const r1 = track(put())
    await waitFor(() => a.showPrompt.calls.length === 1)
    assert.equal(a.showPrompt.calls[0].target.type, 'data-write')
    a.showPrompt.calls[0].resolve('dismiss')
    await r1.promise
    assert.match(r1.error.message, /denied by user/)
    const r2 = track(put())
    await waitFor(() => a.showPrompt.calls.length === 2)
    a.showPrompt.calls[1].resolve('session')
    await r2.promise
    assert.equal(r2.error, undefined)
})

test('a deny during another request preflight does not prompt again', async () => {
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/19/index.html', consentKey: 'bookmark:19' })
    const r1 = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1)
    let release
    preflightHold = new Promise(resolve => { release = resolve })
    fetchLog.length = 0
    const r2 = track(a.host.proxyFetch(get('https://api.example/y')))
    try {
        await waitFor(() => fetchLog.some(entry => entry.proxy === 'preflight'))
        a.showPrompt.calls[0].resolve('deny')
        await r1.promise
        assert.match(r1.error.message, /denied by user/)
    } finally {
        preflightHold = null
        release()
    }
    await waitFor(() => r2.settled || a.showPrompt.calls.length > 1)
    assert.equal(a.showPrompt.calls.length, 1)
    await r2.promise
    assert.match(r2.error.message, /denied by user/)
    assert.equal(a.denied.length, 1)
})

test('a request during a Forever persist follows it without a prompt', async () => {
    let finishPersist
    const persisted = []
    const persistAllow = (url, kind) => new Promise(resolve => {
        persisted.push([url, kind])
        finishPersist = resolve
    })
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/20/index.html', consentKey: 'bookmark:20',
        bookmarkId: 20, persistAllow })
    const b = makeHost({ documentUrl: 'http://twicc/artifacts/20/twicc_widgets/b.html', consentKey: 'bookmark:20',
        bookmarkId: 20, persistAllow })
    const ra = track(a.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1)
    assert.equal(a.showPrompt.calls[0].target.canRemember, true)
    a.showPrompt.calls[0].resolve('forever')
    await waitFor(() => persisted.length === 1)
    const rb = track(b.host.proxyFetch(get('https://api.example/y')))
    await waitFor(() => fetchLog.some(entry => entry.proxy === 'preflight' && entry.url === 'https://api.example/y'))
    await new Promise(resolve => setImmediate(resolve))
    assert.equal(rb.settled, false)
    finishPersist()
    await Promise.all([ra.promise, rb.promise])
    assert.equal(ra.error, undefined)
    assert.equal(rb.error, undefined)
    assert.equal(b.showPrompt.calls.length, 0)
    assert.equal(persisted.length, 1)
})

test('a failed Forever persist rejects with its error and grants nothing', async t => {
    const failure = new Error('persist failed')
    const warn = t.mock.method(console, 'warn', () => {})
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/21/index.html', consentKey: 'bookmark:21',
        bookmarkId: 21, persistAllow: async () => { throw failure } })
    const b = makeHost({ documentUrl: 'http://twicc/artifacts/21/twicc_widgets/b.html', consentKey: 'bookmark:21',
        bookmarkId: 21, persistAllow: async () => { throw failure } })
    const ra = track(a.host.proxyFetch(get('https://api.example/x')))
    const rb = track(b.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1 && b.showPrompt.calls.length === 1)
    a.showPrompt.calls[0].resolve('forever')
    await Promise.all([ra.promise, rb.promise])
    assert.equal(ra.error, failure)
    assert.equal(rb.error, failure)
    assert.equal(warn.mock.callCount(), 1)
    assert.deepEqual(a.denied, [])
    assert.deepEqual(b.denied, [])
    // Nothing granted, no denial remembered: the next request prompts again.
    const r2 = track(b.host.proxyFetch(get('https://api.example/x')))
    await waitFor(() => b.showPrompt.calls.length === 2)
    b.showPrompt.calls[1].resolve('session')
    await r2.promise
    assert.equal(r2.error, undefined)
})

test('a persisted deny that lands while a request waits refuses it without a prompt', async (context) => {
    context.after(() => { preflightKind = 'public' })
    const deniedHosts = {}
    const { host, showPrompt } = makeHost({
        documentUrl: 'http://twicc/artifacts/17/index.html', consentKey: 'bookmark:17', deniedHosts, bookmarkId: 17,
    })
    // B holds a "This session" grant of another kind: the public target re-prompts.
    preflightKind = 'private'
    const granted = track(host.proxyFetch(get('https://b.example/x')))
    await waitFor(() => showPrompt.calls.length === 1)
    showPrompt.calls[0].resolve('session')
    await granted.promise
    assert.deepEqual(getSessionGrantsForBookmark(17)['https://b.example:443'], { kind: 'private' })
    showPrompt.calls.length = 0
    preflightKind = 'public'

    const ra = track(host.proxyFetch(get('https://a.example/x')))
    await waitFor(() => showPrompt.calls.length === 1)
    const rb = track(host.proxyFetch(get('https://b.example/x')))
    // B passed the preflight and now waits behind A's prompt.
    await waitFor(() => fetchLog.some(entry => entry.proxy === 'preflight' && entry.url === 'https://b.example/x'))
    await new Promise(resolve => setImmediate(resolve))
    deniedHosts['https://b.example:443'] = { kind: 'public' }
    showPrompt.calls[0].resolve('session')
    await Promise.all([ra.promise, rb.promise])
    assert.equal(ra.error, undefined)
    assert.match(rb.error.message, /denied by owner/)
    assert.equal(showPrompt.calls.length, 1)
    assert.equal('https://b.example:443' in getSessionGrantsForBookmark(17), false, 'the session grant is cleared')
    // The deny removed: a new request prompts again (the refused request left its entry).
    delete deniedHosts['https://b.example:443']
    const again = track(host.proxyFetch(get('https://b.example/x')))
    await waitFor(() => showPrompt.calls.length === 2)
    assert.equal(showPrompt.calls[1].target.host, 'https://b.example:443')
    showPrompt.calls[1].resolve('session')
    await again.promise
    assert.equal(again.error, undefined)
})

test('a persisted deny that lands while the prompt is shown wins over the answer, for every follower', async () => {
    const deniedHosts = {}
    const a = makeHost({ documentUrl: 'http://twicc/artifacts/18/index.html', consentKey: 'bookmark:18', deniedHosts, bookmarkId: 18 })
    const b = makeHost({ documentUrl: 'http://twicc/artifacts/18/twicc_widgets/b.html', consentKey: 'bookmark:18', deniedHosts, bookmarkId: 18 })
    const ra = track(a.host.proxyFetch(get('https://h.example/x')))
    const rb = track(b.host.proxyFetch(get('https://h.example/x')))
    await waitFor(() => a.showPrompt.calls.length === 1 && b.showPrompt.calls.length === 1)
    deniedHosts['https://h.example:443'] = { kind: 'public' }
    a.showPrompt.calls[0].resolve('session')
    await Promise.all([ra.promise, rb.promise])
    assert.match(ra.error?.message ?? '', /denied by owner/)
    assert.match(rb.error?.message ?? '', /denied by owner/)
    assert.equal('https://h.example:443' in getSessionGrantsForBookmark(18), false)
    assert.equal(fetchLog.some(entry => entry.proxy === 'fetch' && entry.url === 'https://h.example/x'), false, 'nothing reached the host')
})

test('a persisted deny that lands during the preflight of a granted host refuses the request', async (context) => {
    context.after(() => { preflightHold = null })
    const deniedHosts = {}
    const { host, showPrompt } = makeHost({
        documentUrl: 'http://twicc/artifacts/20/index.html', consentKey: 'bookmark:20', deniedHosts, bookmarkId: 20,
    })
    const granted = track(host.proxyFetch(get('https://g.example/x')))
    await waitFor(() => showPrompt.calls.length === 1)
    showPrompt.calls[0].resolve('session')
    await granted.promise
    assert.deepEqual(getSessionGrantsForBookmark(20)['https://g.example:443'], { kind: 'public' })

    let release
    preflightHold = new Promise(resolve => { release = resolve })
    const request = track(host.proxyFetch(get('https://g.example/y')))
    await waitFor(() => fetchLog.some(entry => entry.proxy === 'preflight' && entry.url === 'https://g.example/y'))
    deniedHosts['https://g.example:443'] = { kind: 'public' }
    release()
    await request.promise
    assert.match(request.error?.message ?? '', /denied by owner/)
    assert.equal(showPrompt.calls.length, 1, 'no new prompt')
    assert.equal('https://g.example:443' in getSessionGrantsForBookmark(20), false, 'the grant is cleared')
    assert.equal(fetchLog.some(entry => entry.proxy === 'fetch' && entry.url === 'https://g.example/y'), false, 'nothing reached the host')
})

// ── Link opening (design 2026-12-10) ─────────────────────────────────────────

function makeLinkHost({ n, showPrompt = promptSpy(), linkAllowedHosts = {}, linkDeniedHosts = {},
    allowedHosts = {}, persistLinkAllow, consent = true, ...rest }) {
    const opened = []
    const host = createBrokerHost({
        documentUrl: `http://twicc/artifacts/${n}/index.html`,
        consentKey: consent ? `bookmark:${n}` : undefined,
        showPrompt, inArtifactsRoot: true,
        getBookmarkId: () => n,
        getAllowedHosts: () => allowedHosts,
        getDeniedHosts: () => ({}),
        getLinkAllowedHosts: () => linkAllowedHosts,
        getLinkDeniedHosts: () => linkDeniedHosts,
        persistLinkAllow,
        openWindow: url => opened.push(url),
        ...rest,
    })
    return { host, showPrompt, opened }
}

const PR = 'https://github.com/twidi/twicc/pull/1'

test('a link prompts once per host, then opens; a link grant never covers fetch', async () => {
    const { host, showPrompt, opened } = makeLinkHost({ n: 101 })
    const first = track(host.openLink({ url: PR }))
    await waitFor(() => showPrompt.calls.length === 1)
    assert.deepEqual(showPrompt.calls[0].target, { type: 'link', host: 'https://github.com:443', url: PR, canRemember: false })
    showPrompt.calls[0].resolve('session')
    await first.promise
    assert.equal(first.error, undefined)
    await host.openLink({ url: 'https://github.com/other' })
    assert.deepEqual(opened, [PR, 'https://github.com/other'])
    assert.equal(showPrompt.calls.length, 1, 'no second prompt')
    assert.deepEqual(getSessionLinkDecisionsForBookmark(101), { allowed: ['https://github.com:443'], denied: [] })
    assert.deepEqual(getSessionGrantsForBookmark(101), {}, 'no fetch grant')
    // fetch to the same host still asks its own (network) question.
    const request = track(host.proxyFetch(get('https://github.com/api')))
    await waitFor(() => showPrompt.calls.length === 2)
    assert.equal(showPrompt.calls[1].target.type, 'network')
    showPrompt.calls[1].resolve('deny')
    await request.promise
})

test('a fetch grant or a pending fetch prompt never answers a link', async () => {
    const allowedHosts = { 'https://api.example:443': { kind: 'public' } }
    const { host, showPrompt, opened } = makeLinkHost({ n: 102, allowedHosts })
    const link = track(host.openLink({ url: 'https://api.example/page' }))
    await waitFor(() => showPrompt.calls.length === 1)
    assert.equal(showPrompt.calls[0].target.type, 'link', 'a persisted fetch allow does not cover a link')
    showPrompt.calls[0].resolve('deny')
    await link.promise
    assert.match(link.error?.message ?? '', /denied by user/)

    const request = track(host.proxyFetch(get('https://other.example/x')))
    await waitFor(() => showPrompt.calls.length === 2)
    const link2 = track(host.openLink({ url: 'https://other.example/page' }))
    showPrompt.calls[1].resolve('session') // the fetch prompt
    await request.promise
    await waitFor(() => showPrompt.calls.length === 3)
    assert.equal(showPrompt.calls[2].target.type, 'link', 'the link gets its own prompt')
    showPrompt.calls[2].resolve('deny')
    await link2.promise
    assert.match(link2.error?.message ?? '', /denied by user/)
    assert.deepEqual(opened, [])
})

test('persisted link lists: deny refuses, allow opens at once even behind another prompt', async () => {
    const { host, showPrompt, opened } = makeLinkHost({
        n: 103, linkAllowedHosts: { 'https://ok.example:443': {} }, linkDeniedHosts: { 'https://no.example:443': {} },
    })
    await assert.rejects(host.openLink({ url: 'https://no.example/' }), /denied by owner/)
    const pending = track(host.proxyFetch(get('https://slow.example/x')))
    await waitFor(() => showPrompt.calls.length === 1)
    await host.openLink({ url: 'https://ok.example/a' })
    assert.deepEqual(opened, ['https://ok.example/a'])
    showPrompt.calls[0].resolve('deny')
    await pending.promise
})

test('"Forever" persists the link host only; "Deny" is remembered for the consent unit', async () => {
    const persisted = []
    const { host, showPrompt, opened } = makeLinkHost({ n: 104, persistLinkAllow: async url => { persisted.push(url) } })
    const first = track(host.openLink({ url: PR }))
    await waitFor(() => showPrompt.calls.length === 1)
    assert.equal(showPrompt.calls[0].target.canRemember, true)
    showPrompt.calls[0].resolve('forever')
    await first.promise
    assert.deepEqual(persisted, [PR])
    assert.deepEqual(opened, [PR])

    const denied = track(host.openLink({ url: 'https://evil.example/' }))
    await waitFor(() => showPrompt.calls.length === 2)
    showPrompt.calls[1].resolve('deny')
    await denied.promise
    await assert.rejects(host.openLink({ url: 'https://evil.example/again' }), /denied by user/)
    assert.equal(showPrompt.calls.length, 2, 'no new prompt')
    assert.deepEqual(getSessionLinkDecisionsForBookmark(104).denied, ['https://evil.example:443'])
})

test('a dismissed link prompt refuses without remembering anything', async () => {
    const { host, showPrompt } = makeLinkHost({ n: 105 })
    const first = track(host.openLink({ url: PR }))
    await waitFor(() => showPrompt.calls.length === 1)
    showPrompt.calls[0].resolve('dismiss')
    await first.promise
    assert.match(first.error?.message ?? '', /denied by user/)
    const second = track(host.openLink({ url: PR }))
    await waitFor(() => showPrompt.calls.length === 2)
    showPrompt.calls[1].resolve('deny')
    await second.promise
})

test('links need http(s) and a user activation', async (context) => {
    const { host, showPrompt } = makeLinkHost({ n: 106 })
    for (const url of ['javascript:alert(1)', 'mailto:a@b.c', 'https://u:p@x.example/', 'not a url', 42]) {
        await assert.rejects(host.openLink({ url }), /invalid link/, String(url))
    }
    const descriptor = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
    context.after(() => {
        if (descriptor) Object.defineProperty(globalThis, 'navigator', descriptor)
        else delete globalThis.navigator
    })
    Object.defineProperty(globalThis, 'navigator', { value: { userActivation: { isActive: false } }, configurable: true })
    await assert.rejects(host.openLink({ url: PR }), /user activation/)
    assert.equal(showPrompt.calls.length, 0, 'no prompt without a gesture')
})

test('share mode asks the server, never prompts, and reports only an owner refusal', async (context) => {
    const realFetch = globalThis.fetch
    context.after(() => { globalThis.fetch = realFetch })
    const answers = { 'https://github.com/a': [200, { allowed: true }], 'https://evil.example/': [200, { allowed: false }],
        'https://locked.example/': [401, { error: 'share_password_required' }] }
    globalThis.fetch = async (url, init) => {
        assert.equal(url, '/share/t/api/link-check/')
        const [status, body] = answers[JSON.parse(init.body).url]
        return { ok: status === 200, status, json: async () => body }
    }
    const blocked = []
    const { host, showPrompt, opened } = makeLinkHost({
        n: 107, consent: false, mode: 'share', linkCheckUrl: '/share/t/api/link-check/', onLinkBlocked: key => blocked.push(key),
    })
    await host.openLink({ url: 'https://github.com/a' })
    await assert.rejects(host.openLink({ url: 'https://evil.example/' }), /not allowed/)
    await assert.rejects(host.openLink({ url: 'https://locked.example/' }), /link check failed/)
    assert.deepEqual(opened, ['https://github.com/a'])
    assert.deepEqual(blocked, ['https://evil.example:443'])
    assert.equal(showPrompt.calls.length, 0)
})
