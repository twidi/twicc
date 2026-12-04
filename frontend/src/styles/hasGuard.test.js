import test from 'node:test'
import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse } from '@vue/compiler-sfc'
import postcss from 'postcss'

// Guard: no new `:has()` in the app's own CSS (Vue <style> blocks, .css files, CSS built in JS).
// A `:has()` makes Chrome re-check its anchors on DOM mutations; in rules on large anchors, with
// `::part()`, or with descendants as subject, one childList mutation (Vue does several per second
// while a turn runs) restyled most of the page: 18.6 ms per mutation on the long session page
// before block C, 0.1-0.3 ms after. Set a class or data attribute from the template instead (see
// utils/chatRowClasses.js, SessionList's ink classes, ProjectView's `sidebar-toggle-checked`).
//
// The rules below are kept on purpose. Their condition cannot be tied to a single reactive value
// in code (DOM structure produced by several components, v-html markdown, third-party DOM, or
// :hover), so a class could not be proven equivalent. Measured cost (style + layout of one
// childList mutation, heavy session page, 39 wa-details rendered): with all of them on, 0.1 ms for
// a mutation outside the chat (session header), 1.3 ms in chat text, and up to +7 ms for a mutation
// inside a chat row next to tool cards (motion.css loading guard ~+3 ms, adjacent cards ~+3 ms,
// cross-row cards ~+5-7 ms; they overlap). Every other one: < 1 ms.
/** Comments out, whitespace collapsed. */
const normalize = selector => selector.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\s+/g, ' ').replace(/\( /g, '(').replace(/ \)/g, ')').trim()

