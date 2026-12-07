<script setup>
import { remoteUiMessage } from '../../../i18n/remoteMessages.js'
import { resolveUiMessage } from '../../../i18n/uiMessages.js'
import { useI18n } from 'vue-i18n'
const { t, n } = useI18n()
import { INLINE_ARTIFACT_CONTEXT, INLINE_ARTIFACT_NAVIGATION, revealInlinePublication } from '../../../inline-artifacts/context.js'
import { MARKDOWN_RENDER_VIEW_CONTEXT, STREAMING_VIEW_CONTEXT } from '../../../composables/streamPublicationKeys.js'
import { createMessageSummaryVisit, MESSAGE_SUMMARY_VISIT } from '../../../composables/useMessageSummary.js'
import { computed, watch, ref, reactive, shallowReactive, provide, nextTick, inject, onMounted, onBeforeUnmount, onActivated, onDeactivated, toRef, unref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useResizeObserver } from '@vueuse/core'
import { collectMissingScrollerLines, sameScrollerLoadCandidates } from '../../../utils/scrollerLoadWindow.js'
import { EDGE_TOLERANCE } from '../../../utils/scrollEdges.js'
import { useDataStore } from '../../../stores/data'
import { DISPLAY_MODE, PROCESS_STATE, SYNTHETIC_ITEM } from '../../../constants'
import { createProjectDirectoryStatus, PROJECT_DIRECTORY_STATUS } from '../../../utils/projectDirectoryStatus.js'
import { useSettingsStore } from '../../../stores/settings'
import { toast } from '../../../composables/useToast'
import { apiFetch } from '../../../utils/api'
import { captureEventScroll, planEventScrollRestore, eventStructureChanged } from '../../../utils/chatEvents/scroll.js'
import { isSessionEvent, isTranscriptLoadCandidate } from '../../../utils/chatEvents/rows.js'
import { authorRunKey, authorRunPosition } from '../../../utils/timeline/authorLabel.js'
import { getParsedContent, hasContent } from '../../../utils/parsedContent'
import { isOptimisticUserLineNum } from '../../../utils/midTurnBubbles.js'
import { pendingSessionSearch } from '../../../utils/pendingSearch'
import { createComputePendingHint } from '../../../utils/computePendingHint.js'
import { resolveSessionComposerLock } from '../../../utils/sessionComposerLock.js'
import { buildFileLinkDownloadUrl, classifyHref } from '../../../utils/fileLinks.js'
import { triggerDownload } from '../../../utils/download.js'
import { fileRootsFromStore } from '../../../utils/projectRoots'
import VirtualScroller from '../../virtual-scroller/VirtualScroller.vue'
import SessionItem from './SessionItem.vue'
import DaySeparator from './items/DaySeparator.vue'
import SessionEventNotice from './SessionEventNotice.vue'
import { useSessionEventHistory } from '../../../composables/useSessionEventHistory.js'
import { createLabelsFor } from '../../../utils/timeline/providerLabels.js'
import SessionSearchBar from '../list/SessionSearchBar.vue'
import FetchErrorPanel from '../../ui/FetchErrorPanel.vue'
import GroupToggle from './GroupToggle.vue'
import { useCodeCommentsStore } from '../../../stores/codeComments'
import MessageInput from '../../message/MessageInput.vue'
import EphemeralActionsBar from './EphemeralActionsBar.vue'
import { isLaunchedEphemeral } from '../../../utils/ephemeralSessions.js'
import { isProjectlessSession } from '../../../utils/projectless.js'
import PendingRequestForm from '../../message/PendingRequestForm.vue'
import HybridTerminalBlock from '../../message/HybridTerminalBlock.vue'
import GoalBlock from '../../message/GoalBlock.vue'
import ProcessIndicator from '../../ui/ProcessIndicator.vue'
import TextSelectionComment from './TextSelectionComment.vue'
import ChatNavToolbar from './ChatNavToolbar.vue'
import ChatSkeleton from './ChatSkeleton.vue'
import { useTextSelectionComment } from '../../../composables/useTextSelectionComment'
import { useChatNavigation } from '../../../composables/useChatNavigation'
import { useChatEntrance } from '../../../composables/useChatEntrance.js'
import { useGroupReveal } from '../../../composables/useGroupReveal.js'
import { useListExit } from '../../../composables/useListExit.js'
import { useChatReveal } from '../../../composables/useChatReveal.js'
import { useSendAnchor } from '../../../composables/useSendAnchor.js'
import { useChatKeyboardScroll } from '../../../composables/useChatKeyboardScroll.js'
import { useAssistantTextFollow } from '../../../composables/useAssistantTextFollow.js'
import { useUserMessageClamp } from '../../../composables/useUserMessageClamp.js'
import { createSwitchGate, provideFooterMotion } from '../../../composables/useFooterMotion.js'
import { isInTurnState, shouldNoteViewChange } from '../../../utils/chatEntrance.js'
import { getSessionUnavailableReason } from '../../../utils/sessionAvailability.js'
import { getProviderLabel, getProviderHelpers } from '../../../providers'
import { registerSessionLinkComposer, sessionLinkDrag } from '../../../composables/useSessionLinkDrag.js'
import { SHORTCUT } from '../../../utils/shortcutRegistry'
import { isShortcutEnabled } from '../../../utils/shortcutGate'
import { chatRowClasses } from '../../../utils/chatRowClasses.js'

// All states should animate for the bottom process indicator
const BOTTOM_INDICATOR_ANIMATE_STATES = ['assistant_turn', 'user_turn', 'dead']

// Duration to show temporary indicators (user_turn, dead) in milliseconds
const TEMPORARY_INDICATOR_DURATION = 10000

const props = defineProps({
    viewActive: { type: Boolean, default: false },
    sessionId: {
        type: String,
        required: true
    },
    parentSessionId: {
        type: String,
        default: null
    },
    projectId: {
        type: String,
        required: true
    },
})

const store = useDataStore()
const codeCommentsStore = useCodeCommentsStore()

const emit = defineEmits(['needs-title'])

// KeepAlive active state (provided by SessionView)
const sessionActive = inject('sessionActive', ref(true))

// Track whether items were added while the session was inactive,
// and whether the user was near the bottom before deactivation.
// Used on reactivation to decide if we should auto-scroll to bottom.
let scrollIntent = 0
let scrollIntentAtDeactivation = null
function noteScrollIntent() {
    scrollIntent++
    assistantTextFollow.onManualNavigation()
}
let itemCountAtDeactivation = null
let wasNearBottomAtDeactivation = false

// Saved scroll anchor for KeepAlive restore.
// Acts as a safety net: the VirtualScroller's composable handles suspend/resume
// internally via v-show, but SessionItemsList also captures the anchor in case
// the VirtualScroller needs to be restored from this level (e.g., if items changed
// while inactive and the composable's anchor is stale).
let savedScrollAnchor = null

// Pending scroll-to-bottom operation deferred because the scroller container was
// hidden (e.g., chat tab panel has display:none when navigating directly to /files).
// Set when scrollToBottomUntilStable would be called but the container has 0 height.
// Consumed by onScrollerBecameVisible when the container first gets a positive height.
let pendingScrollToBottom = null

// Reference to the VirtualScroller component
const scrollerRef = ref(null)

// In-session search bar state
const sessionSearchRef = ref(null)
const showSessionSearch = ref(false)

// Flag to track if we're currently auto-scrolling to bottom
// Used to handle new items arriving during the scroll retry loop
const isAutoScrollingToBottom = ref(false)

// Flag to track if we're in the initial scroll phase (scroller hidden until positioned)
// This prevents visible jumping when the scroller first appears at top then scrolls to bottom
const isInitialScrolling = ref(false)

// Loading state (declared here: the reveal below reads it)
const isLoading = computed(() => store.areSessionItemsLoading(props.sessionId))

// Reveal flows (visual refresh step 5a): each running flow (a first load, a retry, a
// reload after compute) keeps the chat hidden until it ends, whatever the others do.
// A count, not an owner.
const revealFlows = ref(0)
function beginRevealFlow() {
    revealFlows.value += 1
    let released = false
    return function release() {
        if (released) return
        released = true
        revealFlows.value -= 1
    }
}

// Is the chat hidden, and is the skeleton showing (utils/chatReveal.js): hidden while
// the items load, a flow runs or the initial scroll positions the chat; the skeleton
// shows only when that takes more than 300ms, then for at least 300ms.
const reveal = useChatReveal(() => isLoading.value || isInitialScrolling.value || revealFlows.value > 0)

// Callback to resolve when scroll stabilizes (set by scrollToEdgeUntilStable)
let onStabilizedCallback = null

// Timeout ID for the stability debounce
let stabilityTimeoutId = null

// Timeout ID for the absolute upper bound on the stability wait (see scrollToEdgeUntilStable).
// Independent of the debounce above — never reset by resize events.
let stabilityMaxWaitId = null

// The edge scroll currently in flight: `{ edge, promise }`, or null.
// Used to prevent concurrent calls to scrollToEdgeUntilStable — including a
// top and a bottom fighting over the scroll position.
let edgeScrollOperation = null

// Delay in ms to wait for no more resize events before considering stable
const STABILITY_DEBOUNCE_MS = 100

// Absolute cap on the initial-reveal stability wait. The debounce above is reset on every
// resize; if resizes never settle (e.g. a sub-pixel ResizeObserver loop), it would never fire
// and the scroller would stay visibility:hidden forever. This bound guarantees the reveal.
const MAX_STABILITY_WAIT_MS = 1000

// Buffer: load N items before/after visible range
const LOAD_BUFFER = 50

// Debounce delay for scroll-triggered loading (ms)
const LOAD_DEBOUNCE_MS = 150

// Minimum item size for the virtual scroller (in pixels)
const MIN_ITEM_SIZE = 50

// Drag and drop state
const dragOverType = ref(null)  // null | 'files' | 'text'
let dragCounter = 0  // Track enter/leave events for nested elements
const messageInputRef = ref(null)
const pendingFormRef = ref(null)
const hybridTerminalRef = ref(null)
const goalBlockRef = ref(null)
// Visibility + attention reported by the hybrid terminal block: drive the
// composer's top separator (visible = open OR the warning callout is up) and
// the composer hybrid-icon tint (attention = the callout is up).
const hybridTerminalVisible = ref(false)
const hybridTerminalAttention = ref(false)
function onHybridTerminalState(state) {
    hybridTerminalVisible.value = state.visible
    hybridTerminalAttention.value = state.attention
}

// Session data
const session = computed(() => store.getSession(props.sessionId))

const inheritedInlineContext = inject(INLINE_ARTIFACT_CONTEXT, null)
const inlineContext = computed(() => {
    const context = unref(inheritedInlineContext)
    return !props.parentSessionId && session.value?.type === 'session'
        && context?.sourceSessionId === props.sessionId ? context : null
})
// Shadow ancestor context for every native subagent or different-source list.
provide(INLINE_ARTIFACT_CONTEXT, inlineContext)
watch([inlineContext, () => props.viewActive, sessionActive], ([context, visible, active]) => {
    context?.runtime.setActive(visible && active)
}, { immediate: true, flush: 'sync' })

// Question hydration is independent of transcript pages and compute status.
watch([() => props.sessionId, () => props.viewActive, sessionActive,
    () => session.value?.provider, () => session.value?.draft], () => {
    if (!props.viewActive || !sessionActive.value || props.parentSessionId
        || session.value?.provider !== 'codex' || session.value?.type === 'subagent'
        || session.value?.draft || isLaunchedEphemeral(session.value)) return
    store.loadAsyncQuestions(props.projectId, props.sessionId).catch(error => console.warn('Failed to load async questions:', error))
}, { immediate: true })
const isEphemeral = computed(() => isLaunchedEphemeral(session.value))
watch(isEphemeral, (active) => { if (active) showSessionSearch.value = false })
const ephemeralNotice = computed(() => {
    const result = session.value?.ephemeralResult
    switch (session.value?.ephemeralPhase) {
        case 'done': return { variant: 'success', text: t('session.ephemeral.finished') }
        case 'error': return { variant: 'danger', text: t('session.ephemeral.failed', { error: result?.error_key === 'session.ephemeral.startFailed' ? t(result.error_key) : resolveUiMessage(remoteUiMessage(result, result?.error || '')) }) }
        case 'stopped': return { variant: 'neutral', text: t('session.ephemeral.stopped') }
        case 'lost': return { variant: 'warning', text: t('session.ephemeral.lost') }
        default: return { variant: 'brand', text: t('session.ephemeral.running', { provider: providerLabel.value }) }
    }
})
const project = computed(() => store.getProject(props.projectId))
// The project whose directory is the projectless root: no session can run in it (the server
// refuses sends with `project_read_only`), so a main session shows a banner instead of the composer.
const isProjectlessRootProject = computed(() => project.value?.projectless_root === true)
const providerLabel = computed(() => getProviderLabel(session.value?.provider))
const settingsStore = useSettingsStore()

// Anchor mode (docs/plans/2026-12-04-anchor-sent-message-design.md §B): the setting replaces
// follow-the-bottom on a main session. The sent bubble ends halfway down the visible chat.
const anchorMode = computed(() => settingsStore.isAnchorSentMessageEnabled && !props.parentSessionId)
const followsBottom = () => !anchorMode.value
const sendAnchor = useSendAnchor({ sessionId: toRef(props, 'sessionId'), enabled: anchorMode, scrollerRef, store })
const keyboardScroll = useChatKeyboardScroll({
    scrollerRef, sendAnchor, followsBottom, sessionId: toRef(props, 'sessionId'),
    active: computed(() => props.viewActive && sessionActive.value),
    onSettled: () => assistantTextFollow.onViewportRestored(),
})
const userMessageClamp = useUserMessageClamp({
    enabled: computed(() => settingsStore.isAnchorSentMessageEnabled), scrollerRef, sendAnchor, onItemResized,
    readingRow: keyboardScroll.readingRow,
})
store.$onAction(({ name, args: [sessionId, from, to] }) => {
    if (name === '_followSendAnchor' && sessionId === props.sessionId) userMessageClamp.follow(from, to)
})
// Once confirmed, the pending reveal can follow the turn without its send
// anchor. Before then, the store needs the anchor to match a background delivery.
onBeforeUnmount(() => {
    if (!props.parentSessionId && (isEphemeral.value || !isOptimisticUserLineNum(sendAnchor.anchor.value?.rowLineNum))) {
        store.endSendAnchor(props.sessionId)
    }
})

// Hybrid CLI mode: the embedded terminal block replaces the pending-request
// widget and the composer is never sending-locked (steering is allowed).
const isHybridSession = computed(() => session.value?.hybrid === true)

// Whether the session is stale (JSONL files deleted, history preserved as read-only)
const isStale = computed(() => session.value?.stale === true)

// Whether the session's provider is currently usable (intent-enabled AND
// runtime-running). Refusal during transient `starting` / `stopping`
// matches the back gate (`ensure_provider_running`).
const isProviderEnabled = computed(() => {
    const p = session.value?.provider
    return p ? store.isProviderAvailable(p) : true
})

// Session items (raw, with metadata + content)
const items = computed(() => store.getSessionItems(props.sessionId))

// Visual items (filtered by display mode and expanded groups)
const sessionRows = computed(() => store.getSessionVisualItems(props.sessionId))
const activityKinds = new Set([SYNTHETIC_ITEM.STARTING_ASSISTANT_MESSAGE.kind,
    SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE.kind, SYNTHETIC_ITEM.BACKGROUND_WORK_STATUS.kind])
const dockedActivityIndex = computed(() => {
    if (!settingsStore.isAnchorSentMessageEnabled) return -1
    // The store appends live activity after the transcript. Only inspect the
    // tail, including streaming rows and any interleaved timeline events.
    const rows = sessionRows.value
    for (let i = rows.length - 1; i >= 0; i--) {
        if (activityKinds.has(rows[i].syntheticKind)) return i
        if (rows[i].lineNum > 0) break
    }
    return -1
})
const dockedActivity = computed(() => sessionRows.value[dockedActivityIndex.value])
const visualItems = computed(() => {
    const index = dockedActivityIndex.value
    if (index < 0) return sessionRows.value
    const rows = sessionRows.value.slice()
    rows.splice(index, 1)
    return rows
})
const activityRef = ref(null)

// Why the history cannot be shown at all (Codex rollout gone from disk, or
// refused by Codex's own rollout migration). Takes precedence over the
// "being prepared" state: the metadata stays stale on purpose. A subagent
// follows its parent. Such a session is read nowhere and written nowhere: no
// items load, and the composer gives way to a banner.
const unavailableReason = computed(() =>
    getSessionUnavailableReason(id => store.getSession(id), props.sessionId, props.parentSessionId))

// Check if session computation is pending
const isComputePending = computed(() => {
    const sess = store.getSession(props.sessionId)
    return sess && sess.compute_version_up_to_date === false && !unavailableReason.value
})
const eventHistory = useSessionEventHistory({ store,
    sessionId: computed(() => props.sessionId),
    eligible: computed(() => !!session.value && !session.value.draft && !session.value.hidden
        && !unavailableReason.value && !isLaunchedEphemeral(session.value)),
    active: computed(() => props.viewActive && sessionActive.value),
})
const eventHistoryPending = computed(() => ['loading', 'recovering'].includes(eventHistory.state.value?.status))
const eventContext = shallowReactive({ sessions: {}, labelsFor: createLabelsFor(getProviderHelpers),
    projectName: id => store.getProject(id) ? store.getProjectDisplayName(id) : null,
    isSubagent: id => store.getSession(id)?.type === 'subagent' })
watch(() => eventHistory.state.value?.snapshot?.sessions, sessions => { eventContext.sessions = sessions || {} }, { immediate: true })

const computePendingHintPhase = ref(null)
const computePendingHint = createComputePendingHint({
    setPhase: phase => { computePendingHintPhase.value = phase },
})

// Error state
const hasError = computed(() => store.didSessionItemsFailToLoad(props.sessionId))

