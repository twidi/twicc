import test from 'node:test'
import assert from 'node:assert/strict'

import { dataFormatOf, parseDataDocument, TooComplexError } from './dataTree.js'
import { childPath, ROOT_PATH } from './jsonPath.js'

const at = (...keys) => keys.reduce(childPath, ROOT_PATH)
// { "a/b": { before: [...] } } with only the filled slots, for readable assertions.
function commentsOf({ comments }) {
    return Object.fromEntries([...comments].map(([path, slots]) => [
        path.split('\u001f').slice(1).join('/'),
        Object.fromEntries(Object.entries(slots).filter(([, list]) => list.length)),
    ]))
}

test('formats by extension', () => {
    assert.equal(dataFormatOf('/a/b.YML'), 'yaml')
    assert.equal(dataFormatOf('/a/b.json5'), 'json5')
    assert.equal(dataFormatOf('/a/b.md'), null)
})

test('JSONC comments are attached to their nodes', async () => {
    const result = await parseDataDocument(`// header
{ // root
  // about a
  "a": 1, // inline a
  "b": { // opens b
    "c": [1, 2] // inline c
    /* dangling in b */
  },
  "empty": {
    // nothing here
  }
} // closing
`, 'jsonc')
    assert.deepEqual(result.data, { a: 1, b: { c: [1, 2] }, empty: {} })
    assert.deepEqual(commentsOf(result), {
        '': { before: ['// header'], inline: ['// root', '// closing'] },
        a: { before: ['// about a'], inline: ['// inline a'] },
        b: { inline: ['// opens b'], after: ['/* dangling in b */'] },
        'b/c': { inline: ['// inline c'] },
        empty: { after: ['// nothing here'] },
    })
})

test('JSON5 syntax and comments', async () => {
    const result = await parseDataDocument("{ /* x */ unquoted: 'v', n: .5, h: 0xFF, // end\n}", 'json5')
    assert.deepEqual(result.data, { unquoted: 'v', n: 0.5, h: 255 })
    assert.equal(result.comments.size > 0, true)
})

test('a .json file may hold comments, and errors stay the JSON ones', async () => {
    const result = await parseDataDocument('{"a": 1, // x\n}', 'json')
    assert.deepEqual(result.data, { a: 1 })
    assert.deepEqual(commentsOf(result), { a: { inline: ['// x'] } })
    await assert.rejects(parseDataDocument('{"a": }', 'json'), SyntaxError)
    await assert.rejects(parseDataDocument('{"a": }', 'jsonc'), /\(1:8\)/)
})

test('YAML 1.2 scalars and comments', async () => {
    const result = await parseDataDocument(`# top
on: push # why
jobs:
  # the tests
  test:
    steps:
      # first step
      - name: "# not a comment"
        run: |
          echo # not a comment either
flag: yes
big: 9007199254740993
# bottom
`, 'yaml')
    assert.deepEqual(result.data, {
        on: 'push',
        jobs: { test: { steps: [{ name: '# not a comment', run: 'echo # not a comment either\n' }] } },
        flag: 'yes',
        big: '9007199254740993',
    })
    assert.deepEqual(commentsOf(result), {
        on: { before: ['# top'], inline: ['# why'] },
        'jobs/test': { before: ['# the tests'] },
        'jobs/test/steps/0': { before: ['# first step'] },
        '': { after: ['# bottom'] },
    })
})

test('a trailing YAML comment stays on its own node, not on an ancestor', async () => {
    const result = await parseDataDocument('jobs:\n  test:\n    steps:\n      - uses: checkout # pinned\n', 'yaml')
    assert.deepEqual(commentsOf(result), { 'jobs/test/steps/0/uses': { inline: ['# pinned'] } })
})

test('YAML documents, merge keys and empty files', async () => {
    const many = await parseDataDocument('a: 1\n---\n# second\nb: 2\n', 'yaml')
    assert.deepEqual(many.data, [{ a: 1 }, { b: 2 }])
    assert.deepEqual(commentsOf(many), { '1': { before: ['# second'] } })
    const merged = await parseDataDocument('base: &b {x: 1}\nuse:\n  <<: *b\n  y: 2\n', 'yaml')
    assert.deepEqual(merged.data.use, { x: 1, y: 2 })
    assert.equal((await parseDataDocument('', 'yaml')).data, null)
})

test('hostile or broken YAML is rejected', async () => {
    let bomb = 'a: &a [x,x,x,x,x,x,x,x,x,x]\n'
    for (const [previous, name] of ['ab', 'bc', 'cd', 'de', 'ef', 'fg']) {
        bomb += `${name}: &${name} [${Array(10).fill(`*${previous}`).join(',')}]\n`
    }
    await assert.rejects(parseDataDocument(bomb, 'yaml'))
    await assert.rejects(parseDataDocument('&a [*a]\n', 'yaml'))
    await assert.rejects(parseDataDocument('['.repeat(100_000), 'yaml'))
    await assert.rejects(parseDataDocument(`a: ${'['.repeat(200)}${']'.repeat(200)}\n`, 'yaml'), TooComplexError)
    await assert.rejects(parseDataDocument('a: [1\n', 'yaml'))
})

test('TOML tables, dates and comments', async () => {
    const result = await parseDataDocument(`# project
name = "demo" # inline
[tool.ruff]
# width
line-length = 120
day = 2026-12-05
list = [
  1, # one
  2,
]
[[bin]]
id = { x.y = 1 }
# the second one
[[bin]]
id = 9007199254740993
`, 'toml')
    assert.deepEqual(result.data, {
        name: 'demo',
        tool: { ruff: { 'line-length': 120, day: '2026-12-05', list: [1, 2] } },
        bin: [{ id: { x: { y: 1 } } }, { id: '9007199254740993' }],
    })
    assert.deepEqual(commentsOf(result), {
        name: { before: ['# project'], inline: ['# inline'] },
        'tool/ruff/line-length': { before: ['# width'] },
        'tool/ruff/list/0': { inline: ['# one'] },
        'bin/1': { before: ['# the second one'] },
    })
    await assert.rejects(parseDataDocument('a = \n', 'toml'))
    assert.deepEqual((await parseDataDocument('__proto__ = 1\n', 'toml')).data, JSON.parse('{"__proto__": 1}'))
})

test('keys with dots keep distinct paths', async () => {
    const result = await parseDataDocument('{"a.b": 1, // x\n "a": {"b": 2}}', 'jsonc')
    assert.equal(result.comments.has(at('a.b')), true)
    assert.equal(result.comments.has(at('a', 'b')), false)
})
