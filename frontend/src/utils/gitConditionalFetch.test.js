import test from 'node:test'
import assert from 'node:assert/strict'

import {
    GIT_VALIDATOR_KIND, appliedRecord, canSkipApply, conditionalGitFetch, createGitValidators, validatedBody,
} from './gitConditionalFetch.js'

const URL_A = '/api/projects/p/git-index-files/'
const URL_B = '/api/projects/p/git-index-files/?git_dir=/other'
const KIND = GIT_VALIDATOR_KIND.LABEL_INDEX

/** A fake response. Body readers count their calls. */
function response({ status = 200, body = null, etag = null } = {}) {
    const reads = { count: 0 }
    return {
        reads,
        ok: status >= 200 && status < 300,
        status,
        headers: { get: name => (name.toLowerCase() === 'etag' ? etag : null) },
        text: async () => { reads.count++; return JSON.stringify(body) },
        json: async () => { reads.count++; return body },
    }
}

/** A fake apiFetch that records its calls (url and argument count) and answers with `next`. */
function fakeFetch(next) {
    const calls = []
    const apiFetch = async (...args) => {
        calls.push(args)
        if (typeof next.value === 'function') return next.value()
        return next.value
    }
    return { apiFetch, calls }
}

const identity = value => value

test('no validator: apiFetch(url) with no options', async () => {
    const validators = createGitValidators()
    const next = { value: response({ body: { a: 1 } }) }
    const { apiFetch, calls } = fakeFetch(next)
    await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    assert.equal(calls.length, 1)
    assert.equal(calls[0].length, 1)
    assert.equal(calls[0][0], URL_A)
})

test('validators are per kind and start empty', () => {
    const validators = createGitValidators()
    assert.deepEqual(Object.keys(validators).sort(), ['gitLog', 'labelIndex', 'paneIndex'])
    assert.ok(Object.values(validators).every(v => v === null))
    assert.notEqual(createGitValidators(), validators)
})

test('a 200 with an ETag stores the raw text and the header verbatim', async () => {
    const validators = createGitValidators()
    const { apiFetch } = fakeFetch({ value: response({ body: { a: 1 }, etag: 'W/"g1-x"' }) })
    const result = await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    assert.equal(result.notModified, false)
    assert.equal(result.failed, false)
    assert.equal(JSON.stringify(result.body), '{"a":1}')
    assert.equal(validators[KIND], result.validator)
    assert.equal(result.validator.url, URL_A)
    assert.equal(result.validator.etag, 'W/"g1-x"')
    assert.equal(result.validator.text, '{"a":1}')
    assert.equal(result.validator.applied, null)
    // The parsed body never shares an object with the stored text's parse.
    assert.notEqual(validatedBody(result.validator), result.body)
})

test('same URL: If-None-Match is the stored value verbatim, cache no-store; another URL: no condition', async () => {
    const validators = createGitValidators()
    const next = { value: response({ body: { a: 1 }, etag: 'W/"g1-x"' }) }
    const { apiFetch, calls } = fakeFetch(next)
    await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    next.value = response({ status: 304 })
    await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    assert.equal(calls[1][0], URL_A)
    assert.equal(calls[1][1].headers['If-None-Match'], 'W/"g1-x"')
    assert.equal(calls[1][1].cache, 'no-store')

    next.value = response({ body: { b: 1 } })
    await conditionalGitFetch(apiFetch, validators, KIND, URL_B)
    assert.equal(calls[2].length, 1)
    assert.equal(calls[2][0], URL_B)
})

test('another kind never sends this kind\'s validator', async () => {
    const validators = createGitValidators()
    const next = { value: response({ body: { a: 1 }, etag: '"g1-x"' }) }
    const { apiFetch, calls } = fakeFetch(next)
    await conditionalGitFetch(apiFetch, validators, GIT_VALIDATOR_KIND.LABEL_INDEX, URL_A)
    await conditionalGitFetch(apiFetch, validators, GIT_VALIDATOR_KIND.PANE_INDEX, URL_A)
    assert.equal(calls[1].length, 1)
})

test('a 304 returns the sent validator, reads no body, and leaves the current validator alone', async () => {
    const validators = createGitValidators()
    const next = { value: response({ body: { a: 1 }, etag: '"g1-x"' }) }
    const { apiFetch } = fakeFetch(next)
    const first = await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    const notModified = response({ status: 304 })
    next.value = notModified
    const result = await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    assert.equal(result.notModified, true)
    assert.equal(result.failed, false)
    assert.equal(result.sent, first.validator)
    assert.equal(validators[KIND], first.validator)
    assert.equal(notModified.reads.count, 0)
})

test('a 304 answers against the validator captured at send time', async () => {
    const validators = createGitValidators()
    const next = { value: response({ body: { a: 1 }, etag: '"g1-v0"' }) }
    const { apiFetch } = fakeFetch(next)
    const v0 = (await conditionalGitFetch(apiFetch, validators, KIND, URL_A)).validator
    // R1 leaves with V0; R2 replaces the current validator while R1 is in flight.
    let release
    next.value = () => new Promise(resolve => { release = resolve })
    const r1 = conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    await new Promise(resolve => setTimeout(resolve, 0))
    next.value = response({ body: { a: 2 }, etag: '"g1-v1"' })
    const v1 = (await conditionalGitFetch(apiFetch, validators, KIND, URL_A)).validator
    release(response({ status: 304 }))
    const result = await r1
    assert.equal(result.sent, v0)
    assert.equal(validators[KIND], v1)
})