// Process state for this session (starting, assistant_turn, user_turn, dead)
const processState = computed(() => store.getProcessState(props.sessionId))
const hasLiveProcess = computed(() => !!processState.value && processState.value.state !== PROCESS_STATE.DEAD)

// The working directory of a stopped main session, checked when the session is
// displayed. A directory that disappears later is reported by the send itself.
const projectDirectory = createProjectDirectoryStatus({
    request: apiFetch,
    onProjectUpdated: updated => store.updateProject(updated),
})

function checkProjectDirectory() {
    const current = session.value
    if (!current || props.parentSessionId || current.draft || isLaunchedEphemeral(current) || hasLiveProcess.value) {
        projectDirectory.clear()
        return
    }
    projectDirectory.check(props.projectId)
}

watch([() => props.sessionId, () => !!session.value], checkProjectDirectory, { immediate: true })
onActivated(checkProjectDirectory)

const directoryBannerStatus = computed(() => {
    const status = projectDirectory.status.value
    return status !== PROJECT_DIRECTORY_STATUS.OK && !hasLiveProcess.value && !props.parentSessionId ? status : null
})
const directoryRecreateError = computed(() => {
    const payload = projectDirectory.recreateError.value
    return payload ? resolveUiMessage(remoteUiMessage(payload, t('session.history.directoryRecreateFailed'))) : ''
})

// Pending requests for this session (tool approvals and/or ask-user questions).
// The CLI can run multiple concurrency-safe tools in parallel, each with its own
// permission ask, so this is a list ordered oldest-first.
const pendingRequests = computed(() => store.getPendingRequests(props.sessionId))

// The next request to show (oldest first — FIFO queue)
const pendingRequest = computed(() => pendingRequests.value[0] || null)

// Whether any pending request is active. On a main session the request and the
// composer share the footer, each independently collapsible; on a subagent the
// request stands alone (no composer).
const hasPendingRequest = computed(() => pendingRequests.value.length > 0)

// Whether the head pending request can be answered from the GUI. Hybrid
// sessions register real answerable requests (the hook polls a status file
// for the answer); a request degraded to `hybrid_terminal` lost its GUI
// channel (CLI-side hook timeout) and is only answerable inside the TUI —
// the terminal block's badge is its surface.
const hasAnswerablePendingRequest = computed(() =>
    hasPendingRequest.value && pendingRequest.value.request_type !== 'hybrid_terminal'
)
const composerSendingLock = computed(() => resolveSessionComposerLock({
    hasAnswerablePendingRequest: hasAnswerablePendingRequest.value,
    isComputePending: isComputePending.value,
}))

// The session's current goal (last entry of the /goal lifecycle history, null
// when none or when the user dismissed it) — drives the goal bar at the very
// top of the footer stack.
const currentGoal = computed(() => store.getSessionCurrentGoal(props.sessionId))

// ── Footer accordion ─────────────────────────────────────────────────────────
// At most one of the four footer panels is open: the message input, the hybrid
// terminal, the pending-request form, or the goal panel. ``openBlock`` is the
// single source of truth — opening one reduces the others. Collapsing the
// composer or the pending-request form reaches the all-minimized 'none' state
// (their minimize button opens nothing else); closing the terminal or the goal
// panel returns to the composer (they displaced it). Each panel is driven
// through emit-free imperative setters (expand/collapse, open/close,
// restore/minimize), so applying the state never loops back into a request.
const openBlock = ref('message-input') // 'message-input' | 'terminal' | 'pending' | 'goal' | 'none'

function applyOpenBlock() {
    const id = openBlock.value
    if (messageInputRef.value) id === 'message-input' ? messageInputRef.value.expand() : messageInputRef.value.collapse()
    if (hybridTerminalRef.value) id === 'terminal' ? hybridTerminalRef.value.open() : hybridTerminalRef.value.close()
    if (pendingFormRef.value) id === 'pending' ? pendingFormRef.value.restoreIfMinimized() : pendingFormRef.value.minimize()
    if (goalBlockRef.value) id === 'goal' ? goalBlockRef.value.open() : goalBlockRef.value.collapse()
}
watch(openBlock, () => nextTick(applyOpenBlock))

// The open goal panel vanishing under the accordion (dismissed — possibly from
// another tab — or superseded state hiding the bar entirely): return home to
// the composer, like the last pending request resolving. No focus steal.
watch(currentGoal, (goal) => {
    if (!goal && openBlock.value === 'goal') goToComposer()
})

// Move keyboard focus into a block's natural target: the composer textarea, the
// embedded terminal, the pending form's primary control, or the goal panel's
// scrollable body. Each child's
// requestFocus is order-independent (focuses now if shown, else once the
// accordion opens it), so this can fire right after flipping ``openBlock``.
function focusBlock(id) {
    if (id === 'message-input') messageInputRef.value?.requestFocus?.()
    else if (id === 'terminal') hybridTerminalRef.value?.requestFocus?.()
    else if (id === 'pending') pendingFormRef.value?.requestFocus?.()
    else if (id === 'goal') goalBlockRef.value?.requestFocus?.()
}

// Open a block (the accordion reduces the others). ``focus`` only when a caller
// wants the caret moved — never on a session switch or the initial mount.
function setOpenBlock(id, { focus = false } = {}) {
    openBlock.value = id
    if (focus) focusBlock(id)
}

// Returning home to the composer — closing the terminal, or the last pending
// request resolving. ``focus`` is controlled by the caller.
function goToComposer(focus = false) {
    setOpenBlock('message-input', { focus })
}

// The pending form's own minimize button — mirrors the composer's: minimize
// everything ('none') and open nothing else, so reducing the open block never
// pops another one up. Collapse it explicitly (not only via the openBlock
// transition) so it still works in the defensive case where ``openBlock`` is
// already 'none' — there setOpenBlock is a no-op, the watcher never fires, and
// applyOpenBlock would never call minimize(). Belt and braces on top of the
// mount-time accordion init (the immediate sessionId watch below).
function collapsePendingRequest() {
    pendingFormRef.value?.minimize()
    openBlock.value = 'none'
}

// A new pending request takes the slot (focus it); resolving the last one
// returns home to the composer and focuses it, ready for the next message —
// except on touch devices, where stealing focus pops the on-screen keyboard.
// `flush: 'post'` is required: the form mounts via `v-if` in the *same* flush,
// so a default 'pre' watcher would run before `pendingFormRef` is set and
// `focusBlock('pending')` would silently no-op (the form's `requestFocus` is
// the unconditional focuser that moves the caret onto `.auto-focused`, even
// out of the composer textarea). Focus only on the active session — a
// background split-view/KeepAlive instance opens the block but never grabs
// focus.
watch(() => pendingRequest.value?.request_id, (id, oldId) => {
    if (id && id !== oldId) setOpenBlock('pending', { focus: sessionActive.value })
    else if (!id && oldId && openBlock.value === 'pending') goToComposer(!settingsStore.isTouchDevice)
}, { flush: 'post' })

// Reset on session switch (this component is reused across sessions). Force a
// re-apply even when the value is unchanged, so the panels reset too.
// ``immediate`` so this also runs on the very first mount: a cold load directly
// onto a session that already has a pending request would otherwise leave
// ``openBlock`` stuck at its 'message-input' default — the accordion invariant
// is never established, applyOpenBlock never runs, and the pending form's
// minimize button (which relies on the openBlock transition) silently no-ops.
watch(() => props.sessionId, () => {
    openBlock.value = pendingRequest.value ? 'pending' : 'message-input'
    nextTick(applyOpenBlock)
}, { immediate: true })

// ── Footer motion (visual refresh step 7d) ───────────────────────────────────
// One controller for the footer blocks (composables/useFooterMotion.js): heights on open /
// collapse, enter / leave on mount / unmount, inset on maximize / restore. No motion while
// the session is inactive, nor from a session switch until the frame after the new
// session's blocks have mounted and reshaped (this component is reused across sessions).
// ``immediate`` arms the first mount too: the accordion init above reshapes the composer.
// The chat stays pinned at its distance from the bottom on a main session; a subagent's
// list never auto-scrolls, and anchor mode never follows the bottom (spec §B3: a viewport
// change never moves the view).
const gate = createSwitchGate()
watch(() => props.sessionId, () => gate.arm(), { immediate: true })
const { capturePin, footerEnter, footerLeave, vFooterEnter } = provideFooterMotion({
    enabled: computed(() => sessionActive.value && gate.open.value),
    pinEnabled: computed(() => !props.parentSessionId && !anchorMode.value),
    getScrollEl: getScrollerElement,
    isAtBottom: () => !!scrollerRef.value?.isAtBottom(),
})
// A block mounts or unmounts (or the hybrid notice appears): read the chat's gap to the
// bottom before the DOM changes (the enter / leave motion pins it).
watch(
    [
        hasAnswerablePendingRequest,
        () => !!currentGoal.value,
        () => isHybridSession.value && !props.parentSessionId && settingsStore.isClaudeHybridEnabled,
        () => isHybridSession.value && !props.parentSessionId && !settingsStore.isClaudeHybridEnabled,
    ],
    () => capturePin(),
    { flush: 'pre' },
)

// External footer-panel navigation (global Alt+Shift+{PageDown/PageUp/T}
// shortcuts and the matching command-palette actions, routed through
// ``gotoChatFooterPanel``). Window events so they reach whichever main session
// is active — guarded to it (not a backgrounded KeepAlive instance, not a
// subagent). Each is a no-op when its target panel can't be shown.
//
// Focus rule: open the panel (reducing the others) and focus it — but ONLY when
// focus isn't already inside it. That honors the shortcuts' "go to X if not
// already there" (already open + focused → nothing happens, no caret jump in the
// composer), keeps focus when arriving from another panel, and still focuses for
// the command-palette actions (the palette has stolen focus by the time they run).
function focusIsInside(selector) {
    return !!document.activeElement?.closest?.(selector)
}
function gotoMessageInput() {
    if (!sessionActive.value || props.parentSessionId) return
    setOpenBlock('message-input', { focus: !focusIsInside('.message-input') })
}
function gotoPendingRequest() {
    if (!sessionActive.value || props.parentSessionId) return
    if (hasAnswerablePendingRequest.value) {
        setOpenBlock('pending', { focus: !focusIsInside('.pending-request-form') })
        return
    }
    // No pending request: Page Up from the message input on a hybrid session
    // opens the CLI terminal instead (its "up" neighbour). The command-palette
    // "Focus Pending Request" never reaches here — its when-guard requires a
    // pending request.
    if (openBlock.value === 'message-input' && isHybridSession.value) {
        setOpenBlock('terminal', { focus: !focusIsInside('.hybrid-terminal-block') })
    }
}
function gotoTerminal() {
    if (!sessionActive.value || props.parentSessionId) return
    if (!isHybridSession.value) return
    setOpenBlock('terminal', { focus: !focusIsInside('.hybrid-terminal-block') })
}
// Alt+Shift+T is double-acting: open the terminal when it isn't the open panel,
// or swap back to the message input when it already is. (The command-palette
// "Open Claude CLI Terminal" stays open-only, via gotoTerminal above.)
function toggleTerminal() {
    if (!sessionActive.value || props.parentSessionId) return
    if (!isHybridSession.value) return
    if (openBlock.value === 'terminal') {
        setOpenBlock('message-input', { focus: !focusIsInside('.message-input') })
    } else {
        setOpenBlock('terminal', { focus: !focusIsInside('.hybrid-terminal-block') })
    }
}
// Alt+Shift+H / "Toggle Hybrid Mode": trigger the composer's hybrid button as if
// clicked (enable / disable a draft, stage / un-stage an SDK session, or open the
// confirm dialog). The composer's own method gates feasibility (Claude only, not
// a committed-permanent session).
function toggleHybrid() {
    if (!sessionActive.value || props.parentSessionId) return
    messageInputRef.value?.hybridToggle?.()
}

/**
 * Whether the VirtualScroller should be visible.
 * Uses v-show (not v-if) to keep the component alive across KeepAlive cycles,
 * preserving the composable's height cache and scroll state.
 *
 * The scroller is shown when:
 * - Not in compute pending state
 * - No loading error
 * - Not currently loading
 * - There are items to display
 */
const showVirtualScroller = computed(() => {
    return !unavailableReason.value && !isComputePending.value && !hasError.value && !isLoading.value && (sessionRows.value.length > 0)
})

// The skeleton covers the load and the initial positioning (one instance per reveal
// phase), never with a callout, the error panel or an empty session.
const showSkeleton = computed(() => reveal.hidden.value && !unavailableReason.value && !isComputePending.value
    && !hasError.value && (isLoading.value || sessionRows.value.length > 0))

// A load still running after this long gets a notice over the skeleton: the network is slow or the
// session is big, not stuck. The load itself only fails when the connection stalls (see the store).
const SLOW_LOAD_NOTICE_DELAY_MS = 8000
const isLoadSlow = ref(false)
let slowLoadTimer = null
watch(isLoading, (loading) => {
    clearTimeout(slowLoadTimer)
    isLoadSlow.value = false
    if (loading) slowLoadTimer = setTimeout(() => { isLoadSlow.value = true }, SLOW_LOAD_NOTICE_DELAY_MS)
}, { immediate: true })
onBeforeUnmount(() => clearTimeout(slowLoadTimer))
// =============================================================================
// Live chat entrances (visual refresh step 5a)
// =============================================================================

// A row that arrives live enters (composables/useChatEntrance.js); nothing else plays
// it. Only while the chat is on screen and revealed.
provide(STREAMING_VIEW_CONTEXT, computed(() => props.viewActive && sessionActive.value &&
    !isLoading.value && !reveal.hidden.value && showVirtualScroller.value))

// Markdown must render before the initial reveal can measure its content.
provide(MARKDOWN_RENDER_VIEW_CONTEXT, computed(() => props.viewActive && sessionActive.value &&
    !isLoading.value && showVirtualScroller.value))

const isRevealed = () => sessionActive.value && !isLoading.value && !reveal.hidden.value && showVirtualScroller.value
const entrance = useChatEntrance({ items: visualItems, getKey: item => item.lineNum, isRevealed })

// Opening or closing a group of hidden elements (visual refresh retouches): the rows it adds enter, the
// rows it removes fold out (kept in the scroller's list for the length of the exit), and the head's own
// item enters or folds out. `displayItems` is the visual items plus those exiting rows.
const groupReveal = useGroupReveal({ items: visualItems, getKey: item => item.lineNum, isMember: item => !isSessionEvent(item) })
const exits = useListExit({
    items: visualItems,
    getKey: item => item.lineNum,
    isEligible: item => !isSessionEvent(item) && groupReveal.isCollapsing(),
    scopeKey: () => props.sessionId,
    getVisibleRange: () => scrollerRef.value?.getVisibleRange() ?? null,
    getHeight: lineNum => scrollerRef.value?.getItemHeight(lineNum) ?? 0,
})
const { displayItems } = exits
let streamSwapSavedScrollTop = null  // pre-swap scrollTop while a restore is in flight
const assistantTextFollow = useAssistantTextFollow({
    anchor: sendAnchor.anchor,
    sessionId: toRef(props, 'sessionId'),
    enabled: anchorMode,
    ephemeral: isEphemeral,
    active: computed(() => props.viewActive && sessionActive.value),
    viewReady: () => !reveal.hidden.value && showVirtualScroller.value
        && !scrollerRef.value?.suspended && streamSwapSavedScrollTop === null && !keyboardScroll.isRestoring(),
    rows: visualItems,
    transcriptRows: sessionRows,
    sourceRows: items,
    scrollerRef,
    anchorIsReady: () => sendAnchor.isApplied() && !sendAnchor.isApplying(),
    getActivityHeight: () => activityRef.value?.offsetHeight ?? 0,
    onTextPlaced: sendAnchor.rememberAssistantPosition,
})

// Event structural scroll transaction.
let pendingEventScroll = null
watch(displayItems, (next, previous) => {
    if (anchorMode.value) return
    if (!eventStructureChanged(previous, next) || pendingEventScroll) return
    const scroller = scrollerRef.value
    if (!scroller || !sessionActive.value || !props.viewActive || unref(scroller.suspended)
        || scroller.getScrollState()?.clientHeight === 0) return
    const transaction = { scroller, sessionId: props.sessionId,
        snapshot: captureEventScroll({ scroller, rows: previous, intent: scrollIntent }) }
    pendingEventScroll = transaction
    nextTick(() => {
        if (pendingEventScroll !== transaction) return
        pendingEventScroll = null
        if (scrollerRef.value !== scroller || props.sessionId !== transaction.sessionId
            || !sessionActive.value || !props.viewActive || unref(scroller.suspended)
            || scroller.getScrollState()?.clientHeight === 0) return
        const decision = planEventScrollRestore({ snapshot: transaction.snapshot, rows: displayItems.value,
            positions: scroller.positions, intent: scrollIntent, revision: scroller.getScrollRevision() })
        if (decision.action === 'anchor') scroller.scrollToAnchor(decision.anchor)
        else if (decision.action === 'bottom') scrollToBottomUntilStable()
    })
}, { flush: 'pre' })
// End event structural scroll transaction.

/** Same row keys in the same order: a recompute that moved nothing. */
function sameRowKeys(previous, next) {
    if (!previous || previous.length !== next.length) return false
    for (let index = 0; index < next.length; index += 1) {
        if (previous[index].lineNum !== next[index].lineNum) return false
    }
    return true
}

// Anchor mode: any rows change (events included, the transaction above stands aside) keeps
// the view still: the sent bubble at the midpoint while the anchor owns the scroll, else the
// rows on screen (useSendAnchor captureRows / restoreRows, spec §B3).
watch(displayItems, (next, previous) => {
    if (!anchorMode.value || sameRowKeys(previous, next)) return
    const scroller = scrollerRef.value
    if (!scroller || !sessionActive.value || !props.viewActive || unref(scroller.suspended)
        || scroller.getScrollState()?.clientHeight === 0) return
    const snapshot = sendAnchor.captureRows(previous)
    if (!snapshot) return
    const sessionId = props.sessionId
    nextTick(() => {
        if (scrollerRef.value !== scroller || props.sessionId !== sessionId) return
        sendAnchor.restoreRows(snapshot, displayItems.value)
    })
}, { flush: 'pre' })

