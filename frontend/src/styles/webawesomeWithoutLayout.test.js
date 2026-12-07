import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

// The app loads Web Awesome's CSS without utilities/layout.css (styles/webawesome-without-layout.css):
// its `[class*='wa-…'] > *` rules made any class change restyle the element's whole subtree. No
// component uses the layout classes, so none needs those rules.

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

test('no component uses the layout classes', () => {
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
    assert.deepEqual(users, {})
})
