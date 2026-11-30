import test from 'node:test'
import assert from 'node:assert/strict'
import { querySelectorAll, assertSameNodes } from './selectorMatcher.js'

// A tiny tree: root > div.list > [div.row.a > (span.x, b), div.row > button.t, div.row.c > i]
function tree() {
    const node = (type, props = {}, children = []) => { const n = { type, props, children }; children.forEach(c => { c.parent = n }); return n }
    const x = node('span', { class: 'x' }), b = node('b'), t = node('button', { class: 't', 'data-k': 'v' }), i = node('i')
    const r1 = node('div', { class: 'row a' }, [x, b]), r2 = node('div', { class: 'row' }, [t]), r3 = node('div', { class: 'row c' }, [i])
    const list = node('div', { class: 'list' }, [r1, { type: '#text', text: ' ' }, r2, r3])
    const root = node('root', {}, [list])
    return { root, list, r1, r2, r3, x, b, t, i }
}

test('the matcher implements the selector features the :has() tests use', () => {
    const { root, list, r1, r2, r3, x, b, t } = tree()
    const q = sel => querySelectorAll(root, sel)
    assertSameNodes(q('.row:has(.x)'), [r1], '.row:has(.x)')
    assertSameNodes(q('.row:has(> .t:first-child)'), [r2], '.row:has(> .t:first-child)')
    assertSameNodes(q('.row:has(+ .row > .t)'), [r1], '.row:has(+ .row > .t)')
    assertSameNodes(q('.row:has(+ .row .t[data-k="v"])'), [r1], '.row:has(+ .row .t[data-k="v"])')
    assertSameNodes(q('.row:not(:has(+ .row))'), [r3], '.row:not(:has(+ .row))')
    assertSameNodes(q('.row:has(~ .c)'), [r1, r2], '.row:has(~ .c)')
    assertSameNodes(q('.list:has(.row .x) > .row.a'), [r1], '.list:has(.row .x) > .row.a')
    assertSameNodes(q('.row + .row'), [r2, r3], '.row + .row')
    assertSameNodes(q('.row ~ .c i'), [r3.children[0]], '.row ~ .c i')
    assertSameNodes(q('.row > :last-child'), [b, t, r3.children[0]], '.row > :last-child')
    assertSameNodes(q('.row > *:nth-child(n + 2)'), [b], '.row > *:nth-child(n + 2)')
    assertSameNodes(q('.row > :nth-child(2)'), [b], '.row > :nth-child(2)')
    assertSameNodes(q('.row:is(.a, .c)'), [r1, r3], '.row:is(.a, .c)')
    assertSameNodes(q('.row:not(.a.c)'), [r1, r2, r3], '.row:not(.a.c)')
    assertSameNodes(q('div:has(> span:only-child)'), [], 'div:has(> span:only-child)')
    assertSameNodes(q('.row:has(span.x:first-child)'), [r1], '.row:has(span.x:first-child)')
    assertSameNodes(q('.list:has(> .row:last-child.c)'), [list], '.list:has(> .row:last-child.c)')
    assertSameNodes(q('[data-k]'), [t], '[data-k]')
    assert.equal(q('.x').length, 1)
    assert.ok(x.parent === r1)
    assert.throws(() => q('.row::before'))
    assert.throws(() => q('.row:hover'))
})
