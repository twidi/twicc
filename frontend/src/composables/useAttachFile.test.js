import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'

const source = readFileSync(new URL('./useAttachFile.js', import.meta.url), 'utf8')

function setup({ addAttachment }) {
    const calls = []
    const useAttachFile = runInNewContext(`${source.replace(/^import .*$/gm, '').replace('export function', 'function')}; useAttachFile`, {
        useI18n: () => ({ t: key => `t:${key}` }),
        useDataStore: () => ({
            addAttachment: async (sessionId, file) => {
                calls.push(['add', sessionId, file.name])
                return addAttachment(sessionId, file)
            },
        }),
        notifyUserDraftUpdated: sessionId => calls.push(['notify', sessionId]),
        toast: { error: (message, options) => calls.push(['toast', message, options]) },
    })
    return { attachFile: useAttachFile().attachFile, calls }
}

test('returns the record and notifies the draft', async () => {
    const record = { id: 'r1', bucket: 's1' }
    const { attachFile, calls } = setup({ addAttachment: () => record })
    const result = await attachFile('s1', { name: 'a.txt' })
    assert.equal(result.record, record)
    assert.equal('error' in result, false)
    assert.deepEqual(calls, [['add', 's1', 'a.txt'], ['notify', 's1']])
})

test('returns the error and shows the attach toast', async () => {
    const failure = new Error('disk full')
    const { attachFile, calls } = setup({ addAttachment: () => { throw failure } })
    const result = await attachFile('s1', { name: 'a.txt' })
    assert.equal(result.error, failure)
    assert.equal('record' in result, false)
    assert.deepEqual(JSON.parse(JSON.stringify(calls)), [
        ['add', 's1', 'a.txt'],
        ['toast', 'disk full', { title: 't:composer.errors.attachFileTitle' }],
    ])
})

test('an error without a message falls back to the generic attach text', async () => {
    const { attachFile, calls } = setup({ addAttachment: () => { throw new Error('') } })
    const result = await attachFile('s1', { name: 'a.txt' })
    assert.ok(result.error instanceof Object)
    assert.deepEqual(JSON.parse(JSON.stringify(calls.at(-1))), [
        'toast', 't:composer.errors.addFile', { title: 't:composer.errors.attachFileTitle' },
    ])
})

test('the composable uses the real store, draft notifier, toast and i18n', () => {
    assert.match(source, /import \{ useI18n \} from 'vue-i18n'/)
    assert.match(source, /import \{ useDataStore \} from '\.\.\/stores\/data'/)
    assert.match(source, /import \{ notifyUserDraftUpdated \} from '\.\/useWebSocket'/)
    assert.match(source, /import \{ toast \} from '\.\/useToast'/)
})
