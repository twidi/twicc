import { test } from 'node:test'
import assert from 'node:assert/strict'
import { buildProjectGroups, buildProjectTree, flattenProjectGroups } from './projectTree.js'

const HOME = '/home/me'
const p = (id, directory) => ({ id, directory })

// A compact picture of a node: "segment[*]" (* = project) with its children.
function shape(node) {
    const own = `${node.segment}${node.project ? '*' : ''}`
    return node.children.length ? [own, node.children.map(shape)] : own
}

test('buildProjectGroups splits the home directory by its folders, the rest by the root folders', () => {
    const groups = buildProjectGroups([
        p('a', '/home/me/dev/a'),
        p('b', '/home/me/dev/b'),
        p('c', '/home/me/clients/c'),
        p('d', '/srv/d'),
    ], HOME)
    assert.deepEqual(groups.map(g => g.label), ['~/clients', '~/dev', '/srv'])
    assert.deepEqual(groups.map(g => g.path), ['/home/me/clients', '/home/me/dev', '/srv'])
    assert.deepEqual(groups[1].children.map(shape), ['a*', 'b*'])
    assert.deepEqual(groups[1].projectIds, ['a', 'b'])
})

test('buildProjectGroups orders home folders, then hidden home folders, then the others', () => {
    const groups = buildProjectGroups([
        p('1', '/tmp/x'),
        p('2', '/home/me/.config/x'),
        p('3', '/home/me/zed/x'),
        p('4', '/home/me/.cache/x'),
        p('5', '/home/me/alpha/x'),
        p('6', '/opt/x'),
    ], HOME)
    assert.deepEqual(groups.map(g => g.label), ['~/alpha', '~/zed', '~/.cache', '~/.config', '/opt', '/tmp'])
})

test('buildProjectGroups merges a group made of one folder into its label', () => {
    const groups = buildProjectGroups([p('a', '/srv/infra/a'), p('b', '/srv/infra/b')], HOME)
    assert.equal(groups.length, 1)
    assert.equal(groups[0].label, '/srv/infra')
    assert.equal(groups[0].path, '/srv/infra')
    assert.equal(groups[0].project, null)
    assert.deepEqual(groups[0].children.map(shape), ['a*', 'b*'])
})

test('buildProjectGroups merges folder chains and stops before a project', () => {
    const groups = buildProjectGroups([
        p('a', '/home/me/dev/web/front/a'),
        p('b', '/home/me/dev/web/front/b'),
        p('c', '/home/me/dev/tools/c'),
    ], HOME)
    assert.equal(groups.length, 1)
    assert.equal(groups[0].label, '~/dev')
    assert.deepEqual(groups[0].children.map(shape), [['tools', ['c*']], ['web/front', ['a*', 'b*']]])
    const webFront = groups[0].children[1]
    assert.equal(webFront.path, '/home/me/dev/web/front')
    assert.deepEqual(webFront.projectIds, ['a', 'b'])
    assert.equal(webFront.children[0].path, '/home/me/dev/web/front/a')
})

test('buildProjectGroups keeps a group with a project of its own, and the projects inside it', () => {
    const groups = buildProjectGroups([p('dev', '/home/me/dev'), p('a', '/home/me/dev/x/a')], HOME)
    assert.equal(groups.length, 1)
    assert.equal(groups[0].label, '~/dev')
    assert.equal(groups[0].project.id, 'dev')
    assert.deepEqual(groups[0].children.map(shape), [['x', ['a*']]])
    assert.deepEqual(groups[0].projectIds, ['dev', 'a'])
})

test('buildProjectGroups puts a project at the home directory in the "~" group', () => {
    const groups = buildProjectGroups([p('home', '/home/me/'), p('a', '/home/me2/a')], HOME)
    // "/home/me2" is not under "/home/me": it is a group of the root, merged down to its folder.
    assert.deepEqual(groups.map(g => [g.label, g.project?.id ?? null]), [['~', 'home'], ['/home/me2', null]])
    assert.deepEqual(groups[0].projectIds, ['home'])
})

test('buildProjectGroups without a home directory groups everything by root folder', () => {
    const groups = buildProjectGroups([p('a', '/home/me/dev/a'), p('b', '/home/me/dev/b')], null)
    assert.deepEqual(groups.map(g => g.label), ['/home/me/dev'])
})

test('buildProjectGroups leaves out projects without a directory', () => {
    assert.deepEqual(buildProjectGroups([p('a', null), p('b', '')], HOME), [])
    assert.deepEqual(buildProjectGroups([], HOME), [])
})

test('buildProjectTree still compresses folder chains and roots the paths', () => {
    const roots = buildProjectTree([p('a', '/home/me/dev/a'), p('b', '/srv/b')])
    assert.deepEqual(roots.map(shape), [['/home/me/dev', ['a*']], ['/srv', ['b*']]])
    assert.equal(roots[0].children[0].path, '/home/me/dev/a')
})

test('flattenProjectGroups lists each group at depth 0, its tree below', () => {
    const items = flattenProjectGroups(buildProjectGroups([
        p('dev', '/home/me/dev'),
        p('a', '/home/me/dev/web/front/a'),
        p('b', '/srv/infra/b'),
    ], HOME))
    assert.deepEqual(items.map(item => [item.segment, item.depth, item.isFolder, item.key, item.path]), [
        ['~/dev', 0, false, 'dev', '/home/me/dev'],
        ['web/front', 1, true, '__folder:/home/me/dev/web/front', '/home/me/dev/web/front'],
        ['a', 2, false, 'a', '/home/me/dev/web/front/a'],
        ['/srv/infra', 0, true, '__folder:/srv/infra', '/srv/infra'],
        ['b', 1, false, 'b', '/srv/infra/b'],
    ])
    assert.equal(items[2].project.id, 'a')
    // Only a project heading its group takes the group's label.
    assert.deepEqual(items.map(item => item.label), ['~/dev', null, null, null, null])
})
