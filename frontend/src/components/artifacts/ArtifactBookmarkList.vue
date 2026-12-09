<script setup>
// ArtifactBookmarkList.vue — the sidebar list in Artifacts mode. The
// artifacts-mode counterpart of SessionList: a flat, recency-sorted list of
// bookmarked artifacts visible in the current sidebar scope (project /
// workspace / all), resolved by computeArtifactBookmarkList (worktree-aware,
// mirroring session pins; one computation per scope for every consumer, see
// useScopedArtifactBookmarks) and
// filtered by the shared matchQuery util on name + relative_path.
//
// Embedded (`embedded`, the home's "Bookmarked artifacts" module): the list
// publishes no count to the sidebar and shows no empty state (the module hides).
// With `bookmarkGroups`, the scope does not filter: the function receives every
// bookmark (newest first) and returns the groups to show, in order; a separator
// names each group instead of the date buckets.
//
// Rows share the session list's styling (styles/sidebar-rows.css) and link
// behaviour: each row is a wa-button rendered as an anchor, `plain`/`neutral` by default and
// `outlined`/`brand` when it is the artifact currently open in the main pane
// (--active), with a focus-ring --highlighted state for keyboard navigation.
// Bookmark lists are small, so there is no virtual scroller — but the
// keyboard-navigation contract mirrors SessionList (handleKeyNavigation
// exposed, focus-search emitted on ArrowUp from the top). The rows on screen cascade
// in when a scope's list arrives, and a new bookmark enters alone, like sessions
// (useListCascade; design: docs/plans/2026-09-29-accent-glow-design.md §17.4).
import { computed, ref, watch, nextTick, onBeforeUnmount, normalizeClass } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useDataStore } from '../../stores/data'
import { useWorkspacesStore } from '../../stores/workspaces'
import { useSettingsStore } from '../../stores/settings'
import { useListCascade } from '../../composables/useListCascade'
import { useListExit } from '../../composables/useListExit'
import { useGlideInk } from '../../composables/useGlideInk'
import { useSidebarScrollbar } from '../../composables/useSidebarScrollbar'
import { visibleIndexRange } from '../../utils/listCascade'
import { useScopedArtifactBookmarks } from '../../utils/sidebarArtifactBookmarks'
import { matchQuery } from '../../utils/textFilter'
import { artifactBookmarkRouteLocation, artifactTypeIcon } from '../../utils/artifactBookmark'
import { activeRowBase, entranceOffset, entryReveal, revealBands } from '../../utils/sidebarRows'
import { revealBehavior, startSmoothScroll } from '../../utils/nearestScroll'
import { buildFilesRouteParams } from '../../utils/granularRoutes'
import { sessionRouteLocation } from '../../utils/sessionRoute'
import { formatDate } from '../../utils/date'
import { dateBucketSeparator } from '../../utils/datePresets'
import { SESSION_TIME_FORMAT } from '../../constants'
import ProjectBadge from '../project/ProjectBadge.vue'
import ProjectMark from '../project/ProjectMark.vue'
import AppTooltip from '../ui/AppTooltip.vue'
import LazyRowMenu from '../ui/LazyRowMenu.vue'
import ScrollableText from '../ui/ScrollableText.vue'
import ArtifactBookmarkDialog from './ArtifactBookmarkDialog.vue'
import ArtifactsHelpButton from './ArtifactsHelpButton.vue'
import SidebarListSeparator from '../sidebar/SidebarListSeparator.vue'
import { isReducedMotion } from '../../utils/reducedMotion'

const props = defineProps({
    effectiveProjectId: { type: String, default: null },
    activeWorkspaceId: { type: String, default: null },
    searchQuery: { type: String, default: '' },
    compactView: { type: Boolean, default: false },
    // When true, ignore the current scope and list every bookmark (still sorted
    // by recency). Driven by the "Show all (ignore scope)" options toggle.
    showAllArtifacts: { type: Boolean, default: false },
    // The bookmark currently open in the main pane (route param). Marks the
    // matching row as --active (outlined/brand), like the selected session.
    activeBookmarkId: { type: [String, Number], default: null },
    // Outside the sidebar (the home): no count published, no empty state.
    embedded: { type: Boolean, default: false },
    // `(bookmarks) => [{ key, label, bookmarks }]`: every bookmark (newest
    // first) in, the groups to show out (see utils/homeArtifactGroups.js).
    // Null: the sidebar's scope and date separators.
    bookmarkGroups: { type: Function, default: null },
})