// Anchor mode: a send anchors (spec §B2), even when the user scrolled up in the history.
// Nothing follows the bottom any more; placeAtBottomOrAnchor handles a hidden panel and a
// missing row.
watch(() => sendAnchor.anchor.value?.seq, async (seq, previousSeq) => {
    if (seq === undefined || seq === previousSeq) return
    stopBottomFollowOperations()
    await placeAtBottomOrAnchor()
})

// Row wrapper classes: the motion classes, plus what the row and the next rendered row
// render (chatRowClasses.js; the options mirror the slot template below).
const chatRowOptions = { events: true, headShown: item => item.isExpanded || groupReveal.isHeadLeaving(item.lineNum) }
const rowClass = (item, neighbors) => [exits.exitClass(item) ?? groupReveal.itemClass(item) ?? entrance.itemClass(item),
    chatRowClasses(item, neighbors, chatRowOptions)]
const rowStyle = item => exits.exitStyle(item) ?? groupReveal.itemStyle(item) ?? entrance.itemStyle(item)

// Store actions feeding the entrances. Separate from the stream-swap listener below
// (that one returns early at the bottom or when inactive). Pinia binds these
// subscriptions to the component: they are removed on unmount.
//
// Actions that recompute this list for a view change (display mode, debug override,
// timestamps, group or detail-block toggle) or a reconnect: the next update is not
// arrival. `setActiveProcesses` also counts when this session's turn started or ended
// during the disconnect: its working/starting row appears or goes at the next recompute.
const VIEW_CHANGE_ACTIONS = new Set([
    'toggleExpandedGroup', 'toggleEventSegment', 'toggleBlockDetailedMode', 'ensureBlockDetailed', 'toggleSessionDebug',
])
const GLOBAL_VIEW_CHANGE_ACTIONS = new Set(['recomputeAllVisualItems', 'setActiveProcesses'])

// Set while a reconnect marks the new tail lines live: they are a catch-up, not arrival.
let suppressLive = false

store.$onAction(({ name, args, after, onError }) => {
    if (name === 'markNewTailItemsLive') {
        if (args[0] !== props.sessionId) return
        suppressLive = true
        after(() => { suppressLive = false })
        onError(() => { suppressLive = false })
        return
    }
    if (name === 'markItemsLive') {
        if (args[0] === props.sessionId && !suppressLive) entrance.noteLive(args[1])
        return
    }
    if (name === '_retireStreamingBlocks') {
        if (args[0] === props.sessionId) after(pairs => entrance.noteRetired(pairs))
        return
    }
    const perSession = VIEW_CHANGE_ACTIONS.has(name)
    if (!perSession && !GLOBAL_VIEW_CHANGE_ACTIONS.has(name)) return
    if (perSession && args[0] !== props.sessionId) return
    const sessionId = props.sessionId
    const listBefore = store.localState.sessionVisualItems[sessionId]
    const tracksTurn = name === 'setActiveProcesses'
    const inTurnBefore = tracksTurn ? isInTurnState(store.processStates[sessionId]?.state) : undefined
    after(() => {
        const change = shouldNoteViewChange({
            listBefore,
            listAfter: store.localState.sessionVisualItems[sessionId],
            inTurnBefore,
            inTurnAfter: tracksTurn ? isInTurnState(store.processStates[sessionId]?.state) : undefined,
        })
        if (change) entrance.noteViewChange()
    })
})

// Timer for temporary indicator display (user_turn, dead)
let temporaryIndicatorTimer = null
const showTemporaryIndicator = ref(false)

// Computed: should we show the bottom process indicator?
// - Always show for starting/assistant_turn
// - Show for user_turn/dead only for TEMPORARY_INDICATOR_DURATION seconds
const shouldShowProcessIndicator = computed(() => {
    if (!processState.value) return false
    const state = processState.value.state
    if (state === 'starting' || state === 'assistant_turn') return true
    if ((state === 'user_turn' || state === 'dead') && showTemporaryIndicator.value) return true
    return false
})

// Watch process state changes to manage temporary indicator
// Only show user_turn/dead when the state actually CHANGES (not on initial mount)
// Guarded: skip timer creation when inactive (KeepAlive deactivated)
watch(() => processState.value?.state, (state, oldState) => {
    // Clear any existing timer
    if (temporaryIndicatorTimer) {
        clearTimeout(temporaryIndicatorTimer)
        temporaryIndicatorTimer = null
    }

    if (!state) {
        showTemporaryIndicator.value = false
        return
    }

    // Skip timer creation when inactive (DOM is detached)
    if (!sessionActive.value) return

    if (state === 'user_turn' || state === 'dead') {
        // Only show if state actually changed (not on initial mount when already in this state)
        if (oldState && oldState !== state) {
            showTemporaryIndicator.value = true
            temporaryIndicatorTimer = setTimeout(() => {
                showTemporaryIndicator.value = false
                temporaryIndicatorTimer = null
            }, TEMPORARY_INDICATOR_DURATION)
        } else {
            // Initial mount or same state - don't show temporary indicator
            showTemporaryIndicator.value = false
        }
    } else {
        showTemporaryIndicator.value = false
    }
}, { immediate: true })

// Cleanup timers when deactivated (KeepAlive moves DOM to detached storage)
onDeactivated(() => {
    if (temporaryIndicatorTimer) {
        clearTimeout(temporaryIndicatorTimer)
        temporaryIndicatorTimer = null
    }
    // End a stability wait in flight (clearing its timers) instead of leaving it
    // pending: the scroll then ends, and with it any reveal flow awaiting it.
    // scrollToEdgeUntilStable skips its final jump while inactive.
    resolveStability()

    // Entrances in flight end here; while inactive, arriving rows only update the baseline.
    entrance.clear()

    pendingEventScroll = null
    scrollIntentAtDeactivation = scrollIntent
    // Rows kept back while another tab of the session was on screen arrived before this:
    // take them in before counting them (see "Deferred rows").
    takeInOffScreenRows()
    // Capture state for reactivation: track item count and scroll position
    itemCountAtDeactivation = visualItems.value?.length ?? null
    const scroller = scrollerRef.value
    wasNearBottomAtDeactivation = scroller ? followsBottom() && scroller.isAtBottom() : false

    // Save scroll anchor as safety net for restoration after reactivation
    savedScrollAnchor = scroller ? scroller.getScrollAnchor() : null

    // Clear pending scroll — KeepAlive deactivation takes over via handlePostResume
    pendingScrollToBottom = null

    // If the initial scroll was deferred (scroller hidden on first load), reset the flag
    // so the scroller isn't left permanently invisible after reactivation.
    isInitialScrolling.value = false
})

// On reactivation: handle scroll restoration after KeepAlive reattaches the DOM.
//
// The VirtualScroller composable handles anchor-based scroll restoration internally
// via suspend/resume. If the container is hidden (e.g., inactive wa-tab-panel),
// resume is deferred until the container becomes visible.
//
// SessionItemsList adds one override on top: if items were added while inactive
// and the user was near bottom, scroll to bottom instead of restoring the anchor.
// This must also be deferred if the container is not yet visible.
onActivated(() => {
    // The route change usually brought the deferred rows in already (see "Deferred rows"
    // below); otherwise bring them in now, before handlePostResume counts them.
    if (store.flushDeferredVisualItems(props.sessionId)) adoptDeferredRows({ follow: false })
    handlePostResume()
    // Coming back to an already-loaded session: verify its items still cover
    // everything the server has. Broadcasts lost during a disconnect can leave
    // holes that neither the reconciliation nor the live gap-fill caught (e.g.
    // an unrelated broadcast refreshed the session's mtime during the
    // reconciliation window, hiding it from the changed-set). Cheap local
    // scan; only fetches when lines are actually missing.
    if (store.areSessionItemsFetched(props.sessionId)) {
        store.ensureSessionItemsCoverage(props.sessionId).catch(() => {})
    }
})

// Watch for deferred resume completion: when the scroller's suspended state
// transitions from true to false, the actual resume just happened (possibly
// deferred because the container was hidden). Apply any post-resume overrides.
watch(
    () => unref(scrollerRef.value?.suspended),
    (newVal, oldVal) => {
        if (oldVal === true && newVal === false) {
            nextTick(() => handlePostResume())
        }
    },
)

/**
 * Apply post-resume logic: scroll to bottom if items were added while inactive
 * and the user was near bottom. Only acts if the scroller is not suspended
 * (i.e., the composable has completed its resume and the container is visible).
 */
function handlePostResume() {
    const scroller = scrollerRef.value
    if (!scroller || unref(scroller.suspended)) return

    sendAnchor.onResume()

    if (
        followsBottom()
        && itemCountAtDeactivation !== null
        && visualItems.value?.length > itemCountAtDeactivation
        && wasNearBottomAtDeactivation
        && scrollIntentAtDeactivation === scrollIntent
    ) {
        scrollToBottomUntilStable()
    }

    // A send made while this list was KeepAlive-inactive (onDeactivated cleared
    // pendingScrollToBottom): apply its anchor now. Not while an apply runs: the
    // became-visible path may own it already.
    if (anchorMode.value && !sendAnchor.isApplying() && sendAnchor.anchor.value && !sendAnchor.isApplied()) {
        placeAtBottomOrAnchor()
    }

    // Clear saved state now that we've handled reactivation
    itemCountAtDeactivation = null
    scrollIntentAtDeactivation = null
    wasNearBottomAtDeactivation = false
    savedScrollAnchor = null
}

/**
 * Handle VirtualScroller becoming visible after being hidden (e.g., switching
 * from Files/Git tab to Chat tab when the session was loaded while Chat was hidden).
 *
 * Executes any deferred placement (at the bottom, or on the send anchor) that couldn't
 * run while the scroller container had 0 height.
 */
function onScrollerBecameVisible() {
    if (pendingScrollToBottom) {
        const options = pendingScrollToBottom
        pendingScrollToBottom = null
        // The skeleton was in a hidden tab: its clock starts now. (Not `reveal.hidden`:
        // this event also fires on a normal first load while the flow still runs. Not
        // `options.isInitial`: a later watcher run can overwrite it while still hidden.)
        if (isInitialScrolling.value) reveal.restartClock()
        placeAtBottomOrAnchor(options)
    }
}

// ── Deferred rows ────────────────────────────────────────────────────────────
// The store defers the rows of a session a list showed and none shows now, and of every
// such session while the page is hidden (stores/data.js registerVisualItemsView). This
// list shows its session while it is on screen and KeepAlive-active, and takes in the
// rows it missed when it shows again: they arrived while it was off screen, so they do
// not enter, and a list shown again does not follow them to the bottom (handlePostResume
// decides on a reactivation). The page showing again is different: a visible list
// followed its rows while the page was hidden.
const keptActive = ref(true)
onActivated(() => { keptActive.value = true })
onDeactivated(() => { keptActive.value = false })
// The rows a catch-up brought in, which the length watcher below must not follow. (A row
// that arrived just before the list showed again loses its entrance too.)
let deferredRows = null
function adoptDeferredRows({ follow }) {
    entrance.resetBaseline()
    deferredRows = follow ? null : visualItems.value
}
const visualItemsView = { onDeferredRecompute: () => adoptDeferredRows({ follow: true }) }
let shownSessionId = null
watch([() => props.sessionId, () => props.viewActive && sessionActive.value && keptActive.value], ([id, shown]) => {
    if (shownSessionId !== null && (!shown || shownSessionId !== id)) {
        store.unregisterVisualItemsView(shownSessionId, visualItemsView)
        shownSessionId = null
    }
    if (shown && shownSessionId === null) {
        shownSessionId = id
        if (store.registerVisualItemsView(id, visualItemsView)) adoptDeferredRows({ follow: false })
    }
}, { immediate: true, flush: 'sync' })
onBeforeUnmount(() => {
    if (shownSessionId !== null) store.unregisterVisualItemsView(shownSessionId, visualItemsView)
})
// On leaving. A list off screen behind another tab of its session let its rows wait, where
// a list never deferred had them before KeepAlive cached it: the deactivation counts them,
// and handlePostResume compares on return. (Its container is hidden, so its scroller
// suspended long before, with the rows of then, in both cases.) A list on screen behind a
// hidden page keeps them waiting: a list never deferred followed them to the bottom, and on
// return handlePostResume, counting them as new, does the same.
function takeInOffScreenRows() {
    if (!props.viewActive && store.flushDeferredVisualItems(props.sessionId)) adoptDeferredRows({ follow: false })
}
// KeepAlive reactivates a cached list when the route comes back to its session view, then
// runs the scroller's resume and handlePostResume, and only then marks the view active.
// Catch up on the route change instead: the list renders the rows before all of that and
// while still inactive (no entrance, no follow), as when the rows were never deferred.
const route = useRoute()
watch(() => route?.params.sessionId === (props.parentSessionId ?? props.sessionId), targeted => {
    if (targeted && !keptActive.value) store.flushDeferredVisualItems(props.sessionId)
}, { flush: 'sync' })

// Build base URL for API calls (handles subagent case)
const apiBaseUrl = computed(() => {
    if (props.parentSessionId) {
        return `/api/projects/${props.projectId}/sessions/${props.parentSessionId}/subagent/${props.sessionId}`
    }
    return `/api/projects/${props.projectId}/sessions/${props.sessionId}`
})

/**
 * Load subagent session details from API and add to store.
 * Called when opening a subagent tab if the session is not already in the store.
 * This handles the case of direct URL access before WebSocket has delivered the session.
 */
async function loadSubagentSession() {
    try {
        const url = `${apiBaseUrl.value}/`
        const requestStartedAt = performance.now()
        const response = await apiFetch(url)
        if (!response.ok) {
            console.error('Failed to load subagent session:', response.status)
            return null
        }
        const sessionData = await response.json()
        // An HTTP row: a statistics payload applied during the request keeps its costs.
        store.updateSessionFromServer(sessionData, { requestStartedAt })
        return sessionData
    } catch (error) {
        console.error('Failed to load subagent session:', error)
        return null
    }
}

/**
 * Load session data: metadata (all items) + initial content (last N items).
 * Fetches both in parallel for faster loading.
 *
 * We only load the last N items initially since sessions open at the bottom.
 * Items at the top will be lazy-loaded when the user scrolls up.
 */
async function loadSessionData(lastLine, options) {
    return store.loadSessionHistory(props.projectId, props.sessionId, lastLine, props.parentSessionId, options)
}

// A server snapshot can promote a draft while preserving the session object.
// One watcher owns promotion, compute readiness, and the arrival of the first
// lines. Watching whether lines exist avoids waking it for every later append.
watch([() => props.sessionId, session, () => session.value?.draft, () => session.value?.compute_version_up_to_date,
    () => (session.value?.last_line || 0) > 0, unavailableReason],
    async ([newSessionId, newSession, , ready], [oldSessionId, , , oldReady] = []) => {
    if (!newSessionId) return
    const sessionChanged = newSessionId !== oldSessionId

    // If session is not in store and this is a subagent, load it first
    // (handles direct URL access before WebSocket delivers the session)
    if (!newSession && props.parentSessionId) {
        const loadedSession = await loadSubagentSession()
        if (!loadedSession) return
        // The watch will re-trigger with the loaded session
        return
    }

    if (!newSession) return

    // A subagent tab opens: read its row once if a reconnect marked it stale
    // (store.markSubagentRowsAfterReconnect). Before the compute gate: a tab
    // "being prepared" needs the fresh row to leave that state.
    if (sessionChanged && props.parentSessionId) store.readStaleSubagentRow(newSessionId)

    // Don't load data for draft sessions (they have no items yet)
    if (newSession.draft || isLaunchedEphemeral(newSession)) {
        return
    }

    // Don't load if computation is pending
    if (newSession.compute_version_up_to_date === false) {
        return
    }

    // Nothing reads a session whose history is unavailable (the backend refuses too)
    if (unavailableReason.value) return

    const lastLine = newSession.last_line
    if (!lastLine) return

    // Only initialize and load if not already done
    const isFirstLoad = !store.areSessionItemsFetched(newSessionId)

    // An already-loaded session finishing a recompute needs fresh metadata.
    // Initial readiness uses the first-load path, including its tool states.
    if (!isFirstLoad && !sessionChanged && ready === true && oldReady !== true) {
        await onComputeCompleted()
        return
    }

    // A first load is a reveal flow: the chat stays hidden (skeleton after 300ms) until
    // the load, the tool states and the initial scroll are all done.
    const release = isFirstLoad ? beginRevealFlow() : null
    try {
        if (isFirstLoad) {
            await loadSessionData(lastLine)

            // Fetch tool states first (the /subagents/ snapshot itself carries the
            // agent run state; the order of the two fetches stays as-is)
            await store.fetchToolStates(props.projectId, newSessionId)

            // For parent sessions, fetch all subagent states.
            // Populates the agent link cache (tool_use_id → agent_id) for View Agent buttons,
            // and creates synthetic process states for agents still running.
            if (!props.parentSessionId) {
                store.fetchSubagentsState(props.projectId, newSessionId)
                // Workflow tool-links (View Workflow buttons). Only sessions that
                // actually ran a local workflow carry them, so gate on has_workflows
                // to skip the derive scan everywhere else.
                if (store.getSession(newSessionId)?.has_workflows) {
                    store.fetchWorkflowLinks(props.projectId, newSessionId)
                }
            }
        } else if (sessionChanged) {
            // Navigating (back) to an already-loaded session: verify its items
            // still cover everything the server has — see the same call in
            // onActivated. Gated on sessionChanged because this watch also fires
            // on every mutation of the session object (each session_updated),
            // where a coverage scan would race the in-flight items_added stream.
            store.ensureSessionItemsCoverage(newSessionId).catch(() => {})
        }

        // Skip DOM-manipulating scroll when inactive (KeepAlive deactivated)
        if (!sessionActive.value) return

        // Subagent tabs open at the top — skip scroll-to-bottom
        if (props.parentSessionId) return

        // A session-object replacement (same id, items already loaded — e.g. the
        // reconciliation's loadSessions after a WebSocket reconnect) is not an
        // opening: follow the bottom only when the user was already there, exactly
        // like live-arriving items. Only a real opening scrolls unconditionally.
        // Anchor mode never follows the bottom.
        if (!isFirstLoad && !sessionChanged) {
            const scroller = scrollerRef.value
            if (!scroller) return
            if (!followsBottom() || (!isAutoScrollingToBottom.value && !scroller.isAtBottom())) return
        }

        // Scroll to end of session (with retry until stable)
        // Mark as initial scroll to hide scroller until positioned (only on first load)
        // When returning to an already-loaded session, items are already sized so no resize events will fire
        await nextTick()

        // Check if the scroller container is visible (chat tab panel is active).
        // When navigating directly to a non-chat tab (e.g., /files), the chat panel
        // has display:none and scrollToBottom has no effect. In that case, defer the
        // scroll until the chat tab becomes visible (handled by onScrollerBecameVisible).
        // The flow then ends: isInitialScrolling keeps the chat hidden until the tab shows.
        const scroller = scrollerRef.value
        const scrollState = scroller?.getScrollState()
        if (scrollState && scrollState.clientHeight === 0) {
            pendingScrollToBottom = { isInitial: isFirstLoad }
            if (isFirstLoad) {
                isInitialScrolling.value = true
            }
        } else {
            pendingScrollToBottom = null
            // Awaited: the reveal flow covers the whole scroll. A live send anchor beats the
            // bottom (spec §B2: the Claude draft promotion takes this path).
            await placeAtBottomOrAnchor({ isInitial: isFirstLoad })
        }
    } finally {
        release?.()
    }
}, { immediate: true })