const ALLOWED = new Map([
    // Loading line of an opened details: its content is slotted by many components (cost ~+3 ms in a chat row).
    ['styles/motion.css', 'wa-details[data-motion-loading]:not(:has(> :not([slot])))::part(content)'],
    ['styles/motion.css', 'wa-details[data-motion-loading]:not(:has(> :not([slot])))::part(content)::before'],
    ['styles/motion.css', 'wa-details[data-motion-loading]:not(:has(> :not([slot])))::part(content)::after'],
    // Group reveal on placeholder rows (inline style of the row content).
    ['styles/group-reveal.css', '.session-items .virtual-scroller-item.group-row-growing:has(> [style*="min-height"])'],
    // CodeMirror DOM (not Vue) and hover state.
    ['extensions/collapsedBar.js', '.cm-collapsedBar:has(.cm-cb-up:is(:hover, :focus-visible)) .cm-cb-preview-up'],
    ['extensions/collapsedBar.js', '.cm-collapsedBar:has(.cm-cb-down:is(:hover, :focus-visible)) .cm-cb-preview-down'],
    ['components/editor/DiffEditor.vue', '.diff-editor .cm-content .cm-changedLine:has(.cm-deletedLine)'],
    // Text-to-speech button state inside the toolbar, and hover in v-html markdown.
    ['components/ui/MarkdownContent.vue', '.message-summary-hidden > .markdown-toolbar:has(.markdown-toolbar-speech--busy)'],
    ['components/ui/MarkdownContent.vue', '.markdown-content-wrapper .markdown-toolbar:has(.markdown-toolbar-speech--busy)'],
    ['components/ui/MarkdownContent.vue', '.markdown-body blockquote:has(blockquote:hover, .code-tools:hover) > .block-tools-bar'],
    ['components/json/JsonHumanView.vue', '.jhv-markdown :deep(.markdown-body:has(> .markdown-block:only-child > .code-tools:only-child))'],
    // Third-party (Notivue) wrappers.
    ['components/tips/TipToast.vue', '.Notivue__content-message:has(> .tip-toast)'],
    ['components/tips/TipToast.vue', '.Notivue__notification:has(.tip-toast) .Notivue__icon'],
    // Teleported file previews (the dock region / overlay that ends up holding them).
    ['components/session/layout/LayoutOverlay.vue', '.layout-overlay:has(.file-pane-preview--fullscreen)'],
    ['components/session/layout/DockRegion.vue', '.dock-region:has(.file-pane-preview--fullscreen)'],
    // Footer blocks' maximized / restoring state (several child components).
    ['components/session/detail/SessionItemsList.vue', '.session-footer:has(.pending-request-form.maximized)'],
    ['components/session/detail/SessionItemsList.vue', '.session-footer:has(.hybrid-terminal-block.maximized)'],
    ['components/session/detail/SessionItemsList.vue', '.session-footer:has(.goal-block.maximized)'],
    ['components/session/detail/SessionItemsList.vue', '.session-footer:has([data-footer-restoring])'],
    // Chat item structure produced by the item components (last child of a message, adjacent cards).
    ['components/session/detail/SessionItem.vue', '.session-items .session-item:not([data-kind="user_message"]) > *:nth-child(n + 2):has(+ .message-timestamp)'],
    ['components/session/detail/SessionItem.vue', 'wa-details:has(+wa-details)'],
    ['components/session/detail/SessionItem.vue', 'wa-details:has(+wa-details)::part(base)'],
    ['components/session/detail/SessionItem.vue', 'wa-details.item-details:has(+ wa-details)::part(base)'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has(wa-details.item-details:last-child)'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has(wa-details.item-details:last-child):has(+ .virtual-scroller-item wa-details.item-details:nth-child(2))'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has(wa-details.item-details:last-child):not(:has(+ .virtual-scroller-item)):not(:has(.session-item.is-block-end))'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has(wa-details.item-details:last-child):has(+ .virtual-scroller-item wa-details.item-details:nth-child(2)) wa-details.item-details:last-child'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has(wa-details.item-details:last-child):not(:has(+ .virtual-scroller-item)):not(:has(.session-item.is-block-end)) wa-details.item-details:last-child'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has(wa-details.item-details:last-child):has(+ .virtual-scroller-item wa-details.item-details:nth-child(2)) wa-details.item-details:last-child::part(base)'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has(wa-details.item-details:last-child):not(:has(+ .virtual-scroller-item)):not(:has(.session-item.is-block-end)) wa-details.item-details:last-child::part(base)'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has(wa-details.item-details:last-child) + .virtual-scroller-item wa-details.item-details:nth-child(2)'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has(wa-details.item-details:last-child) + .virtual-scroller-item wa-details.item-details:nth-child(2)::part(base)'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has( > .session-item[data-kind="assistant_message"] > .text-content:last-child)\n    + .virtual-scroller-item > .session-item[data-kind="assistant_message"] > .text-content:nth-child(2)'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has( > .session-item[data-kind="assistant_message"] > .text-content:last-child)\n    + .virtual-scroller-item > .session-item[data-kind="assistant_message"]:has(> .working-assistant-message:nth-child(2))'],
    ['components/session/detail/SessionItem.vue', '.session-items .virtual-scroller-item:has( > .session-item > :is(.message-timestamp, .anchored-clamp-footer):last-child)\n    + .virtual-scroller-item > .session-item:is(\n        [data-synthetic-kind="background-work-status"],\n        [data-synthetic-kind="starting-assistant-message"],\n        [data-synthetic-kind="working-assistant-message"],\n        [data-synthetic-kind="streaming-block"]\n    ) > .text-content:nth-child(2)'],
    // Small components (cheap anchors; class not proven yet).
    ['components/project/ProjectDetailHeader.vue', '.detail-stats:not(:has(+ .detail-nav-list))'],
    ['components/terminal/TerminalExtraKeysBar.vue', '.extra-key:has(wa-icon)'],
    ['components/session/detail/SessionHeader.vue', '.session-project :deep(.project-badge-name:has(+ .project-badge-sep))'],
    ['components/sidebar/SidebarRail.vue', '.panel-card:has(.android-app-menu-host)'],
    // Settings (block A files).
    ['components/app/SettingsPopover.vue', '.settings-sections .setting-group > :not(label):not(.setting-group-hint):has(+ .setting-group-hint)'],
    ['components/app/NotificationSettings.vue', '.settings-section .setting-group > .notif-switch-row:has(+ .notif-switch-row)'],
].map(([file, selector]) => [`${file}: ${normalize(selector)}`, true]))

const SRC = fileURLToPath(new URL('..', import.meta.url))

function files(dir) {
    return readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
        const path = join(dir, entry.name)
        if (entry.isDirectory()) return files(path)
        return /\.(vue|css)$/.test(entry.name) || (/\.js$/.test(entry.name) && !/\.test\.js$/.test(entry.name)) ? [path] : []
    })
}

