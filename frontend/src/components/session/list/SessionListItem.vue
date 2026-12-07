<script setup>
import { canOfferSessionMove } from '../../../utils/sessionMoveEligibility.js'
import { useI18n } from 'vue-i18n'
const { t, n, locale } = useI18n()
/**
 * SessionListItem - Renders a single session entry in the SessionList.
 *
 * Extracted from SessionList to isolate per-item store lookups into computed
 * properties. Previously, getProcessState() and getPendingRequests() were
 * called ~9 and ~4 times respectively in the template for the same session.
 * Now each is called once via a computed, and Vue caches the result.
 */
import { computed, watch, inject, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useCodeCommentsStore } from '../../../stores/codeComments'
import { useDataStore } from '../../../stores/data'
import { useSessionSelectionStore } from '../../../stores/sessionSelection'
import { useSettingsStore } from '../../../stores/settings'
import { formatDate } from '../../../utils/date'
import { getSessionDisplayName } from '../../../utils/sessionTitle'
import { sessionRouteLocation } from '../../../utils/sessionRoute'
import { projectPathTitle } from '../../../utils/projectName'
import { isProjectlessSession } from '../../../utils/projectless.js'
import { canToggleSessionReadState, isSessionUnread } from '../../../utils/sessions'
import { TREE_MAX_INDENT_LEVEL, treeGuides } from '../../../utils/sessionTree'
import { processActivityDisplayMode } from '../../../utils/processActivity'
import { PROCESS_STATE, PROCESS_STATE_COLORS, SESSION_TIME_FORMAT } from '../../../constants'
import {
    archiveStopLabel,
    backgroundShellCount,
    processStateTooltip,
    userTurnBackgroundShellCount,
} from '../../../utils/backgroundWork'
import { markSessionReadState, cancelSessionViewedThrottle, interruptSession } from '../../../composables/useWebSocket'
import { stopSessionProcess } from '../../../composables/useStopSessionProcess'
import { toggleSessionMute } from '../../../composables/useSessionMute'
import { useDragHover } from '../../../composables/useDragHover'
import {
    isSessionLinkDragActive, sessionLinkDrag, SIDEBAR_SESSION_DROP_ATTR, startSessionLinkDrag, useSessionLinkTarget,
} from '../../../composables/useSessionLinkDrag.js'
import { buildSessionLinkMarkdown } from '../../../utils/sessionLink.js'
import { isSidebarGroupingSession } from '../../../utils/sidebarPlacement.js'
import { registerSelectedActiveRow } from '../../../utils/sidebarSelectedActiveRows.js'
import ProjectBadge from '../../project/ProjectBadge.vue'
import ProjectMark from '../../project/ProjectMark.vue'
import ProcessIndicator from '../../ui/ProcessIndicator.vue'
import ProcessDuration from '../../ui/ProcessDuration.vue'
import ProcessActivityIndicator from '../../ui/ProcessActivityIndicator.vue'
import CostDisplay from '../../ui/CostDisplay.vue'
import AppTooltip from '../../ui/AppTooltip.vue'
import LazyRowMenu from '../../ui/LazyRowMenu.vue'
import ScrollableText from '../../ui/ScrollableText.vue'
import { getProviderHelpers, getProviderLabel, getProviderIcon } from '../../../providers'
import ProviderIcon from '../../ui/ProviderIcon.vue'

const props = defineProps({
    // Alternate render locations keep tooltip IDs separate from sidebar rows.
    idPrefix: { type: String, default: '' },
    showMenu: { type: Boolean, default: true },
    // Preview rows navigate without changing sidebar selection or accepting drops.
    selectionEnabled: { type: Boolean, default: true },
    // Main sidebar rows only: the session can be dragged onto the open chat to
    // insert a link to it.
    linkSource: { type: Boolean, default: false },
    // Set by the interactive sidebar list when it displays the tree.
    sidebarDrop: { type: Object, default: null },
    // Preview rows keep active semantics without the sidebar selection style.
    highlightActive: { type: Boolean, default: true },
    // Offers sidebar placement actions when the tree option is on.
    canDetachFromTree: {
        type: Boolean,
        default: false
    },
    session: {
        type: Object,
        required: true
    },
    active: {
        type: Boolean,
        default: false
    },
    highlighted: {
        type: Boolean,
        default: false
    },
    compactView: {
        type: Boolean,
        default: false
    },
    // Show the provider icon glyph in the row (the rail and dialogs keep it).
    showProviderIcon: {
        type: Boolean,
        default: true
    },
    showProjectName: {
        type: Boolean,
        default: false
    },
    showTitleTooltip: {
        type: Boolean,
        default: true
    },
    // Natural scope project IDs for the current sidebar filter (single-project,
    // workspace, or all-projects). When non-null and the session's project is
    // not in this set, the session is "cross-filter" (e.g. deep-linked extra
    // session or a pinned session whose mode brings it in from another project)
    // and the project badge is shown even when showProjectName is false.
    // null = no scope filter (all-projects mode): rely on showProjectName alone.
    scopeProjectIds: {
        type: Array,
        default: null
    },
    // The single real project the sidebar is filtering on, or null in workspace /
    // all-projects mode. Used to hide the worktree marker when we're filtering
    // directly on this session's worktree (every session there is already from
    // it, so the marker would be noise).
    filterProjectId: {
        type: String,
        default: null
    },
    // Session tree metadata for this row (null = flat list, rendered as before):
    // { depth, isLast, through, hasChildren, expanded, activity, hint }
    // `through`: per ancestor column, whether its guide line continues through this row.
    // `activity`: cumulative `summarizeProcessActivity` result of a collapsed parent (the node and
    // all its descendants), null otherwise.
    treeRow: {
        type: Object,
        default: null
    }
})

function rowId(name) {
    return `${props.idPrefix}${name}-${props.session.id}`
}

const emit = defineEmits(['select', 'drop-data', 'selection-click', 'toggle-tree', 'insert-link', 'sidebar-placement-action'])

/** Indentation steps of a tree row, capped. Carried by the wrapper, never by the button. */
const treeIndentLevel = computed(() => props.treeRow ? Math.min(props.treeRow.depth, TREE_MAX_INDENT_LEVEL) : 0)

/** Guide lines of a child row (null for roots and flat rows). */
const guides = computed(() => props.treeRow ? treeGuides(props.treeRow) : null)

/** Expanded parent whose children are indented: its guide starts under the arrow. */
const showGuideStub = computed(() =>
    !!props.treeRow?.hasChildren && props.treeRow.expanded && props.treeRow.depth < TREE_MAX_INDENT_LEVEL
)

/**
 * Display mode of the cumulative indicator of a collapsed parent (null: the row keeps its
 * own indicators). It takes the place of the process, pending-request and unread indicators.
 */
const cumulativeMode = computed(() =>
    props.treeRow?.activity ? processActivityDisplayMode(props.treeRow.activity) : null
)

function handleToggleTree(event) {
    event.stopPropagation()
    emit('toggle-tree', props.session)
}

const showActiveStyle = computed(() => props.active && props.highlightActive)

// ═══════════════════════════════════════════════════════════════════════════
// Drag-hover: spring-loaded session switching (hover 1s while dragging to switch)
// ═══════════════════════════════════════════════════════════════════════════

const { onDragenter, onDragleave, onDragover, onDrop, isPending: isDragPending, cancel: cancelDragHover } = useDragHover({
    onActivate: () => emit('select', props.session),
    shouldActivate: () => props.selectionEnabled && !props.active,
    onDropData: (data) => {
        // onActivate already navigated to this session — just forward the drop data
        emit('drop-data', { session: props.session, ...data })
    },
})

// Cancel pending drag timer when the virtual scroller recycles this component for a different session
watch(() => props.session.id, () => {
    cancelDragHover()
})

const route = useRoute()
const router = useRouter()
const store = useDataStore()
const settingsStore = useSettingsStore()
const codeCommentsStore = useCodeCommentsStore()
const selectionStore = useSessionSelectionStore()

/** Whether this item is selected in the multi-select mode. */
const selected = computed(() =>
    props.selectionEnabled && selectionStore.active && selectionStore.selectedIds.has(props.session.id)
)

