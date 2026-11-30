import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse } from '@vue/compiler-sfc'
import postcss from 'postcss'

// The app loads Web Awesome's CSS without utilities/layout.css (styles/webawesome-without-layout.css):
// its `[class*='wa-…'] > *` rules made any class change restyle the element's whole subtree. The
// only user of the layout classes, ActivityDashboard.vue, carries an exact copy of the rules it uses.

const SRC = fileURLToPath(new URL('..', import.meta.url))
const WA = fileURLToPath(new URL('../../node_modules/@awesome.me/webawesome/dist/styles/', import.meta.url))
const read = path => readFileSync(path, 'utf8')
const imports = css => [...css.matchAll(/@import url\('([^']+)'\);/g)].map(m => m[1])

test('the entry imports exactly what webawesome.css imports, in order, minus utilities/layout.css', () => {
    const expand = (file, base) => imports(read(join(WA, file))).flatMap(path => (path === 'utilities.css' ? expand('utilities.css') : [path]))
    const expected = expand('webawesome.css').filter((path, index, all) => !(path === 'layers.css' && all.indexOf(path) !== index))
        .filter(path => path !== 'utilities/layout.css')
    const actual = imports(read(join(SRC, 'styles/webawesome-without-layout.css'))).map(path => path.replace('@awesome.me/webawesome/dist/styles/', ''))
    assert.deepEqual(actual, expected)
    const main = read(join(SRC, 'main.js'))
    assert.match(main, /import '\.\/styles\/webawesome-without-layout\.css'/)
    assert.doesNotMatch(main, /webawesome\.css'/)
})

function sourceFiles(dir) {
    return readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
        const path = join(dir, entry.name)
        if (entry.isDirectory()) return sourceFiles(path)
        return /\.(vue|js|html|json|md)$/.test(entry.name) && !entry.name.endsWith('.test.js') ? [path] : []
    })
}

test('only ActivityDashboard uses layout classes, and only cluster / flank / stack (no variants)', () => {
    const users = {}
    for (const path of sourceFiles(SRC)) {
        // Comments out (the plural "wa-split-panels" in two comments is prose, not a class).
        const source = read(path).replace(/<style[\s\S]*?<\/style>/g, '').replace(/<!--[\s\S]*?-->|\/\*[\s\S]*?\*\/|(^|[^:])\/\/[^\n]*/g, '$1')
        // Any token holding a layout utility name, whatever surrounds it (the CSS matched substrings).
        // `wa-split-panel` itself is the Web Awesome element's tag name, never a class.
        const tokens = [...source.matchAll(/[\w:-]*wa-(?:cluster|flank|frame|grid|split|stack)[\w:-]*/g)].map(m => m[0])
            .filter(token => token !== 'wa-split-panel')
        if (tokens.length) users[relative(SRC, path)] = [...new Set(tokens)].sort()
    }
    assert.deepEqual(users, { 'components/activity/ActivityDashboard.vue': ['wa-cluster', 'wa-flank', 'wa-stack', 'wa-stack-wrap'] })
})

test('ActivityDashboard copies the layout.css rules it needs, same layer, same order, same declarations', () => {
    const declsOf = rule => rule.nodes.filter(n => n.type === 'decl').map(d => `${d.prop}: ${d.value}`)
    const original = []
    postcss.parse(read(join(WA, 'utilities/layout.css'))).walkRules(rule => {
        if (rule.parent.type === 'atrule' && rule.parent.name === 'layer') original.push({ selector: rule.selector.replace(/\s+/g, ' '), decls: declsOf(rule) })
    })
    const { descriptor } = parse(read(join(SRC, 'components/activity/ActivityDashboard.vue')))
    const global = descriptor.styles.find(style => !style.scoped)
    const copy = []
    postcss.parse(global.content).walkRules(rule => {
        assert.equal(rule.parent.type === 'atrule' && rule.parent.name === 'layer' && rule.parent.params, 'wa-utilities')
        copy.push({ selector: rule.selector.replace(/\s+/g, ' '), decls: declsOf(rule) })
    })
    const S = ".wa-cluster, .wa-flank, .wa-stack, .wa-stack-wrap"
    const map = [
        ["\\[class\\*='wa-cluster'\\], \\[class\\*='wa-flank'\\], \\[class\\*='wa-frame'\\], \\[class\\*='wa-grid'\\], \\[class\\*='wa-stack'\\], \\[class\\*='wa-split'\\] \\) > \\*$", `:is(${S}) > *`],
        ["^:where\\( \\[class\\*='wa-cluster'\\]", `:where(${S})`],
        ["^\\[class\\*='wa-cluster'\\]$", '.wa-cluster'],
        ["^:where\\(\\[class\\*='wa-cluster'\\]\\)$", ':where(.wa-cluster)'],
        ["^\\[class\\*='wa-flank'\\]$", '.wa-flank'],
        ["^\\[class\\*='wa-flank'\\]:not\\(\\[class\\*='\\\\:end'\\]\\) > :first-child", '.wa-flank:not(.wa-flank\\:end) > :first-child'],
        ["^\\[class\\*='wa-flank'\\]:not\\(\\[class\\*='\\\\:end'\\]\\) > :last-child", '.wa-flank:not(.wa-flank\\:end) > :last-child'],
        ["^:where\\(\\[class\\*='wa-flank'\\]\\)$", ':where(.wa-flank)'],
        ["^\\[class\\*='wa-stack'\\]$", ':is(.wa-stack, .wa-stack-wrap)'],
        ["^:where\\(\\[class\\*='wa-stack'\\]\\)$", ':where(.wa-stack, .wa-stack-wrap)'],
    ]
    const expected = map.map(([pattern, selector]) => {
        const source = original.find(rule => new RegExp(pattern).test(rule.selector))
        assert.ok(source, pattern)
        return { selector, decls: source.decls }
    })
    // The original order of these rules in layout.css is kept.
    const order = map.map(([pattern]) => original.findIndex(rule => new RegExp(pattern).test(rule.selector)))
    assert.deepEqual(order, [...order].sort((a, b) => a - b))
    assert.deepEqual(copy, expected)
})