const emit = defineEmits(['select', 'focus-search'])

const dataStore = useDataStore()
const workspacesStore = useWorkspacesStore()
const settingsStore = useSettingsStore()
const route = useRoute()
const router = useRouter()

// The bookmarks of the sidebar scope (every bookmark with `bookmarkGroups`)...
// Shared with the widget board (same scope, one computation).
const inScope = useScopedArtifactBookmarks(() => ({
    dataStore,
    workspacesStore,
    effectiveProjectId: props.effectiveProjectId,
    activeWorkspaceId: props.activeWorkspaceId,
    showAll: props.showAllArtifacts || !!props.bookmarkGroups,
}))

// ...arranged in the groups, when given...
const groups = computed(() => (props.bookmarkGroups ? props.bookmarkGroups(inScope.value) : null))

// ...before the search filter (the cascade's source size, like allSessions for sessions)...
const scoped = computed(() => (groups.value ? groups.value.flatMap(group => group.bookmarks) : inScope.value))

// ...and the rendered rows: filtered by the search query.
const list = computed(() => {
    const q = props.searchQuery.trim()
    if (!q) return scoped.value
    return scoped.value.filter(b => matchQuery(q, b.name) || matchQuery(q, b.relative_path))
})

// The scoped list is complete once both boot loads are in: the bookmarks (a
// bookmark's detail, fetched by the open artifact's view, may land first and
// store that one alone) and the projects (the scope maps a worktree to its main
// repository through them). The cascade's arrival waits for both.
const listReady = computed(() => dataStore.artifactBookmarksLoaded && dataStore.projectsLoaded)

// Publish the rendered count (search filter included) so ProjectView's
// `data-has-items` presence flag tracks the artifacts mode exactly as
// `displayedSessionIds` does for sessions. Cleared on unmount so a stale count
// never lingers when the sidebar is gone.
watch(() => list.value.length, (count) => {
    if (!props.embedded) dataStore.setDisplayedArtifactBookmarkCount(count)
}, { immediate: true })
// Also removes the live-bookmark subscription (declared with the cascade below), and ends a
// smooth reveal in flight (its listener and timer).
onBeforeUnmount(() => {
    if (!props.embedded) dataStore.setDisplayedArtifactBookmarkCount(0)
    stopLiveBookmarks()
    endSmooth()
})

/** Whether a bookmark is the one currently open in the main pane. */
function isActive(b) {
    return props.activeBookmarkId != null && String(b.id) === String(props.activeBookmarkId)
}

/**
 * Color for the compact-mode project dot. A worktree with no color of its own
 * inherits its main repository's color (matching SessionListItem).
 */
function dotColor(b) {
    const p = dataStore.getProject(b.project_id)
    if (!p) return null
    if (p.worktree_of) return p.color || dataStore.getProject(p.worktree_of)?.color || null
    return p.color || null
}

/** Icon URL for the bookmark's project (server-resolved), else null → color dot. */
function iconUrl(b) {
    return dataStore.resolvedProjectIcons[b.project_id] || null
}

// Last-update time — rendered exactly like the session list (clock icon +
// relative or smart-absolute time, per the same user setting).
const sessionTimeFormat = computed(() => settingsStore.getSessionTimeFormat)
const useRelativeTime = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ||
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_NARROW,
)
const relativeTimeFormat = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ? 'short' : 'narrow',
)
function updatedDate(b) {
    return b.updated_at ? new Date(b.updated_at) : new Date()
}
function updatedTs(b) {
    return b.updated_at ? Math.floor(new Date(b.updated_at).getTime() / 1000) : 0
}

