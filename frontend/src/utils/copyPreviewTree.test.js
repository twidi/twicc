import test from 'node:test'
import assert from 'node:assert/strict'
import { ancestorPaths, buildCopyTree, conflictPaths, visibleCopyRows } from './copyPreviewTree.js'

const entry = (path, kind = 'file', status = 'new', reason = null) => ({ path, kind, status, reason })

// Server order: depth first, directories before their children, sorted by name.
const entries = [
    entry('.git', 'directory', 'excluded', 'vcs'),
    entry('README.md', 'file', 'conflict'),
    entry('b.txt'),
    entry('link', 'file', 'excluded', 'symlink'),
    entry('src', 'directory'),
    entry('src/Z.js', 'file', 'conflict'),
    entry('src/a.js'),
    entry('src/lib', 'directory'),
    entry('src/lib/deep.js', 'file', 'conflict'),
    entry('vendor', 'directory', 'excluded', 'type_clash'),
]

test('buildCopyTree nests the entries under their directories', () => {
    const roots = buildCopyTree(entries)
    const src = roots.find(node => node.name === 'src')
    assert.deepEqual(src, {
        name: 'src', path: 'src', kind: 'directory', status: 'new', reason: null,
        children: [
            { name: 'lib', path: 'src/lib', kind: 'directory', status: 'new', reason: null, children: [
                { name: 'deep.js', path: 'src/lib/deep.js', kind: 'file', status: 'conflict', reason: null, children: null },
            ] },
            { name: 'a.js', path: 'src/a.js', kind: 'file', status: 'new', reason: null, children: null },
            { name: 'Z.js', path: 'src/Z.js', kind: 'file', status: 'conflict', reason: null, children: null },
        ],
    })
})

test('buildCopyTree sorts directories first, then names without case', () => {
    assert.deepEqual(buildCopyTree(entries).map(node => node.name),
        ['.git', 'src', 'vendor', 'b.txt', 'link', 'README.md'])
})

test('an excluded directory has no children', () => {
    const roots = buildCopyTree(entries)
    for (const name of ['.git', 'vendor']) {
        const node = roots.find(item => item.name === name)
        assert.equal(node.status, 'excluded')
        assert.equal(node.children, null)
    }
    assert.equal(roots.find(node => node.name === '.git').reason, 'vcs')
    assert.equal(roots.find(node => node.name === 'vendor').reason, 'type_clash')
    // A stray child of an excluded directory never lands inside it.
    const stray = buildCopyTree([entry('.git', 'directory', 'excluded', 'vcs'), entry('.git/HEAD')])
    assert.deepEqual(stray.map(node => node.path), ['.git', '.git/HEAD'])
})

test('buildCopyTree accepts an empty or missing list', () => {
    assert.deepEqual(buildCopyTree([]), [])
    assert.deepEqual(buildCopyTree(undefined), [])
})

test('conflictPaths lists the conflicting files in entry order', () => {
    assert.deepEqual(conflictPaths(entries), ['README.md', 'src/Z.js', 'src/lib/deep.js'])
    assert.deepEqual(conflictPaths([]), [])
})

test('ancestorPaths opens the path to each conflict', () => {
    assert.deepEqual([...ancestorPaths(conflictPaths(entries))].sort(), ['src', 'src/lib'])
})

test('visibleCopyRows shows the children of open directories only', () => {
    const roots = buildCopyTree(entries)
    const rows = open => visibleCopyRows(roots, new Set(open)).map(({ node, depth }) => `${depth}:${node.path}`)
    assert.deepEqual(rows([]), ['0:.git', '0:src', '0:vendor', '0:b.txt', '0:link', '0:README.md'])
    assert.deepEqual(rows(['src', 'src/lib', '.git']), [
        '0:.git', '0:src', '1:src/lib', '2:src/lib/deep.js', '1:src/a.js', '1:src/Z.js',
        '0:vendor', '0:b.txt', '0:link', '0:README.md',
    ])
    // A closed parent hides an open child.
    assert.deepEqual(rows(['src/lib']), rows([]))
})