// Retry loading session data after error
// Minimum time the Retry button shows its spinner: a failure that comes back at once must stay visible.
const RETRY_MIN_FEEDBACK_MS = 600
const isRetrying = ref(false)

async function handleRetry() {
    if (!session.value || isRetrying.value) return

    const lastLine = session.value.last_line
    if (!lastLine) return

    const sId = props.sessionId

    // Reset fetched state to allow reload
    if (store.localState.sessions[sId]) {
        store.localState.sessions[sId].itemsFetched = false
    }
    // Clear existing items
    delete store.sessionItems[sId]
    delete store.localState.sessionVisualItems[sId]

    const release = beginRevealFlow()
    isRetrying.value = true
    try {
        // Forced: a retry always starts a fresh load, even over a stalled one.
        await Promise.all([
            loadSessionData(lastLine, { force: true }),
            new Promise(resolve => setTimeout(resolve, RETRY_MIN_FEEDBACK_MS)),
        ])
        isRetrying.value = false

        // The error panel stayed on screen during the retry's load: the skeleton
        // starts counting only now.
        if (!hasError.value) reveal.restartClock()

        // Subagent tabs open at the top — skip scroll-to-bottom
        if (props.parentSessionId) return

        // Scroll to bottom (or to a live send anchor) after successful load
        // Mark as initial scroll to hide scroller until positioned
        await nextTick()
        await placeAtBottomOrAnchor({ isInitial: true })
    } finally {
        isRetrying.value = false
        release()
    }
}

/**
 * Called when session becomes ready (compute completed).
 * Triggered by watching compute_version_up_to_date transition.
 */
async function onComputeCompleted() {
    if (!session.value) return

    const lastLine = session.value.last_line
    if (!lastLine) return

    const release = beginRevealFlow()
    try {
        await loadSessionData(lastLine)

        // Skip DOM-manipulating scroll when inactive (KeepAlive deactivated)
        if (!sessionActive.value) return

        // Subagent tabs open at the top — skip scroll-to-bottom
        if (props.parentSessionId) return

        // Mark as initial scroll to hide scroller until positioned. A live send anchor
        // beats the bottom (spec §B2).
        await nextTick()
        await placeAtBottomOrAnchor({ isInitial: true })
    } finally {
        release()
    }
}

watch(
    [() => props.sessionId, isComputePending],
    ([, pending]) => computePendingHint.update(pending),
    { immediate: true },
)

/**
 * Watch for new items being added to the session.
 * Auto-scrolls to bottom if user was near bottom (or already auto-scrolling).
 *
 * Uses a pre-flush watcher to capture "wasNearBottom" state BEFORE Vue updates the DOM,
 * then scrolls after the DOM update if needed.
 */
watch(
    () => visualItems.value?.length,
    async (newLength, oldLength) => {
        // Rows a list shown again takes in did not arrive now (see "Deferred rows").
        const adopted = deferredRows
        deferredRows = null
        if (visualItems.value === adopted) return
        // The displayItems transaction owns event-related structure changes.
        if (visualItems.value.some(isSessionEvent) || displayItems.value.some(isSessionEvent)) return
        // Only handle additions (not initial load or removals)
        if (!newLength || !oldLength || newLength <= oldLength) return

        // Skip DOM-manipulating scroll when inactive (KeepAlive deactivated).
        // The reactivation handler will check if items were added and scroll if needed.
        if (!sessionActive.value) return

        const scroller = scrollerRef.value
        if (!scroller) return

        // Check if we should auto-scroll (never in anchor mode):
        // 1. We're currently in the middle of an auto-scroll operation, OR
        // 2. User was near the bottom before the new items arrived
        const shouldAutoScroll = followsBottom() && (isAutoScrollingToBottom.value || scroller.isAtBottom())

        if (shouldAutoScroll) {
            // Wait for Vue to render the new items
            await nextTick()
            scrollToBottomUntilStable()
        }
    }
)

/**
 * Preserve the scroll position across the streaming-to-real item swap.
 *
 * When a streamed block is retired (_retireStreamingBlocks), the synthetic item
 * (negative lineNum) is replaced by the real JSONL item (positive lineNum). The
 * scroller does not know the real item's height for a few frames -- and the
 * real item then re-renders its markdown asynchronously -- so scrollHeight
 * collapses and the browser clamps scrollTop, dumping a reader of the streamed
 * text at the bottom, where the at-bottom machinery then pins them. The content
 * is identical, so the position is fully recoverable:
 *
 *   1. capture scrollTop synchronously BEFORE the swap ($onAction runs before
 *      the action body);
 *   2. wait until the position is REACHABLE again -- scrollHeight recovered
 *      enough that the write would not be clamped. A height-stability debounce
 *      is the wrong signal here: it can fire while the item still renders
 *      empty, and never fire while another block keeps streaming;
 *   3. write it back, then hold it for a few frames: the clamp may have flipped
 *      the at-bottom flag on, and until the sentinel observer reports back, any
 *      DOM growth natively re-pins the view to the bottom.
 *
 * Any manual scroll gesture aborts the restore: the user's move is a newer
 * intent than the saved position.
 *
 * The restore alone proved insufficient: within the clamped window, unrelated
 * watchers (session_updated, new items) read the phantom at-bottom state and
 * legitimately scroll to the bottom on their own. The height floor applied in
 * the after() hook is therefore the primary defense -- it prevents the dip
 * (and thus the phantom state) from ever existing; the capture/restore below
 * remains as a safety net.
 */
let streamSwapSeq = 0                // only the latest swap performs the restore

// Manual-scroll gestures that abort a pending restore.
const STREAM_SWAP_USER_EVENTS = ['wheel', 'touchstart', 'mousedown', 'keydown']

// Upper bound on the reachability wait. Hit only when the final layout ends up
// genuinely shorter than the streamed one (e.g. a streamed-open thinking block
// re-rendering collapsed): restoring would land somewhere wrong -- give up.
const STREAM_SWAP_RESTORE_MAX_MS = 3000

// How many frames the restore re-asserts the position (see point 3 above).
const STREAM_SWAP_HOLD_FRAMES = 8

// Height floor bridging the swap: the real item inherits the streamed item's
// measured height (scroller cache seed + CSS min-height on the element) so
// scrollHeight never dips while its markdown re-renders. Cleared after a
// delay: kept forever it would block legitimate shrinks (e.g. the user
// collapsing a code block inside the item).
const streamSwapHeightFloors = reactive(new Map())  // realLineNum -> px
const STREAM_SWAP_FLOOR_MS = 3000
const streamSwapItemMinHeight = (item) => streamSwapHeightFloors.get(item.lineNum) ?? null

// Floors are keyed by lineNum within one session only.
watch(() => props.sessionId, () => streamSwapHeightFloors.clear())

store.$onAction(({ name, args, after }) => {
    if (name !== '_retireStreamingBlocks') return
    if (args[0] !== props.sessionId) return
    // Without streaming state the action is a no-op -- nothing will move.
    if (!store.localState.streamingBlocks[props.sessionId]) return
    if (!sessionActive.value) return
    const scroller = scrollerRef.value
    if (!scroller) return
    const state = scroller.getScrollState()
    if (!state || state.clientHeight === 0) return
    // At the bottom, native bottom-follow owns the scroll. In anchor mode the
    // text follow resumes after the replacement has restored the reading position.
    if (followsBottom() && scroller.isAtBottom()) return

    const seq = ++streamSwapSeq
    // A restore already in flight keeps its saved value: the current scrollTop
    // may already be clamped by a previous swap of the same turn.
    if (streamSwapSavedScrollTop === null) streamSwapSavedScrollTop = state.scrollTop
    const saved = streamSwapSavedScrollTop

    after(async (retiredPairs) => {
        // Primary defense, synchronous (before the caller's recomputeVisualItems
        // renders the swap): carry the streamed item's measured height onto the
        // real item, in the scroller's height cache (positions/spacers) AND as
        // a DOM min-height floor on the mounted element. With both in place,
        // scrollHeight never dips, the browser never clamps, and the at-bottom
        // machinery never mistakes the reader for being at the bottom.
        if (Array.isArray(retiredPairs)) {
            assistantTextFollow.onRowsRetired(retiredPairs)
            for (const { streamingLineNum, realLineNum } of retiredPairs) {
                const h = scroller.getItemHeight(streamingLineNum)
                if (!h || h <= MIN_ITEM_SIZE) continue
                scroller.seedItemHeight(realLineNum, h)
                streamSwapHeightFloors.set(realLineNum, h)
                setTimeout(() => streamSwapHeightFloors.delete(realLineNum), STREAM_SWAP_FLOOR_MS)
            }
        }

        const container = scroller.$el
        let userTookOver = false
        const markUserScroll = () => { userTookOver = true }
        for (const ev of STREAM_SWAP_USER_EVENTS) {
            container?.addEventListener(ev, markUserScroll, { passive: true })
        }
        const nextFrame = () => new Promise(requestAnimationFrame)
        try {
            // The caller (addSessionItems) runs recomputeVisualItems right after
            // this action returns; nextTick lets the DOM reflect the swap first.
            await nextTick()

            // Phase 1 -- wait until the saved position is reachable again.
            const deadline = performance.now() + STREAM_SWAP_RESTORE_MAX_MS
            while (true) {
                if (seq !== streamSwapSeq) return  // superseded: the newer swap restores
                if (userTookOver) {
                    streamSwapSavedScrollTop = null
                    return
                }
                const st = scroller.getScrollState()
                if (st.clientHeight > 0 && st.scrollHeight - st.clientHeight >= saved - 0.5) break
                if (performance.now() >= deadline) {
                    streamSwapSavedScrollTop = null
                    return
                }
                await nextFrame()
            }

            // Phase 2 -- write, then keep re-asserting for a few frames.
            // setScrollTop is a no-op when the position is already in place, so
            // the quiet frames cost nothing.
            for (let frame = 0; frame < STREAM_SWAP_HOLD_FRAMES; frame++) {
                if (seq !== streamSwapSeq) return
                if (userTookOver) break
                // Anchor mode: a list restore, not a user scroll since the anchor applied.
                if (anchorMode.value) sendAnchor.writeKeepingApplied(() => scroller.setScrollTop(saved))
                else scroller.setScrollTop(saved)
                await nextFrame()
            }
            streamSwapSavedScrollTop = null
        } finally {
            assistantTextFollow.onLayout()
            for (const ev of STREAM_SWAP_USER_EVENTS) {
                container?.removeEventListener(ev, markUserScroll)
            }
        }
    })
})

/**
 * Resolve the pending initial-scroll stability wait, if any, clearing both its debounce
 * and its absolute max-wait timers. Idempotent — safe to call from whichever timer fires first.
 */
function resolveStability() {
    if (stabilityTimeoutId) {
        clearTimeout(stabilityTimeoutId)
        stabilityTimeoutId = null
    }
    if (stabilityMaxWaitId) {
        clearTimeout(stabilityMaxWaitId)
        stabilityMaxWaitId = null
    }
    if (onStabilizedCallback) {
        const callback = onStabilizedCallback
        onStabilizedCallback = null
        callback()
    }
}

/**
 * Handle item resize events from VirtualScroller.
 * Used to detect when items have finished resizing for scroll stability detection.
 */
function onItemResized() {
    // Row height changes also move retained frames below the resized row.
    inlineContext.value?.runtime.geometry.schedule()
    assistantTextFollow.onLayout()
    // If we're waiting for stability, reset the debounce timer
    if (onStabilizedCallback) {
        // Clear existing timeout
        if (stabilityTimeoutId) {
            clearTimeout(stabilityTimeoutId)
        }

        // Set new timeout - if no more resizes happen within STABILITY_DEBOUNCE_MS,
        // we consider it stable
        stabilityTimeoutId = setTimeout(() => {
            resolveStability()
        }, STABILITY_DEBOUNCE_MS)
    }
}

/** A gesture owns the scroll immediately, including during the stability wait. */
function onUserScroll(event) {
    scrollIntent++
    assistantTextFollow.onGesture(event)
    stopBottomFollowOperations()
}

/** Cancel every edge scroll in flight, the bottom follow and a deferred placement. */
function stopBottomFollowOperations() {
    if (edgeScrollOperation) edgeScrollOperation.cancelled = true
    isAutoScrollingToBottom.value = false
    pendingScrollToBottom = null
    resolveStability()
}

/**
 * Scroll to bottom and wait until the scroll position stabilizes.
 *
 * Thin wrapper kept for the many automatic call sites (session open, live
 * items, KeepAlive resume, …) — see scrollToEdgeUntilStable.
 *
 * @param {Object} [options] - Options for the scroll operation
 * @param {boolean} [options.isInitial=false] - Whether this is the initial scroll after session load.
 */
function scrollToBottomUntilStable(options = {}) {
    return scrollToEdgeUntilStable('bottom', options)
}

/**
 * Place the view at the bottom, unless a live send anchor takes the placement (spec §B2:
 * a live anchor beats every placement at the bottom).
 *
 * - Being applied: the running apply places the view.
 * - Applied, then scrolled away by the user: the view stays where the user left it.
 * - Live: apply it. Hidden panel: defer it to onScrollerBecameVisible, keeping the anchor.
 *   Anchored row missing: end the anchor, then place at the bottom.
 * - No anchor: place at the bottom.
 *
 * @param {Object} [options] - Options for scrollToBottomUntilStable
 * @param {boolean} [options.isInitial=false] - A reveal flow: the chat stays hidden until placed.
 */
async function placeAtBottomOrAnchor(options = {}) {
    const anchor = sendAnchor.anchor.value
    if (anchor) {
        // An apply in flight owns the placement (and the reveal it ends).
        if (sendAnchor.isApplying()) return
        if (sendAnchor.isApplied() && sendAnchor.scrolledSinceApply()) {
            // End the reveal like scrollToEdgeUntilStable: unconditionally (see there).
            isInitialScrolling.value = false
            return
        }
        const result = await sendAnchor.apply()
        if (result === true) {
            isInitialScrolling.value = false
            // Text can arrive before a hidden chat applies its send anchor.
            assistantTextFollow.onLayout()
            return
        }
        if (result === 'hidden') {
            pendingScrollToBottom = { isInitial: !!options.isInitial }
            // Like the hidden first-load path: the list stays hidden until the anchor applies.
            if (options.isInitial) isInitialScrolling.value = true
            return
        }
        // 'missing'. A newer send replaced the anchor meanwhile: its own placement runs.
        const current = sendAnchor.anchor.value
        if (current && current.seq !== anchor.seq) return
        if (current) store.endSendAnchor(props.sessionId)
    }
    await scrollToBottomUntilStable(options)
}

/**
 * Scroll to one end of the transcript and wait until the position stabilizes.
 *
 * The first scroll brings the target edge into view, after which native browser
 * scroll anchoring takes over and holds it as items continue to resize
 * (CodeMirror, mermaid, etc. rendering async). We still wait for stability
 * before revealing the scroller on initial load so the user doesn't see a
 * visible jump from the first scroll position to the final settled position.
 *
 * @param {'top' | 'bottom'} edge - Which end to scroll to.
 * @param {Object} [options] - Options for the scroll operation
 * @param {boolean} [options.isInitial=false] - Whether this is the initial scroll after session load.
 *   When true, the scroller is kept invisible until scroll is stable to prevent visual jumping.
 *   Only ever set for the bottom edge.
 */
