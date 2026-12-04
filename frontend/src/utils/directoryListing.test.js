import test from 'node:test'
import assert from 'node:assert/strict'

import { loadDirectoryChain } from './directoryListing.js'

const stub = name => ({ name, type: 'directory', loaded: false })
const file = name => ({ name, type: 'file' })

// The tree's compaction rule: walk single-directory chains of loaded nodes.
function chainOf(root, rootPath) {
    return () => {
        let node = root
        let path = rootPath
        while (node.loaded !== false && node.children.length === 1 && node.children[0].type === 'directory') {
            node = node.children[0]
            path = `${path}/${node.name}`
        }
        return { effectiveNode: node, effectivePath: path }
    }
}

function listings(map) {
    const requested = []
    return {
        requested,
        fetch: async path => {
            requested.push(path)
            if (map[path] instanceof Error) throw map[path]
            return { children: map[path] }
        },
    }
}

test('follows single-directory levels until there is something to show', async () => {
    const root = stub('archive')
    const { requested, fetch } = listings({
        '/archive': [stub('backup')],
        '/archive/backup': [stub('system')],
        '/archive/backup/system': [stub('home'), file('a.txt')],
    })

    await loadDirectoryChain(chainOf(root, '/archive'), fetch)

    assert.deepEqual(requested, ['/archive', '/archive/backup', '/archive/backup/system'])
    assert.equal(chainOf(root, '/archive')().effectivePath, '/archive/backup/system')
})

test('stops on an empty directory', async () => {
    const { requested, fetch } = listings({ '/d': [] })

    await loadDirectoryChain(chainOf(stub('d'), '/d'), fetch)

    assert.deepEqual(requested, ['/d'])
})

test('a failing level keeps the levels already loaded and throws', async () => {
    const root = stub('d')
    const { fetch } = listings({ '/d': [stub('e')], '/d/e': Error('dead') })

    await assert.rejects(loadDirectoryChain(chainOf(root, '/d'), fetch), /dead/)

    assert.equal(root.loaded, true)
    assert.equal(root.children[0].loaded, false)
})

test('stops once cancelled', async () => {
    const { requested, fetch } = listings({ '/d': [stub('e')] })
    let cancelled = false

    await loadDirectoryChain(chainOf(stub('d'), '/d'), async path => {
        cancelled = true
        return fetch(path)
    }, () => cancelled)

    assert.deepEqual(requested, ['/d'])
})
