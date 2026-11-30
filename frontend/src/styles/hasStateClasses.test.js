import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parse } from '@vue/compiler-sfc'

// Static proofs for the state classes that replaced `:has()` rules (block C of the main-thread
// work): each class is set from the same condition that renders what the `:has()` looked for.
// The chat rows have their own render test (utils/chatRowClasses.test.js).

const SRC = fileURLToPath(new URL('..', import.meta.url))
const read = path => readFileSync(join(SRC, path), 'utf8')
const ELEMENT = 1, ATTRIBUTE = 6, DIRECTIVE = 7

function templateAst(path) {
    return parse(read(path), { filename: path, templateParseOptions: { isCustomElement: tag => tag.startsWith('wa-') } }).descriptor.template.ast
}
function staticAttr(node, name) { return (node.props ?? []).find(p => p.type === ATTRIBUTE && p.name === name)?.value?.content ?? null }
function directive(node, name, arg = null) {
    return (node.props ?? []).find(p => p.type === DIRECTIVE && p.name === name && (arg === null || p.arg?.content === arg)) ?? null
}
function walk(node, visit, ancestors = []) {
    visit(node, ancestors)
    for (const child of node.children ?? []) if (child.type === ELEMENT) walk(child, visit, [...ancestors, node])
}
function vueFiles(dir) {
    return readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
        const path = join(dir, entry.name)
        if (entry.isDirectory()) return vueFiles(path)
        return entry.name.endsWith('.vue') ? [relative(SRC, path)] : []
    })
}
/** The v-if / v-else-if / v-else of a node, with the conditions of the branches before it. */
function branch(node, parent) {
    const own = node.props.find(p => p.type === DIRECTIVE && ['if', 'else-if', 'else'].includes(p.name))
    if (!own) return null
    const siblings = parent.children.filter(c => c.type === ELEMENT)
    const before = []
    for (let i = siblings.indexOf(node) - 1; i >= 0 && own.name !== 'if'; i--) {
        const d = siblings[i].props.find(p => p.type === DIRECTIVE && ['if', 'else-if'].includes(p.name))
        if (!d) break
        before.unshift(`!(${d.exp.content})`)
        if (d.name === 'if') break
    }
    return [...before, own.exp ? own.exp.content : 'true'].join(' && ')
}

test('ProjectView: the wrapper class and the checkbox read the same `checked` ref, synced on every checkbox write', () => {
    const source = read('views/ProjectView.vue')
    assert.match(source, /<div class="project-view-wrapper"\s+:class="\{ 'project-view-wrapper--peer': peerSystemConfigured, 'sidebar-toggle-checked': checked \}"/)
    assert.match(source, /<input type="checkbox" id="sidebar-toggle-state" class="sidebar-toggle-checkbox" :checked="checked" @change="handleSidebarToggle"\/>/)
    const script = source.match(/<script setup>([\s\S]*?)<\/script>/)[1]
    const body = name => { const start = script.indexOf(`function ${name}(`); return script.slice(start, script.indexOf('\n}', start)) }
    assert.match(body('handleSidebarToggle'), /syncSidebarState\(\)/)
    assert.match(body('syncSidebarState'), /if \(checkbox\) checked.value = checkbox.checked/)
    // Every direct write of the checkbox state is followed, before the end of its block, by a
    // sync, by handleSidebarToggle, or by a `change` event (whose handler syncs).
    const writes = [...script.matchAll(/checkbox\.checked = [^\n]+\n/g)]
    assert.ok(writes.length >= 6)
    for (const write of writes) {
        const rest = script.slice(write.index + write[0].length)
        const next = rest.slice(0, rest.search(/\n\s*\}/))
        assert.match(next, /syncSidebarState\(\)|handleSidebarToggle\(\)|dispatchEvent\(new Event\('change'\)\)/, write[0])
    }
    assert.match(read('utils/railScopeNavigation.js'), /checkbox\.checked = mobile\s+checkbox\.dispatchEvent\(new Event\('change'\)\)/)
    // Only ProjectView reads or writes this checkbox.
    for (const file of vueFiles(SRC).filter(f => f !== 'views/ProjectView.vue')) assert.doesNotMatch(read(file), /sidebar-toggle-state|sidebar-toggle-checkbox/, file)
})