const hasCodeComments = computed(() =>
    codeCommentsStore.countBySession(props.session.project_id, props.session.id) > 0
)

// ═══════════════════════════════════════════════════════════════════════════
// Cached store lookups (the whole point of this component)
// ═══════════════════════════════════════════════════════════════════════════

/** Process state for this session — single lookup, used everywhere in template. */
const processState = computed(() => store.getProcessState(props.session.id))

/** Human-readable provider label, used in tooltips/dropdown labels. */
const providerLabel = computed(() => getProviderLabel(props.session.provider))

/** Web Awesome icon name for the session's provider. */
const providerIcon = computed(() => getProviderIcon(props.session.provider))

/** Whether a share host is configured — gates the "Share" menu action (drafts
 *  have no transcript to share, so they're excluded too). Mirrors SessionHeader. */
const sharingEnabled = computed(() => !!settingsStore.getUsableShareBaseUrl)

/** Whether this session has any pending request waiting for user response. */
const pendingRequest = computed(() => store.getPendingRequests(props.session.id).length > 0)

/** Whether the process has active cron jobs. */
const hasActiveCrons = computed(() => processState.value?.active_crons?.length > 0)

/** Background shells still running behind a finished turn (terminal icon). */
const userTurnBackgroundShells = computed(() => userTurnBackgroundShellCount(processState.value))

/** Process-state tooltip: state, background shells, active crons. */
const processTooltip = computed(() =>
    processState.value ? processStateTooltip(providerLabel.value, processState.value) : ''
)

/** Archive entry label: says the process stops, and which shells it kills. */
const archiveLabel = computed(() => canStop.value
    ? archiveStopLabel(t('common.actions.archive'), providerLabel.value, backgroundShellCount(processState.value))
    : t('common.actions.archive')
)

/** Project for this session — single lookup. */
const project = computed(() => store.getProject(props.session.project_id))

/** Whether this session's project is a git worktree of another project. */
const isProjectWorktree = computed(() => !!project.value?.worktree_of)

/**
 * Whether to show the worktree marker (a code-branch icon) before the title.
 * Shown for any worktree session in every filter context, except when we're
 * filtering directly on that worktree — there, all sessions belong to it, so
 * the marker would add nothing. (filterProjectId is null in workspace /
 * all-projects mode, so the marker shows there too.)
 */
const showWorktreeIcon = computed(() =>
    isProjectWorktree.value && props.session.project_id !== props.filterProjectId
)

/**
 * Color for the project dot. A worktree with no color of its own inherits its
 * main repository's color (matching the dot shown elsewhere for worktrees).
 */
const projectDotColor = computed(() => {
    const p = project.value
    if (!p) return null
    if (p.worktree_of) return p.color || store.getProject(p.worktree_of)?.color || null
    return p.color || null
})

/**
 * Whether to show the project badge for this specific session.
 * True when the parent explicitly asked (all-projects mode with multiple
 * visible projects), or when the session falls outside the current filter's
 * natural scope (cross-filter deep link or cross-filter pinned session —
 * the badge tells the user it belongs elsewhere).
 */
const effectiveShowProjectName = computed(() => {
    // A tree child in its parent's project: the parent row already shows it.
    if (props.treeRow?.sameProjectAsParent) return false
    if (props.showProjectName) return true
    if (!props.scopeProjectIds) return false
    return !props.scopeProjectIds.includes(props.session.project_id)
})

/**
 * Whether the session has unread content (new assistant messages since last view).
 *
 * Delegates to the canonical `isSessionUnread` predicate so this per-row eye
 * stays in lockstep with the unread badges/favicon and never drifts on the
 * archived/hidden/subagent guards — an archived session surfaced via "Show
 * archived" must not read as unread. The only extra rule here is the `active`
 * guard: the row the user is currently viewing never shows the eye (UI guard
 * against the race where last_new_content_at updates while the session is on
 * screen).
 */
const hasUnread = computed(() => {
    if (props.active) return false
    return isSessionUnread(props.session, processState.value)
})

/**
 * Whether the mark as read/unread menu items should be shown.
 * Delegates to the shared gate so this menu, the palette and the multi-select
 * bar stay in step. Active session is allowed (mark-unread will deselect it).
 */
const canToggleReadState = computed(() =>
    canToggleSessionReadState(props.session, processState.value)
)

/**
 * Whether non-danger menu items are shown after the pin block (mark-read/unread,
 * archive/unarchive). Used to decide whether to render a divider between the pin
 * block and the rest. The danger section has its own divider, so we only need
 * our own if there's something between pin and danger.
 */
const hasItemsAfterPinBlock = computed(() => {
    const s = props.session
    return canToggleReadState.value || (!s.draft && !s.archived) || s.archived
})

// ═══════════════════════════════════════════════════════════════════════════
// Settings
// ═══════════════════════════════════════════════════════════════════════════

const showCosts = computed(() => settingsStore.areCostsShown)
const sessionTimeFormat = computed(() => settingsStore.getSessionTimeFormat)
const useRelativeTime = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ||
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_NARROW
)
const relativeTimeFormat = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ? 'short' : 'narrow'
)

// ═══════════════════════════════════════════════════════════════════════════
// Display helpers
// ═══════════════════════════════════════════════════════════════════════════

// Only assistant_turn should animate in session list
const animateStates = ['assistant_turn']


/**
 * Get the color for a process state.
 * @param {string} state
 * @returns {string} CSS color variable
 */
function getProcessColor(state) {
    return PROCESS_STATE_COLORS[state] || PROCESS_STATE_COLORS[PROCESS_STATE.DEAD]
}

/**
 * Format memory in bytes to a human-readable string.
 * - KB: no decimal (e.g., "512 KB")
 * - MB < 10: 1 decimal (e.g., "4.6 MB")
 * - MB >= 10: no decimal (e.g., "420 MB")
 * - GB: 1 decimal (e.g., "1.5 GB")
 * @param {number|null} bytes
 * @returns {string}
 */
function formatMemory(bytes) {
    if (bytes == null) return ''

    const kb = bytes / 1024
    const mb = kb / 1024
    const gb = mb / 1024

    if (gb >= 1) {
        return `${n(gb, { minimumFractionDigits: 1, maximumFractionDigits: 1 })} GB`
    }
    if (mb >= 10) {
        return `${n(Math.round(mb))} MB`
    }
    if (mb >= 1) {
        return `${n(mb, { minimumFractionDigits: 1, maximumFractionDigits: 1 })} MB`
    }
    return `${n(Math.round(kb))} KB`
}

/**
 * Convert Unix timestamp (seconds) to Date object for wa-relative-time.
 * @param {number} timestamp - Unix timestamp in seconds
 * @returns {Date}
 */
function timestampToDate(timestamp) {
    if (!timestamp) return new Date()
    return new Date(timestamp * 1000)
}

/**
 * Check if a session's process can be stopped (any state except dead).
 * @returns {boolean}
 */
const canStop = computed(() => {
    if (props.session.ephemeral && !props.session.draft) return props.session.ephemeralPhase === 'running'
    const state = processState.value?.state
    return state && state !== PROCESS_STATE.DEAD
})

// Stopping state, shared across all UIs via the store.
const stoppingProcess = computed(() => store.isSessionStopping(props.session.id))

/**
 * Whether the current turn can be interrupted in place (session stays alive).
 * Same rule as the session header: a real process in ASSISTANT_TURN, on a
 * provider that wired the soft-interrupt hook.
 */
const canInterrupt = computed(() => {
    const s = props.session
    const ps = processState.value
    if (s.ephemeral || !ps || ps.synthetic || ps.state !== PROCESS_STATE.ASSISTANT_TURN) return false
    return !!getProviderHelpers(s.provider)?.canInterruptTurn()
})

// ═══════════════════════════════════════════════════════════════════════════
// Link href for native "open in new tab" support
// ═══════════════════════════════════════════════════════════════════════════

const sessionHref = computed(() => router.resolve(sessionRouteLocation(props.session, route)).href)

// Touch selection stays on the link, so tree toggles and row menus keep their own gestures.
let touchOrigin = null
let longPressTimer = null
let longPressTriggered = false
let suppressTouchClick = false

