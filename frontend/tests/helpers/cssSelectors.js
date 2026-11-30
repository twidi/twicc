// The selectors of a source file's CSS as the browser resolves CSS nesting: a nested rule's `&`
// is `:is(<parent selector list>)`, and a nested rule without `&` is `:is(<parent list>) <rule>`.
// Lets tests read the real selectors of a .vue/.css file instead of copies of them.
import { readFileSync } from 'node:fs'
import { parse } from '@vue/compiler-sfc'
import postcss from 'postcss'

/** The CSS of a file: the concatenated <style> blocks of a .vue, or the whole .css file. */
export function cssOf(path) {
    const source = readFileSync(path, 'utf8')
    if (!path.endsWith('.vue')) return source
    return parse(source, { filename: path }).descriptor.styles.map(style => style.content).join('\n')
}

const clean = selector => selector.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\s+/g, ' ').trim()

function resolved(rule) {
    let parent = rule.parent
    while (parent && parent.type !== 'rule') parent = parent.parent
    const own = rule.selectors.map(clean)
    if (!parent) return own
    const outer = resolved(parent)
    const ref = `:is(${outer.join(', ')})`
    return own.map(inner => (inner.includes('&') ? inner.replaceAll('&', ref) : `${ref} ${inner}`))
}

/** Every rule of the CSS: { selector, decls: { prop: value } } for each selector of its list. */
export function flatRules(css) {
    const out = []
    postcss.parse(css).walkRules(rule => {
        const decls = {}
        for (const node of rule.nodes) if (node.type === 'decl') decls[node.prop] = node.value
        for (const selector of resolved(rule)) out.push({ selector, decls })
    })
    return out
}