// Date separators: walk the recency-sorted list and mark the first bookmark of
// each date bucket (Last 24 hours, then the "older than <X>" thresholds — the
// same system as the session list, dates only). Keyed off `updated_at` (the sort
// field) so the separators follow the list order. A Map of bookmark id ->
// SidebarListSeparator props, consumed in the v-for to render one before the
// first item of each bucket.
const separatorBeforeIds = computed(() => {
    const map = new Map()
    // Groups: one separator naming each group, before its first listed bookmark.
    if (groups.value) {
        const groupOf = new Map()
        for (const group of groups.value) {
            for (const b of group.bookmarks) groupOf.set(b.id, group)
        }
        let prevGroup = null
        for (const b of list.value) {
            const group = groupOf.get(b.id)
            if (group !== prevGroup) {
                prevGroup = group
                map.set(b.id, { label: group.label, icon: group.icon })
            }
        }
        return map
    }
    const nowMs = Date.now()
    let prevKey = null
    for (const b of list.value) {
        const { key, entry } = dateBucketSeparator(updatedTs(b), nowMs)
        if (key !== prevKey) {
            prevKey = key
            map.set(b.id, entry)
        }
    }
    return map
})

function onSelect(b) {
    emit('select', b)
}

// Real hrefs give every row native browser link behaviour (context menu,
// middle-click, Ctrl/Cmd-click, Shift-click). Plain left-click remains an SPA
// navigation through ProjectView's existing selection handler.
function bookmarkHref(b) {
    return router.resolve(artifactBookmarkRouteLocation(b, route)).href
}

function handleClick(event, b) {
    if (event.button !== 0) return
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    onSelect(b)
}

// ═══════════════════════════════════════════════════════════════════════════
// Row actions — the same four the ArtifactsBrowserView header offers, so a
// bookmark can be managed without opening it first.
// ═══════════════════════════════════════════════════════════════════════════

// Share is gated on a configured share host, and routes through the
// globally-mounted artifact ShareDialog (ProjectView) via the shared window
// event, so the list never mounts a share dialog per row.
const sharingEnabled = computed(() => !!settingsStore.getUsableShareBaseUrl)
function openShare(b) {
    window.dispatchEvent(new CustomEvent('twicc:open-share-dialog', {
        detail: { bookmarkId: b.id, allowedHosts: b.allowed_hosts || {}, title: b.name || '' },
    }))
}

// Edit reuses the create/edit dialog, mounted ONCE for the whole list and
// retargeted at the row being edited (its props are per-bookmark), rather than
// one instance per row.
const editDialogRef = ref(null)
const editBookmark = ref(null)
async function openEdit(b) {
    editBookmark.value = b
    await nextTick()
    editDialogRef.value?.open(b)
}

// Mirrors ArtifactsBrowserView: derive the route family from the route name so
// navigation stays within the current (project / all-projects) mode.
const isAllProjectsMode = computed(() => route.name?.startsWith('projects-'))
const queryWithWorkspace = () => (route.query.workspace ? { workspace: route.query.workspace } : {})

/** Leave the artifact pane empty — only when the removed row was the open one. */
function backToList() {
    if (isAllProjectsMode.value) {
        router.push({ name: 'projects-artifacts', query: queryWithWorkspace() })
    } else {
        router.push({ name: 'project-artifacts', params: { projectId: route.params.projectId } })
    }
}

// Open the source session's Artifacts tab with this file revealed.
// buildFilesRouteParams applies encodePath internally, so the RAW relative_path
// is passed.
function openInSession(b) {
    router.push(sessionRouteLocation(
        { id: b.session_id, project_id: b.project_id },
        route,
        { tab: 'artifacts', params: buildFilesRouteParams({ rootKey: 'artifacts', filePath: b.relative_path }) },
    ))
}

async function removeBookmark(b) {
    const wasActive = isActive(b)
    try {
        await dataStore.deleteArtifactBookmark(b.id)
    } catch {
        // Even on failure, the bookmark is gone server-side or the store will
        // resync via WS — the row leaves the list either way.
    }
    if (wasActive) backToList()
}

/** The dialog removed the bookmark it was opened on. */
function onRemovedFromDialog() {
    if (editBookmark.value && isActive(editBookmark.value)) backToList()
}

function handleMenuSelect(event, b) {
    const action = event.detail.item.value
    if (action === 'edit') {
        openEdit(b)
    } else if (action === 'share') {
        openShare(b)
    } else if (action === 'open-session') {
        openInSession(b)
    } else if (action === 'remove') {
        removeBookmark(b)
    }
}

// ═══════════════════════════════════════════════════════════════════════════
// Keyboard navigation (mirrors SessionList, without the virtual scroller)
// ═══════════════════════════════════════════════════════════════════════════