// ═══════════════════════════════════════════════════════════════════════════
// Drop this session on the open chat to insert a link, or on a sidebar row to group it.
// Mouse: pointer events, the drag starts after a 5 px move (same model as the
// layout tab drag). Touch: the long press arms it, then a move starts it. The
// touch drag follows touch events, not pointer events: the row wears
// `touch-action: pan-y`, so the browser may take a vertical move for a scroll
// and cancel the pointer, while touch events keep coming in any direction.
// ═══════════════════════════════════════════════════════════════════════════

const MOUSE_DRAG_DISTANCE = 5
const TOUCH_DRAG_DISTANCE = 9

const sessionLinkTarget = useSessionLinkTarget()
const isLinkable = computed(() => !props.session.draft && !props.session.ephemeral)
const isGroupingSession = computed(() => isSidebarGroupingSession(props.session))
// Cross-filter rows can accept a drop even when they have no tree row metadata.
const sidebarDropId = computed(() =>
    props.linkSource && props.selectionEnabled && props.sidebarDrop && isGroupingSession.value ? props.session.id : null)
const sidebarDropActive = computed(() =>
    sidebarDropId.value !== null && sessionLinkDrag.overSidebarSessionId === sidebarDropId.value)

function canStartLinkDrag() {
    return !selectionStore.active && (sidebarDropId.value !== null || showInsertLinkEntry.value)
}

// The long press armed a touch drag: the row already looks selected (as the
// multi-select long press always did), a move starts the drag, a release
// without move enters multi-select.
const linkArmed = ref(false)
let linkArmPoint = null

// The open row drawn as selected (multi-select or armed link drag): exactly the row the
// wrapper's `sidebar-row-wrapper--selected` and the button's `sidebar-row--active` classes
// both mark. The session list counts these mounted rows to tint its gliding ink.
registerSelectedActiveRow(() => (selected.value || linkArmed.value) && showActiveStyle.value)
let lastTouchPoint = null
let linkDragStarted = false
let cancelOwnedTouchDrag = null
let mouseGesture = null

function linkSessionSnapshot() {
    const session = props.session
    return {
        id: session.id,
        projectId: session.project_id,
        title: getSessionDisplayName(session),
        markdown: buildSessionLinkMarkdown(session, router),
    }
}

function endMouseGesture() {
    window.removeEventListener('pointermove', onMouseGestureMove)
    window.removeEventListener('pointerup', endMouseGesture)
    window.removeEventListener('pointercancel', endMouseGesture)
    mouseGesture = null
}