async function scrollToEdgeUntilStable(edge, options = {}) {
    const { isInitial = false } = options
    const scroller = scrollerRef.value
    if (!scroller) return

    const requestedRevision = scroller.getScrollRevision()

    // If a scroll operation is already in progress, wait for it to complete
    // This prevents concurrent calls from interfering with each other
    if (edgeScrollOperation) {
        const previousEdge = edgeScrollOperation.edge
        // A different edge replaces the old intent before its final correction.
        if (previousEdge !== edge) {
            edgeScrollOperation.cancelled = true
            isAutoScrollingToBottom.value = false
            resolveStability()
        }
        await edgeScrollOperation.promise
        if (scrollerRef.value !== scroller || scroller.getScrollRevision() !== requestedRevision) return
        // After waiting, the previous operation already reached this same edge,
        // so we can return early unless this is an initial scroll that needs
        // visibility handling. A different edge is a new intent — carry on.
        if (previousEdge === edge && !isInitial) return
    }

    const jump = edge === 'top' ? scroller.scrollToTop : scroller.scrollToBottom

    // Create a new promise for this operation and store it
    let resolveScrollPromise
    const operation = {
        edge,
        cancelled: false,
        promise: new Promise(resolve => {
            resolveScrollPromise = resolve
        }),
    }
    edgeScrollOperation = operation

    try {
        // Only the bottom edge feeds the "follow the conversation" logic; a
        // scroll to the top must not make live items pull the view back down.
        if (edge === 'bottom') {
            isAutoScrollingToBottom.value = true
        }

        // For initial scroll, hide the scroller until we're positioned
        if (isInitial) {
            isInitialScrolling.value = true
        }

        // Scroll to the edge: at the bottom this brings the anchor sentinel into
        // view so native scroll anchoring engages for any subsequent height growth.
        jump({ behavior: 'auto' })
        const jumpRevision = scroller.getScrollRevision()

        // Wait for stability: no more resize events for STABILITY_DEBOUNCE_MS,
        // OR an absolute MAX_STABILITY_WAIT_MS ceiling (whichever comes first).
        await new Promise(resolve => {
            onStabilizedCallback = resolve

            // Absolute upper bound on the wait. The debounce below is reset on every
            // resize; if resizes never settle (e.g. a sub-pixel ResizeObserver loop),
            // it would never fire and the scroller would stay visibility:hidden forever.
            // This timer is independent — never reset by resizes — so the reveal always happens.
            stabilityMaxWaitId = setTimeout(() => {
                resolveStability()
            }, MAX_STABILITY_WAIT_MS)

            // IMPORTANT: Don't start the timer immediately!
            // We need to wait for Vue to render and ResizeObserver to fire.
            // Use requestAnimationFrame + setTimeout to ensure we start AFTER
            // the initial batch of resize events has a chance to arrive.
            requestAnimationFrame(() => {
                if (edgeScrollOperation !== operation || operation.cancelled) return
                setTimeout(() => {
                    if (edgeScrollOperation !== operation || operation.cancelled) return
                    // Start the stability timer only after giving resize events a chance to fire
                    // If no resize events have arrived by now and reset this timer,
                    // we're already stable
                    if (!stabilityTimeoutId) {
                        stabilityTimeoutId = setTimeout(() => {
                            resolveStability()
                        }, STABILITY_DEBOUNCE_MS)
                    }
                }, 0)
            })
        })

        // Final scroll to ensure we're at the very edge — not while inactive: the
        // wait was ended by onDeactivated and the scroller is suspended.
        if (sessionActive.value && !operation.cancelled && scrollerRef.value === scroller &&
            scroller.getScrollRevision() === jumpRevision) jump({ behavior: 'auto' })

        isAutoScrollingToBottom.value = false

        // Reveal the scroller now that we're positioned at the bottom. Clear UNCONDITIONALLY:
        // isInitialScrolling may have been set by the load watcher (first load while the chat tab
        // was hidden) while this call runs with isInitial=false — a later watcher pass can overwrite
        // pendingScrollToBottom to { isInitial: false } without resetting the flag. Gating the reveal
        // on isInitial would then leave the scroller visibility:hidden forever (Firefox blank-chat bug).
        isInitialScrolling.value = false
    } finally {
        // Clear the operation and resolve it so any waiters can proceed
        if (edgeScrollOperation === operation) edgeScrollOperation = null
        resolveScrollPromise()
    }
}

/**
 * Convert an array of line numbers to ranges for API calls.
 * e.g., [1, 2, 3, 5, 6, 10] -> [[1, 3], [5, 6], [10, 10]]
 */
// Gap loading ownership belongs to this mounted, visible session scope.
function lineNumsToRanges(lineNums) {
    if (lineNums.length === 0) return []

    const sorted = [...lineNums].sort((a, b) => a - b)
    const ranges = []
    let rangeStart = sorted[0]
    let rangeEnd = sorted[0]

    for (let i = 1; i < sorted.length; i++) {
        if (sorted[i] === rangeEnd + 1) {
            rangeEnd = sorted[i]
        } else {
            ranges.push([rangeStart, rangeEnd])
            rangeStart = sorted[i]
            rangeEnd = sorted[i]
        }
    }

    ranges.push([rangeStart, rangeEnd])
    return ranges
}

const gapMounted = ref(false)
const gapActive = ref(true)
const gapRange = ref(null)
const gapMeasurementRevision = ref(0)
let gapGeneration = 0
let gapTimer = null
let gapRequest = null
let gapRetryPending = false
let attemptedGap = []
const gapReady = computed(() => {
    // DOM height is not reactive. Measured updates and native scrolls refresh this cached decision.
    gapMeasurementRevision.value
    return gapMounted.value && gapActive.value && sessionActive.value && props.viewActive &&
        !!scrollerRef.value && !unref(scrollerRef.value.suspended) && scrollerRef.value.getScrollState().clientHeight > 0
})
const missingLines = computed(previous => {
    if (!gapReady.value || !gapRange.value) return []
    const lines = collectMissingScrollerLines(visualItems.value ?? [], gapRange.value, LOAD_BUFFER)
    return previous && sameScrollerLoadCandidates(previous, lines) ? previous : lines
})

// Membership can change while the same missing lines remain. Track only the
// bounded ordered keys; streaming content and geometry are not retry signals.
const gapMembership = computed(previous => {
    if (!gapReady.value || !gapRange.value) return []
    const items = visualItems.value ?? []
    const { start, end } = gapRange.value
    const keys = items.slice(Math.max(0, start - LOAD_BUFFER), Math.min(items.length, end + LOAD_BUFFER + 1))
        .map(item => item?.lineNum)
    return previous && sameScrollerLoadCandidates(previous, keys) ? previous : keys
})

// Read layout again at the action boundary: observer delivery can lag a hidden DOM.
function canLoadGap() {
    return gapReady.value && scrollerRef.value.getScrollState().clientHeight > 0
}

function cancelGapTimer() {
    clearTimeout(gapTimer)
    gapTimer = null
}

function scheduleGapLoad(retry = false) {
    if (!canLoadGap() || !missingLines.value.length) { cancelGapTimer(); return }
    if (gapRequest) { gapRetryPending ||= retry; return }
    if (!retry && sameScrollerLoadCandidates(attemptedGap, missingLines.value)) return
    if (gapTimer) return
    gapTimer = setTimeout(executePendingLoad, LOAD_DEBOUNCE_MS)
}

async function executePendingLoad() {
    cancelGapTimer()
    if (!canLoadGap() || gapRequest || !missingLines.value.length) return
    const lines = [...missingLines.value]
    attemptedGap = lines
    const owner = { generation: gapGeneration, scroller: scrollerRef.value }
    gapRequest = owner
    gapRetryPending = false
    const current = () => gapRequest === owner && owner.generation === gapGeneration && canLoadGap() &&
        scrollerRef.value === owner.scroller
    const scrollRevision = owner.scroller.getScrollRevision()
    const initialState = owner.scroller.getScrollState()
    // History loading preserves an actual bottom position. The observer's 150px
    // "near bottom" zone also contains readers who have started scrolling up.
    const wasAtBottom = followsBottom() && owner.scroller.isAtBottom() &&
        initialState.scrollHeight - initialState.scrollTop - initialState.clientHeight <= 5
    const ownsScroll = () => current() && owner.scroller.getScrollRevision() === scrollRevision
    let succeeded = false
    try {
        await store.loadSessionItemsRanges(props.projectId, props.sessionId, lineNumsToRanges(lines), props.parentSessionId)
        succeeded = true
        if (ownsScroll() && wasAtBottom) {
            const state = owner.scroller.getScrollState()
            if (state.scrollHeight - state.scrollTop - state.clientHeight > 5) {
                await nextTick()
                if (ownsScroll()) scrollToBottomUntilStable()
            }
        }
    } catch {
        // A failed gap waits for a new range, membership, or activation opportunity.
    } finally {
        const ownsSettlement = current()
        gapRequest = null
        if (canLoadGap() && (gapRetryPending || (ownsSettlement && succeeded &&
            !sameScrollerLoadCandidates(lines, missingLines.value)))) scheduleGapLoad(gapRetryPending)
        gapRetryPending = false
    }
}

// A changed availability window permits retry, including a previously filled gap.
// Equal candidate snapshots stay stable, so failed/no-progress gaps do not self-loop.
watch(missingLines, () => scheduleGapLoad(true))
watch(gapMembership, () => scheduleGapLoad(true))
watch([gapReady, () => props.projectId, () => props.sessionId, () => props.parentSessionId], () => {
    gapGeneration++
    cancelGapTimer()
    attemptedGap = []
    gapRetryPending = false
    if (gapReady.value) scheduleGapLoad(true)
}, { flush: 'sync' })
onMounted(() => { gapMounted.value = true })
onActivated(() => { gapActive.value = true })
onDeactivated(() => { gapActive.value = false })
onBeforeUnmount(() => { gapMounted.value = false; cancelGapTimer() })

function onScrollerUpdate({ visibleStartIndex, visibleEndIndex }) {
    gapMeasurementRevision.value++
    assistantTextFollow.onLayout()
    if (gapRange.value?.start === visibleStartIndex && gapRange.value?.end === visibleEndIndex) return
    gapRange.value = { start: visibleStartIndex, end: visibleEndIndex }
    scheduleGapLoad(true)
}

// A real scroll can retry an unchanged gap after failure without geometry churn.
function onGapScroll() {
    if (!keyboardScroll.isRestoring()) sendAnchor.onScroll()
    assistantTextFollow.onScroll()
    inlineContext.value?.runtime.geometry.schedule()
    gapMeasurementRevision.value++
    scheduleGapLoad(true)
}

/**
 * Toggle a group's expanded state.
 * Called when clicking on a GroupToggle component.
 */
function toggleGroup(groupHeadLineNum) {
    const head = visualItems.value?.find(item => item.lineNum === groupHeadLineNum)
    const headEl = scrollerRef.value?.$el?.querySelector(`.session-item[data-line-num="${groupHeadLineNum}"]`)
    groupReveal.noteToggle(groupHeadLineNum, !head?.isExpanded, headEl?.getBoundingClientRect().height ?? 0)
    store.toggleExpandedGroup(props.sessionId, groupHeadLineNum)
}

/** Set of tool line numbers that have code comments (for GroupToggle indicators). */
const commentedToolLineNums = computed(() => {
    // Comments are stored with the root session ID, not the subagent's.
    const rootSessionId = props.parentSessionId || props.sessionId
    if (codeCommentsStore.countBySession(props.projectId, rootSessionId) === 0) return null
    if (codeCommentsStore.countBySource(props.projectId, rootSessionId, 'tool') === 0) return null

    const comments = codeCommentsStore.getCommentsBySession(props.projectId, rootSessionId)
        .filter(c => c.source === 'tool')

    const lineNums = new Set()
    if (props.parentSessionId) {
        // Inside a subagent: only this subagent's toolLineNums
        for (const c of comments) {
            if (c.subagentSessionId === props.sessionId && c.toolLineNum != null) {
                lineNums.add(c.toolLineNum)
            }
        }
    } else {
        // Main session: direct tool comments + subagent comments via subagentToolLineNum
        for (const c of comments) {
            if (!c.subagentSessionId && c.toolLineNum != null) {
                // Direct tool in main session
                lineNums.add(c.toolLineNum)
            } else if (c.subagentSessionId && c.subagentToolLineNum != null) {
                // Subagent tool — use the parent session's Agent/Task tool_use line number
                lineNums.add(c.subagentToolLineNum)
            }
        }
    }
    return lineNums.size > 0 ? lineNums : null
})

/**
 * Set of conversation-mode block IDs (user_message lineNums) that contain
 * tool comments. Pre-computed by scanning visual items to determine block
 * boundaries and checking if any commentedToolLineNum falls within each block.
 */
const blocksWithComments = computed(() => {
    const toolLineNums = commentedToolLineNums.value
    if (!toolLineNums) return null

    const items = visualItems.value
    if (!items || items.length === 0) return null

    // Collect block boundaries: each block starts after a user_message
    // and ends before the next user_message (or end of items).
    const blocks = []  // [{ blockId, startLineNum, endLineNum }]
    let currentBlockId = null
    let blockStartLineNum = null

    for (const item of items) {
        if (item.detailToggleFor != null) {
            // This item has a toggle → it belongs to a block
            if (currentBlockId !== null && currentBlockId !== item.detailToggleFor) {
                // Close previous block
                blocks.push({ blockId: currentBlockId, start: blockStartLineNum })
            }
            currentBlockId = item.detailToggleFor
            blockStartLineNum = item.lineNum
        }
    }

    // If no blocks have toggles, nothing to check
    if (blocks.length === 0 && currentBlockId === null) return null

    // Check which blocks have comments (using a simple approach:
    // for each commented line num, check if it's > blockId for any block)
    const result = new Set()
    for (const ln of toolLineNums) {
        // A tool at lineNum ln belongs to the block whose blockId (user_message lineNum)
        // is the largest blockId that is less than ln
        let bestBlockId = null
        for (const item of items) {
            if (item.kind === 'user_message' && item.lineNum < ln) {
                bestBlockId = item.lineNum
            }
        }
        if (bestBlockId !== null) result.add(bestBlockId)
    }
    return result.size > 0 ? result : null
})

/** Count comments in a conversation-mode block (1 if has comments, 0 otherwise). */
function blockCommentsCount(blockId) {
    return blocksWithComments.value?.has(blockId) ? 1 : 0
}

/** Count tool comments that fall within a group's line number range. */
function groupCommentsCount(groupHeadLineNum, groupTailLineNum) {
    const lineNums = commentedToolLineNums.value
    if (!lineNums) return 0
    const tail = groupTailLineNum ?? groupHeadLineNum
    let count = 0
    for (const ln of lineNums) {
        if (ln >= groupHeadLineNum && ln <= tail) count++
    }
    return count
}

// First and last row of each run of events: the notices of a run share one band, each row draws its part. Inside
// a band, the place of each notice in its author run: the "by ..." label shows once, under the run's last row.
const eventRunEdges = computed(() => {
    const rows = displayItems.value, edges = new Map()
    const keyAt = i => (isSessionEvent(rows[i]) ? authorRunKey(rows[i].event) : null)
    rows.forEach((row, i) => {
        if (!isSessionEvent(row)) return
        edges.set(row.lineNum, { first: !isSessionEvent(rows[i - 1]), last: !isSessionEvent(rows[i + 1]),
            authorRun: authorRunPosition(keyAt(i - 1), keyAt(i), keyAt(i + 1)) })
    })
    return edges
})

// Parent-owned slot dependencies. Parsed content stays a reactive read inside
// each row, so streaming does not subscribe the entire scroller to every delta.
function rowMemo(item) {
    const edges = eventRunEdges.value.get(item.lineNum)
    return [edges ? `${edges.first}${edges.last}${edges.authorRun}` : null, props.projectId, props.sessionId, props.parentSessionId,
        item.isGroupHead ? groupCommentsCount(item.segmentRange?.head ?? item.lineNum, item.segmentRange?.tail ?? item.groupTail) : 0,
        item.detailToggleFor != null ? blockCommentsCount(item.detailToggleFor) : 0,
        item.isGroupHead ? groupReveal.isHeadLeaving(item.lineNum) : false,
        item.isGroupHead ? groupReveal.headLeaveClass(item.lineNum) : null,
        item.isGroupHead ? JSON.stringify(groupReveal.headLeaveStyle(item.lineNum)) : null,
        userMessageClamp.budgetFor(item),
        item.kind === 'user_message' && userMessageClamp.isExpanded(item.lineNum)]
}

/**
 * Get the scroller element for scroll compensation.
 * @returns {HTMLElement|null}
 */
function getScrollerElement() {
    return scrollerRef.value?.$el ?? null
}

// =============================================================================
// Drag and Drop Handlers
// =============================================================================

/**
 * Handle dragenter event.
 * Uses a counter to properly handle nested elements.
 */
function onDragEnter(event) {
    const types = event.dataTransfer?.types
    // Only handle file or text drops (not internal browser drags like link/bookmark)
    const hasFiles = types?.includes('Files')
    const hasText = types?.includes('text/plain')
    if (!hasFiles && !hasText) return
    event.preventDefault()
    dragCounter++
    if (dragCounter === 1) {
        // Files take precedence (a file drop may also carry text/plain)
        dragOverType.value = hasFiles ? 'files' : 'text'
        // Listen for drag cancellation (Escape key, drop outside window, etc.)
        // dragend fires on the source element when the drag ends without a successful drop.
        document.addEventListener('dragend', onDragEnd, true)
    }
}

/**
 * Handle dragend event (fires when drag is cancelled, e.g. by Escape).
 * This is the only reliable way to detect drag cancellation, since the browser
 * consumes the first Escape keypress to cancel the native drag before it
 * reaches keydown listeners.
 */
function onDragEnd() {
    dragCounter = 0
    dragOverType.value = null
    document.removeEventListener('dragend', onDragEnd, true)
}

/**
 * Handle dragleave event.
 * Uses a counter to properly handle nested elements.
 */
function onDragLeave(event) {
    const types = event.dataTransfer?.types
    if (!types?.includes('Files') && !types?.includes('text/plain')) return
    event.preventDefault()
    dragCounter--
    if (dragCounter === 0) {
        dragOverType.value = null
        document.removeEventListener('dragend', onDragEnd, true)
    }
}

/**
 * Handle dragover event - required to allow drop.
 */
function onDragOver(event) {
    const types = event.dataTransfer?.types
    if (!types?.includes('Files') && !types?.includes('text/plain')) return
    event.preventDefault()
}

/**
 * Handle drop event - process dropped files or insert dropped text.
 */