/** The full selectors of a rule, with CSS nesting resolved against its parent rules. */
function fullSelectors(rule) {
    let parent = rule.parent
    while (parent && parent.type !== 'rule') parent = parent.parent
    if (!parent) return rule.selectors
    const out = []
    for (const outer of fullSelectors(parent)) {
        for (const inner of rule.selectors) out.push(inner.includes('&') ? inner.replaceAll('&', outer) : `${outer} ${inner}`)
    }
    return out
}

/** The string literals of a script: '…', "…" and `…` (escapes honoured, comments skipped). */
export function jsStrings(code) {
    const out = []
    for (let i = 0; i < code.length; i++) {
        const c = code[i]
        if (c === '/' && code[i + 1] === '/') { i = code.indexOf('\n', i); if (i < 0) break; continue }
        if (c === '/' && code[i + 1] === '*') { i = code.indexOf('*/', i + 2) + 1; if (i <= 0) break; continue }
        if (c !== "'" && c !== '"' && c !== '`') continue
        let j = i + 1, text = ''
        while (j < code.length && code[j] !== c) { if (code[j] === '\\') { text += code[j + 1]; j += 2 } else text += code[j++] }
        out.push(text)
        i = j
    }
    return out
}

/** Every selector of the file that contains `:has(`. */
function hasSelectors(path) {
    const source = readFileSync(path, 'utf8')
    if (!source.includes(':has(')) return []
    const out = []
    if (path.endsWith('.js') || path.endsWith('.vue')) {
        // CSS built in JS (CodeMirror themes, style strings…): every string literal of the script.
        const { descriptor } = path.endsWith('.vue') ? parse(source, { filename: path }) : { descriptor: null }
        const script = descriptor ? [descriptor.script?.content, descriptor.scriptSetup?.content].filter(Boolean).join('\n') : source
        out.push(...jsStrings(script).filter(text => text.includes(':has(')).map(normalize))
        if (!descriptor) return out
    }
    const blocks = path.endsWith('.vue') ? parse(source, { filename: path }).descriptor.styles.map(s => s.content) : [source]
    for (const css of blocks) {
        if (!css.includes(':has(')) continue
        postcss.parse(css).walkRules(rule => {
            for (const selector of fullSelectors(rule)) if (selector.includes(':has(')) out.push(normalize(selector))
        })
    }
    return out
}

test('no :has() in the app CSS outside the measured allow-list', () => {
    const found = []
    for (const path of files(SRC)) for (const selector of hasSelectors(path)) found.push(`${relative(SRC, path)}: ${selector}`)
    const unexpected = found.filter(entry => !ALLOWED.has(entry))
    assert.deepEqual(unexpected, [], `New :has() selectors (set a class from the template instead):\n${unexpected.join('\n')}`)
    const stale = [...ALLOWED.keys()].filter(entry => !found.includes(entry))
    assert.deepEqual(stale, [], 'Allow-list entries without a rule: remove them')
})

test('the guard reads every kind of JS string literal', () => {
    assert.deepEqual(jsStrings(`const a = '.x:has(.y)', b = ".p:has(+ .q)", c = \`.r:has(\${s}) .t\` // '.no:has(1)'\n/* ".no:has(2)" */`),
        ['.x:has(.y)', '.p:has(+ .q)', '.r:has(${s}) .t'])
})

test('the guard finds :has() in nested rules, .css files and CSS built in JS', () => {
    const css = '.a { &:has(.b) { color: red } .c:has(+ .d) { color: red } }'
    const selectors = []
    postcss.parse(css).walkRules(rule => { for (const s of fullSelectors(rule)) if (s.includes(':has(')) selectors.push(s) })
    assert.deepEqual(selectors, ['.a:has(.b)', '.a .c:has(+ .d)'])
})
