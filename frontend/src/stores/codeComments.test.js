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
import { buildKeyArray, buildCommentKey, commentedSessionIds, rekeyedComments, useCodeCommentsStore, formatComment, formatAllComments } from './codeComments.js'
import { installColonBlocks } from '../utils/markdownColonBlocks.js'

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

test('comments of a re-homed session move to its new project', () => {
    const other = { ...comment, sessionId: 't' }
    const before = { [buildCommentKey(comment)]: comment, [buildCommentKey(other)]: other }
    const { comments, moved } = rekeyedComments(before, 's', 'b')
    const expected = { ...comment, projectId: 'b' }
    assert.deepEqual(comments, { [buildCommentKey(expected)]: expected, [buildCommentKey(other)]: other })
    assert.deepEqual(moved, [{ oldKey: ['a', 's', 'x.py', 'file', '', 3], comment: expected }])
})

test('a session already in its project moves nothing', () => {
    const before = { [buildCommentKey(comment)]: comment }
    const { comments, moved } = rekeyedComments(before, 's', 'a')
    assert.equal(comments, before)
    assert.deepEqual(moved, [])
})

test('the commented sessions are listed once each', () => {
    const second = { ...comment, lineNumber: 4 }
    const other = { ...comment, sessionId: 't' }
    const all = { [buildCommentKey(comment)]: comment, [buildCommentKey(second)]: second, [buildCommentKey(other)]: other }
    assert.deepEqual(commentedSessionIds(all), ['s', 't'])
})

function commentsFixture(comments = [comment]) {
    const store = useCodeCommentsStore(createPinia())
    store.comments = Object.fromEntries(comments.map(c => [buildCommentKey(c), structuredClone(c)]))
    return store
}

test('reconciliation applies each visible row and leaves hidden sessions alone', async () => {
    const store = commentsFixture([comment, { ...comment, sessionId: 'hidden' }])
    const rekeys = []
    store.rekeySessionComments = (...args) => rekeys.push(args)
    await store.reconcileCommentProjects(async ids => {
        assert.deepEqual(ids, ['hidden', 's'])
        return [{ id: 's', project_id: 'b' }]
    })
    assert.deepEqual(rekeys, [['s', 'b', true]])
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

// IndexedDB serializes read/write transactions. Each fake transaction takes a
// snapshot when it starts and publishes it only when the transaction commits.
function commentDatabase(t, initial) {
    let rows = new Map(initial.map(c => [JSON.stringify(buildKeyArray(c)), structuredClone(c)]))
    let queue = Promise.resolve()
    let abortNext = false
    let gate
    const db = {
        close() {},
        transaction() {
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