async function onDrop(event) {
    event.preventDefault()
    dragCounter = 0
    dragOverType.value = null
    document.removeEventListener('dragend', onDragEnd, true)

    const dataTransfer = event.dataTransfer
    const hasFiles = dataTransfer?.types?.includes('Files')

    if (hasFiles) {
        const files = dataTransfer.files
        if (!files || files.length === 0) return

        // Process each file
        for (const file of files) {
            await processDroppedFile(file)
        }
    } else {
        // Dropped text — insert into the message textarea
        const text = dataTransfer?.getData('text/plain')
        if (text && messageInputRef.value) {
            messageInputRef.value.insertTextAtCursor(text)
        }
    }
}

/**
 * Attach a single dropped file, whatever its type or size (spec 2026-10-03
 * §9.1): ``store.addAttachment`` stages its upload and the composer shows its
 * chip. Only a local failure (the draft storage write) surfaces here as a
 * thrown ``Error``, which we toast.
 */
async function processDroppedFile(file) {
    try {
        await store.addAttachment(props.sessionId, file)
    } catch (error) {
        toast.error(error.message || t('session.drop.processFailed'), {
            title: t('session.drop.attachFailed')
        })
    }
}

// =============================================================================
// In-session search (Ctrl+F)
// =============================================================================

// Search highlight terms provided to child components (MarkdownContent uses them)
const searchHighlightTerms = ref([])
provide('searchHighlightTerms', searchHighlightTerms)

provide(MESSAGE_SUMMARY_VISIT, createMessageSummaryVisit(
    lineNum => scrollToLineNum(lineNum, { align: 'start', highlight: false }),
    () => {
        noteScrollIntent()
        scrollerRef.value?.holdScrollPosition()
    },
))

// File-link resolution for MarkdownContent rendered inside the session items
// list. Classification reads the current session/project roots lazily so that
// late-arriving sync data (cwd, git_directory) is picked up on the next render.
const fileLinksRouter = useRouter()
const openFileInFilesTab = inject('viewFileInFilesTab', null)

/**
 * Probe candidate absolute paths via the lightweight `meta_only` endpoint and
 * return the first (in order) that exists on disk, or null if none do.
 */
async function firstExistingPath(paths) {
    const checks = await Promise.all(paths.map(async (p) => {
        try {
            const res = await apiFetch(`/api/file-content/?path=${encodeURIComponent(p)}&meta_only=true`)
            return res.ok
        } catch {
            return false
        }
    }))
    const idx = checks.findIndex(Boolean)
    return idx === -1 ? null : paths[idx]
}

/**
 * Pick the first existing candidate when several roots match a relative link.
 * Keep a single candidate synchronous so downloads retain the user's gesture.
 */
function withMarkdownFilePath(candidates, usePath) {
    if (!candidates?.length) return
    if (candidates.length === 1) return usePath(candidates[0])
    return firstExistingPath(candidates).then(path => usePath(path ?? candidates[0]))
}

function openMarkdownFileLink(candidates, opts) {
    if (!openFileInFilesTab) return
    // Markdown links are the one caller that opts into the Plan-tab redirect
    // for tracked plan documents; explicit Files-tab buttons stay literal.
    return withMarkdownFilePath(candidates, path => openFileInFilesTab(path, { preferPlanTab: true, ...opts }))
}

function downloadMarkdownFileLink(candidates) {
    const rootSessionId = props.parentSessionId ?? props.sessionId
    const rootSession = store.getSession(rootSessionId)
    const scope = {
        projectId: rootSession?.project_id ?? props.projectId,
        sessionId: rootSession?.draft ? null : rootSessionId,
        artifactsDir: session.value?.artifacts_dir || null,
    }
    return withMarkdownFilePath(candidates, path => triggerDownload(buildFileLinkDownloadUrl(path, scope)))
}

provide('markdownFileLinks', {
    // artifactsDir lets classifyHref route the session's artifact paths
    // (absolute, or relative "artifacts/<session_id>/…") to the Artifacts tab
    // via viewFileInFilesTab. Only set once the session has artifacts.
    classifyHref: (href) => classifyHref(href, {
        router: fileLinksRouter,
        roots: fileRootsFromStore(project.value, session.value, store),
        artifactsDir: session.value?.artifacts_dir || null,
    }),
    openFile: openMarkdownFileLink,
    downloadFile: downloadMarkdownFileLink,
})

// Provide a function for child components (e.g., ToolUseContent) to request
// scroll-to-bottom when they are about to expand (auto-open diffs, etc.).
// Native scroll anchoring on the sentinel keeps us pinned during the expansion
// animation; the explicit scroll-to-bottom call brings us back to the sentinel
// in case rendering jitter pushed it slightly out of view.
provide('requestScrollToBottomIfNeeded', () => {
    if (props.parentSessionId) return // Subagent sessions don't auto-scroll
    const scroller = scrollerRef.value
    if (!scroller) return
    if (followsBottom() && (isAutoScrollingToBottom.value || scroller.isAtBottom())) {
        scrollToBottomUntilStable()
    }
})

function handleSearchTerms(terms) {
    searchHighlightTerms.value = terms
}

/**
 * Check whether the current selection lives inside the session items area
 * (the virtual scroller) and outside any CodeMirror editor — used to decide
 * whether to prefill the in-session search bar with the selected text.
 */
function isSelectionInSessionContent(selection) {
    const anchor = selection?.anchorNode
    if (!anchor) return false
    const scrollerEl = scrollerRef.value?.$el
    if (!scrollerEl?.contains(anchor)) return false
    if (anchor.closest?.('.cm-editor') || anchor.parentElement?.closest('.cm-editor')) return false
    return true
}

/**
 * Toggle the in-session search bar.
 * Only responds when this is a main session (not subagent) and is currently active.
 *
 * When opening: sets e.detail.handled = true so App.vue blocks the native browser Find.
 * When closing: leaves handled = false so the native Ctrl+F passes through to the browser.
 */
function handleToggleSessionSearch(e) {
    if (isEphemeral.value) return
    // Only respond for the main chat tab (not subagent views)
    if (props.parentSessionId) return
    // Only respond when this session is active (KeepAlive)
    if (!sessionActive.value) return

    if (showSessionSearch.value) {
        closeSessionSearch()
        // Don't set handled — let the browser open its native Find bar
    } else {
        // Capture selection before opening the bar (focus would clear it).
        // Only prefill when the selection lives inside the session items area.
        const selection = window.getSelection()
        let prefill = ''
        if (selection && isSelectionInSessionContent(selection)) {
            prefill = selection.toString().replace(/\s+/g, ' ').trim()
        }

        showSessionSearch.value = true
        nextTick(() => {
            if (prefill) {
                sessionSearchRef.value?.openWithQuery(prefill)
            } else {
                sessionSearchRef.value?.open()
            }
        })
        e.detail.handled = true
    }
}

function closeSessionSearch() {
    showSessionSearch.value = false
    sessionSearchRef.value?.reset()
    searchHighlightTerms.value = []
}

/**
 * Handle global keyboard shortcuts for in-session search.
 * When the search bar is visible:
 * - F3 / Shift+F3: navigate to next/previous match
 * - Escape: close the search bar
 * These work regardless of where focus is within the session.
 */
function handleSessionSearchKeydown(e) {
    if (!showSessionSearch.value) return
    if (props.parentSessionId) return
    if (!sessionActive.value) return

    if (e.key === 'F3' && isShortcutEnabled(e.shiftKey ? SHORTCUT.PREVIOUS_MATCH : SHORTCUT.NEXT_MATCH)) {
        e.preventDefault()
        if (e.shiftKey) {
            sessionSearchRef.value?.goToPrevious()
        } else {
            sessionSearchRef.value?.goToNext()
        }
    } else if (e.key === 'Escape') {
        e.preventDefault()
        closeSessionSearch()
    }
}

onMounted(() => {
    window.addEventListener('twicc:toggle-session-search', handleToggleSessionSearch)
    window.addEventListener('keydown', handleSessionSearchKeydown)
    window.addEventListener('twicc:goto-message-input', gotoMessageInput)
    window.addEventListener('twicc:goto-pending-request', gotoPendingRequest)
    window.addEventListener('twicc:goto-terminal', gotoTerminal)
    window.addEventListener('twicc:toggle-terminal', toggleTerminal)
    window.addEventListener('twicc:toggle-hybrid', toggleHybrid)
})
onBeforeUnmount(() => {
    computePendingHint.dispose()
    window.removeEventListener('twicc:toggle-session-search', handleToggleSessionSearch)
    window.removeEventListener('keydown', handleSessionSearchKeydown)
    window.removeEventListener('twicc:goto-message-input', gotoMessageInput)
    window.removeEventListener('twicc:goto-pending-request', gotoPendingRequest)
    window.removeEventListener('twicc:goto-terminal', gotoTerminal)
    window.removeEventListener('twicc:toggle-terminal', toggleTerminal)
    window.removeEventListener('twicc:toggle-hybrid', toggleHybrid)
})

// Watch for pending search from the global SearchOverlay.
// When the user clicks a session result in the overlay, the query is stored in
// pendingSessionSearch. This watcher picks it up once the target session's
// SessionItemsList is active and opens the in-session search bar with that query.
watch(pendingSessionSearch, (pending) => {
    if (!pending) return
    if (pending.sessionId !== props.sessionId) return
    if (props.parentSessionId) return  // Only main session, not subagent
    if (!sessionActive.value) return

    // Consume the pending search
    const q = pending.query
    pendingSessionSearch.value = null

    // Open the search bar with the query
    showSessionSearch.value = true
    nextTick(() => {
        sessionSearchRef.value?.openWithQuery(q)
    })
}, { immediate: true })

// =============================================================================
// Scroll to line number (generic, used by search navigation and future features)
// =============================================================================

// Counter to detect stale scroll operations (when user clicks next/prev rapidly)
let scrollToLineNumGeneration = 0

/**
 * Scroll the virtual scroller to make the item at the given lineNum visible.
 *
 * Handles:
 * - Conversation mode: expands the block if the item is hidden (non-last assistant message)
 * - Content loading: ensures the target item's content is loaded before scrolling
 * - Pre-loading: fetches a buffer of items around the target to reduce placeholder flicker
 * - Jump-settle-correct: delegates to VirtualScroller.scrollToKey for stable positioning
 *
 * @param {number|string} lineNum - The key of the item to scroll to (a line number, or a
 *   day separator's synthetic key)
 * @param {Object} [options]
 * @param {'start' | 'center' | 'end'} [options.align='center'] - Where to leave the item
 * @param {number} [options.offset=0] - Pixels of room to leave before the item
 * @param {boolean} [options.highlight=true] - Refine the position onto the item's first
 *   search highlight. Only wanted when the search bar drives the scroll.
 * @param {boolean} [options.revealTarget=true] - Open the target's projected tool segment.
 * @returns {Promise<boolean>} true if the item was successfully scrolled into view
 */
async function scrollToLineNum(lineNum, options = {}) {
    noteScrollIntent()
    const { align = 'center', offset = 0, highlight = true, revealTarget = true } = options
    const generation = ++scrollToLineNumGeneration
    const scroller = scrollerRef.value
    if (!scroller) return false

    const visItems = visualItems.value

    // Step 1: Check if the item is already in the visual items list
    let found = visItems.some(vi => vi.lineNum === lineNum)

    // Step 2: If not found and in conversation mode, expand the block
    // (effective mode, so a per-session debug override is accounted for)
    if (!found && store.getEffectiveDisplayMode(props.sessionId) === DISPLAY_MODE.CONVERSATION) {
        const rawItems = items.value
        const rawItem = rawItems.find(ri => ri.line_num === lineNum)

        if (rawItem) {
            // Find the blockId: walk backwards from this item to find the last user_message
            let blockId = null
            for (let i = rawItems.indexOf(rawItem) - 1; i >= 0; i--) {
                if (rawItems[i].kind === 'user_message') {
                    blockId = rawItems[i].line_num
                    break
                }
            }

            if (blockId !== null) {
                store.ensureBlockDetailed(props.sessionId, blockId)
                await nextTick()
                found = visualItems.value.some(vi => vi.lineNum === lineNum)
            }
        }
    }

    const targetRow = visualItems.value.find(item => item.lineNum === lineNum)
    if (revealTarget && typeof lineNum === 'number' && (!found || (targetRow?.isGroupHead && !targetRow.isExpanded))) {
        const segment = store.localState.sessionEventSegments[props.sessionId]?.find(segment => segment.members.includes(lineNum))
        if (segment && !segment.internal) {
            store.expandGroup(props.sessionId, segment.head)
            store.recomputeVisualItems(props.sessionId)
            await nextTick()
            found = visualItems.value.some(item => item.lineNum === lineNum)
        }
    }
    if (!found) return false
    if (generation !== scrollToLineNumGeneration) return false  // Stale

    // Step 3: Ensure the target item's content is loaded (plus a buffer around it)
    const visItems2 = visualItems.value
    const targetIndex = visItems2.findIndex(vi => vi.lineNum === lineNum)
    if (targetIndex === -1) return false

    // Collect lineNums that need loading in a buffer around the target
    const bufferSize = typeof lineNum === 'number' ? LOAD_BUFFER : 0
    const startIdx = Math.max(0, targetIndex - bufferSize)
    const endIdx = Math.min(visItems2.length - 1, targetIndex + bufferSize)
    const lineNumsToLoad = []

    for (let i = startIdx; i <= endIdx; i++) {
        if (typeof lineNum === 'number' && isTranscriptLoadCandidate(visItems2[i])) {
            lineNumsToLoad.push(visItems2[i].lineNum)
        }
    }

    if (lineNumsToLoad.length > 0) {
        const ranges = lineNumsToRanges(lineNumsToLoad)
        await store.loadSessionItemsRanges(
            props.projectId,
            props.sessionId,
            ranges,
            props.parentSessionId
        )
        if (generation !== scrollToLineNumGeneration) return false  // Stale
        await nextTick()
    }

    // Step 4: Scroll to the item via the virtual scroller's jump-settle-correct
    const visible = await scroller.scrollToKey(lineNum, { align, offset })
    if (!visible) return false
    if (generation !== scrollToLineNumGeneration) return false  // Stale

    // Step 5: If the item is tall, scroll to the first search highlight within it
    if (highlight) {
        await nextTick()  // Let v-highlight directive apply marks
        scrollToFirstHighlight(lineNum)
    }

    return true
}

/**
 * Scroll the virtual scroller container so the first <mark class="search-highlight">
 * inside the given item is visible. Useful when an item is taller than the viewport
 * and the highlight is out of view after the initial scroll-to-item.
 */
function scrollToFirstHighlight(lineNum) {
    const scrollerEl = scrollerRef.value?.$el
    if (!scrollerEl) return

    const itemEl = scrollerEl.querySelector(`.session-item[data-line-num="${lineNum}"]`)
    if (!itemEl) return

    const mark = itemEl.querySelector('mark.search-highlight')
    if (!mark) return

    // Check if the mark is already visible in the scroller viewport
    const scrollerRect = scrollerEl.getBoundingClientRect()
    const markRect = mark.getBoundingClientRect()
    const isMarkVisible = markRect.top >= scrollerRect.top && markRect.bottom <= scrollerRect.bottom
    if (isMarkVisible) return

    // Scroll the mark into view within the scroller container
    mark.scrollIntoView({ block: 'center', behavior: 'instant' })
}

// The "replaced" notice of a superseded inline artifact jumps to the latest placement.
provide(INLINE_ARTIFACT_NAVIGATION, async (lineNum, publicationKey) => {
    if (!await scrollToLineNum(lineNum, { align: 'start', highlight: false })) return
    await nextTick()
    revealInlinePublication(scrollerRef.value?.$el, publicationKey)
})

/**
 * Handle navigate event from the search bar.
 */
function handleSearchNavigate(lineNum) {
    if (visualItems.value.some(item => item.lineNum === lineNum && item.kind === 'user_message')) {
        userMessageClamp.expandForSearch(lineNum)
    }
    scrollToLineNum(lineNum)
}

// =============================================================================
// Chat navigation toolbar (extremes + block by block)
// =============================================================================

// The scrolling element itself, so the toolbar pinned over it can forward wheel
// events instead of swallowing them.
const scrollerElement = computed(() => scrollerRef.value?.$el ?? null)
const hasMoreBelow = ref(false)
const lastContent = ref(null)
function updateBottomShadow() {
    const el = scrollerElement.value
    const key = displayItems.value.at(-1)?.lineNum
    if (!el?.clientHeight || key == null || !showVirtualScroller.value || reveal.hidden.value) {
        lastContent.value = null
        hasMoreBelow.value = false
        return
    }
    // Measure the card inside the row. The row can keep a stream's old height,
    // and the scroller adds padding and an empty tail after all rows.
    const card = el.querySelector(`:scope > [data-item-key="${key}"] > :last-child`)
    lastContent.value = card
    if (!card) {
        // The last row is outside the virtual window.
        hasMoreBelow.value = scrollerRef.value.totalHeight > el.scrollTop + el.clientHeight + EDGE_TOLERANCE
        return
    }
    const band = card.matches('.session-event-notice') ? card.firstElementChild : card
    // A timestamp's negative margin can place it outside the card's box.
    const footer = card.querySelector(':scope > .message-timestamp')
    const bottom = Math.max(band.getBoundingClientRect().bottom, footer?.getBoundingClientRect().bottom ?? -Infinity)
    hasMoreBelow.value = bottom > el.getBoundingClientRect().top + el.clientTop + el.clientHeight + EDGE_TOLERANCE
}
useResizeObserver(lastContent, updateBottomShadow)
watch([
    scrollerElement, showVirtualScroller, () => reveal.hidden.value,
    displayItems, () => settingsStore.areMessageTimestampsShown,
    () => scrollerRef.value?.scrollTop, () => scrollerRef.value?.totalHeight,
    () => scrollerRef.value?.observedClientHeight,
], updateBottomShadow, { flush: 'post', immediate: true })
const textNavigation = computed(() => store.getEffectiveDisplayMode(props.sessionId) !== DISPLAY_MODE.CONVERSATION)