test('ProjectView: the sidebar divider and header classes use the conditions of what follows them', () => {
    const ast = templateAst('views/ProjectView.vue')
    let aside = null
    walk(ast, node => { if (node.tag === 'aside' && staticAttr(node, 'class') === 'sidebar') aside = node })
    const kids = aside.children.filter(c => c.type === ELEMENT)
    const at = kids.findIndex(k => staticAttr(k, 'class') === 'sidebar-sessions')
    const [header, divider, list] = kids.slice(at - 2, at + 1)
    assert.equal(staticAttr(header, 'class'), 'sidebar-header')
    assert.equal(directive(header, 'bind', 'class').exp.content, "{ 'sidebar-header--list-has-items': hasDisplayedItems }")
    assert.equal(divider.tag, 'wa-divider')
    assert.equal(directive(divider, 'bind', 'class').exp.content, "{ 'sidebar-list-divider--list-has-items': hasDisplayedItems }")
    assert.equal(directive(list, 'bind', 'data-has-items').exp.content, 'hasDisplayedItems')
    for (const node of [header, divider, list]) assert.equal(branch(node, aside), null, 'unconditional')
    const footerAt = kids.findIndex(k => staticAttr(k, 'class') === 'sidebar-footer')
    const footerDivider = kids[footerAt - 1], footer = kids[footerAt]
    assert.equal(footerDivider.tag, 'wa-divider')
    assert.equal(branch(footerDivider, aside), 'hasSidebarFooter')
    assert.equal(branch(footer, aside), 'hasSidebarFooter')
    assert.equal(directive(footerDivider, 'bind', 'class').exp.content, "{ 'sidebar-footer-divider--usage': quotaHasUsage && quotaComputed }")
    const usage = footer.children.filter(c => c.type === ELEMENT).filter(c => (staticAttr(c, 'class') ?? '').split(' ').includes('sidebar-footer-usage'))
    assert.equal(usage.length, 1)
    assert.equal(branch(usage[0], footer), 'quotaHasUsage && quotaComputed')
    // The other direct wa-divider children of the sidebar are not followed by the list or the footer.
    assert.equal(kids.filter(k => k.tag === 'wa-divider').length, 2)
})

test('every wa-button-group with a direct accent wa-button, and only those, carry button-group--accent', () => {
    // Direct children that are components: their root element (pinned).
    const componentRoots = {
        AppTooltip: () => assert.match(read('components/ui/AppTooltip.vue'), /<template>\s*<wa-tooltip/),
        NewSessionProjectPicker: () => assert.match(read('components/project/NewSessionProjectPicker.vue'), /<template>\s*<wa-dropdown/),
        TextToSpeechButton: () => assert.match(read('components/ui/TextToSpeechButton.vue'), /<template>\s*<wa-button\s[^>]*appearance="filled"/),
    }
    const groups = []
    for (const file of vueFiles(SRC)) {
        if (!read(file).includes('<wa-button-group')) continue
        walk(templateAst(file), node => {
            if (node.tag !== 'wa-button-group') return
            const direct = []
            const collect = parent => { for (const c of parent.children.filter(x => x.type === ELEMENT)) {
                if (c.tag === 'template' && !directive(c, 'slot')) { assert.equal(directive(c, 'if') || directive(c, 'else-if') || directive(c, 'for'), null, `${file}: conditional template in a button group`); collect(c) } else direct.push(c)
            } }
            collect(node)
            let accent = false
            for (const child of direct) {
                if (/^[A-Z]/.test(child.tag)) { assert.ok(componentRoots[child.tag], `${file}: unknown component ${child.tag} in a button group`); componentRoots[child.tag](); continue }
                if (child.tag !== 'wa-button') continue
                assert.equal(directive(child, 'bind', 'appearance'), null, `${file}: dynamic appearance`)
                const appearance = staticAttr(child, 'appearance') ?? 'accent' // Web Awesome's default, reflected
                if (appearance === 'accent') {
                    assert.equal(directive(child, 'if') || directive(child, 'else-if') || directive(child, 'else') || directive(child, 'for'), null, `${file}: conditional accent button`)
                    accent = true
                }
            }
            const classes = (staticAttr(node, 'class') ?? '').split(/\s+/)
            assert.equal(directive(node, 'bind', 'class'), null, `${file}: dynamic group class`)
            assert.equal(classes.includes('button-group--accent'), accent, `${file}:${node.loc.start.line}`)
            groups.push(`${file}:${accent}`)
        })
    }
    assert.ok(groups.filter(g => g.endsWith('true')).length === 5, groups.join('\n'))
    assert.ok(groups.length >= 9)
})