function handlePointerDown(event) {
    if (!props.linkSource || event.pointerType !== 'mouse' || event.button !== 0
        || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
    if (isSessionLinkDragActive()) return
    endMouseGesture()
    mouseGesture = { pointerId: event.pointerId, x: event.clientX, y: event.clientY }
    window.addEventListener('pointermove', onMouseGestureMove)
    window.addEventListener('pointerup', endMouseGesture)
    window.addEventListener('pointercancel', endMouseGesture)
}

function onMouseGestureMove(event) {
    const gesture = mouseGesture
    if (!gesture || event.pointerId !== gesture.pointerId) return
    if (Math.hypot(event.clientX - gesture.x, event.clientY - gesture.y) < MOUSE_DRAG_DISTANCE || !canStartLinkDrag()) return
    endMouseGesture()
    linkDragStarted = true
    startSessionLinkDrag(linkSessionSnapshot(), {
        pointerId: gesture.pointerId, pointerType: 'mouse', x: event.clientX, y: event.clientY,
        sidebarDrop: sidebarDropId.value ? props.sidebarDrop : null,
    })
}

// Pin the list after the long press. Restore its position and scrolling when
// the gesture ends or hands off to the chat.
let touchScroller = null
let scrollPin = null

function pinListScroll() {
    if (!touchScroller || scrollPin) return
    scrollPin = { el: touchScroller, top: touchScroller.scrollTop, overflowY: touchScroller.style.overflowY }
    touchScroller.style.overflowY = 'hidden'
    touchScroller.addEventListener('scroll', keepListPinned, { passive: true })
}

function keepListPinned() {
    if (scrollPin && scrollPin.el.scrollTop !== scrollPin.top) scrollPin.el.scrollTop = scrollPin.top
}

function unpinListScroll(pin) {
    if (!pin || scrollPin !== pin) return
    const { el, top, overflowY } = pin
    scrollPin = null
    el.removeEventListener('scroll', keepListPinned)
    el.style.overflowY = overflowY
    el.scrollTop = top
}

function beginTouchLinkDrag(touch) {
    const pin = scrollPin
    linkArmed.value = false
    linkDragStarted = true
    touchOrigin = null
    cancelOwnedTouchDrag = startSessionLinkDrag(linkSessionSnapshot(), {
        pointerType: 'touch', touchId: touch.identifier, x: touch.clientX, y: touch.clientY,
        sidebarDrop: sidebarDropId.value ? props.sidebarDrop : null,
        releaseScrollPin: pin ? () => unpinListScroll(pin) : undefined,
    })
}

// The menu can insert a link to this row even during multi-select.
const showInsertLinkEntry = computed(() => {
    const targetId = sessionLinkTarget.targetSessionId.value
    return props.linkSource && isLinkable.value && !!targetId && targetId !== props.session.id
})

// The dropdown gives the focus back to its trigger once hidden: insert after
// that, so the composer keeps the focus. The timer covers a missed event.
function emitInsertLinkAfterMenu(dropdown) {
    let done = false
    let timer = null
    const emitOnce = () => {
        if (done) return
        done = true
        clearTimeout(timer)
        dropdown?.removeEventListener?.('wa-after-hide', onHide)
        if (showInsertLinkEntry.value) emit('insert-link', props.session)
    }
    const onHide = (event) => { if (event.target === dropdown) emitOnce() }
    dropdown?.addEventListener?.('wa-after-hide', onHide)
    timer = setTimeout(emitOnce, 600)
}

// The link drag replaces the native drag of the row link (its URL).
function handleDragStart(event) {
    if (canStartLinkDrag()) event.preventDefault()
}

function clearLongPressTimer() {
    clearTimeout(longPressTimer)
    longPressTimer = null
}

function handleTouchCancel() {
    // A recycled or unmounted row may lose the original touch event target.
    cancelOwnedTouchDrag?.()
    cancelOwnedTouchDrag = null
    clearLongPressTimer()
    touchOrigin = null
    linkArmed.value = false
    if (!linkDragStarted) unpinListScroll(scrollPin)
}

function handleTouchStart(event) {
    handleTouchCancel()
    suppressTouchClick = false
    longPressTriggered = false
    linkArmed.value = false
    linkDragStarted = false
    if (!props.selectionEnabled || event.touches.length !== 1) return
    const touch = event.touches[0]
    touchOrigin = { x: touch.clientX, y: touch.clientY }
    lastTouchPoint = touchOrigin
    touchScroller = event.currentTarget?.closest?.('.virtual-scroller') ?? null
    if (selectionStore.active) return
    longPressTimer = setTimeout(() => {
        longPressTimer = null
        if (!props.selectionEnabled) return
        longPressTriggered = true
        suppressTouchClick = true
        if (touchOrigin && canStartLinkDrag()) {
            // Multi-select waits for the release: a move drags instead.
            linkArmPoint = lastTouchPoint
            linkArmed.value = true
            pinListScroll()
            return
        }
        selectionStore.enter(props.session.id)
        selectionStore.setSelection([props.session.id], { anchor: props.session.id })
    }, 500)
}

function handleTouchMove(event) {
    keepListPinned()
    const touch = event.touches[0]
    if (linkArmed.value) {
        if (event.touches.length !== 1) handleTouchCancel()
        else if (Math.hypot(touch.clientX - linkArmPoint.x, touch.clientY - linkArmPoint.y) > TOUCH_DRAG_DISTANCE) {
            beginTouchLinkDrag(touch)
        }
        return
    }
    if (!touchOrigin) return
    if (touch) lastTouchPoint = { x: touch.clientX, y: touch.clientY }
    if (event.touches.length !== 1
        || Math.hypot(touch.clientX - touchOrigin.x, touch.clientY - touchOrigin.y) > 10) {
        handleTouchCancel()
    }
}

function handleTouchEnd(event) {
    clearLongPressTimer()
    if (props.selectionEnabled && (longPressTriggered || (touchOrigin && selectionStore.active))) {
        // Cancel the compatibility click: it must neither open nor toggle the session again.
        event.preventDefault()
        suppressTouchClick = true
        if (!longPressTriggered) selectionStore.toggle(props.session.id)
        else if (linkArmed.value && !linkDragStarted) {
            selectionStore.enter(props.session.id)
            selectionStore.setSelection([props.session.id], { anchor: props.session.id })
        }
    }
    touchOrigin = null
    longPressTriggered = false
    linkArmed.value = false
    if (!linkDragStarted) unpinListScroll(scrollPin)
}

function handleContextMenu(event) {
    if (props.selectionEnabled && (touchOrigin || (suppressTouchClick && event.pointerType === 'touch'))) {
        event.preventDefault()
    }
}

watch(() => props.session.id, () => {
    handleTouchCancel()
    longPressTriggered = false
    suppressTouchClick = false
    linkArmed.value = false
    endMouseGesture()
})
onBeforeUnmount(() => {
    handleTouchCancel()
    endMouseGesture()
})

function handleClick(event) {
    if (event.button !== 0) return // middle/right click: let the browser handle it
    if (suppressTouchClick) {
        suppressTouchClick = false
        if (event.pointerType !== 'mouse' && event.detail !== 0) {
            event.preventDefault()
            return
        }
    }
    const modifier = event.ctrlKey || event.metaKey || event.shiftKey
    if (props.selectionEnabled && selectionStore.active && modifier) {
        // Multi-select mode: modifier clicks drive the selection instead of
        // the browser's native open-in-new-tab/window behaviors.
        event.preventDefault()
        emit('selection-click', {
            session: props.session,
            shift: event.shiftKey,
            ctrl: event.ctrlKey || event.metaKey,
        })
        return
    }
    // Auto-enter: Shift+clicking while a session is open reads as "select
    // from the open session to here" — enter the mode with the open session
    // as anchor and process the click as a range selection.
    if (props.selectionEnabled && event.shiftKey && route.params.sessionId) {
        event.preventDefault()
        selectionStore.enter(route.params.sessionId)
        emit('selection-click', {
            session: props.session,
            shift: true,
            ctrl: event.ctrlKey || event.metaKey,
        })
        return
    }
    // Let browser handle modifier-key clicks natively (open in new tab, etc.)
    if (modifier) return
    event.preventDefault()
    emit('select', props.session)
}

function handleMousedown(event) {
    // Shift+mousedown extends the browser text selection before our click
    // handler runs; suppress it whenever the click will drive the selection
    // (mode active, or about to auto-enter via Shift+click on an open session).
    if (!props.selectionEnabled || !event.shiftKey) return
    if (selectionStore.active || route.params.sessionId) event.preventDefault()
}

// ═══════════════════════════════════════════════════════════════════════════
// Actions
// ═══════════════════════════════════════════════════════════════════════════

// Rename dialog (provided by ProjectView)
const openRenameDialog = inject('openRenameDialog', null)

/** Whether the menu offers detach/reattach: regular spawned sessions only. */
const showTreeDetachEntry = computed(() =>
    props.canDetachFromTree && isGroupingSession.value && !!props.session.spawned_by)
const showRemoveSidebarParentEntry = computed(() =>
    props.linkSource && isGroupingSession.value
    && (props.session.sidebar_parent_id != null || !!props.session.sidebar_tree_root))
const showMoveEntry = computed(() => canOfferSessionMove(props.session, store))
// A projectless session has no project to edit: its menu offers its trust instead,
// once its session folder exists (not for a draft).
const isProjectless = computed(() => isProjectlessSession(props.session))
const showSessionTrustEntry = computed(() =>
    isProjectless.value && !props.session.draft && !!props.session.projectless_folder)

/**
 * Handle dropdown menu selection for a session.
 * @param {CustomEvent} event - The wa-select event
 */
function handleMenuSelect(event) {
    const action = event.detail.item.value
    const session = props.session
    if (action === 'insert-link') {
        emitInsertLinkAfterMenu(event.target)
        return
    }
    if (action === 'edit-project') {
        // Opens the globally-mounted ProjectEditDialog (App.vue) for the
        // session's own project — same event as the command palette's "Edit
        // Current Project". Handled before the ephemeral branch: the entry is
        // offered for every session, ephemeral ones included.
        window.dispatchEvent(new CustomEvent('twicc:open-edit-project-dialog', {
            detail: { projectId: session.project_id },
        }))
        return
    }
    if (action === 'session-trust') {
        // Opens the globally-mounted ProjectlessSessionTrustDialog (App.vue).
        if (showSessionTrustEntry.value) {
            window.dispatchEvent(new CustomEvent('twicc:open-session-trust-dialog', { detail: { sessionId: session.id } }))
        }
        return
    }
    if (action === 'move-session') {
        if (showMoveEntry.value && !session.hybrid) {
            window.dispatchEvent(new CustomEvent('twicc:open-session-move-dialog', { detail: { sessionId: session.id } }))
        }
        return
    }
    if (session.ephemeral && !session.draft) {
        if (action === 'stop') store.stopEphemeralSession(session.id)
        if (action === 'delete-draft') store.discardEphemeralSession(session.id)
        return
    }
    if (action === 'rename') {
        openRenameDialog(session)
    } else if (action === 'remove-sidebar-parent' || action === 'detach-tree' || action === 'attach-tree') {
        emit('sidebar-placement-action', session.id, action)
    } else if (action === 'share') {
        // Open the globally-mounted ShareDialog (ProjectView) for this session.
        window.dispatchEvent(new CustomEvent('twicc:open-share-dialog', {
            detail: { sessionId: session.id },
        }))
    } else if (action === 'mute' || action === 'unmute') {
        toggleSessionMute(session.id)
    } else if (action === 'interrupt') {
        if (canInterrupt.value) interruptSession(session.id)
    } else if (action === 'stop') {
        if (!stoppingProcess.value) stopSessionProcess(session.id)
    } else if (action === 'delete-draft') {
        // If viewing this draft, deselect it first (navigate to project home)
        if (props.active) {
            emit('select', session)
        }
        store.deleteDraftSession(session.id, { releaseAttachments: true })
    } else if (action === 'archive') {
        // Delegates to the composable: it handles the crons / background shells confirmation
        // and the combined kill+archive in one place.
        stopSessionProcess(session.id, { archive: true })
    } else if (action === 'unarchive') {
        store.setSessionArchived(session.project_id, session.id, false)
    } else if (action === 'pin-none' || action === 'pin-project' || action === 'pin-workspace' || action === 'pin-all') {
        const requested = action === 'pin-none' ? null : action.slice(4)
        // Re-selecting the currently active mode toggles it off.
        const current = session.pinned || null
        const mode = requested !== null && requested === current ? null : requested
        store.setSessionPinMode(session.project_id, session.id, mode)
    } else if (action === 'mark-unread') {
        // Cancel any pending session_viewed trailing throttle to prevent it
        // from immediately resetting last_viewed_at after we mark unread
        cancelSessionViewedThrottle(session.id)
        markSessionReadState(session.id, true)
        // If viewing this session, deselect it (navigate to project home)
        // to prevent session_viewed from re-marking it as read
        if (props.active) {
            emit('select', session)
        }
    } else if (action === 'mark-read') {
        markSessionReadState(session.id, false)
    }
}

</script>

<template>
    <div
        class="session-item-wrapper sidebar-row-wrapper"
        :class="{
            'session-item-wrapper--no-menu': !showMenu,
            'session-item-wrapper--active': showActiveStyle,
            'session-item-wrapper--highlighted': highlighted,
            'session-item-wrapper--compact': compactView,
            'session-item-wrapper--drag-pending': isDragPending,
            'session-item-wrapper--selected': selected || linkArmed,
            'session-item-wrapper--tree': !!treeRow,
            'session-item-wrapper--tree-parent': !!treeRow?.hasChildren,
            'session-item-wrapper--tree-hinted': !!treeRow?.hint,
            'sidebar-row-wrapper--active': showActiveStyle,
            'sidebar-row-wrapper--compact': compactView,
            'sidebar-row-wrapper--selected': selected || linkArmed,
        }"
        :[SIDEBAR_SESSION_DROP_ATTR]="sidebarDropId"
        :style="treeRow ? { '--tree-indent-level': treeIndentLevel } : undefined"
        @dragenter="selectionEnabled && onDragenter($event)"
        @dragleave="selectionEnabled && onDragleave($event)"
        @dragover="selectionEnabled && onDragover($event)"
        @drop="selectionEnabled && onDrop($event)"
    >
        <!-- Guide lines (decorative): the ancestors' lines, the row's own line and elbow, and the stub under an expanded parent's arrow -->
        <template v-if="guides || showGuideStub">
            <span v-for="column in guides?.columns" :key="column" class="tree-guide" :style="{ '--tree-column': column }" aria-hidden="true"></span>
            <template v-if="guides">
                <span class="tree-guide" :class="{ 'tree-guide--ends': guides.ownEnds }" :style="{ '--tree-column': guides.ownColumn }" aria-hidden="true"></span>
                <span class="tree-elbow" :style="{ '--tree-column': guides.ownColumn }" aria-hidden="true"></span>
            </template>
            <span v-if="showGuideStub" class="tree-guide tree-guide--stub" :style="{ '--tree-column': treeIndentLevel }" aria-hidden="true"></span>
        </template>
        <!-- Tree toggle (outside the row button: no nested buttons). Only rows with children have one. -->
        <button
            v-if="treeRow?.hasChildren"
            :id="rowId('tree-toggle')"
            type="button"
            class="tree-toggle"
            :aria-expanded="treeRow.expanded ? 'true' : 'false'"
            :aria-label="treeRow.expanded ? $t('session.list.collapseChildren') : $t('session.list.expandChildren')"
            @click="handleToggleTree"
            @mousedown.stop
        >
            <wa-icon :name="treeRow.expanded ? 'chevron-down' : 'chevron-right'"></wa-icon>
        </button>
        <wa-button
            :id="rowId('session-button')"
            :href="sessionHref"
            :appearance="showActiveStyle ? 'outlined' : 'plain'"
            :variant="showActiveStyle ? 'brand' : 'neutral'"
            class="session-item sidebar-row"
            :class="{
                'session-item--active': showActiveStyle,
                'session-item--highlighted': highlighted,
                'sidebar-row--active': showActiveStyle,
                'sidebar-row--highlighted': highlighted,
                'session-item--touch-selectable': selectionEnabled,
                'session-item--link-source': linkSource,
                'session-item--sidebar-drop-active': sidebarDropActive,
            }"
            @click="handleClick"
            @mousedown="handleMousedown"
            @touchstart.passive="handleTouchStart"
            @touchmove.passive="handleTouchMove"
            @touchend="handleTouchEnd"
            @touchcancel="handleTouchCancel"
            @contextmenu="handleContextMenu"
            @pointerdown="handlePointerDown"
            @dragstart="handleDragStart"
        >
            <div v-if="treeRow?.hint" class="tree-hint">{{ $t('session.list.fromParent', { parent: treeRow.hint }) }}</div>
            <div class="session-name-row">
                <!-- Compact mode: inline project color dot (instead of full ProjectBadge line) -->
                <ProjectMark
                    v-if="compactView && effectiveShowProjectName"
                    :id="rowId('compact-project-dot')"
                    :icon-url="store.resolvedProjectIcons[session.project_id] || null"
                    :color="projectDotColor"
                />
                <AppTooltip deferred :hoist="!!idPrefix" v-if="compactView && effectiveShowProjectName" :for="rowId('compact-project-dot')">
                    <ProjectBadge v-if="isProjectWorktree" :project-id="session.project_id" :dot="false" />
                    <template v-else-if="isProjectless">{{ store.getProjectDisplayName(session.project_id) }}</template>
                    <template v-else>{{ projectPathTitle(store.getProject(session.project_id)) || store.getProjectDisplayName(session.project_id) }}</template>
                </AppTooltip>
                <!-- Marker icons: tighter gap among themselves; the gaps to the project mark and to the title are the row's -->
                <span class="session-leading-icons">
                <wa-icon v-if="session.pinned" name="thumbtack" class="pinned-icon"></wa-icon>
                <wa-icon v-if="session.archived" :id="rowId('session-archived')" name="box-archive" :label="$t('common.status.archived')" class="session-state-icon session-state-icon--archived"></wa-icon>
                <AppTooltip deferred :hoist="!!idPrefix" v-if="session.archived" :for="rowId('session-archived')">{{ $t('common.status.archived') }}</AppTooltip>
                <wa-icon v-if="session.ephemeral && !session.archived" name="ghost" :label="$t('session.status.ephemeral')" class="session-state-icon session-state-icon--ephemeral" :class="session.ephemeralPhase"></wa-icon>
                <wa-icon v-if="session.draft && !processState && !session.archived" :id="rowId('session-draft')" name="pencil" :label="$t('session.status.draft')" class="session-state-icon session-state-icon--draft"></wa-icon>
                <AppTooltip deferred :hoist="!!idPrefix" v-if="!session.archived && session.draft && !processState" :for="rowId('session-draft')">{{ $t('session.status.draft') }}</AppTooltip>
                <wa-icon v-if="session.stale" :id="rowId('session-stale')" name="circle-xmark" :label="$t('session.status.filesDeletedLabel')" class="session-state-icon session-state-icon--stale"></wa-icon>
                <AppTooltip deferred :hoist="!!idPrefix" v-if="session.stale" :for="rowId('session-stale')">{{ $t('session.status.filesDeletedTooltip') }}</AppTooltip>
                <ProviderIcon v-if="showProviderIcon && providerIcon" :provider="session.provider" :colored="false" class="provider-icon" />
                <wa-icon
                    v-if="showWorktreeIcon"
                    :id="rowId('session-worktree')"
                    name="code-branch"
                    auto-width
                    class="session-worktree-icon"
                ></wa-icon>
                <AppTooltip deferred :hoist="!!idPrefix" v-if="showWorktreeIcon" :for="rowId('session-worktree')">
                    <ProjectBadge :project-id="session.project_id" :dot="false" />
                </AppTooltip>
                </span>
                <ScrollableText class="session-name" :text="getSessionDisplayName(session)" />
                <!-- Compact mode: code comments indicator -->
                <wa-icon
                    v-if="compactView && hasCodeComments"
                    name="comment"
                    variant="regular"
                    class="compact-comments-indicator"
                ></wa-icon>
                <!-- Compact mode: unread eye of a session without process (no background work to alternate with) -->
                <wa-icon
                    v-if="compactView && !cumulativeMode && hasUnread && !processState"
                    :id="rowId('compact-unread')"
                    name="eye"
                    class="compact-unread-indicator"
                ></wa-icon>
                <AppTooltip deferred :hoist="!!idPrefix" v-if="compactView && !cumulativeMode && hasUnread && !processState" :for="rowId('compact-unread')">{{ $t('session.list.unread') }}</AppTooltip>
                <!-- Compact mode: pending request indicator (takes priority over process indicator) -->
                <wa-icon
                    v-if="compactView && !cumulativeMode && !hasUnread && pendingRequest"
                    :id="rowId('compact-pending-request')"
                    name="hand"
                    class="compact-pending-request-indicator"
                ></wa-icon>
                <AppTooltip deferred :hoist="!!idPrefix" v-if="compactView && !cumulativeMode && !hasUnread && pendingRequest" :for="rowId('compact-pending-request')">{{ $t('session.status.awaitingResponse') }}</AppTooltip>
                <!-- Compact mode: process indicator (shows the unread eye itself; hidden when the pending request hand is shown) -->
                <ProcessIndicator
                    v-if="compactView && !cumulativeMode && processState && !session.ephemeral && (hasUnread || !pendingRequest)"
                    :id="rowId('compact-process-indicator')"
                    :state="processState.state"
                    :has-active-crons="hasActiveCrons"
                    :background-shells="userTurnBackgroundShells"
                    :unread="hasUnread"
                    size="small"
                    :animate-states="animateStates"
                    :style="hasUnread ? { fontSize: 'var(--wa-font-size-xs)' } : undefined"
                    class="compact-process-indicator"
                />
                <AppTooltip deferred :hoist="!!idPrefix" v-if="compactView && !cumulativeMode && processState && !session.ephemeral && (hasUnread || !pendingRequest)" :for="rowId('compact-process-indicator')">{{ hasUnread ? $t('session.list.unreadProcess', { status: processTooltip }) : processTooltip }}</AppTooltip>
                <!-- Collapsed tree row, compact: the cumulative indicator replaces the three above -->
                <ProcessActivityIndicator
                    v-if="compactView && cumulativeMode"
                    :summary="treeRow.activity"
                    size="small"
                    class="compact-process-indicator"
                />
            </div>
            <!-- Project badge line (hidden in compact mode, dot is shown inline instead) -->
            <!-- When unread + no process: show unread indicator on the project line (right-aligned) -->
            <div v-if="!compactView && (effectiveShowProjectName || hasCodeComments || (hasUnread && !processState && !cumulativeMode))" class="session-project-row">
                <ProjectBadge v-if="effectiveShowProjectName" :project-id="session.project_id" class="session-project" />
                <wa-icon
                    v-if="hasCodeComments"
                    name="comment"
                    variant="regular"
                    class="session-comments-indicator"
                ></wa-icon>
                <wa-icon
                    v-if="hasUnread && !processState && !cumulativeMode"
                    :id="rowId('standalone-unread')"
                    name="eye"
                    class="unread-indicator standalone-unread-indicator"
                ></wa-icon>
                <AppTooltip deferred :hoist="!!idPrefix" v-if="hasUnread && !processState && !cumulativeMode" :for="rowId('standalone-unread')">{{ $t('session.list.unread') }}</AppTooltip>
            </div>
            <!-- Process info row (hidden in compact mode): the own process (memory, duration, indicator) and/or
                 the cumulative indicator of a collapsed tree parent, which takes the place of the own indicators -->
            <div
                v-if="!compactView && ((processState && !session.ephemeral) || cumulativeMode)"
                class="process-info"
                :style="processState && !session.ephemeral ? { color: getProcessColor(processState.state) } : undefined"
            >
                <span :id="rowId('process-memory')" class="process-memory">
                    <template v-if="processState && !session.ephemeral && processState.memory">
                        {{ formatMemory(processState.memory) }}
                    </template>
                </span>
                <AppTooltip deferred :hoist="!!idPrefix" v-if="processState && !session.ephemeral" :for="rowId('process-memory')">{{ $t('session.process.memoryUsageTooltip', { provider: providerLabel }) }}</AppTooltip>

                <span :id="rowId('process-duration')" class="process-duration">
                    <ProcessDuration
                        v-if="processState && !session.ephemeral && processState.state === PROCESS_STATE.ASSISTANT_TURN && processState.state_changed_at"
                        :state-changed-at="processState.state_changed_at"
                    />
                </span>
                <AppTooltip deferred :hoist="!!idPrefix" v-if="processState && !session.ephemeral" :for="rowId('process-duration')">{{ $t('session.process.turnDurationTooltip') }}</AppTooltip>

                <span class="process-indicator-cell">
                    <ProcessActivityIndicator
                        v-if="cumulativeMode"
                        :summary="treeRow.activity"
                        size="small"
                    />
                    <template v-else>
                        <wa-icon
                            v-if="pendingRequest"
                            :id="rowId('pending-request')"
                            name="hand"
                            class="pending-request-indicator"
                        ></wa-icon>
                        <AppTooltip deferred :hoist="!!idPrefix" v-if="pendingRequest" :for="rowId('pending-request')">{{ $t('session.status.awaitingResponse') }}</AppTooltip>
                        <!-- The indicator shows the unread eye itself (alone, or alternating with background work) -->
                        <ProcessIndicator
                            :id="rowId('process-indicator')"
                            :state="processState.state"
                            :has-active-crons="hasActiveCrons"
                            :background-shells="userTurnBackgroundShells"
                            :unread="hasUnread"
                            size="small"
                            :animate-states="animateStates"
                        />
                        <AppTooltip deferred :hoist="!!idPrefix" :for="rowId('process-indicator')">{{ hasUnread ? $t('session.list.unreadProcess', { status: processTooltip }) : processTooltip }}</AppTooltip>
                    </template>
                </span>
            </div>
            <!-- Meta row (not shown for draft sessions, hidden in compact mode) -->
            <div v-if="!compactView && !session.draft && !session.ephemeral" class="session-meta" :class="{ 'session-meta--no-cost': !showCosts }">
                <span :id="rowId('session-messages')" class="session-messages"><wa-icon auto-width name="comment" variant="regular"></wa-icon>{{ session.user_message_count == null ? '??' : n(session.user_message_count) }}</span>
                <AppTooltip deferred :hoist="!!idPrefix" :for="rowId('session-messages')">{{ $t('session.stats.messages.tooltip') }}</AppTooltip>

                <template v-if="showCosts">
                    <CostDisplay :id="rowId('session-cost')" :cost="session.total_cost" class="session-cost" />
                    <AppTooltip deferred :hoist="!!idPrefix" :for="rowId('session-cost')">{{ $t('session.stats.cost.tooltip') }}</AppTooltip>
                </template>

                <span :id="rowId('session-mtime')" class="session-mtime">
                    <wa-icon auto-width name="clock" variant="regular"></wa-icon>
                    <wa-relative-time v-if="useRelativeTime" :date.prop="timestampToDate(session.mtime)" :format="relativeTimeFormat" numeric="always" sync></wa-relative-time>
                    <template v-else>{{ formatDate(session.mtime, { smart: true }) }}</template>
                </span>
                <AppTooltip deferred :hoist="!!idPrefix" :for="rowId('session-mtime')">{{ useRelativeTime ? $t('session.list.activityAt', { date: formatDate(session.mtime, { smart: true }) }) : $t('session.stats.activity.tooltip') }}</AppTooltip>
            </div>
        </wa-button>
        <AppTooltip deferred :hoist="!!idPrefix" v-if="showTitleTooltip" :for="rowId('session-button')" placement="right">{{ getSessionDisplayName(session) }}</AppTooltip>
        <!-- Session dropdown menu (outside button to avoid nesting issues), mounted on first use -->
        <LazyRowMenu
            v-if="showMenu"
            :trigger-id="rowId('session-menu-trigger')"
            :label="$t('session.list.actionsLabel')"
            menu-class="session-menu"
            trigger-class="session-menu-trigger"
            :hoist-tooltip="!!idPrefix"
            deferred-tooltip
            @select="handleMenuSelect"
        >
            <!-- Standard actions -->
            <wa-dropdown-item v-if="!session.ephemeral || session.draft" value="rename">
                <wa-icon slot="icon" name="pencil"></wa-icon>
                {{ $t('common.actions.rename') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="!session.draft && !session.ephemeral && sharingEnabled" value="share">
                <wa-icon slot="icon" name="share-nodes"></wa-icon>
                {{ $t('session.list.share') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="showInsertLinkEntry" value="insert-link">
                <wa-icon slot="icon" name="link"></wa-icon>
                {{ $t('session.list.insertLink') }}
            </wa-dropdown-item>
            <template v-if="!session.draft && !session.ephemeral">
                <wa-divider></wa-divider>
                <wa-dropdown-item type="checkbox" :checked="!session.pinned" value="pin-none">
                    {{ $t('session.pin.none') }}
                </wa-dropdown-item>
                <wa-dropdown-item type="checkbox" :checked="session.pinned === 'project'" value="pin-project">
                    {{ $t('session.pin.project') }}
                </wa-dropdown-item>
                <wa-dropdown-item type="checkbox" :checked="session.pinned === 'workspace'" value="pin-workspace">
                    {{ $t('session.pin.workspace') }}
                </wa-dropdown-item>
                <wa-dropdown-item type="checkbox" :checked="session.pinned === 'all'" value="pin-all">
                    {{ $t('session.pin.everywhere') }}
                </wa-dropdown-item>
                <wa-divider v-if="hasItemsAfterPinBlock"></wa-divider>
            </template>
            <wa-dropdown-item v-if="canToggleReadState && hasUnread" value="mark-read">
                <wa-icon slot="icon" name="eye-slash"></wa-icon>
                {{ $t('session.actions.markRead') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="canToggleReadState && !hasUnread" value="mark-unread">
                <wa-icon slot="icon" name="eye"></wa-icon>
                {{ $t('session.actions.markUnread') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="!session.draft && !session.ephemeral" :value="session.mute_on_user_turn ? 'unmute' : 'mute'">
                <wa-icon slot="icon" :name="session.mute_on_user_turn ? 'bell' : 'bell-slash'"></wa-icon>
                {{ session.mute_on_user_turn ? $t('session.list.unmute') : $t('session.list.mute') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="showRemoveSidebarParentEntry" value="remove-sidebar-parent">
                <wa-icon slot="icon" name="sitemap"></wa-icon>
                {{ $t('session.list.removeSidebarParent') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="showTreeDetachEntry" :value="session.tree_detached ? 'attach-tree' : 'detach-tree'">
                <wa-icon slot="icon" name="sitemap"></wa-icon>
                {{ session.tree_detached ? $t('session.list.reattach') : $t('session.list.detach') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="!session.draft && !session.ephemeral && !session.archived" value="archive">
                <wa-icon slot="icon" name="box-archive"></wa-icon>
                {{ archiveLabel }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="session.archived" value="unarchive">
                <wa-icon slot="icon" name="box-open"></wa-icon>
                {{ $t('common.actions.unarchive') }}
            </wa-dropdown-item>
            <!-- Danger actions -->
            <template v-if="canStop || session.draft || session.ephemeral">
                <wa-divider></wa-divider>
                <wa-dropdown-item v-if="canInterrupt" value="interrupt">
                    <wa-icon slot="icon" name="circle-stop"></wa-icon>
                    {{ $t('session.list.interrupt') }}
                </wa-dropdown-item>
                <wa-dropdown-item v-if="canStop" value="stop" :disabled="stoppingProcess">
                    <wa-icon slot="icon" name="ban"></wa-icon>
                    {{ stoppingProcess ? $t('session.list.stopping') : $t('session.process.stopProviderTooltip', { provider: providerLabel }) }}
                </wa-dropdown-item>
                <wa-dropdown-item v-if="session.draft || session.ephemeral" value="delete-draft" variant="danger">
                    <wa-icon slot="icon" name="trash"></wa-icon>
                    {{ $t('session.actions.discard') }}
                </wa-dropdown-item>
            </template>
            <!-- Edit project is available even for a draft or an ephemeral session, never for a
                 projectless one (no project to edit): Trust… takes its place. -->
            <wa-divider v-if="!isProjectless || showSessionTrustEntry || showMoveEntry"></wa-divider>
            <wa-dropdown-item v-if="showSessionTrustEntry" value="session-trust">
                <wa-icon slot="icon" name="shield-halved"></wa-icon>
                {{ $t('session.projectless.trust') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="!isProjectless" value="edit-project" :aria-describedby="showMoveEntry && session.hybrid ? rowId('move-disabled') : null">
                <wa-icon slot="icon" name="pencil"></wa-icon>
                <!-- The project is named with the same badge as everywhere else
                     (color dot / icon, and the main repo ▸ folder pair when the
                     session lives in a worktree). The sidebar list mixes
                     projects, so the entry names it instead of relying on the
                     route. -->
                <span class="menu-project-entry">
                    {{ $t('session.list.editProject') }}
                    <span class="menu-project-badge">
                        <ProjectBadge :project-id="session.project_id" />…
                    </span>
                </span>
            </wa-dropdown-item>
            <wa-dropdown-item v-if="showMoveEntry" value="move-session" :disabled="session.hybrid">
                <wa-icon slot="icon" name="folder-tree"></wa-icon>
                {{ $t('session.move.action') }}
                <small v-if="session.hybrid" :id="rowId('move-disabled')" class="move-disabled">{{ $t('session.move.hybrid') }}</small>
            </wa-dropdown-item>
        </LazyRowMenu>
    </div>
</template>

<style scoped>
.move-disabled { display: block; white-space: normal; }
.session-item--touch-selectable {
    -webkit-touch-callout: none;
    user-select: none;
}

/* Session link drag: a vertical move stays a native scroll of the list, a
   sideways move (towards the chat) is ours. */
.session-item--link-source {
    touch-action: pan-y;
}

.session-item--sidebar-drop-active {
    outline: 2px solid var(--wa-color-brand-border-loud);
    outline-offset: -2px;
    border-radius: var(--wa-form-control-border-radius);
}


/* Row look (padding, keyboard highlight, multi-select fill, the lit open row, the row
   menu): styles/sidebar-rows.css, shared with the artifacts list. */
.session-item-wrapper {
    padding-inline: var(--sidebar-row-inset, var(--wa-space-2xs));
    /* The menu sits closer to the row's right edge than in the shared default (xs); the room kept
       for it before the title and the indicators (1.5rem at the default) shrinks by the same amount. */
    --sidebar-row-menu-right: var(--wa-space-3xs);
    --session-menu-reserve: calc(1.5rem - var(--wa-space-xs) + var(--sidebar-row-menu-right));
}

/* Tree rows. The wrapper carries the indentation (the button keeps its base box, which the
   gliding ink measures): one step per level, capped. A row without children reserves no space,
   so a leaf at depth 0 is laid out exactly like a flat row.
   --tree-step is the arrow's width AND the indentation step: a parent's arrow centre is the
   guide column of its children, and each elbow ends at the child's box (arrow or button). */
.session-item-wrapper--tree {
    --tree-step: 1.25rem;
    --tree-line: var(--wa-border-width-s) solid var(--divider-color);
    padding-inline-start: calc(
        var(--sidebar-row-inset, var(--wa-space-2xs)) + var(--tree-indent-level, 0) * var(--tree-step)
    );
    /* Vertical centre of the title line, from the wrapper's top: the arrow, the elbows and the
       stub anchor to it. Compact rows have a single line: their middle. Other rows: the
       button's padding and border, then half the name row (font-size-s * line-height). */
    --tree-anchor: 50%;
    --tree-elbow-gap: 2px;   /* the elbow stops this far short of the child's box */
    --tree-stub-gap: 0.5rem; /* the stub starts this far under the title line's centre (below the arrow) */
}

.session-item-wrapper--tree:not(.session-item-wrapper--compact) {
    --tree-anchor: calc(
        var(--wa-space-xs) + var(--wa-border-width-s)
        + var(--wa-font-size-s) * var(--wa-line-height-normal) / 2
    );
}

/* A "from" hint line sits above the title line (compact rows too: their padding is 2xs). */
.session-item-wrapper--tree-hinted.session-item-wrapper--compact {
    --tree-anchor: calc(
        var(--wa-space-2xs) + var(--wa-border-width-s)
        + var(--wa-font-size-2xs) * var(--wa-line-height-normal) + var(--wa-space-3xs)
        + var(--wa-font-size-s) * var(--wa-line-height-normal) / 2
    );
}

/* A "from" hint line sits above the title line. */
.session-item-wrapper--tree-hinted:not(.session-item-wrapper--compact) {
    --tree-anchor: calc(
        var(--wa-space-xs) + var(--wa-border-width-s)
        + var(--wa-font-size-2xs) * var(--wa-line-height-normal) + var(--wa-space-3xs)
        + var(--wa-font-size-s) * var(--wa-line-height-normal) / 2
    );
}

/* The row menu belongs to the title line: push it below the "from" hint line. */
.session-item-wrapper--tree-hinted {
    --tree-hint-height: calc(var(--wa-font-size-2xs) * var(--wa-line-height-normal) + var(--wa-space-3xs));
}

.session-item-wrapper--tree-hinted :deep(.sidebar-row-menu) {
    top: calc(var(--wa-space-2xs) + var(--tree-hint-height));
}

.session-item-wrapper--tree-hinted.session-item-wrapper--compact :deep(.sidebar-row-menu) {
    top: var(--tree-hint-height);
}

/* Parent rows: the arrow comes before the row button. */
.session-item-wrapper--tree-parent {
    display: flex;
    align-items: flex-start;
}

.session-item-wrapper--tree-parent > .session-item {
    flex: 1 1 0;
    width: auto;
    min-width: 0;
}

/* Native button: Web Awesome's native.css forces a height and display, reset them. */
.tree-toggle {
    flex: 0 0 var(--tree-step);
    width: var(--tree-step);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    height: auto;
    align-self: stretch;
    margin: 0;
    padding: 0;
    border: 0;
    background: none;
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-xs);
    cursor: pointer;
}

/* Taller rows: the arrow is centred on the title line, not on the whole row. */
.session-item-wrapper--tree:not(.session-item-wrapper--compact) > .tree-toggle {
    align-self: flex-start;
    height: calc(2 * var(--tree-anchor));
}

.tree-toggle:hover,
.tree-toggle:focus-visible {
    color: var(--wa-color-text-normal);
}

/* Guide lines (the wrapper is the positioning context). Column c is centred on the arrow of
   the ancestor at depth c. The vertical line spans the whole row; it stops at the elbow (the
   title line's centre) for the last child. The stub continues an expanded parent's line from under its arrow. */
.tree-guide,
.tree-elbow {
    position: absolute;
    pointer-events: none;
    inset-inline-start: calc(
        var(--sidebar-row-inset, var(--wa-space-2xs)) + var(--tree-column, 0) * var(--tree-step) + var(--tree-step) / 2
    );
}

.tree-guide {
    inset-block: 0;
    border-inline-start: var(--tree-line);
}

.tree-guide--ends {
    inset-block-end: calc(100% - var(--tree-anchor));
}

.tree-guide--stub {
    inset-block-start: calc(var(--tree-anchor) + var(--tree-stub-gap));
}

.tree-elbow {
    inset-block-start: var(--tree-anchor);
    inline-size: calc(var(--tree-step) / 2 - var(--tree-elbow-gap));
    border-block-start: var(--tree-line);
}

.tree-hint {
    font-size: var(--wa-font-size-2xs);
    font-weight: var(--wa-font-weight-body);
    color: var(--wa-color-text-quiet);
    margin-bottom: var(--wa-space-3xs);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

/* No menu: no room kept for it, after the title nor under the compact indicators (they move
   left by the reserve: with the title's margin alone gone, they would cover its end). */
.session-item-wrapper--no-menu {
    --session-menu-reserve: 0px;
}

.session-name-row {
    display: flex;
    align-items: center;
    gap: calc(var(--wa-space-xs) * 0.75);
    min-width: 0;
}

/* Marker icons before the title (pin, state, provider, worktree): wrapped to tighten their mutual gap. */
.session-leading-icons {
    display: flex;
    align-items: center;
    gap: 1px;
}

.session-leading-icons:empty {
    display: none;
}

/* Marker icons are drawn at 75% of their former size. */
.session-leading-icons .session-state-icon {
    font-size: 0.75em;
}

.pinned-icon {
    flex-shrink: 0;
    font-size: var(--wa-font-size-2xs);
    color: var(--wa-color-yellow-80) !important;
    transform: rotate(30deg);
}

.provider-icon {
    flex-shrink: 0;
    font-size: 0.75em;
}

/* Marker shown before the title when the session lives in a git worktree. */
.session-worktree-icon {
    flex-shrink: 0;
    color: var(--wa-color-text-quiet);
    font-size: calc(0.85em * 0.75);
}

.session-name {
    font-size: var(--wa-font-size-s);
    font-weight: 700;
    /* Visual space for dropdown button */
    margin-right: var(--session-menu-reserve);
}


/* Compact mode: inline code comments indicator */
.compact-comments-indicator {
    margin-left: auto;
    flex-shrink: 0;
    color: var(--wa-color-brand);
    font-size: var(--wa-font-size-xs);
    position: relative;
    left: calc(-1 * var(--session-menu-reserve));
}

/* Compact mode: inline pending request indicator */
.compact-pending-request-indicator {
    margin-left: auto;
    flex-shrink: 0;
    color: var(--wa-color-warning-60);
    font-size: var(--wa-font-size-xs);
    animation: pending-pulse 1.5s ease-in-out infinite;
    position: relative;
    left: calc(-1 * var(--session-menu-reserve));
}

/* Compact mode: inline unread indicator */
.compact-unread-indicator {
    margin-left: auto;
    flex-shrink: 0;
    color: var(--wa-color-warning-60);
    font-size: var(--wa-font-size-xs);
    position: relative;
    left: calc(-1 * var(--session-menu-reserve));
    /* The unread eye breathes (opacity only: kept under reduced motion). */
    animation: motion-status-pulse 2.4s ease-in-out infinite;
}

/* Compact mode: inline process indicator pushed to the right */
.compact-process-indicator {
    margin-left: auto;
    flex-shrink: 0;
    position: relative;
    left: calc(-1 * var(--session-menu-reserve));
}

/* Unread indicator — orange eye icon (same color as warning/pending) */
.unread-indicator {
    color: var(--wa-color-warning-60);
    font-size: var(--wa-font-size-s);
    flex-shrink: 0;
    /* The standalone eye breathes, as the compact one. */
    animation: motion-status-pulse 2.4s ease-in-out infinite;
}

/* Project + unread row wrapper (non-compact mode) */
.session-project-row {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    margin-top: var(--wa-space-3xs);
}

.session-project-row .session-project {
    margin-top: 0;
}

.session-comments-indicator {
    margin-left: auto;
    flex-shrink: 0;
    color: var(--wa-color-brand);
    font-size: var(--wa-font-size-xs);
}

.standalone-unread-indicator {
    margin-left: auto;
}

/* When comments indicator is present, unread doesn't need margin-left: auto */
.session-comments-indicator + .standalone-unread-indicator {
    margin-left: 0;
}

/* "Edit project <badge>…" menu entry: keep the label, the badge and the
   ellipsis on one baseline-aligned line. */
.menu-project-entry {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    min-width: 0;
}

/* The badge and the trailing ellipsis form one item: no gap between them. */
.menu-project-badge {
    display: inline-flex;
    align-items: center;
    min-width: 0;
}

.session-project {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
    font-weight: var(--wa-font-weight-body);;
    margin-top: var(--wa-space-3xs);
    max-width: 100%;
}

/* Process info row - shows memory, duration, and indicator */
.process-info {
    display: grid;
    grid-template-columns: 1fr auto 0.6fr;
    align-items: center;
    justify-items: end;
    gap: var(--wa-space-xs);
    font-size: var(--wa-font-size-xs);
    font-weight: var(--wa-font-weight-body);
    margin-top: var(--wa-space-3xs);
    overflow: hidden;
}

.process-memory {
    justify-self: start;
}

.process-duration {
    justify-self: center;
}

.process-indicator-cell {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: var(--wa-space-2xs);
}

.pending-request-indicator {
    color: var(--wa-color-warning-60);
    font-size: var(--wa-font-size-xs);
    animation: pending-pulse 1.5s ease-in-out infinite;
}

@keyframes pending-pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.3; }
}

.session-meta {
    display: grid;
    grid-template-columns: 1fr 1fr 1fr;
    align-items: center;
    justify-items: start;
    gap: var(--wa-space-xs);
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
    font-weight: var(--wa-font-weight-body);;
    margin-top: var(--wa-space-2xs);
    overflow: hidden;
}

.session-meta > span {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
}

.session-mtime {
    justify-self: end;
}
.session-cost {
    justify-self: center;
}

.session-meta--no-cost {
    grid-template-columns: 1fr 1fr;
}

/* Responsive: container queries reference the 'session-list' container
   defined in the parent SessionList component. CSS container queries
   work across component boundaries (DOM hierarchy, not component tree). */

@container session-list (width <= 12rem) {
    /* Hide memory when container is too narrow */
    .process-info {
        grid-template-columns: auto 0.6fr;
    }
    .process-duration {
        justify-self: start;
    }
    .process-memory {
        display: none !important;
    }
    /* Hide cost when container is too narrow */
    .session-meta {
        grid-template-columns: 1fr 1fr;
    }
    .session-cost {
        display: none !important;
    }
}

@container session-list (width <= 9rem) {
    /* Hide duration when container is very narrow (keep only indicator) */
    .process-info {
        grid-template-columns: 1fr;
    }
    .process-duration {
        display: none !important;
    }
    /* Hide messages when container is very narrow (keep only mtime) */
    .session-meta {
        grid-template-columns: 1fr;
    }
    .session-messages {
        display: none !important;
    }
}
</style>