const navigation = useChatNavigation({
    scrollerRef,
    visualItems,
    displayItems,
    textNavigation,
    onNavigate: noteScrollIntent,
    // `align: 'start'` pins the block to the top of the viewport, so the reader
    // gets the whole screen to read it. scrollToIndex clamps to the maximum
    // scroll, so the last block simply lands as high as it can go.
    scrollToItem: (lineNum, offset) =>
        scrollToLineNum(lineNum, { align: 'start', highlight: false, revealTarget: false, offset }),
    scrollToEdge: (edge) => scrollToEdgeUntilStable(edge),
})

// Expose methods for parent components
/**
 * Process externally forwarded drop data (from drag-hover on tabs or session list).
 * Accepts pre-extracted files and text since dataTransfer is only available
 * synchronously in the original drop event handler.
 * @param {{ files: File[], text: string|null }} data
 */
async function handleForwardedDrop({ files, text, sessionLink = false, input = null }) {
    if (sessionLink) {
        if (text) await insertSessionLink(text, { input })
        return
    }
    if (files && files.length > 0) {
        for (const file of files) {
            await processDroppedFile(file)
        }
    } else if (text) {
        if (messageInputRef.value) {
            messageInputRef.value.insertTextAtCursor(text)
        }
    }
}

// =============================================================================
// Session links (a sidebar session dragged onto the chat, or the row menu entry)
// =============================================================================

const rootRef = ref(null)

/**
 * Insert a Markdown session link into the composer, padded with spaces where it
 * would touch other text. Never displaces another footer panel: a minimized
 * composer opens; with the terminal, a pending request or the goal panel open,
 * the link is appended to the draft. The composer takes the focus after a mouse
 * gesture only, so a touch drop does not pop the virtual keyboard.
 * @returns {Promise<boolean>} whether the link was inserted
 */
async function insertSessionLink(markdown, { input = null } = {}) {
    const composer = messageInputRef.value
    if (!composer) return false
    const focus = input === 'touch' ? false : input === 'mouse' ? true : !settingsStore.isTouchDevice
    if (openBlock.value === 'none') {
        openBlock.value = 'message-input'
        composer.expand()
        await nextTick()
        composer.insertTextAtCursor(markdown, { focus, pad: true })
    } else if (openBlock.value === 'message-input') {
        composer.insertTextAtCursor(markdown, { focus, pad: true })
    } else {
        composer.insertTextAtCursor(markdown, { focus: false, pad: true })
    }
    return true
}

// The main chat registers itself while its composer is mounted: only then can a
// session link be dropped on it or sent to it from the sidebar menu.
let unregisterSessionLinkComposer = null
watch([messageInputRef, () => props.sessionId], ([composer, sessionId]) => {
    unregisterSessionLinkComposer?.()
    unregisterSessionLinkComposer = null
    if (!composer || props.parentSessionId) return
    unregisterSessionLinkComposer = registerSessionLinkComposer(sessionId, {
        el: () => rootRef.value,
        insert: insertSessionLink,
    })
}, { immediate: true })
onBeforeUnmount(() => unregisterSessionLinkComposer?.())

// The sidebar session being dragged is over this chat: show the drop overlay.
const sessionLinkOver = computed(() => sessionLinkDrag.overSessionId === props.sessionId)

// =============================================================================
// Text selection comment (ephemeral annotation on selected session text)
// =============================================================================

/** True when `el` holds both ends of the selection, not just its start. */
function holdsWholeSelection(el, selection) {
    if (!selection?.rangeCount) return false
    const range = selection.getRangeAt(0)
    return el.contains(range.startContainer) && el.contains(range.endContainer)
}

/**
 * Decide how a conversation selection should be quoted. The chat mixes prose
 * with two kinds of code view, and the formatted comment mirrors whichever the
 * selection sits entirely inside:
 *  - a tool diff/write block (CodeMirror) → fenced, language from the file path;
 *  - a code block the agent wrote (shiki <pre>) → fenced, language from the
 *    data-language attribute MarkdownContent adds after render;
 *  - anything else, or a selection straddling both → blockquote.
 */
function describeChatSelection(anchor, selection) {
    const el = anchor?.nodeType === Node.ELEMENT_NODE ? anchor : anchor?.parentElement
    if (!el) return { quoteMode: 'quote' }

    const toolBlock = el.closest('[data-file-path]')
    if (toolBlock && holdsWholeSelection(toolBlock, selection)) {
        return { quoteMode: 'code', filePath: toolBlock.dataset.filePath || null }
    }

    const pre = el.closest('pre')
    if (pre && holdsWholeSelection(pre, selection)) {
        const lang = pre.dataset.language
            || pre.querySelector('code[class*="language-"]')?.className.match(/language-(\S+)/)?.[1]
        return { quoteMode: 'code', lang: lang && lang !== 'text' ? lang : null }
    }

    return { quoteMode: 'quote' }
}

const {
    textSelectionCommentRef,
    textSelectionText,
    textSelectionPosition,
    textSelectionMetadata,
    closeTextSelectionComment,
} = useTextSelectionComment({
    containerRef: scrollerRef,
    enrichNativeMetadata: describeChatSelection,
    enabled: ref(true),
})

defineExpose({
    getScrollerElement,
    handleForwardedDrop,
    // Transcript navigation, for the command-palette commands SessionView
    // registers: the conversation-block and transcript-edge moves.
    chatNav: {
        // A getter, not the ref itself: only top-level exposed refs are
        // unwrapped, and reading `.value` through two proxies invites the kind
        // of silent `undefined` a guard would swallow.
        hasNavigation: () => navigation.hasNavigation.value,
        goTop: navigation.goTop,
        goPrevBlock: navigation.goPrevBlock,
        goNextBlock: navigation.goNextBlock,
        goBottom: navigation.goBottom,
    },
    insertTextAtCursor: (text, options) => messageInputRef.value?.insertTextAtCursor(text, options),
    startSelectionCommentSend: (text, options) => messageInputRef.value?.startSelectionCommentSend(text, options),
    get selectionCommentSendAvailable() { return messageInputRef.value?.selectionCommentSendAvailable ?? false },
    get selectionCommentSendPending() { return messageInputRef.value?.selectionCommentSendPending ?? false },
    getSessionSetting: (key) => messageInputRef.value?.getSessionSetting(key) ?? null,
    setSessionSetting: (key, value) => messageInputRef.value?.setSessionSetting(key, value),
    getSessionGateState: () => messageInputRef.value?.getSessionGateState() ?? null,
})
</script>