for (const [name, make] of [
    ['200 without ETag', () => response({ body: { a: 2 } })],
    ['error', () => response({ status: 500, body: { error: 'x' } })],
    ['404', () => response({ status: 404, body: { error: 'x' } })],
]) {
    test(`a ${name} drops the validator`, async () => {
        const validators = createGitValidators()
        const next = { value: response({ body: { a: 1 }, etag: '"g1-x"' }) }
        const { apiFetch, calls } = fakeFetch(next)
        await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
        next.value = make()
        await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
        assert.equal(validators[KIND], null)
        next.value = response({ body: { a: 1 } })
        await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
        assert.equal(calls[2].length, 1)  // next request unconditional
    })
}

test('an error is reported as failed with the response', async () => {
    const validators = createGitValidators()
    const failure = response({ status: 500 })
    const { apiFetch } = fakeFetch({ value: failure })
    const result = await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    assert.equal(result.failed, true)
    assert.equal(result.res, failure)
    assert.equal(failure.reads.count, 0)
})

test('a network failure drops the validator and throws', async () => {
    const validators = createGitValidators()
    const next = { value: response({ body: { a: 1 }, etag: '"g1-x"' }) }
    const { apiFetch } = fakeFetch(next)
    await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    next.value = () => { throw new Error('network') }
    await assert.rejects(conditionalGitFetch(apiFetch, validators, KIND, URL_A), /network/)
    assert.equal(validators[KIND], null)
})

test('an invalid JSON body drops the validator and throws', async () => {
    const validators = createGitValidators()
    const next = { value: response({ body: { a: 1 }, etag: '"g1-x"' }) }
    const { apiFetch } = fakeFetch(next)
    await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    next.value = { ...response({ etag: '"g1-y"' }), text: async () => '{' }
    await assert.rejects(conditionalGitFetch(apiFetch, validators, KIND, URL_A))
    assert.equal(validators[KIND], null)
})

test('a 304 without a sent condition is an error and drops the validator', async () => {
    const validators = createGitValidators()
    const next = { value: response({ body: { a: 1 }, etag: '"g1-x"' }) }
    const { apiFetch } = fakeFetch(next)
    await conditionalGitFetch(apiFetch, validators, KIND, URL_A)
    next.value = response({ status: 304 })
    const result = await conditionalGitFetch(apiFetch, validators, KIND, URL_B)
    assert.equal(result.failed, true)
    assert.equal(result.notModified, false)
    assert.equal(validators[KIND], null)
})

test('applied record: raw values of each state ref and the epoch', () => {
    const tree = { stats: {} }
    const proxy = { raw: tree }
    const toRaw = value => (value && value.raw ? value.raw : value)
    const record = appliedRecord({ indexFilesData: { value: proxy }, hasMore: { value: false } }, 3, toRaw)
    assert.equal(record.epoch, 3)
    assert.equal(record.state.indexFilesData, tree)
    assert.equal(record.state.hasMore, false)
})

test('clean tree: a null state is a record, not "not applied"', () => {
    const refs = { indexFilesData: { value: null } }
    const record = appliedRecord(refs, 0, identity)
    assert.notEqual(record, null)
    assert.equal(record.state.indexFilesData, null)
    assert.equal(canSkipApply({ applied: record }, refs, 0, identity), true)
})

test('fast path: needs a record, the same epoch, and the same values in every ref', () => {
    const tree = { stats: {} }
    const refs = { indexFilesData: { value: tree }, hasMore: { value: true } }
    const sent = { applied: appliedRecord(refs, 2, identity) }
    assert.equal(canSkipApply(sent, refs, 2, identity), true)
    assert.equal(canSkipApply({ applied: null }, refs, 2, identity), false)
    assert.equal(canSkipApply(sent, refs, 3, identity), false)
    assert.equal(canSkipApply(sent, { ...refs, indexFilesData: { value: { stats: {} } } }, 2, identity), false)
    assert.equal(canSkipApply(sent, { ...refs, hasMore: { value: false } }, 2, identity), false)
})

test('fast path compares raw values', () => {
    const tree = { stats: {} }
    const toRaw = value => (value && value.raw ? value.raw : value)
    const sent = { applied: appliedRecord({ indexFilesData: { value: tree } }, 0, identity) }
    assert.equal(canSkipApply(sent, { indexFilesData: { value: { raw: tree } } }, 0, toRaw), true)
})

test('validatedBody parses the stored text each time', () => {
    const validator = { text: '{"a":[1]}' }
    const first = validatedBody(validator)
    const second = validatedBody(validator)
    assert.equal(JSON.stringify(first), '{"a":[1]}')
    assert.notEqual(first, second)
    assert.equal(validatedBody({ text: 'null' }), null)
})