test('ToolUseContent: hasSummaryButton is the union of the template branches that render a summary button', () => {
    const file = 'components/session/detail/items/ToolUseContent.vue'
    let right = null
    walk(templateAst(file), node => { if (staticAttr(node, 'class') === 'items-details-summary-right') right = node })
    const found = []
    walk(right, (node, ancestors) => {
        if (node.tag !== 'wa-button') return
        const chain = [...ancestors.slice(ancestors.indexOf(right) + 1), node]
            .map((n, i, all) => branch(n, i === 0 ? right : all[i - 1])).filter(Boolean)
        found.push(chain.join(' && '))
    })
    assert.deepEqual(found, [
        'isAgentCard && !(isAgentSpawnPending) && agentId',
        'isAgentCard && !(isAgentSpawnPending) && agentId && showStopAgent',
        'isWorkflow && !parentSessionId && workflowRunId',
        'canViewInFilesTab',
    ])
    const source = read(file)
    assert.match(source, /const hasSummaryButton = computed\(\(\) =>\s+\(isAgentCard\.value && !isAgentSpawnPending\.value && !!agentId\.value\)\s+\|\| \(isWorkflow\.value && !props\.parentSessionId && !!workflowRunId\.value\)\s+\|\| !!canViewInFilesTab\.value\)/)
    assert.match(source, /class="item-details tool-use" :class="\{ 'item-details--summary-button': hasSummaryButton \}"/)
    // The other summary right blocks hold no button; no other component renders one; no card nests a card.
    for (const other of ['components/session/detail/items/claude_code/ThinkingContent.vue', 'components/session/detail/items/codex/Reasoning.vue']) {
        let block = null
        walk(templateAst(other), node => { if (staticAttr(node, 'class') === 'items-details-summary-right') block = node })
        const buttons = []
        walk(block, node => { if (node.tag === 'wa-button') buttons.push(node) })
        assert.equal(buttons.length, 0, other)
    }
    const producers = vueFiles(SRC).filter(f => /class="items-details-summary-right"/.test(read(f)))
    assert.deepEqual(producers.sort(), [file, 'components/session/detail/items/claude_code/ThinkingContent.vue', 'components/session/detail/items/codex/Reasoning.vue'].sort())
    const cardImporters = vueFiles(SRC).filter(f => /import (ToolUseContent|ThinkingContent|CodexReasoning|Reasoning) from/.test(read(f)))
    assert.deepEqual(cardImporters.sort(), ['components/session/detail/SessionItem.vue', 'components/session/detail/items/claude_code/ContentList.vue',
        'components/session/detail/items/codex/Message.vue', 'components/session/detail/items/codex/ToolUse.vue'].sort())
})

test('SearchOverlay: the ink is marked visited exactly when the selected card is visited', () => {
    const source = read('components/app/SearchOverlay.vue')
    const cards = source.slice(source.indexOf('v-for="(result, index) in results"'), source.indexOf('v-for="(result, index) in results"') + 300)
    assert.match(cards, /selected: index === selectedIndex,\s+visited: visitedSessionIds\.has\(result\.session_id\),/)
    assert.match(source, /class="glide-ink" :class="\{ 'glide-ink--visited': !!results\[selectedIndex\] && visitedSessionIds\.has\(results\[selectedIndex\]\.session_id\) \}"/)
})