const listRef = ref(null)
const highlightedIndex = ref(-1)
const PAGE_SIZE = 10

/**
 * The smooth reveal in flight (design: docs/plans/2026-09-29-sidebar-row-glide-design.md
 * §10.7): { target, token, cancel }, null otherwise. While set, a reveal takes its target as
 * the current scroll. `smoothToken` guards its end: an older one never clears a newer one.
 */
let smoothTo = null
let smoothToken = 0

/**
 * End the smooth reveal in flight, if any: invalidate its token, clear its destination and
 * resolve its `done`. Called on a scrolling gesture the browser performs itself (it cancels
 * the animation: a wheel, a touch pan, a scrollbar drag, Space) and before every other
 * scroll write of the list.
 */
function endSmooth() {
    if (!smoothTo) return
    const { cancel } = smoothTo
    smoothTo = null
    smoothToken++
    cancel()
}

/** A pointercancel from a touch: the browser took it for panning. */
function endSmoothOnTouchPan(event) {
    if (event.pointerType === 'touch') endSmooth()
}

/**
 * Scroll the row at `index` into view (no virtual scroller — plain DOM), for keyboard
 * navigation. Returns the promise it scrolls in. It ends a smooth reveal in flight only when
 * it moved the list: a no-op highlight keeps the reveal's destination.
 */
function scrollRowIntoView(index) {
    if (index < 0) return
    return nextTick(() => {
        const list = listRef.value
        if (!list) return
        const before = list.scrollTop
        list.querySelectorAll(':scope > .bookmark-entry')[index]?.scrollIntoView({ block: 'nearest' })
        if (list.scrollTop !== before) endSmooth()
    })
}

/**
 * Reveal the open row's entry (label and row) only as far as needed: no scroll when it lies
 * inside the list's zone, the visible area minus the reveal bands (styles/sidebar-rows.css),
 * otherwise the minimal scroll to the nearer band edge (design:
 * docs/plans/2026-09-29-sidebar-row-glide-design.md §10). offsetTop, not the rect: the
 * list is the entry's offsetParent, so it is a content coordinate, unaffected by the scroll
 * and by the entrance translate. A short move scrolls smoothly (§10.7), never while the
 * arrival cascade is pending or playing; a reveal during a smooth one is judged from where
 * it is going. Returns the promise it scrolls in (the cascade's start waits for it).
 * Keyboard navigation keeps scrollRowIntoView.
 */
function revealEntry(index) {
    if (index < 0) return
    return nextTick(() => {
        const list = listRef.value
        const el = list?.querySelectorAll(':scope > .bookmark-entry')[index]
        if (!list || !el) return
        const current = smoothTo ? smoothTo.target : list.scrollTop
        const target = entryReveal({
            offsetTop: el.offsetTop,
            offsetHeight: el.offsetHeight,
            scrollTop: current,
            clientHeight: list.clientHeight,
            scrollHeight: list.scrollHeight,
        }, revealBands(list))
        // Inside the zone: no write, a smooth reveal in flight finishes.
        if (target === null) return
        const behavior = revealBehavior({
            distance: Math.abs(target - current),
            viewport: list.clientHeight,
            reduced: isReducedMotion(),
            allowed: !cascade.isArriving(),
        })
        endSmooth()
        if (behavior === 'auto') {
            list.scrollTop = target
            return
        }
        const token = ++smoothToken
        const { done, cancel } = startSmoothScroll(list, target)
        smoothTo = { target, token, cancel }
        done.then(() => {
            if (smoothTo?.token === token) smoothTo = null
        })
    })
}

/**
 * The entries on screen, { start, end } with `end` exclusive (the range
 * contract of VirtualScroller.getVisibleRange); null when the list is not
 * mounted or has no size (hidden sidebar mode: the rows show at once).
 */
function visibleEntryRange() {
    const el = listRef.value
    if (!el) return null
    const view = el.getBoundingClientRect()
    if (!view.width || !view.height) return null
    const entries = [...el.children].filter((child) => child.classList.contains('bookmark-entry'))
    return visibleIndexRange(entries.map((entry) => entry.getBoundingClientRect()), view)
}

/**
 * Starting index for keyboard navigation: the current highlight if any,
 * otherwise the active (open) bookmark, otherwise none.
 */
