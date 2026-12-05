import test from 'node:test'
import assert from 'node:assert/strict'

import { buildListingTree, filterListingTree, isArchivePath, singleChildPaths } from './archiveListing.js'

const outline = (node) => node.type === 'directory'
    ? { [`${node.name}/ ${node.size}`]: node.children.map(outline) }
    : `${node.name} ${node.size}`

test('archive extensions', () => {
    for (const name of ['a.zip', 'a.TAR.GZ', 'a.tzst', 'a.7z', 'a.rar', 'a.whl']) {
        assert.equal(isArchivePath(`/x/${name}`), true, name)
    }
    for (const name of ['a.gz', 'a.docx', 'zip', 'a.zip.txt']) {
        assert.equal(isArchivePath(`/x/${name}`), false, name)
    }
})

test('builds implied directories, sorts and sums sizes', () => {
    const { root, fileCount, folderCount } = buildListingTree([
        ['./b.txt', 1, 'file'],
        ['src/lib/z.py', 10, 'file'],
        ['src/A.py', 5, 'file'],
        ['src/', null, 'directory'],
        ['empty/', null, 'directory'],
        ['/latest', null, 'link'],
    ], 'x.zip')
    assert.deepEqual(outline(root), {
        'x.zip/ 16': [
            { 'empty/ 0': [] },
            { 'src/ 15': [{ 'lib/ 10': ['z.py 10'] }, 'A.py 5'] },
            'b.txt 1',
            'latest null',
        ],
    })
    assert.deepEqual([fileCount, folderCount], [4, 3])
})

test('duplicates: the last one wins, a directory beats a file', () => {
    const { root, fileCount, folderCount } = buildListingTree([
        ['a', 1, 'file'],
        ['a/b', 2, 'file'],
        ['a', 3, 'file'],
        ['c', 4, 'file'],
        ['c', 5, 'file'],
        ['__proto__', 6, 'file'],
    ], 'r')
    assert.deepEqual(outline(root), { 'r/ 13': [{ 'a/ 2': ['b 2'] }, '__proto__ 6', 'c 5'] })
    assert.deepEqual([fileCount, folderCount], [3, 1])
})

test('opens the lone chain of top directories only', () => {
    const lone = buildListingTree([['p/src/a', 1, 'file'], ['p/src/b', 1, 'file']], 'r').root
    assert.deepEqual([...singleChildPaths(lone, 'r')], ['r/p', 'r/p/src'])
    const two = buildListingTree([['p/a', 1, 'file'], ['q/a', 1, 'file']], 'r').root
    assert.equal(singleChildPaths(two, 'r').size, 0)
})

test('filtering keeps ancestors and the content of a matching directory', () => {
    const { root } = buildListingTree([
        ['docs/guide.md', 1, 'file'],
        ['src/Guide.py', 2, 'file'],
        ['src/main.py', 3, 'file'],
    ], 'guide.zip')
    assert.deepEqual(outline(filterListingTree(root, 'GUIDE').root), {
        'guide.zip/ 6': [{ 'docs/ 1': ['guide.md 1'] }, { 'src/ 5': ['Guide.py 2'] }],
    })
    assert.deepEqual(outline(filterListingTree(root, 'docs').root), {
        'guide.zip/ 6': [{ 'docs/ 1': ['guide.md 1'] }],
    })
    assert.deepEqual(filterListingTree(root, 'absent'), { root: null, truncated: false })
})

test('filtering stops at the limit and says so', () => {
    const { root } = buildListingTree([['d/a1', 1, 'file'], ['d/a2', 1, 'file'], ['d/a3', 1, 'file']], 'r')
    const cut = filterListingTree(root, 'a', 2)
    assert.deepEqual(outline(cut.root), { 'r/ 3': [{ 'd/ 3': ['a1 1', 'a2 1'] }] })
    assert.equal(cut.truncated, true)
    assert.equal(filterListingTree(root, 'a', 3).truncated, false)
    // A matching directory counts for itself and each kept child.
    assert.equal(filterListingTree(root, 'd', 3).truncated, true)
})
