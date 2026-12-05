// frontend/src/stores/codeComments.test.js
//
// Run with:  node --test src/stores/codeComments.test.js   (from the frontend dir)
//
// Covers session project changes and formatComment's markdown output — the `:::` container it emits
// and the way each source's selection is quoted. The container is parsed back
// with markdown-it (the same rule the renderer installs) so the assertions are
// about what the user actually sees, not about string shapes.

import test from 'node:test'
import assert from 'node:assert/strict'
import MarkdownIt from 'markdown-it'

import { createPinia } from 'pinia'
import { buildKeyArray, buildCommentKey, useCodeCommentsStore, formatComment, formatAllComments } from './codeComments.js'
import { installColonBlocks } from '../utils/markdownColonBlocks.js'
import { noteRowRemoval } from '../utils/rootRowsReread.js'

const md = MarkdownIt({ html: false, breaks: true })
installColonBlocks(md)

/** Root-level token types, as splitMarkdownBlocks would slice them. */
function rootTypes(source) {
    return md.parse(source, {}).filter(t => t.level === 0 && t.map).map(t => t.type)
}

/** Child block types directly inside the single container of `source`. */
function containerChildren(source) {
    const tokens = md.parse(source, {})
    const start = tokens.findIndex(t => t.type === 'container_open')
    const end = tokens.findIndex(t => t.type === 'container_close')
    // Opening tokens (nesting 1) and self-contained blocks like `fence` (nesting 0).
    return tokens.slice(start + 1, end).filter(t => t.level === 1 && t.nesting >= 0).map(t => t.type)
}

test('code mode fences the selection, with the language of the file', () => {
    const out = formatComment(
        { lineText: 'def f():\n    return 1', content: 'why?', filePath: 'src/a.py', lineFrom: 10, lineTo: 11 },
        { isSelectedText: true, quoteMode: 'code' },
    )
    assert.match(out, /^\n::: comment on selected text from `src\/a\.py` lines 10-11\n```python\n/)
    assert.deepEqual(containerChildren(out), ['fence', 'paragraph_open'])
})

test('quote mode blockquotes the selection', () => {
    const out = formatComment(
        { lineText: 'watcher reads from last_offset', content: 'and if truncated?' },
        { isSelectedText: true, quoteMode: 'quote' },
    )
    assert.match(out, /\n> watcher reads from last_offset\n/)
    assert.deepEqual(containerChildren(out), ['blockquote_open', 'paragraph_open'])
})

test('the comment stays outside the quote (no lazy continuation)', () => {
    const out = formatComment(
        { lineText: 'line one\nline two', content: 'my comment' },
        { isSelectedText: true, quoteMode: 'quote' },
    )
    const html = md.render(out)
    assert.doesNotMatch(html, /my comment[\s\S]*<\/blockquote>/)
    assert.match(html, /<\/blockquote>[\s\S]*<p>my comment<\/p>/)
})

test('an explicit language wins when there is no file path', () => {
    const out = formatComment(
        { lineText: 'x = 1', content: 'ok' },
        { isSelectedText: true, quoteMode: 'code', lang: 'python' },
    )
    assert.match(out, /```python\n/)
})

test('a source label lands in the container label', () => {
    const out = formatComment(
        { lineText: 'ENOTEMPTY', content: 'note' },
        { isSelectedText: true, sourceLabel: 'from terminal' },
    )
    assert.match(out, /^\n::: comment on selected text from terminal\n/)
})

test('an empty comment yields an excerpt container', () => {
    const out = formatComment({ lineText: 'plain', content: '' }, { isSelectedText: true, quoteMode: 'quote' })
    assert.match(out, /^\n::: excerpt of selected text\n/)
    assert.deepEqual(containerChildren(out), ['blockquote_open'])
})