function getNavigationStartIndex() {
    if (highlightedIndex.value >= 0) return highlightedIndex.value
    if (props.activeBookmarkId != null) {
        const i = list.value.findIndex(b => isActive(b))
        if (i >= 0) return i
    }
    return -1
}

/**
 * Handle keyboard navigation from the filter input or the list itself.
 *
 * @param {KeyboardEvent} event
 * @param {Object} [options]
 * @param {boolean} [options.fromSearch=false] - True when called from the
 *   filter input: navigation always starts from scratch (ArrowDown → first row)
 *   rather than relative to the active bookmark.
 * @returns {boolean} True if the event was handled (caller should preventDefault).
 */
function handleKeyNavigation(event, { fromSearch = false } = {}) {
    const count = list.value.length
    if (count === 0) return false

    const key = event.key
    const startIndex = (fromSearch && highlightedIndex.value < 0) ? -1 : getNavigationStartIndex()
    let newIndex = highlightedIndex.value

    switch (key) {
        case 'ArrowDown':
            newIndex = startIndex < 0 ? 0 : Math.min(startIndex + 1, count - 1)
            break

        case 'ArrowUp':
            // At the first row, ArrowUp returns focus to the filter input.
            if (startIndex === 0) {
                highlightedIndex.value = -1
                emit('focus-search')
                return true
            }
            newIndex = startIndex < 0 ? count - 1 : Math.max(startIndex - 1, 0)
            break

        case 'Home':
            newIndex = 0
            break

        case 'End':
            newIndex = count - 1
            break

        case 'PageDown':
            newIndex = startIndex < 0 ? PAGE_SIZE - 1 : Math.min(startIndex + PAGE_SIZE, count - 1)
            break

        case 'PageUp':
            if (startIndex === 0) {
                highlightedIndex.value = -1
                emit('focus-search')
                return true
            }
            newIndex = startIndex < 0 ? 0 : Math.max(startIndex - PAGE_SIZE, 0)
            break

        case 'Enter':
            if (highlightedIndex.value >= 0 && highlightedIndex.value < count) {
                onSelect(list.value[highlightedIndex.value])
                return true
            }
            return false

        case 'Escape':
            if (highlightedIndex.value >= 0) {
                highlightedIndex.value = -1
                return true
            }
            return false

        default:
            return false
    }

    if (newIndex !== highlightedIndex.value) {
        highlightedIndex.value = newIndex
        // Keep focus on the list so subsequent keys keep navigating, and bring
        // the highlighted row into view.
        nextTick(() => {
            scrollRowIntoView(newIndex)
            listRef.value?.focus()
        })
    }
    return true
}

/** Keydown handler bound to the list container (focus is in the list). */
function handleListKeydown(event) {
    const navigationKeys = ['ArrowDown', 'ArrowUp', 'Home', 'End', 'PageUp', 'PageDown', 'Enter', 'Escape']
    if (!navigationKeys.includes(event.key)) {
        // A key the list does not handle and the browser scrolls: it ends a smooth reveal.
        if (event.key === ' ' && !event.defaultPrevented) endSmooth()
        return
    }
    if (handleKeyNavigation(event)) event.preventDefault()
}

// Entrances (visual refresh step 5c, artifacts list: accent glow §17.4): the rows
// on screen cascade in when a scope's list arrives; a new bookmark enters alone.
// The key names the list the sidebar shows: with "show all" on, every bookmark,
// whatever the project; otherwise the project id (it encodes the workspace in
// all-projects mode). Declared before the activeBookmarkId watcher: its
// immediate run holds the cascade's start on the open row.
const cascade = useListCascade({
    items: list,
    getKey: (b) => b.id,
    sourceSize: () => (listReady.value ? scoped.value.length : 0),
    scopeKey: () => (props.showAllArtifacts ? 'all' : (props.effectiveProjectId ?? '')),
    getVisibleRange: visibleEntryRange,
})