test('SessionItem: the detail toggle wrapper class is the render condition of its comments indicator', () => {
    const item = read('components/session/detail/SessionItem.vue')
    assert.match(item, /<div v-if="showDetailToggle" class="detail-toggle-wrapper" :class="\{ 'detail-toggle-wrapper--comments': blockCommentsCount > 0 \}">/)
    assert.match(item, /<CodeCommentsIndicator :count="blockCommentsCount" :show-tooltip="false" class="detail-toggle-comments" \/>/)
    const indicator = read('components/ui/CodeCommentsIndicator.vue')
    assert.match(indicator, /<template>\s*<span v-if="effectiveCount > 0" class="code-comments-indicator">/)
    assert.match(indicator, /const effectiveCount = computed\(\(\) => \{\s*if \(props\.count !== null\) return props\.count\s*if \(effectiveProjectIds\.value\)/)
    assert.match(item, /blockCommentsCount: \{\s*type: Number,\s*default: 0/)
    for (const file of vueFiles(SRC)) if (file !== 'components/session/detail/SessionItem.vue') assert.doesNotMatch(read(file), /detail-toggle-comments/, file)
})

test('SessionItem: the JSON view is never a first child (the former :has() rules on it never matched)', () => {
    const producers = vueFiles(SRC).filter(f => /\bjson-view\b(?!-|er)/.test(read(f).replace(/<style[\s\S]*?<\/style>/g, '')))
    assert.deepEqual(producers, ['components/session/detail/SessionItem.vue'])
    const root = templateAst('components/session/detail/SessionItem.vue').children.find(c => c.type === ELEMENT)
    const kids = root.children.filter(c => c.type === ELEMENT)
    assert.equal(kids[0].tag, 'div')
    assert.equal(branch(kids[0], root), null, 'the first child is unconditional')
    assert.equal(staticAttr(kids[1], 'class'), 'json-view')
    const nested = []
    walk(root, node => { if (node !== kids[1] && (staticAttr(node, 'class') ?? '').split(' ').includes('json-view')) nested.push(node) })
    assert.equal(nested.length, 0)
})

test('sidebar lists: the ink classes come from the classes the rows render', () => {
    const list = read('components/session/list/SessionList.vue')
    assert.match(list, /:item-class="rowClass"/)
    assert.match(list, /<template #before="\{ rendered \}"><span ref="inkRef" class="glide-ink" :class="inkClass\(rendered\)"/)
    assert.match(list, /'glide-ink--arriving': rendered\.some\(row => normalizeClass\(rowClass\(row\.item\)\)\.split\(' '\)\.includes\('list-arriving'\)\)/)
    assert.match(list, /'glide-ink--selected-active': selectedActiveRows\.size > 0/)
    assert.match(read('components/virtual-scroller/VirtualScroller.vue'), /<slot name="before" :rendered="renderedItems" \/>/)
    const bookmarks = read('components/artifacts/ArtifactBookmarkList.vue')
    const entries = bookmarks.slice(bookmarks.indexOf('v-for="(b, index) in displayItems"'), bookmarks.indexOf('v-for="(b, index) in displayItems"') + 200)
    assert.match(entries, /class="bookmark-entry"\s+:class="entryClass\(b\)"/)
    assert.match(bookmarks, /<span ref="inkRef" class="glide-ink" :class="inkClass\(\)" aria-hidden="true">/)
    assert.match(bookmarks, /function inkClass\(\) \{\s*return \{ 'glide-ink--arriving': displayItems\.value\.some\(b => normalizeClass\(entryClass\(b\)\)\.split\(' '\)\.includes\('list-arriving'\)\) \}/)
    assert.doesNotMatch(bookmarks, /sidebar-row-wrapper--selected/)
    const row = read('components/session/list/SessionListItem.vue')
    assert.match(row, /'sidebar-row-wrapper--selected': selected \|\| linkArmed,/)
    assert.match(row, /'sidebar-row--active': showActiveStyle,/)
    assert.match(row, /registerSelectedActiveRow\(\(\) => \(selected\.value \|\| linkArmed\.value\) && showActiveStyle\.value\)/)
    assert.match(list, /provide\('sidebarSelectedActiveRows', selectedActiveRows\)/)
    assert.match(read('utils/sidebarSelectedActiveRows.js'), /export const SELECTED_ACTIVE_ROWS_KEY = 'sidebarSelectedActiveRows'/)
})