test('a per-line file comment uses the same container', () => {
    const out = formatComment({ lineText: 'const a = 1', content: 'rename', filePath: 'src/a.js', lineNumber: 42 })
    assert.match(out, /^\n::: comment on `src\/a\.js` line 42\n```javascript\n/)
    assert.deepEqual(containerChildren(out), ['fence', 'paragraph_open'])
})

test('a colon run in the selection lengthens the marker', () => {
    const out = formatComment(
        { lineText: 'a\n:::\nb', content: 'note' },
        { isSelectedText: true, quoteMode: 'code' },
    )
    assert.match(out, /^\n:::: comment on/)
    // Still one container, and the inner `:::` stayed inside the fence.
    assert.deepEqual(containerChildren(out), ['fence', 'paragraph_open'])
})

test('a colon run in the comment lengthens the marker too', () => {
    const out = formatComment(
        { lineText: 'plain', content: 'see:\n::::\nx' },
        { isSelectedText: true, quoteMode: 'quote' },
    )
    assert.match(out, /^\n::::: comment on/)
    assert.deepEqual(rootTypes(out.trimStart()), ['container_open'])
})

test('several blocks in one draft stay separate, with the typed text between them', () => {
    // Three "Add to message" clicks, mixed modes, one with a colon clash in the
    // selection, and text the user typed in between.
    const draft = [
        'first:',
        formatComment(
            { lineText: 'x = 1', content: 'why?', filePath: 'a.py', lineFrom: 1, lineTo: 1 },
            { isSelectedText: true, quoteMode: 'code' },
        ),
        '\nthen:',
        formatComment({ lineText: 'prose', content: 'hm' }, { isSelectedText: true, quoteMode: 'quote' }),
        formatComment({ lineText: 'a\n:::\nb', content: 'note' }, { isSelectedText: true }),
        '\nthanks.',
    ].join('')

    assert.deepEqual(rootTypes(draft), [
        'paragraph_open',
        'container_open',
        'paragraph_open',
        'container_open',
        'container_open',
        'paragraph_open',
    ])
    // The `:::` inside the third selection stayed inside its fence.
    const html = md.render(draft)
    assert.equal(html.match(/md-container md-container-comment/g).length, 3)
})

test('formatAllComments yields one container per comment', () => {
    const all = formatAllComments([
        { filePath: 'b.js', lineNumber: 3, lineText: 'let x', content: 'const?' },
        { filePath: 'a.py', lineNumber: 9, lineText: 'pass', content: 'todo' },
    ])
    assert.deepEqual(rootTypes(all), ['container_open', 'container_open'])
})

test('inserted after existing text, it still opens its own block', () => {
    const out = formatComment({ lineText: 'a', content: 'b' }, { isSelectedText: true, quoteMode: 'quote' })
    assert.deepEqual(rootTypes(`already typed${out}\n`), ['paragraph_open', 'container_open'])
})

const comment = { projectId: 'a', sessionId: 's', filePath: 'x.py', source: 'file', sourceRef: '', lineNumber: 3, content: 'hi' }

test('a live move updates the project counts and preserves unrelated comments', async t => {
    const other = { ...comment, sessionId: 't' }
    const db = commentDatabase(t, [comment, other])
    const store = commentsFixture([comment, other])
    const untouched = store.comments[buildCommentKey(other)]
    await store.rekeySessionComments('s', 'b')
    assert.deepEqual(db.all(), [other, { ...comment, projectId: 'b' }])
    assert.equal(store.comments[buildCommentKey(other)], untouched)
    assert.equal(store.countByProject('a'), 1)
    assert.equal(store.countByProject('b'), 1)
    await store.rekeySessionComments('s', 'b')
    await store.rekeySessionComments('absent', 'b')
    assert.deepEqual(db.transactions, ['readwrite'])
})

function commentsFixture(comments = [comment]) {
    const store = useCodeCommentsStore(createPinia())
    store._loadComments(structuredClone(comments))
    return store
}

test('reconciliation applies each visible row and leaves hidden sessions alone', async t => {
    const hidden = { ...comment, sessionId: 'hidden' }
    const db = commentDatabase(t, [comment, hidden])
    const store = commentsFixture([comment, hidden])
    await store.reconcileCommentProjects(async ids => {
        assert.deepEqual(ids.sort(), ['hidden', 's'])
        return [{ id: 's', project_id: 'b' }]
    })
    assert.deepEqual(db.all(), [hidden, { ...comment, projectId: 'b' }])
})

test('reconciliation skips the read when there are no comments', async t => {
    const read = t.mock.fn()
    await commentsFixture([]).reconcileCommentProjects(read)
    assert.equal(read.mock.callCount(), 0)
})

test('a failed read logs the error and keeps the comments', async t => {
    const warn = t.mock.method(console, 'warn', () => {})
    const store = commentsFixture()
    const before = store.comments
    await store.reconcileCommentProjects(async () => { throw new Error('network') })
    assert.equal(store.comments, before)
    assert.equal(warn.mock.callCount(), 1)
})

test('a live move supersedes an older row read even when the frame already matches the comment', async () => {
    const store = commentsFixture()
    let finish
    const pending = store.reconcileCommentProjects(() => new Promise(resolve => { finish = resolve }))
    store.rekeySessionComments('s', 'a')
    finish([{ id: 's', project_id: 'b' }])
    await pending
    assert.deepEqual(Object.values(store.comments), [comment])
})

test('a session hidden during the project lookup keeps its local comments', async t => {
    const row = { ...comment, sessionId: 'removed-during-lookup' }
    const db = commentDatabase(t, [row])
    const store = commentsFixture([row])
    await store.reconcileCommentProjects(async () => {
        noteRowRemoval(row.sessionId)
        return [{ id: row.sessionId, project_id: 'b' }]
    })
    assert.deepEqual(Object.values(store.comments), [row])
    assert.deepEqual(db.transactions, [])
})

// IndexedDB serializes read/write transactions. Each fake transaction takes a
// snapshot when it starts and publishes it only when the transaction commits.
function commentDatabase(t, initial) {
    let rows = new Map(initial.map(c => [JSON.stringify(buildKeyArray(c)), structuredClone(c)]))
    let queue = Promise.resolve()
    let abortNext = false
    let gate
    const transactions = []
    const db = {
        close() {},
        transaction(name, mode) {
            transactions.push(mode)
            const jobs = []
            const tx = { objectStore: () => store }
            const request = run => {
                const req = {}
                jobs.push(values => {
                    req.result = run(values)
                    req.onsuccess?.()
                })
                return req
            }
            const store = {
                get: key => request(values => values.get(JSON.stringify(key))),
                getAll: () => request(values => [...values.values()]),
                delete: key => request(values => values.delete(JSON.stringify(key))),
                put: value => request(values => values.set(JSON.stringify(buildKeyArray(value)), structuredClone(value))),
            }
            queue = queue.then(async () => {
                if (gate) await gate
                const values = new Map(rows)
                for (const job of jobs) job(values)
                if (abortNext) {
                    abortNext = false
                    tx.error = new Error('transaction aborted')
                    tx.onabort?.()
                } else {
                    rows = values
                    tx.oncomplete?.()
                }
            })
            return tx
        },
    }
    const previous = globalThis.indexedDB
    globalThis.indexedDB = { open() {
        const request = { result: db }
        queueMicrotask(() => request.onsuccess())
        return request
    } }
    t.after(() => {
        db.onversionchange?.()
        if (previous) globalThis.indexedDB = previous
        else delete globalThis.indexedDB
    })
    return {
        transactions,
        all: () => [...rows.values()],
        failNext: () => { abortNext = true },
        pause() {
            let release
            gate = new Promise(resolve => { release = resolve })
            return () => { gate = null; release() }
        },
        settle: async () => { await new Promise(resolve => setImmediate(resolve)); await queue },
    }
}

test('one readonly transaction checks 100 sessions without replacing rows or rebuilding counts', async t => {
    const comments = Array.from({ length: 1000 }, (_, i) => ({
        ...comment, sessionId: String(i % 100), lineNumber: i,
    }))
    const db = commentDatabase(t, comments)
    const store = commentsFixture(comments)
    const original = Object.values(store.comments)
    const counts = store.counts.byProject
    await store.reconcileCommentProjects(async ids => ids.map(id => ({ id, project_id: 'a' })))
    assert.deepEqual(db.transactions, ['readonly'])
    assert.equal(store.counts.byProject, counts)
    assert.ok(original.every(row => store.comments[buildCommentKey(row)] === row))
})

test('startup reuses hydration when the visible projects are already known', async t => {
    const db = commentDatabase(t, [comment, { ...comment, sessionId: 'empty', content: '' }])
    const store = commentsFixture([])
    await store.hydrateComments({ readRows: ids => ids.map(id => ({ id, project_id: 'a' })) })
    assert.deepEqual(db.transactions, ['readonly'])
    assert.equal(store.countByProject('a'), 1)
    assert.equal(store.keysBySession.size, 2)
})

test('one readonly snapshot applies remote edits and deletions to counts', async t => {
    const blank = { ...comment, content: '', updatedAt: 20 }
    const deleted = { ...comment, lineNumber: 4 }
    const db = commentDatabase(t, [blank])
    const store = commentsFixture([comment, deleted])
    await store.reconcileCommentProjects(async () => [{ id: 's', project_id: 'a' }])
    assert.deepEqual(db.transactions, ['readonly'])
    assert.deepEqual(Object.values(store.comments), [blank])
    assert.equal(store.countByProject('a'), 0)
    assert.equal(store.keysBySession.get('s').size, 1)
})

test('a live move during the readonly check wins over the older project and snapshot', async t => {
    const db = commentDatabase(t, [comment])
    const store = commentsFixture()
    const release = db.pause()
    const pass = store.reconcileCommentProjects(async () => [{ id: 's', project_id: 'a' }])
    await new Promise(resolve => setImmediate(resolve))
    const move = store.rekeySessionComments('s', 'c')
    release()
    await Promise.all([pass, move])
    assert.deepEqual(db.all(), [{ ...comment, projectId: 'c' }])
    assert.deepEqual(Object.values(store.comments), db.all())
})

test('a local edit during the readonly check survives a missing destination and an expired debounce', async t => {
    const intermediate = { ...comment, projectId: 'b' }
    const db = commentDatabase(t, [intermediate])
    const store = commentsFixture()
    const release = db.pause()
    const pass = store.reconcileCommentProjects(async () => [{ id: 's', project_id: 'a' }])
    await new Promise(resolve => setImmediate(resolve))
    store.updateComment(comment, 3, 'local')
    await new Promise(resolve => setTimeout(resolve, 550))
    release()
    await pass
    await db.settle()
    assert.deepEqual(db.all().map(c => [c.projectId, c.content]), [['a', 'local']])
    assert.deepEqual(Object.values(store.comments), db.all())
})

test('reconciliation retries a failed move even after the visible comments moved', async t => {
    const db = commentDatabase(t, [comment])
    const store = commentsFixture()
    t.mock.method(console, 'error', () => {})
    db.failNext()
    store.rekeySessionComments('s', 'b')
    await db.settle()
    assert.deepEqual(db.all(), [comment])
    await store.reconcileCommentProjects(async () => [{ id: 's', project_id: 'b' }])
    await db.settle()
    assert.deepEqual(db.all(), [{ ...comment, projectId: 'b' }])
})

for (const removeAll of [false, true]) {
    test(`deleting ${removeAll ? 'all comments' : 'a comment'} after an aborted move removes the stored source`, async t => {
        const db = commentDatabase(t, [comment])
        const store = commentsFixture()
        t.mock.method(console, 'error', () => {})
        db.failNext()
        store.rekeySessionComments('s', 'b')
        await db.settle()
        if (removeAll) store.removeAllSessionComments('b', 's')
        else store.removeComment({ ...comment, projectId: 'b' }, comment.lineNumber)
        await db.settle()
        await store.hydrateComments()
        assert.deepEqual(store.comments, {})
    })
}

for (const [label, rows, expected] of [
    ['newer stored source', [{ ...comment, content: 'newer', updatedAt: 20 }], 'newer'],
    ['already moved and edited destination', [{ ...comment, projectId: 'b', content: 'later', updatedAt: 20 }], 'later'],
    ['source deleted by another tab', [], null],
]) {
    test(`a move respects a ${label}`, async t => {
        const db = commentDatabase(t, rows)
        const store = commentsFixture()
        store.rekeySessionComments('s', 'b')
        await db.settle()
        const values = Object.values(store.comments)
        assert.deepEqual(values, db.all())
        assert.deepEqual(values.map(c => [c.projectId, c.content]), expected ? [['b', expected]] : [])
    })
}

test('a move preserves an unflushed local edit and does not recreate its old key', async t => {
    const db = commentDatabase(t, [comment])
    const store = commentsFixture()
    store.updateComment(comment, 3, 'local edit')
    store.rekeySessionComments('s', 'b')
    await db.settle()
    assert.deepEqual(db.all().map(c => [c.projectId, c.content]), [['b', 'local edit']])
})

test('an edit during a delayed move survives even when its debounce fires before commit', async t => {
    const db = commentDatabase(t, [comment])
    const store = commentsFixture()
    const release = db.pause()
    store.rekeySessionComments('s', 'b')
    store.updateComment({ ...comment, projectId: 'b' }, 3, 'during move')
    await new Promise(resolve => setTimeout(resolve, 550))
    release()
    await db.settle()
    assert.deepEqual(db.all().map(c => [c.projectId, c.content]), [['b', 'during move']])
})

test('a later move recovers the first source after an aborted move', async t => {
    const db = commentDatabase(t, [comment])
    const store = commentsFixture()
    t.mock.method(console, 'error', () => {})
    db.failNext()
    store.rekeySessionComments('s', 'b')
    store.rekeySessionComments('s', 'c')
    await db.settle()
    assert.deepEqual(db.all(), [{ ...comment, projectId: 'c' }])
})

test('multiple old project copies converge to the newest value at the destination', async t => {
    const other = { ...comment, projectId: 'other', content: 'other copy', updatedAt: 20 }
    const target = { ...comment, projectId: 'b' }
    const db = commentDatabase(t, [comment, other, target])
    const store = commentsFixture([comment, other, target])
    store.updateComment(target, 3, 'local destination edit')
    store.rekeySessionComments('s', 'b')
    await db.settle()
    assert.deepEqual(db.all().map(c => [c.projectId, c.content]), [['b', 'local destination edit']])
})

for (const projectId of ['c', 'a']) {
    test(`one reconnect recovers a comment another tab moved to an intermediate project before moving to ${projectId}`, async t => {
        const intermediate = { ...comment, projectId: 'b', content: 'edited in b', updatedAt: 20 }
        const db = commentDatabase(t, [intermediate])
        const store = commentsFixture()
        await store.reconcileCommentProjects(async () => [{ id: 's', project_id: projectId }])
        await db.settle()
        const expected = [{ ...intermediate, projectId }]
        assert.deepEqual(db.all(), expected)
        assert.deepEqual(Object.values(store.comments), expected)
    })
}

test('deleting after a failed move also removes an unknown intermediate key', async t => {
    const db = commentDatabase(t, [{ ...comment, projectId: 'b' }])
    const store = commentsFixture()
    t.mock.method(console, 'error', () => {})
    db.failNext()
    await store.rekeySessionComments('s', 'c')
    store.removeComment({ ...comment, projectId: 'c' }, 3)
    await db.settle()
    assert.deepEqual(db.all(), [])
})