// Exits (visual refresh retouches): a bookmark removed while its entry is on screen stays for its
// exit animation (it fades, slides out and folds its height), so the entries below glide up. Not for
// a scope or search change: those lists just swap. The entries are plain DOM children (no virtual
// scroller): the height is read from the entry itself.
const exits = useListExit({
    items: list,
    getKey: (b) => b.id,
    isEligible: () => true,
    scopeKey: () => [props.showAllArtifacts ? 'all' : (props.effectiveProjectId ?? ''), props.searchQuery].join('|'),
    getVisibleRange: visibleEntryRange,
    getHeight: (id) => {
        const index = exits.displayItems.value.findIndex((b) => b.id === id)
        const entries = [...(listRef.value?.children ?? [])].filter((child) => child.classList.contains('bookmark-entry'))
        return entries[index]?.getBoundingClientRect().height ?? 0
    },
})
const { displayItems } = exits
const entryClass = (b) => exits.exitClass(b) ?? cascade.itemClass(b)
const entryStyle = (b) => exits.exitStyle(b) ?? cascade.itemStyle(b)
// The gliding ink hides while an entry carries `list-arriving` (the same entryClass the
// entries bind): a class on the ink, a `:has()` on the list made every DOM mutation of the
// page restyle it.
function inkClass() {
    return { 'glide-ink--arriving': displayItems.value.some(b => normalizeClass(entryClass(b)).split(' ').includes('list-arriving')) }
}

// Gliding open-row fill (visual refresh step 6a-bis, design:
// docs/plans/2026-09-29-sidebar-row-glide-design.md): the open row's lit look is an ink,
// the list's first child, that glides from row to row (styles/sidebar-rows.css). It takes
// the box of the open button's base part, minus its entrance translate. The entries are
// observed: a row that renders its button after the patch, or an entry above the open one
// that changes height, re-places the ink. The cascade's scope key: a new list snaps.
const inkRef = ref(null)
useSidebarScrollbar(listRef, 'artifacts')
useGlideInk({
    container: listRef,
    flushTarget: inkRef,
    getActive: () => activeRowBase(listRef.value),
    getActiveOffset: () => entranceOffset(listRef.value),
    getItems: () => [...(listRef.value?.querySelectorAll(':scope > .bookmark-entry') ?? [])],
    sources: [() => props.activeBookmarkId, list, () => props.compactView],
    resetKey: () => (props.showAllArtifacts ? 'all' : (props.effectiveProjectId ?? '')),
})

// Live ids: a bookmark created in this tab or received from the server (one
// action for both). Noted before the mutation; the full snapshot
// (setArtifactBookmarks) and a detail refresh are not live.
const stopLiveBookmarks = dataStore.$onAction(({ name, args }) => {
    if (name === 'upsertArtifactBookmark') cascade.noteLive(args[0]?.id)
})

// Reset the highlight whenever the list contents change out from under it.
watch(() => props.searchQuery, () => { highlightedIndex.value = -1 })
watch(() => props.effectiveProjectId, () => { highlightedIndex.value = -1 })
watch(() => props.activeWorkspaceId, () => { highlightedIndex.value = -1 })

// When the open bookmark changes, drop any keyboard highlight and reveal the
// newly-active row near an edge (mirrors SessionList revealing the selected session). The
// cascade's start waits (capped) for that scroll when the row is off screen.
watch(() => props.activeBookmarkId, (id) => {
    highlightedIndex.value = -1
    if (id == null) return
    const i = list.value.findIndex(b => isActive(b))
    if (i >= 0) cascade.holdTarget(list.value[i].id, revealEntry(i))
}, { immediate: true })

// Reveal the open row when it joins the complete scoped list (the reload case:
// the list mounts before the bookmarks load, so the watcher above saw an empty
// list). On `scoped`, not the filtered list: the search filter never scrolls.
// flush 'post': it runs after the cascade's pre-flush watcher has started the
// arrival, whatever order Vue queues the pre jobs in. Not immediate: at mount,
// the watcher above handles an open row already listed.
watch(() => listReady.value && scoped.value.some(isActive), (hasOpenRow) => {
    if (!hasOpenRow) return
    const i = list.value.findIndex(isActive)
    if (i >= 0) cascade.holdTarget(list.value[i].id, revealEntry(i))
}, { flush: 'post' })

defineExpose({
    handleKeyNavigation,
    // The bookmarks listed before the search filter: the home module hides at 0.
    bookmarkCount: computed(() => scoped.value.length),
})
</script>

