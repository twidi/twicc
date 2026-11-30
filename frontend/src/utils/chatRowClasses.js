// Classes of a chat row (the virtual scroller's row wrapper in SessionItemsList and
// ShareItemsList) that describe what the row renders and what the next rendered row
// renders. The chat's CSS (SessionItem.vue, SessionEventNotice.vue) keys on them instead
// of `:has()`: a `:has()` on the rows made every DOM mutation of the page restyle the
// whole chat (measured 5-15 ms per mutation, Vue mutates the DOM every second while a
// turn runs).
//
// `chatRowShape` mirrors, branch for branch, the row slot template of both lists (keep
// them in sync; chatRowClasses.test.js pins the correspondence):
//
//     <DaySeparator v-if="item.isDaySeparator" />                     -> .day-separator
//     <SessionEventNotice v-else-if="item.isSessionEvent" />          -> .session-event-notice (SessionItemsList only)
//     <div v-else-if="!hasContent(item)" />                           -> placeholder
//     <template v-else-if="item.isGroupHead">
//         <GroupToggle />                                             -> .group-toggle, first child
//         <SessionItem v-if="<head shown>" :kind="item.kind" />       -> .session-item[data-kind]
//     </template>
//     <SessionItem v-else :kind="item.kind" />                        -> .session-item[data-kind]

import { computed, isReactive, toRaw } from 'vue'
import { hasContent } from './parsedContent.js'

// Whether an item's content is loaded, read through one cached computed per item: the
// scroller's render reads it for every row and its next row, and a streaming row's parsed
// content is replaced once per animation frame (data.js _onBufferDrain). A computed boolean
// only notifies when the presence itself changes, so a stream does not re-render the whole
// scroller. A non-reactive item has nothing to track: read directly.
const contentPresence = new WeakMap()
function isContentLoaded(item) {
    if (!isReactive(item)) return hasContent(item)
    const raw = toRaw(item)
    let presence = contentPresence.get(raw)
    if (!presence) {
        presence = computed(() => hasContent(item))
        contentPresence.set(raw, presence)
    }
    return presence.value
}

/**
 * What one row renders.
 * @param {object|null} item - the row's display item (null: no row)
 * @param {{ events: boolean, headShown: (item: object) => boolean }} options - `events`:
 *   the list has the SessionEventNotice branch; `headShown`: the v-if of the SessionItem
 *   that follows a group head's toggle.
 * @returns {{ day: boolean, notice: boolean, toggle: boolean, toggleLast: boolean, user: boolean }|null}
 */
export function chatRowShape(item, options) {
    if (!item) return null
    const shape = { day: false, notice: false, toggle: false, toggleLast: false, user: false }
    if (item.isDaySeparator) shape.day = true
    else if (options.events && item.isSessionEvent) shape.notice = true
    else if (!isContentLoaded(item)) { /* placeholder: none of the classes */ }
    else if (item.isGroupHead) {
        const shown = !!options.headShown(item)
        shape.toggle = true
        shape.toggleLast = !shown
        shape.user = shown && item.kind === 'user_message'
    } else shape.user = item.kind === 'user_message'
    return shape
}

/**
 * The row classes, for VirtualScroller's `itemClass(item, { next })`.
 *
 * - `chat-row--user`: the row contains `.session-item[data-kind="user_message"]`
 * - `chat-row--day`: the row contains `.day-separator` (always its only child)
 * - `chat-row--notice`: the row contains `.session-event-notice`
 * - `chat-row--toggle-first` / `chat-row--toggle-last`: `.group-toggle` is the row's first /
 *   last child (it is always the first child of a group-head row)
 * - `chat-row--last`: no rendered row follows
 * - `chat-row--next-user`, `chat-row--next-day`, `chat-row--next-toggle-first`: the same
 *   facts for the rendered row that follows
 */
export function chatRowClasses(item, neighbors, options) {
    const own = chatRowShape(item, options)
    if (!own) return []
    const next = chatRowShape(neighbors?.next ?? null, options)
    const classes = []
    if (own.user) classes.push('chat-row--user')
    if (own.day) classes.push('chat-row--day')
    if (own.notice) classes.push('chat-row--notice')
    if (own.toggle) classes.push('chat-row--toggle-first')
    if (own.toggleLast) classes.push('chat-row--toggle-last')
    if (!next) classes.push('chat-row--last')
    else {
        if (next.user) classes.push('chat-row--next-user')
        if (next.day) classes.push('chat-row--next-day')
        if (next.toggle) classes.push('chat-row--next-toggle-first')
    }
    return classes
}
