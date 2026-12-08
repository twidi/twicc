import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import { declarationsOf } from '../../tests/helpers/cssDeclarations.js'

// An absolute element takes the nearest positioned ancestor as its containing block. A scroll container that is
// not positioned, between the element and that ancestor, does not clip it: the element gives the ancestor a scroll
// range. A modal <dialog> is fixed and `overflow: auto` (browser styles), so a visually hidden element deep in a
// dialog body let a drag on the header or footer scroll the whole panel, content and glass layer, inside its frame.

const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8')
const styleOf = (source) => source.slice(source.indexOf('<style'))

test('the body of every dialog and drawer is the containing block of its absolute content', () => {
    const style = styleOf(read('../App.vue'))
    assert.ok(style.includes('\nwa-dialog::part(body),\nwa-drawer::part(body) {'), 'one rule for both panels')
    const body = declarationsOf(style, 'wa-drawer::part(body)')
    assert.equal(body.get('position'), 'relative')
    assert.equal(body.has('z-index'), false, 'no stacking context: the scroll shadows and the glass border keep their order')
})

test('the reorder handle contains its visually hidden announcement', () => {
    const style = styleOf(read('../components/ui/ReorderHandle.vue'))
    assert.equal(declarationsOf(style, '.reorder-announcement').get('position'), 'absolute')
    assert.equal(declarationsOf(style, '.reorder-control').get('position'), 'relative')
})

test('the settings detail scroller contains its absolute content', () => {
    const style = styleOf(read('../components/app/SettingsPopover.vue'))
    const detail = declarationsOf(style, '.settings-detail')
    assert.equal(detail.get('overflow-y'), 'auto')
    assert.equal(detail.get('position'), 'relative')
})

// Web Awesome locks the page behind an open dialog or drawer with `overflow: hidden` on <body>. The viewport takes
// the root's overflow when the root declares one, so with `:root { overflow-y: auto }` that lock does nothing.
test('an open dialog or drawer locks the scroll of the page', () => {
    const style = styleOf(read('../App.vue'))
    assert.equal(declarationsOf(style, ':root.wa-scroll-lock').get('overflow'), 'hidden')
})

test('menus, popovers and their scrollers keep the scroll to themselves', () => {
    const contained = (path, selector) => {
        assert.equal(declarationsOf(styleOf(read(path)), selector).get('overscroll-behavior'), 'contain', `${path} ${selector}`)
    }
    contained('../App.vue', 'wa-popover::part(body)')
    contained('../components/app/SettingsPopover.vue', '.settings-nav')
    contained('../components/app/SettingsPopover.vue', '.settings-detail')
    contained('../components/message/CommandPickerPopup.vue', '.picker-list')
    contained('../components/message/MessageHistoryPickerPopup.vue', '.picker-list')
    contained('../components/files/FilePickerPopup.vue', '.picker-panel :deep(.tree-container)')
})