<template>
    <div class="bookmark-list-container">
        <div v-if="displayItems.length === 0 && !embedded" class="empty-state">
            <template v-if="searchQuery.trim()">{{ $t('artifacts.bookmarks.noFilterMatches') }}</template>
            <template v-else>
                <div>{{ $t('artifacts.bookmarks.emptyScope') }}</div>
                <ArtifactsHelpButton />
            </template>
        </div>
        <div
            v-else-if="displayItems.length"
            ref="listRef"
            class="bookmark-list sidebar-row-list"
            :class="{ 'sidebar-row-list--compact': compactView }"
            tabindex="0"
            @keydown="handleListKeydown"
            @wheel.passive="endSmooth"
            @pointercancel="endSmoothOnTouchPan"
            @pointerdown.self="endSmooth"
        >
            <span ref="inkRef" class="glide-ink" :class="inkClass()" aria-hidden="true"></span>
            <!-- One element per bookmark, holding its separator and its row, so
                 both enter together (the cascade's classes land here). -->
            <div
                v-for="(b, index) in displayItems"
                :key="b.id"
                class="bookmark-entry"
                :class="entryClass(b)"
                :style="entryStyle(b)"
            >
            <SidebarListSeparator
                v-if="separatorBeforeIds.has(b.id)"
                v-bind="separatorBeforeIds.get(b.id)"
            />
            <div
                class="bookmark-item-wrapper sidebar-row-wrapper"
                :class="{
                    'bookmark-item-wrapper--compact': compactView,
                    'sidebar-row-wrapper--active': isActive(b),
                    'sidebar-row-wrapper--compact': compactView,
                }"
            >
            <wa-button
                :href="bookmarkHref(b)"
                :appearance="isActive(b) ? 'outlined' : 'plain'"
                :variant="isActive(b) ? 'brand' : 'neutral'"
                class="bookmark-item sidebar-row"
                :class="{
                    'bookmark-item--active': isActive(b),
                    'bookmark-item--highlighted': index === highlightedIndex,
                    'bookmark-item--compact': compactView,
                    'sidebar-row--active': isActive(b),
                    'sidebar-row--highlighted': index === highlightedIndex,
                }"
                @click="(event) => handleClick(event, b)"
            >
                <div class="bookmark-name-row">
                    <!-- Compact: inline project color dot (worktree inherits its parent's color) -->
                    <ProjectMark
                        v-if="compactView"
                        :id="`bookmark-dot-${b.id}`"
                        :icon-url="iconUrl(b)"
                        :color="dotColor(b)"
                    />
                    <AppTooltip v-if="compactView" :for="`bookmark-dot-${b.id}`">
                        <ProjectBadge :project-id="b.project_id" :dot="false" />
                    </AppTooltip>
                    <!-- File-type icon, before the name (both modes) -->
                    <wa-icon class="bookmark-type" :name="artifactTypeIcon(b.file_ext)"></wa-icon>
                    <ScrollableText class="bookmark-name" :text="b.name" />
                </div>
                <!-- Non-compact: project badge (left) + last-update time (right) -->
                <div v-if="!compactView" class="bookmark-meta">
                    <ProjectBadge :project-id="b.project_id" class="bookmark-project" />
                    <span class="bookmark-time">
                        <wa-icon auto-width name="clock" variant="regular"></wa-icon>
                        <wa-relative-time
                            v-if="useRelativeTime"
                            :date.prop="updatedDate(b)"
                            :format="relativeTimeFormat"
                            numeric="always"
                            sync
                        ></wa-relative-time>
                        <template v-else>{{ formatDate(updatedTs(b), { smart: true }) }}</template>
                    </span>
                </div>
            </wa-button>
            <!-- Row actions menu (outside the button to avoid nesting), mirroring
                 the ArtifactsBrowserView header. Share is gated on a configured
                 share host. Mounted on first use. -->
            <LazyRowMenu
                :trigger-id="`bookmark-menu-trigger-${b.id}`"
                :label="$t('artifacts.bookmarks.actions')"
                menu-class="bookmark-menu"
                trigger-class="bookmark-menu-trigger"
                @select="(e) => handleMenuSelect(e, b)"
            >
                <wa-dropdown-item value="edit">
                    <wa-icon slot="icon" name="pencil"></wa-icon>
                    {{ $t('artifacts.bookmarks.edit') }}
                </wa-dropdown-item>
                <wa-dropdown-item v-if="sharingEnabled" value="share">
                    <wa-icon slot="icon" name="share-nodes"></wa-icon>
                    {{ $t('artifacts.sharing.shareMenu') }}
                </wa-dropdown-item>
                <wa-dropdown-item value="open-session">
                    <wa-icon slot="icon" name="house"></wa-icon>
                    {{ $t('artifacts.bookmarks.openInSession') }}
                </wa-dropdown-item>
                <wa-divider></wa-divider>
                <wa-dropdown-item value="remove" variant="danger">
                    <wa-icon slot="icon" name="trash"></wa-icon>
                    {{ $t('artifacts.bookmarks.remove') }}
                </wa-dropdown-item>
            </LazyRowMenu>
            </div>
            </div>
        </div>

        <!-- Edit dialog, retargeted at the row being edited (one instance for the
             whole list). -->
        <ArtifactBookmarkDialog
            v-if="editBookmark"
            ref="editDialogRef"
            :session-id="editBookmark.session_id"
            :relative-path="editBookmark.relative_path"
            @removed="onRemovedFromDialog"
        />
    </div>
</template>

<style scoped>
.bookmark-list-container {
    flex: 1;
    min-height: 0;
    width: 100%;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    container-type: inline-size;
    container-name: bookmark-list;
}

.bookmark-list {
    /* Containing block of the gliding ink (absolutely placed: not a flex item). */
    position: relative;
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    scrollbar-gutter: stable;
    /* Rows fade out at the top and bottom edges instead of being cut: always on, not tied to the
       scroll position. The padding equals the fade, so nothing is faded at rest. */
    --sidebar-list-fade: var(--wa-space-xs);
    padding-block: var(--sidebar-list-fade);
    -webkit-mask-image: linear-gradient(to bottom, transparent, #000 var(--sidebar-list-fade), #000 calc(100% - var(--sidebar-list-fade)), transparent);
    mask-image: linear-gradient(to bottom, transparent, #000 var(--sidebar-list-fade), #000 calc(100% - var(--sidebar-list-fade)), transparent);
    padding-inline-start: var(--sidebar-gutter, var(--wa-space-2xs));
    padding-inline-end: 0; /* the scrollbar sits at the sidebar's right edge */
    --sidebar-separator-inset: 0px;
    display: flex;
    flex-direction: column;
}

/* Highlight is shown on the items, not the list itself. */
.bookmark-list:focus {
    outline: none;
}

/* Row look (padding, keyboard highlight, the lit open row, the row menu):
   styles/sidebar-rows.css, shared with the session list. Here only the gap between
   rows, the same as the session list's (SessionList.vue). */
.bookmark-item-wrapper:not(.bookmark-item-wrapper--compact) {
    margin-block: var(--wa-space-3xs);
}

.bookmark-item-wrapper {
    /* The menu sits closer to the row's right edge than in the shared default (xs); the room kept
       for it before the name (1.5rem at the default) shrinks by the same amount (as SessionListItem). */
    --sidebar-row-menu-right: var(--wa-space-3xs);
    --bookmark-menu-reserve: calc(1.5rem - var(--wa-space-xs) + var(--sidebar-row-menu-right));
}

.bookmark-name-row {
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: calc(var(--wa-space-xs) * 0.75);
    width: 100%;
    min-width: 0;
}

/* Compact-mode project color dot (mirrors SessionListItem's compact dot). */

.bookmark-type {
    flex-shrink: 0;
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-s);
}

.bookmark-name {
    font-size: var(--wa-font-size-s);
    font-weight: 700;
    min-width: 0;
    /* Visual space for the actions menu overlaying the row's top-right corner,
       so a long name ellipsizes before it rather than running underneath
       (matches SessionListItem). */
    margin-right: var(--bookmark-menu-reserve);
}

.bookmark-meta {
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: var(--wa-space-xs);
    width: 100%;
    min-width: 0;
    margin-top: var(--wa-space-3xs);
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
    font-weight: var(--wa-font-weight-body);
}

.bookmark-project {
    min-width: 0;
    overflow: hidden;
}

.bookmark-time {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    flex-shrink: 0;
    margin-left: auto;
}

.empty-state {
    flex: 1;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-m);
    text-align: center;
    padding: var(--wa-space-l);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-m);
}
</style>