<template>
    <div
        ref="rootRef"
        class="session-items-list"
        :data-session-link-drop="parentSessionId ? null : sessionId"
        :class="{ 'drag-over': dragOverType || sessionLinkOver }"
        @dragenter="onDragEnter"
        @dragleave="onDragLeave"
        @dragover="onDragOver"
        @drop="onDrop"
    >
        <wa-callout v-if="isEphemeral" :variant="ephemeralNotice.variant" class="ephemeral-notice">
            <wa-spinner v-if="session.ephemeralPhase === 'running'" slot="icon"></wa-spinner>
            <span>{{ ephemeralNotice.text }}</span>
            <!-- A projectless run works in a new folder, deleted when the run ends. -->
            <span v-if="isProjectlessSession(session) && session.ephemeralPhase === 'running'">{{ ' ' + $t('session.ephemeral.projectlessFolderNotice') }}</span>
            <span v-if="settingsStore.areCostsShown && session.ephemeralResult?.cost_usd != null"> · {{ n(Number(session.ephemeralResult.cost_usd), { style: 'currency', currency: 'USD', minimumFractionDigits: 4, maximumFractionDigits: 4 }) }}</span>
            <span v-if="session.ephemeralResult?.duration_ms != null">{{ $t('session.history.durationSeconds', { duration: n(session.ephemeralResult.duration_ms / 1000, { minimumFractionDigits: 1, maximumFractionDigits: 1 }) }) }}</span>
        </wa-callout>

        <!-- In-session search bar (Ctrl+F): it slides down from the top edge of this list, which
             clips what is above it (overflow: hidden), and back up when it closes. -->
        <Transition name="session-search">
            <SessionSearchBar
                v-if="showSessionSearch"
                ref="sessionSearchRef"
                :session-id="sessionId"
                @close="closeSessionSearch"
                @navigate="handleSearchNavigate"
                @update:terms="handleSearchTerms"
            />
        </Transition>

        <!-- Hidden while the socket is down: the connection indicator already says so, and the reconnection
             refreshes the history by itself. -->
        <div v-if="eventHistory.state.value?.status === 'error' && store.wsConnected && !unavailableReason && !isComputePending" class="session-event-history-status" role="status">
            <span>{{ $t('session.history.eventsLoadFailed') }}</span>{{ ' ' }}<button type="button" @click="eventHistory.retry">{{ $t('common.actions.retry') }}</button>
        </div>

        <!-- The chat's stage: the states below and the scroll area, with the skeleton
             laid over them while the chat loads and positions itself. The notice and
             the search bar above, and the footer below, stay outside. -->
        <div class="chat-stage" :class="{ 'has-activity': showVirtualScroller && dockedActivity }" :aria-busy="showSkeleton ? 'true' : null">
            <!-- Unavailable history (Codex rollout gone or refused by Codex's migration) -->
            <div v-if="unavailableReason" class="compute-pending-state">
                <wa-callout variant="danger">
                    <wa-icon slot="icon" name="circle-exclamation"></wa-icon>
                    <div class="compute-pending-copy">
                        <span>{{ $t('session.history.unavailable') }}</span>
                        <span v-if="unavailableReason === 'rollout_missing'">
                            {{ $t('session.history.rolloutMissing') }}
                        </span>
                        <span v-else-if="unavailableReason.startsWith('codex_migration_failed')">
                            {{ $t('session.history.migrationFailed', { reason: unavailableReason }) }}
                        </span>
                        <span v-else>{{ $t('session.history.reason', { reason: unavailableReason }) }}</span>
                    </div>
                </wa-callout>
            </div>

            <!-- Compute pending state -->
            <div v-else-if="isComputePending" class="compute-pending-state">
                <wa-callout variant="warning">
                    <wa-icon slot="icon" name="hourglass"></wa-icon>
                    <div class="compute-pending-copy">
                        <span>{{ $t('session.history.preparing') }}</span>
                        <span v-if="computePendingHintPhase">
                            {{ $t('session.history.preparingSlow') }}
                        </span>
                        <span v-if="computePendingHintPhase === 'restart'">
                            {{ $t('session.history.restartHint') }}
                        </span>
                    </div>
                </wa-callout>
            </div>

            <!-- Error state -->
            <FetchErrorPanel
                v-else-if="hasError"
                :loading="isLoading || isRetrying"
                :detail="store.getSessionItemsLoadingErrorReason(sessionId)"
                @retry="handleRetry"
            >
                {{ $t('session.history.contentLoadFailed') }}
            </FetchErrorPanel>

            <!-- Loading state: an empty spacer, the skeleton overlay covers it -->
            <div v-else-if="isLoading" class="chat-skeleton-area"></div>

            <!-- Draft session empty state -->
            <div v-else-if="session?.draft && !sessionRows.length" class="empty-state">
            </div>

            <!-- Empty state (no items and not a special state above) -->
            <div v-else-if="!sessionRows.length && !eventHistoryPending && eventHistory.state.value?.status !== 'error'" class="empty-state">
                {{ $t('session.history.empty') }}
            </div>

            <!--
                The list and toolbar share visibility. The toolbar is positioned
                against the chat stage, which also includes any docked activity.

                IMPORTANT: Uses v-show instead of v-if/v-else-if to keep the VirtualScroller
                mounted across KeepAlive deactivation/activation cycles. Without this, the
                v-else-if chain causes the VirtualScroller to be destroyed and recreated,
                losing the composable's height cache and scroll state.
                See spec: "Problems Encountered > VirtualScroller Scroll Position Loss"
            -->
            <div v-show="showVirtualScroller" class="chat-scroll-area">
                <VirtualScroller
                    ref="scrollerRef"
                    :items="displayItems"
                    :item-key="item => item.lineNum"
                    :item-min-height="streamSwapItemMinHeight"
                    :min-item-height="MIN_ITEM_SIZE"
                    :buffer="5000"
                    :unload-buffer="10000"
                    :prevent-auto-scroll-to-bottom="!!parentSessionId"
                    :tail-height="keyboardScroll.tailHeight"
                    :tail-content-below="keyboardScroll.tailContentBelow"
                    :follow-bottom="!anchorMode"
                    :item-class="rowClass"
                    :item-style="rowStyle"
                    :item-memo="rowMemo"
                    class="session-items"
                    :class="{ 'initial-scrolling': reveal.hidden.value, 'user-message-clamp-enabled': settingsStore.isAnchorSentMessageEnabled }"
                    @update="onScrollerUpdate"
                    @scroll="onGapScroll"
                    @user-scroll="onUserScroll"
                    @item-resized="onItemResized"
                    @became-visible="onScrollerBecameVisible"
                >
                    <template #default="{ item, index }">
                        <!-- Day separator (horizontal rule + date) — must come before the
                             placeholder branch since separators carry no content. -->
                        <DaySeparator
                            v-if="item.isDaySeparator"
                            :label="item.dayLabel"
                            :day-key="item.dayKey"
                        />

                        <SessionEventNotice
                            v-else-if="item.isSessionEvent"
                            :event="item.event"
                            :context="eventContext"
                            :first="eventRunEdges.get(item.lineNum)?.first ?? true"
                            :last="eventRunEdges.get(item.lineNum)?.last ?? true"
                            :author-run="eventRunEdges.get(item.lineNum)?.authorRun ?? null"
                        />

                        <!-- Placeholder (no content loaded yet) -->
                        <div
                            v-else-if="!hasContent(item)"
                            :class="{ 'is-block-start': item.isBlockStart, 'is-block-end': item.isBlockEnd }"
                            :style="{ minHeight: MIN_ITEM_SIZE + 'px' }"
                        ></div>

                        <!-- Group head: show toggle (+ item content if expanded) -->
                        <template v-else-if="item.isGroupHead">
                            <GroupToggle
                                :class="{ 'is-block-start': item.isBlockStart, 'is-block-end': item.isBlockEnd && !item.isExpanded }"
                                :expanded="item.isExpanded"
                                :item-count="item.groupSize"
                                :comments-count="groupCommentsCount(item.segmentRange?.head ?? item.lineNum, item.segmentRange?.tail ?? item.groupTail)"
                                @toggle="toggleGroup(item.lineNum)"
                            />
                            <SessionItem
                                v-if="item.isExpanded || groupReveal.isHeadLeaving(item.lineNum)"
                                :class="[{ 'is-block-end': item.isBlockEnd }, groupReveal.headLeaveClass(item.lineNum)]"
                                :style="groupReveal.headLeaveStyle(item.lineNum)"
                                :content="getParsedContent(item)"
                                :kind="item.kind"
                                :synthetic-kind="item.syntheticKind || null"
                                :publication-identity="item.publicationIdentity || null"
                                :project-id="projectId"
                                :session-id="sessionId"
                                :parent-session-id="parentSessionId"
                                :line-num="item.lineNum"
                                :externally-grouped="item.externallyGrouped || false"
                                :is-block-end="item.isBlockEnd || false"
                            />
                        </template>

                        <!-- Regular item (including ALWAYS with prefix/suffix): show item content -->
                        <SessionItem
                            v-else
                            :class="{ 'is-block-start': item.isBlockStart, 'is-block-end': item.isBlockEnd }"
                            :content="getParsedContent(item)"
                            :kind="item.kind"
                            :synthetic-kind="item.syntheticKind || null"
                                :publication-identity="item.publicationIdentity || null"
                            :project-id="projectId"
                            :session-id="sessionId"
                            :parent-session-id="parentSessionId"
                            :line-num="item.lineNum"
                            :externally-grouped="item.externallyGrouped || false"
                            :group-head="item.groupHead"
                            :group-tail="item.groupTail"
                            :prefix-segment-range="item.prefixSegmentRange"
                            :suffix-segment-range="item.suffixSegmentRange"
                            :event-internal-controls="item.eventInternalControls"
                            :prefix-expanded="item.prefixExpanded || false"
                            :suffix-expanded="item.suffixExpanded || false"
                            :detail-toggle-for="item.detailToggleFor ?? null"
                            :block-comments-count="item.detailToggleFor != null ? blockCommentsCount(item.detailToggleFor) : 0"
                            :is-block-start="item.isBlockStart || false"
                            :is-block-end="item.isBlockEnd || false"
                            @toggle-suffix="toggleGroup(item.suffixGroupHead)"
                            :is-live-timestamp-anchor="item.isLiveTimestampAnchor || false"
                            :clamp-max-height="userMessageClamp.budgetFor(item)"
                            :clamp-expanded="userMessageClamp.isExpanded(item.lineNum)"
                            @toggle-clamp="userMessageClamp.toggle(item.lineNum, $event)"
                        />
                    </template>
                </VirtualScroller>

                <div v-if="!reveal.hidden.value" data-scroll-shadow-edge="bottom" class="chat-bottom-shadow"
                    :style="{ '--scroll-edge-bottom': hasMoreBelow ? 1 : 0 }" aria-hidden="true"></div>

                <!-- Hidden alongside the scroller while the chat is hidden (load and
                     initial scroll; `.initial-scrolling` only covers the scroller itself),
                     and on a transcript that fits on one screen. -->
                <ChatNavToolbar
                    v-if="showVirtualScroller && !reveal.hidden.value && navigation.hasNavigation.value"
                    :key="sessionId"
                    :navigation="navigation"
                    :scroll-element="scrollerElement"
                />
            </div>

            <div v-if="showVirtualScroller && dockedActivity" ref="activityRef" class="chat-activity"
                :class="{ 'initial-scrolling': reveal.hidden.value, 'has-navigation': navigation.hasNavigation.value }">
                <SessionItem
                    :key="sessionId + ':' + dockedActivity.lineNum"
                    :content="getParsedContent(dockedActivity)"
                    :kind="dockedActivity.kind"
                    :synthetic-kind="dockedActivity.syntheticKind"
                    :project-id="projectId"
                    :session-id="sessionId"
                    :parent-session-id="parentSessionId"
                    :line-num="dockedActivity.lineNum"
                    :detail-toggle-for="dockedActivity.detailToggleFor ?? null"
                    :block-comments-count="dockedActivity.detailToggleFor != null ? blockCommentsCount(dockedActivity.detailToggleFor) : 0"
                />
            </div>

            <!-- One skeleton instance per reveal phase, over the load and the positioning.
                 The key sits on the Transition: a restarted clock (new phase) replaces the
                 instance at once, a normal phase end plays the leave (a crossfade). -->
            <Transition name="chat-skeleton" type="transition" :key="reveal.phaseId.value">
                <ChatSkeleton
                    v-if="showSkeleton"
                    class="chat-skeleton-overlay"
                    :visible="reveal.skeletonShown.value"
                    :align="parentSessionId ? 'start' : 'end'"
                />
            </Transition>

            <!-- Slow load: over the skeleton (and the error panel while a retry runs). -->
            <Transition name="chat-slow-notice">
                <wa-callout v-if="isLoadSlow" class="chat-slow-notice" variant="warning">
                    <wa-icon slot="icon" name="hourglass"></wa-icon>
                    <div class="chat-slow-notice-copy">
                        <span>{{ $t('session.history.slowNetwork') }}</span>
                    </div>
                </wa-callout>
            </Transition>
        </div>

        <div class="session-footer">
            <!-- Footer motion (step 7d): each block mounts and unmounts through a JS-only
                 Transition (height + fade); the banners grow in (v-footer-enter). -->
            <template v-if="isEphemeral">
                <Transition :css="false" @enter="footerEnter" @leave="footerLeave">
                    <PendingRequestForm
                        v-if="hasAnswerablePendingRequest"
                        ref="pendingFormRef"
                        :session-id="sessionId"
                        :pending-request="pendingRequest"
                        :pending-count="pendingRequests.length"
                        @request-open="setOpenBlock('pending', { focus: true })"
                        @request-collapse="collapsePendingRequest"
                    />
                </Transition>
                <EphemeralActionsBar :session-id="sessionId" />
            </template>
            <!-- Unavailable history: nothing may write to this session, so the banner replaces
                 the message input and the hybrid terminal. One exception: a process that already
                 runs and waits on an answerable request keeps its form above the banner, so the
                 user can answer it (or stop the process) instead of leaving it blocked. -->
            <template v-else-if="unavailableReason">
                <Transition :css="false" @enter="footerEnter" @leave="footerLeave">
                    <PendingRequestForm
                        v-if="hasAnswerablePendingRequest"
                        ref="pendingFormRef"
                        :session-id="sessionId"
                        :pending-request="pendingRequest"
                        :pending-count="pendingRequests.length"
                        @request-open="setOpenBlock('pending', { focus: true })"
                        @request-collapse="collapsePendingRequest"
                    />
                </Transition>
                <div v-footer-enter class="stale-banner unavailable-banner">
                    <wa-callout variant="warning">
                        <wa-icon slot="icon" name="circle-exclamation"></wa-icon>
                        <div class="stale-banner-content">
                            <strong>{{ $t('session.history.readOnly') }}</strong>
                            <span>{{ $t('session.history.cannotContinue') }}</span>
                        </div>
                    </wa-callout>
                </div>
            </template>
            <!-- Stale session banner (replaces message input for stale main sessions) -->
            <div v-else-if="isStale && !parentSessionId" v-footer-enter class="stale-banner">
                <wa-callout variant="warning">
                    <wa-icon slot="icon" name="circle-xmark" class="session-state-icon session-state-icon--stale"></wa-icon>
                    <div class="stale-banner-content">
                        <strong>{{ $t('session.history.readOnly') }}</strong>
                        <span>{{ $t('session.history.cleanedUp', { provider: providerLabel }) }}</span>
                    </div>
                </wa-callout>
            </div>
            <!-- Projectless root banner (replaces message input for main sessions of the root project) -->
            <div v-else-if="isProjectlessRootProject && !parentSessionId" v-footer-enter class="stale-banner">
                <wa-callout variant="warning">
                    <wa-icon slot="icon" name="lock"></wa-icon>
                    <div class="stale-banner-content">
                        <strong>{{ $t('session.history.readOnly') }}</strong>
                        <span>{{ $t('session.projectless.rootReadOnly') }}</span>
                    </div>
                </wa-callout>
            </div>
            <!-- Provider disabled banner (replaces message input when the session's provider is disabled) -->
            <div v-else-if="!isProviderEnabled && !parentSessionId" v-footer-enter class="provider-disabled-banner">
                <wa-callout variant="warning">
                    <wa-icon slot="icon" name="circle-pause"></wa-icon>
                    <div class="provider-disabled-content">
                        <strong>{{ $t('session.history.providerDisabled', { provider: providerLabel }) }}</strong>
                        <span>
                            <i18n-t keypath="session.history.enableProvider" scope="global"><template #provider>{{ providerLabel }}</template><template #settings><strong>{{ $t('session.history.providersSettings') }}</strong></template></i18n-t>
                        </span>
                    </div>
                </wa-callout>
            </div>
            <!-- Missing working directory (replaces message input for stopped main sessions) -->
            <div v-else-if="directoryBannerStatus" v-footer-enter class="stale-banner">
                <wa-callout variant="warning">
                    <wa-icon slot="icon" name="circle-exclamation"></wa-icon>
                    <div class="stale-banner-content">
                        <strong>{{ $t('session.history.directoryGone') }}</strong>
                        <span class="directory-banner-path">{{ project?.directory }}</span>
                        <span v-if="directoryBannerStatus === PROJECT_DIRECTORY_STATUS.BLOCKED">{{ $t('session.history.directoryBlocked') }}</span>
                        <div v-else class="directory-banner-actions">
                            <wa-button
                                size="small"
                                variant="brand"
                                :loading="projectDirectory.recreating.value"
                                :disabled="projectDirectory.recreating.value"
                                @click="projectDirectory.recreate(projectId)"
                            >
                                <wa-icon slot="start" name="folder-plus"></wa-icon>
                                {{ $t('session.history.directoryRecreate') }}
                            </wa-button>
                        </div>
                        <span v-if="directoryRecreateError" class="directory-banner-error" role="alert">{{ directoryRecreateError }}</span>
                    </div>
                </wa-callout>
            </div>
            <template v-else>
                <!-- Current goal bar (topmost of the footer stack). Collapsed to a
                     single-line bar by default; opening it (read-only objectives
                     panel) goes through the accordion like the other panels.
                     Hidden once the user dismisses a closed goal; a new goal
                     brings it back. -->
                <Transition :css="false" @enter="footerEnter" @leave="footerLeave">
                    <GoalBlock
                        v-if="currentGoal"
                        ref="goalBlockRef"
                        :session-id="sessionId"
                        :project-id="projectId"
                        :sending-locked="hasAnswerablePendingRequest"
                        @request-open="setOpenBlock('goal', { focus: true })"
                        @request-collapse="goToComposer(true)"
                    />
                </Transition>
                <!-- Pending request form. When multiple parallel requests are pending, the
                     oldest is shown and a counter is displayed for the others. On a main
                     session it stacks above the composer; the two coordinate so at most one
                     is expanded — opening the request reduces the composer (`@expand`),
                     while reducing either leaves the other as-is. On a subagent it stands
                     alone (no composer). On hybrid sessions the same widget renders for
                     answerable requests (dual surface: the TUI dialog stays answerable
                     too, first responder wins); only a request degraded to badge-only
                     (`hybrid_terminal`, GUI channel expired) hides it. -->
                <Transition :css="false" @enter="footerEnter" @leave="footerLeave">
                    <PendingRequestForm
                        v-if="hasAnswerablePendingRequest"
                        ref="pendingFormRef"
                        :session-id="sessionId"
                        :pending-request="pendingRequest"
                        :pending-count="pendingRequests.length"
                        @request-open="setOpenBlock('pending', { focus: true })"
                        @request-collapse="collapsePendingRequest"
                    />
                </Transition>
                <!-- Hybrid CLI sessions: the embedded terminal, with a badge in the
                     block header pointing at pending prompts (the TUI surface).
                     Gated by the hybrid feature flag — see the notice below for the
                     flag-off case (an existing hybrid session on a server where the
                     feature is disabled). -->
                <Transition :css="false" @enter="footerEnter" @leave="footerLeave">
                    <HybridTerminalBlock
                        v-if="isHybridSession && !parentSessionId && settingsStore.isClaudeHybridEnabled"
                        ref="hybridTerminalRef"
                        :session-id="sessionId"
                        @request-open="setOpenBlock('terminal', { focus: true })"
                        @request-collapse="goToComposer(true)"
                        @show-pending-form="setOpenBlock('pending', { focus: true })"
                        @state-change="onHybridTerminalState"
                    />
                </Transition>
                <!-- Hybrid mode disabled on this server: the session is hybrid but
                     the feature is gated off, so the CLI terminal can't run. Show a
                     notice in its place rather than a dead terminal. Its own v-if
                     (the terminal's v-else before): a v-else cannot follow a
                     Transition. -->
                <div
                    v-if="isHybridSession && !parentSessionId && !settingsStore.isClaudeHybridEnabled"
                    v-footer-enter
                    class="hybrid-disabled-notice"
                >
                    <wa-callout variant="warning" size="small">
                        <wa-icon slot="icon" name="triangle-exclamation" variant="classic"></wa-icon>
                        {{ $t('session.history.hybridDisabled') }}
                    </wa-callout>
                </div>
                <!-- Message input (main sessions only). Always rendered so prepared text is
                     preserved. Sending is locked while session computation is pending or an
                     answerable request is open; the textarea remains usable. Opening it reduces
                     the request (`@expand`); both can be reduced at once. On hybrid sessions only
                     the degraded badge-only state (no form, answer happens inside the TUI) keeps
                     sending possible: it would steer or queue in the TUI. -->
                <MessageInput
                    v-if="!parentSessionId && !isEphemeral"
                    ref="messageInputRef"
                    :session-id="sessionId"
                    :project-id="projectId"
                    :sending-locked="composerSendingLock.locked"
                    :sending-locked-reason="composerSendingLock.reason"
                    :sending-locked-presentation="composerSendingLock.presentation"
                    :hide-async-questions="hasAnswerablePendingRequest"
                    :has-panel-above="hasAnswerablePendingRequest || hybridTerminalVisible || !!currentGoal"
                    :terminal-visible="hybridTerminalVisible"
                    :terminal-attention="hybridTerminalAttention"
                    @needs-title="emit('needs-title')"
                    @request-expand="openBlock = 'message-input'"
                    @request-collapse="openBlock = 'none'"
                    @open-terminal="setOpenBlock('terminal', { focus: true })"
                />
            </template>
        </div>

        <!-- Drop zone overlay -->
        <div v-if="sessionLinkOver" class="drop-overlay" aria-hidden="true">
            <div class="drop-overlay-content">
                <wa-icon name="link" style="font-size: 3rem;"></wa-icon>
                <span>{{ $t('session.drop.sessionLink') }}</span>
            </div>
        </div>
        <div v-else-if="dragOverType" class="drop-overlay">
            <div class="drop-overlay-content">
                <wa-icon :name="dragOverType === 'files' ? 'cloud-upload' : 'text-indent-left'" style="font-size: 3rem;"></wa-icon>
                <span>{{ dragOverType === 'files' ? $t('session.drop.files') : $t('session.drop.text') }}</span>
            </div>
        </div>

        <!-- Ephemeral text selection comment widget (teleported to body to avoid overflow clipping) -->
        <Teleport to="body">
            <TextSelectionComment
                v-if="textSelectionPosition"
                ref="textSelectionCommentRef"
                :selected-text="textSelectionText"
                :position="textSelectionPosition"
                :metadata="textSelectionMetadata"
                read-origin="rendered"
                focus-composer-on-add
                @close="closeTextSelectionComment"
            />
        </Teleport>
    </div>
</template>

<style scoped>
.session-event-history-status {
    padding: var(--wa-space-xs) var(--wa-space-m);
    text-align: center;
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

.ephemeral-notice { margin: 0.75rem; flex-shrink: 0; }
.session-items-list {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-height: 0;
    overflow: hidden;
    position: relative;
    /* The maximized pending request card's corners follow the host card's clip: in a
       panel card, under a tab bar or a header, the list reaches its bottom corners only. */
    --pending-maximized-radius: 0 0 var(--panel-inner-radius) var(--panel-inner-radius);
}
/* The ephemeral session's list is the card itself: all four corners. */
.session-items-list.panel-card {
    --pending-maximized-radius: var(--panel-inner-radius);
}

/* Drop zone visual feedback */
.session-items-list.drag-over {
    outline: 3px dashed var(--wa-color-primary);
    outline-offset: -3px;
}

.drop-overlay {
    position: absolute;
    inset: 0;
    background: rgba(0, 0, 0, 0.5);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 100;
    pointer-events: none;
}

.drop-overlay-content {
    display: flex;
    flex-direction: column;
    align-items: center;
    /* A narrow chat wraps the label: keep it off the edges. */
    padding-inline: var(--wa-space-l);
    text-align: center;
    gap: var(--wa-space-m);
    color: white;
    font-size: var(--wa-font-size-xl);
    font-weight: 500;
}

/* The chat stage positions both the toolbar and the bottom shadow. */
.chat-scroll-area {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-height: 0;
}

/* Keep the shadow against the footer even when the activity line wraps. */
.chat-bottom-shadow {
    position: absolute;
    inset-inline: 0;
    bottom: 0;
    margin: 0;
}

.session-items {
    flex: 1;
    min-height: 0;
    --scroller-block-padding: var(--wa-space-2xl);
    padding-bottom: var(--scroller-block-padding);
    /* No horizontal scrollbar flash while a user message enters from the right: no
       row is wider than the scroller (wide content scrolls inside its own card). */
    overflow-x: hidden;
    transition: opacity var(--motion-dur-2) var(--motion-ease);
}

/* Expanding can introduce a scrollbar. Reserve its width so visible text keeps
   the same line breaks before and after the toggle. */
.session-items.user-message-clamp-enabled {
    scrollbar-gutter: stable;
}

.chat-activity {
    flex: none;
    /* Align the last status line with the navigation chevrons, including when
       the status wraps or the navigation button is hidden. */
    padding: 0 var(--wa-space-m) var(--wa-space-s);
}

.chat-activity::before {
    content: '';
    display: block;
    /* With one status line, the dock spans the toggle plus equal gaps above
       and below it. Further lines grow upward with the same top spacing. */
    font-size: var(--wa-font-size-s);
    height: max(0px, calc(2 * var(--chat-nav-inset) + var(--wa-form-control-height) * var(--chat-nav-scale)
        - 1.5 * var(--wa-font-size-m) - var(--wa-space-s)));
}

.chat-activity.has-navigation {
    padding-right: var(--wa-form-control-height);
}

/* At large font sizes a wrapped status can exceed the whole stage. Keep its
   last line against the composer when the message list has shrunk to zero. */
.chat-stage.has-activity {
    justify-content: flex-end;
}

/* Keep the final layout measurable while the chat takes its initial position. */
.session-items.initial-scrolling,
.chat-activity.initial-scrolling {
    visibility: hidden;
    opacity: 0;
}

/* The chat's stage (states + scroll area + skeleton overlay): the branches keep a
   flex-column parent. */
.chat-stage {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    position: relative;
    /* Squeezed to nothing (a phone with its keyboard open, the footer taller than the room
       left): the scroller keeps its minimum height and would spill under the footer, whose
       translucent fields then show the chat through. Clip it to the stage. */
    overflow: clip;
}

.chat-skeleton-area {
    flex: 1;
    min-height: 0;
}

.chat-skeleton-overlay {
    position: absolute;
    inset: 0;
}

.chat-slow-notice {
    position: absolute;
    top: var(--wa-space-l);
    left: 50%;
    transform: translateX(-50%);
    width: min(440px, calc(100% - 2rem));
    z-index: 2;
}

.chat-slow-notice-copy {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
}

.chat-slow-notice-enter-active,
.chat-slow-notice-leave-active {
    transition: opacity var(--wa-transition-normal, 200ms) ease;
}

.chat-slow-notice-enter-from,
.chat-slow-notice-leave-to {
    opacity: 0;
}

.empty-state {
    flex: 1;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-s);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-l);
}

.compute-pending-state {
    flex: 1;
    padding: var(--wa-space-l);
    display: flex;
    align-items: center;
    justify-content: center;
}

.compute-pending-state wa-callout {
    max-width: 500px;
}

.compute-pending-copy {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
}

.session-footer {
    position: relative;
    overflow-y: auto;
    > wa-divider {
        --width: var(--divider-size);
        --spacing: 0;
    }
}
.session-footer:has(.pending-request-form.maximized),
.session-footer:has(.hybrid-terminal-block.maximized),
.session-footer:has(.goal-block.maximized) {
    position: static;
}
/* A block restoring from maximized (footer motion, step 7d) is held absolute for the run:
   same containing block (the list), and the footer's overflow does not clip it. */
.session-footer:has([data-footer-restoring]) {
    position: static;
}

.stale-banner {
    padding: var(--wa-space-s);
}

.hybrid-disabled-notice {
    padding: var(--wa-space-s);
}

.stale-banner-content {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
}

.directory-banner-path {
    font-family: var(--wa-font-family-code);
    font-size: var(--wa-font-size-s);
    overflow-wrap: anywhere;
}

.directory-banner-actions {
    margin-top: var(--wa-space-2xs);
}

/* A narrow screen wraps the long label: wa-button fixes its height and forbids wrapping. */
.directory-banner-actions wa-button {
    max-width: 100%;
}

.directory-banner-actions wa-button::part(base) {
    height: auto;
    min-height: var(--wa-form-control-height);
    padding-block: var(--wa-space-xs);
    line-height: var(--wa-line-height-condensed);
    white-space: normal;
}

.directory-banner-error {
    color: var(--wa-color-danger-on-quiet);
}

.provider-disabled-banner {
    padding: var(--wa-space-s);
}

.provider-disabled-content {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
}

</style>
