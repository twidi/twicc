import { i18n } from '../i18n/index.js'
import { claimBrowserSender } from '../utils/browserSendIdentity.js'
import { generateUUID } from '../utils/crypto.js'
import { configureTelemetry, setTelemetryEpoch, reportClient } from '../utils/telemetryClient.js'
import { localUiMessage } from '../i18n/uiMessages.js'
import { remoteUiMessage } from '../i18n/remoteMessages.js'
import { useSummariesStore } from '../stores/summaries'
import { handleAgentEvent } from '../utils/agentLinkIndex'
import { isLaunchedEphemeral } from '../utils/ephemeralSessions'
import { noteRowFrame, noteRowRemoval } from '../utils/rootRowsReread.js'
// frontend/src/composables/useWebSocket.js

import { ref, watch, h, defineAsyncComponent, onScopeDispose } from 'vue'
import { useWebSocket as useVueWebSocket, useDebounceFn, useIntervalFn, useThrottleFn } from '@vueuse/core'
import { useRoute } from 'vue-router'
import { useDataStore } from '../stores/data'
import { applySessionItemsAdded } from './wsSessionItems'
import { applyBackgroundWork, shouldNotifyProcessState } from './wsProcessState'
import { useSharesStore } from '../stores/shares'
import { useAuthStore } from '../stores/auth'
import { useReconciliation } from './useReconciliation'
import { toast } from './useToast'
import { computeUsageData, formatExtraUsageAmount } from '../utils/usage'
import { useSettingsStore } from '../stores/settings'
import { getProviderHelpers, getProviderLabel, getProviderIcon, getProviderIconColor, getProviderWsHandler, getProviderStore } from '../providers'
import { playNotificationSound, sendBrowserNotification, isPageActive } from '../utils/notificationSounds'
import { installPresenceHeartbeat, isLocallyPresent } from '../utils/presence'
import { handleResyncRequired } from '../utils/resync'
import { truncateTitle } from '../utils/truncate'
import { peerMessageRouting, peerRoutingText } from '../utils/peerMessageRouting'
import { toWorkspaceProjectId } from '../utils/workspaceIds'
import { getUpdateInstructions } from '../utils/updateInstructions.js'
import { createUpdateReminder, UPDATE_REMINDER_KEY } from '../utils/updateReminder.js'
import { getProcessStateNotificationEffects, getUserTurnNotificationText } from '../utils/processStateNotifications.js'
import { buildTitleSuggestionRequest } from '../utils/titleSuggestion.js'
import { autoResumeMutesNotifications } from '../utils/autoResume.js'
import { isProjectlessProjectId } from '../utils/projectless.js'

// Lazy (async) toast body for peer events — toast.custom detects a component
// via its `setup` key, which an async wrapper has (see useToast.js precedent
// with SessionToastContent). Keeps the peer components out of the main chunk.
const PeerToastContent = defineAsyncComponent(() => import('../components/peer/PeerToastContent.vue'))

// A burst of artifact file edits doesn't carry fresh share "outdated" state
// (source_updated_at is computed server-side only when a share is serialized), so
// debounce-refresh the shares once edits settle — gated on an artifact share
// actually existing, to avoid an idle refetch. Keeps the per-row "outdated" tag,
// the "Push update to all" banner and the warning-tinted share buttons live.
const refreshSharesOnArtifactChange = useDebounceFn(() => {
    const shares = useSharesStore()
    if (shares.list.some((s) => s.kind === 'artifact')) shares.loadShares()
}, 1500)

// WebSocket close code sent by backend when authentication fails
const WS_CLOSE_AUTH_FAILURE = 4001

// Initialized by the app's single WebSocket composable instance.
let updateReminder = null

// Module-level state, preserved across HMR reloads via import.meta.hot.
// Without this, Vite HMR resets these variables to their initial values,
// causing "WebSocket not initialized" errors even though the connection is alive.
const __hmrState = import.meta.hot?.data ?? {}
__hmrState.browserSender ??= claimBrowserSender(window)

// Module-level reference to the WebSocket send function
// Allows components to access it without going through the composable
if (!('wsSendFn' in __hmrState)) __hmrState.wsSendFn = null

// Track whether the last close was due to auth failure.
// When true, auto-reconnect is suppressed until explicitly reset.
if (!('lastCloseWasAuthFailure' in __hmrState)) __hmrState.lastCloseWasAuthFailure = false

// Server version received on first WebSocket connection.
// Compared on reconnections to detect backend upgrades.
if (!('serverVersion' in __hmrState)) __hmrState.serverVersion = null

// Debounced function for user draft notifications (10 seconds)
// This prevents spamming the server while still keeping the process alive
if (!('debouncedDraftNotifications' in __hmrState)) __hmrState.debouncedDraftNotifications = new Map() // sessionId -> debouncedFn

// Throttled functions for session_viewed notifications (30 seconds per session)
// First call passes immediately, subsequent calls are throttled
if (!('throttledViewedNotifications' in __hmrState)) __hmrState.throttledViewedNotifications = new Map() // sessionId -> throttledFn

// Cancelled session_viewed throttles — prevents trailing calls from firing after mark-unread
if (!('cancelledViewedThrottles' in __hmrState)) __hmrState.cancelledViewedThrottles = new Set() // sessionId

// Active user_turn toast tracking — prevents duplicates, allows cleanup from SessionToastContent
if (!('activeUserTurnToasts' in __hmrState)) __hmrState.activeUserTurnToasts = new Set() // sessionId

// Route's current session id, kept in sync by useWebSocket()'s watcher.
// Used by the visibility listener to know which session to flush/mark on
// tab focus/blur transitions, independent of any Vue component lifecycle.
if (!('currentRouteSessionId' in __hmrState)) __hmrState.currentRouteSessionId = null

// Previous active-state of the page, for detecting transitions in the
// visibility listener. Initialised to the current state on first module load.
if (!('lastVisibilityActive' in __hmrState)) __hmrState.lastVisibilityActive = isPageActive()

// Timestamp of the last message received on the WebSocket, plus the live
// status ref / open function of the current useWebSocket() instance. Used by
// the visibility probe below to detect a zombie socket. Kept on __hmrState so
// the module-level listener keeps working across HMR reloads.
if (!('lastWsMessageAt' in __hmrState)) __hmrState.lastWsMessageAt = 0
if (!('wsStatusRef' in __hmrState)) __hmrState.wsStatusRef = null
if (!('wsOpenFn' in __hmrState)) __hmrState.wsOpenFn = null
if (!('wsCloseFn' in __hmrState)) __hmrState.wsCloseFn = null
if (!('wsProbeInFlight' in __hmrState)) __hmrState.wsProbeInFlight = false

// How long the visibility probe waits for ANY inbound traffic before declaring
// the socket dead. Matches the heartbeat's pongTimeout.
const WS_PROBE_TIMEOUT_MS = 5000

// After closing a zombie socket, how long to wait for its onclose to land
// before force-reopening anyway.
const WS_PROBE_REOPEN_DEADLINE_MS = 2000

/**
 * Liveness probe, fired when the page becomes visible/focused again.
 *
 * On mobile, a socket silently killed during sleep can still read as OPEN
 * after wake-up: without this probe the connection dot stays green with NO
 * data flowing until the 30s heartbeat finally times out (~35s of stale UI
 * and no reconciliation). Send an immediate ping; if nothing at all comes
 * back within the timeout, force a reconnect cycle — which triggers the
 * usual reconciliation on reopen.
 */
function probeConnectionAlive() {
    if (__hmrState.wsProbeInFlight) return
    if (__hmrState.wsStatusRef?.value !== 'OPEN' || !__hmrState.wsSendFn) return

    __hmrState.wsProbeInFlight = true
    const receivedBefore = __hmrState.lastWsMessageAt
    try {
        __hmrState.wsSendFn(JSON.stringify({ type: 'ping' }))
    } catch {
        // Sending may throw synchronously on a dead socket — the timeout
        // below handles the reopen either way.
    }
    setTimeout(() => {
        __hmrState.wsProbeInFlight = false
        const gotTraffic = __hmrState.lastWsMessageAt > receivedBefore
        if (gotTraffic || __hmrState.wsStatusRef?.value !== 'OPEN') return

        console.warn('[ws] no traffic after visibility probe — recycling zombie socket')
        // Close first, reopen only once the old socket's onclose has landed:
        // calling open() right away would race that stale onclose, which sets
        // the status to CLOSED unconditionally — it could land AFTER the new
        // socket reports OPEN and leave the app believing it is disconnected
        // while the fresh socket is alive.
        __hmrState.wsCloseFn?.()
        const deadline = Date.now() + WS_PROBE_REOPEN_DEADLINE_MS
        const reopenWhenClosed = () => {
            if (__hmrState.wsStatusRef?.value === 'CLOSED' || Date.now() > deadline) {
                __hmrState.wsOpenFn?.()
            } else {
                setTimeout(reopenWhenClosed, 50)
            }
        }
        reopenWhenClosed()
    }, WS_PROBE_TIMEOUT_MS)
}

// Lazy-cached reference to the workspaces store factory. The static import is
// avoided to prevent a useWebSocket.js ↔ workspaces.js circular dependency
// (workspaces.js → data.js, and other modules in that subgraph end up needing
// this composable). Used synchronously by the `session_updated` permissive
// guard once resolved; until then the guard simply falls back to the existing
// project/all-projects checks.
let _useWorkspacesStoreRef = null
import('../stores/workspaces')
    .then(({ useWorkspacesStore }) => { _useWorkspacesStoreRef = useWorkspacesStore })
    .catch(err => console.warn('Failed to preload workspaces store reference', err))

// Permissive guard: `true` if `projectId` belongs to any workspace whose
// sessions have been fetched (the workspace scope `ws:<id>` is in
// `localState.projects` with `sessionsFetched=true`). Returns `false` until
// the lazy reference above resolves — in that window the existing
// `areProjectSessionsFetched` / `areAllProjectsSessionsFetched` checks still
// apply, so the fallback is consistent with prior behavior.
function isProjectInFetchedWorkspace(projectId, dataStore) {
    if (!_useWorkspacesStoreRef) return false
    const wsStore = _useWorkspacesStoreRef()
    for (const ws of wsStore.workspaces) {
        if (!ws.projectIds.includes(projectId)) continue
        if (dataStore.areProjectSessionsFetched(toWorkspaceProjectId(ws.id))) {
            return true
        }
    }
    return false
}

// Install the visibility/focus listener once at module load. HMR-safe: the
// flag survives reloads via __hmrState, so we never attach duplicates.
//
// Semantics: a session is "viewed" only while the tab is actually visible AND
// the OS window has focus. On every transition we update last_viewed_at for
// the session currently on the SPA route:
// - becoming inactive → flush with NOW (capture "I was watching up to here"
//   before going dark, so a pending throttle trailing that fires later doesn't
//   matter — and the listener's call uses _sendSessionViewed directly to
//   bypass the gates installed in notifySessionViewed / forceNotifySessionViewed)
// - becoming active → mark with NOW (the user is back, anything new in the
//   meantime that survived the gates can be cleared from the unread state)
if (!__hmrState.visibilityListenerInstalled) {
    const handleVisibilityChange = () => {
        const nowActive = isPageActive()
        const wasActive = __hmrState.lastVisibilityActive
        __hmrState.lastVisibilityActive = nowActive
        if (nowActive === wasActive) return
        // Coming back to the page: make sure the socket is actually alive
        // (a zombie OPEN socket after mobile sleep would otherwise sit green
        // and silent until the heartbeat times out).
        if (nowActive) probeConnectionAlive()
        const sessionId = __hmrState.currentRouteSessionId
        if (!sessionId) return
        if (wasActive && !nowActive) {
            _sendSessionViewed(sessionId, 'tab-hide-flush')
        } else {
            _sendSessionViewed(sessionId, 'tab-reactivated')
        }
    }
    document.addEventListener('visibilitychange', handleVisibilityChange)
    window.addEventListener('focus', handleVisibilityChange)
    window.addEventListener('blur', handleVisibilityChange)
    __hmrState.visibilityListenerInstalled = true
}

// Install the presence heartbeat once at module load (HMR-safe via __hmrState).
// It pings the backend while a human is active here so "away-only" external
// notifications are held while you're at a TwiCC client. Pings are best-effort:
// the wrapper drops them silently while the WS is down (routine on mobile
// backgrounding/reconnect) instead of going through sendWsMessage, which would
// log a "not initialized" warning on every attempt. Presence resumes on the
// next ping after reconnect.
if (!__hmrState.presenceHeartbeatInstalled) {
    installPresenceHeartbeat(
        (data) => {
            if (__hmrState.wsSendFn) sendWsMessage(data)
            reportClient({ locale: i18n.global.locale.value })
        },
        // On resumed local activity, refresh "viewed" for the session currently
        // on the route. Covers the case where the user steps away and returns
        // without any focus/visibility change (the window stayed focused), which
        // no other path would catch — otherwise the session would stay falsely
        // unread while the user is looking right at it. Throttled + gated inside
        // notifySessionViewed; the resolved isPageActive() holds because input
        // only reaches a focused, visible tab.
        () => {
            const sessionId = __hmrState.currentRouteSessionId
            if (sessionId) notifySessionViewed(sessionId, 'presence-active')
        },
    )
    __hmrState.presenceHeartbeatInstalled = true
}

/**
 * Reactive flag: true when a backend version change was detected.
 * Used by App.vue to show the reload dialog.
 */
export const versionMismatchDetected = ref(false)

/**
 * Send a JSON message through the WebSocket connection.
 * Returns false if not connected.
 * @param {object} data - The data to send (will be JSON-stringified)
 * @param {object} options - Set buffer:false to require immediate socket dispatch.
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function sendWsMessage(data, { buffer = true } = {}) {
    if (!__hmrState.wsSendFn) {
        console.warn('WebSocket not initialized, cannot send message')
        return false
    }
    // Structured sends must roll back when disconnected, never enter the reconnect buffer.
    // A socket that throws did not send the frame: report it like a closed one.
    try {
        if (!buffer) return __hmrState.wsSendFn(JSON.stringify(data), false)
        __hmrState.wsSendFn(JSON.stringify(data))
        return true
    } catch (error) {
        console.warn('WebSocket send failed:', error)
        return false
    }
}

/** Check one shared request at a time, only when a local audit would change its snapshot. */
let sharedSendLookup = Promise.resolve()
export function readSharedSendState(sessionId, sendId) {
    sharedSendLookup = sharedSendLookup.then(() => new Promise(resolve => {
        const requestId = generateUUID()
        const finish = result => {
            clearTimeout(timer)
            window.removeEventListener('twicc:session-move-result', receive)
            resolve(result)
        }
        const receive = ({ detail }) => {
            if (detail.request_id === requestId && detail.session_id === sessionId) finish(detail.send_state ?? null)
        }
        const timer = setTimeout(() => finish(null), 5000)
        window.addEventListener('twicc:session-move-result', receive)
        if (!sendWsMessage({ type: 'session_move_check_send', session_id: sessionId, request_id: requestId,
            send_id: sendId }, { buffer: false })) finish(null)
    }))
    return sharedSendLookup
}

/**
 * Kill a running Claude process by session ID.
 * Only processes in 'starting' or 'assistant_turn' state can be killed.
 * The state change to 'dead' will be received via the process_state message.
 * @param {string} sessionId - The session ID of the process to kill
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function killProcess(sessionId, { force = false } = {}) {
    return sendWsMessage({
        type: 'kill_process',
        session_id: sessionId,
        force,
    })
}

/**
 * Stop a running subagent (Task) via the SDK's stop_task.
 * @param {string} sessionId - The parent session ID that spawned the subagent
 * @param {string} subagentId - The subagent ID (from AgentLink)
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function stopSubagent(sessionId, subagentId) {
    return sendWsMessage({
        type: 'stop_subagent',
        session_id: sessionId,
        subagent_id: subagentId
    })
}

/**
 * Interrupt a session's current turn WITHOUT killing the process.
 * Aborts whatever the agent is doing now and drops it back to USER_TURN,
 * ready for the next message. Only meaningful while in ASSISTANT_TURN; the
 * backend no-ops otherwise. The resulting state arrives via process_state.
 * @param {string} sessionId - The session whose current turn to interrupt
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function interruptSession(sessionId) {
    return sendWsMessage({
        type: 'interrupt_session',
        session_id: sessionId,
    })
}

/**
 * Request a title suggestion for a session.
 * The result will arrive via WebSocket as title_suggested message.
 * @param {string} sessionId - The session ID (draft or canonical)
 * @param {string|null} prompt - Optional prompt text (for draft/new sessions)
 * @param {string} systemPrompt - System prompt with {text} placeholder
 * @param {Object} [options]
 * @param {string} [options.model] - Title model to use instead of the effective
 *     setting (a one-off choice: the setting is not touched).
 * @param {boolean} [options.noFallback] - Fail instead of using another provider.
 * @returns {boolean} - True if message was sent, false if no provider could be resolved or WS is down
 */
export function requestTitleSuggestion(sessionId, prompt = null, systemPrompt, options = {}) {
    // ``provider`` travels in the payload because draft sessions don't exist in
    // the backend DB yet — the backend can't resolve them via the ``Session``
    // table, so the frontend (which knows the provider from draft creation
    // onwards) hands it over explicitly. Resolved against the same store entry
    // for both draft and real sessions.
    const provider = useDataStore().getSession(sessionId)?.provider
    if (!provider) {
        console.warn(`[useWebSocket] requestTitleSuggestion: unknown provider for session ${sessionId}`)
        return false
    }
    const message = buildTitleSuggestionRequest({
        sessionId,
        provider,
        systemPrompt,
        prompt,
        // The EFFECTIVE model, not the stored one: a forced choice whose
        // provider is disabled already displays as the other provider's model
        // in settings, so asking for it here would make the backend report a
        // fallback the user was never shown as one. The backend keeps its own
        // fallback for what only it can see (quota, errors, hot toggles).
        titleSuggestionModel: options.model || useSettingsStore().getEffectiveTitleSuggestionModel,
        noFallback: options.noFallback,
    })
    return sendWsMessage(message)
}

/**
 * Notify the server that the user is actively preparing a message.
 * This resets the inactivity timeout for the process.
 * Debounced to 10 seconds per session to avoid spamming.
 * @param {string} sessionId - The session ID
 */
export function notifyUserDraftUpdated(sessionId) {
    if (!sessionId) return

    // Get or create debounced function for this session
    if (!__hmrState.debouncedDraftNotifications.has(sessionId)) {
        const debouncedFn = useDebounceFn(() => {
            sendWsMessage({
                type: 'user_draft_updated',
                session_id: sessionId
            })
        }, 10000) // 10 seconds debounce
        __hmrState.debouncedDraftNotifications.set(sessionId, debouncedFn)
    }

    // Call the debounced function
    __hmrState.debouncedDraftNotifications.get(sessionId)()
}

/**
 * Send a session_viewed message to the backend and update the store optimistically.
 * @param {string} sessionId - The session ID
 * @param {string} reason - Why this notification is being sent (for debugging)
 */
function _sendSessionViewed(sessionId, reason) {
    sendWsMessage({
        type: 'session_viewed',
        session_id: sessionId,
        viewed_at: new Date().toISOString(),
        reason,
    })
    // Optimistic update: set last_viewed_at locally immediately
    const store = useDataStore()
    const session = store.getSession(sessionId)
    if (session) {
        store.updateSession({ ...session, last_viewed_at: new Date().toISOString() })
    }
}

/**
 * Notify the server that the user is viewing a session.
 * Updates last_viewed_at in the database for "unread" detection.
 * Throttled to 30 seconds per session: first call fires immediately (leading),
 * and a trailing call is guaranteed at the end of the window if any calls
 * were made during the throttle period. This ensures last_viewed_at stays
 * fresh even when content arrives shortly after navigation.
 * @param {string} sessionId - The session ID
 * @param {string} reason - Why this notification is being sent (for debugging)
 * @param {object} [options]
 * @param {boolean} [options.requirePresence=false] - When true, only mark viewed
 *   if a human is genuinely present here (isLocallyPresent()), not merely if the
 *   tab is visible+focused. Use for passive auto-marks so an unattended desktop
 *   does not steal the global last_viewed_at from the user's actual device.
 */
export function notifySessionViewed(sessionId, reason, { requirePresence = false } = {}) {
    if (!sessionId) return
    // Skip when the page is not actively watched (tab hidden or window unfocused).
    // The visibility listener installed at module load handles flushing on hide
    // and re-marking on return, so there's nothing more to do here.
    if (!isPageActive()) return
    // For passive auto-marks (assistant finished, items streaming in), also
    // require a genuinely present human on this device — a tab left visible+
    // focused but unattended must NOT advance the (global) last_viewed_at, or it
    // steals "read" from the device where the user actually is. Explicit marks
    // (navigation, focus return) pass requirePresence=false and are unaffected.
    if (requirePresence && !isLocallyPresent()) return

    // Clear any cancellation from a previous mark-unread action
    __hmrState.cancelledViewedThrottles.delete(sessionId)

    // Store the latest reason + presence requirement so the throttled callback can use them
    __hmrState.lastViewedReason = __hmrState.lastViewedReason || {}
    __hmrState.lastViewedReason[sessionId] = reason
    __hmrState.lastViewedRequirePresence = __hmrState.lastViewedRequirePresence || {}
    __hmrState.lastViewedRequirePresence[sessionId] = requirePresence

    // Get or create throttled function for this session
    if (!__hmrState.throttledViewedNotifications.has(sessionId)) {
        const throttledFn = useThrottleFn(() => {
            // Skip if cancelled by mark-unread (trailing call after cancellation)
            if (__hmrState.cancelledViewedThrottles.has(sessionId)) return
            // Skip a trailing call that fires after the user has left the page —
            // the timestamp would otherwise mask new content that arrived while
            // the tab was hidden, leaving the session falsely marked as read.
            if (!isPageActive()) return
            // Same presence requirement on the trailing edge: the user may have
            // stepped away during the 30s window while the tab kept focus.
            if (__hmrState.lastViewedRequirePresence?.[sessionId] && !isLocallyPresent()) return
            _sendSessionViewed(sessionId, __hmrState.lastViewedReason?.[sessionId] || 'throttle-trailing')
        }, 30000, true) // 30s throttle, trailing=true (leading=true by default)
        __hmrState.throttledViewedNotifications.set(sessionId, throttledFn)
    }

    // Call the throttled function
    __hmrState.throttledViewedNotifications.get(sessionId)()
}

/**
 * Force-send a session_viewed notification, bypassing the throttle.
 * Used when leaving a session (onDeactivated) to ensure last_viewed_at
 * is up to date before the session becomes visible in the sidebar as potentially unread.
 * @param {string} sessionId - The session ID
 * @param {string} reason - Why this notification is being sent (for debugging)
 * @param {object} [options]
 * @param {boolean} [options.requirePresence=false] - See notifySessionViewed.
 */
export function forceNotifySessionViewed(sessionId, reason, { requirePresence = false } = {}) {
    if (!sessionId) return
    // Skip when the page is not actively watched. The visibility listener
    // already handles flushing/marking on tab transitions, so all the public
    // entry points stay gated symmetrically — only the listener bypasses.
    if (!isPageActive()) return
    // Passive auto-marks (assistant finished) also require a present human, so
    // an unattended-but-focused desktop does not advance the global last_viewed_at.
    if (requirePresence && !isLocallyPresent()) return
    // Skip if cancelled by mark-unread (e.g. onDeactivated fires after mark-unread navigates away)
    if (__hmrState.cancelledViewedThrottles.has(sessionId)) return
    // Cancel any pending trailing throttle call to prevent a stale session_viewed
    // from firing after the user has left this session. Deleting from the Map
    // prevents reuse, and adding to the cancel Set ensures the trailing callback
    // (whose timer is still alive inside useThrottleFn) is skipped when it fires.
    __hmrState.throttledViewedNotifications.delete(sessionId)
    __hmrState.cancelledViewedThrottles.add(sessionId)
    _sendSessionViewed(sessionId, reason)
}

/**
 * Mark a session as read or unread.
 * Mark as read: sets last_viewed_at = now.
 * Mark as unread: sets last_new_content_at = now, clears last_viewed_at.
 * The backend broadcasts session_updated to all clients after the change.
 * @param {string} sessionId - The session ID
 * @param {boolean} unread - True to mark as unread, false to mark as read
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function markSessionReadState(sessionId, unread) {
    if (!sessionId) return false
    return sendWsMessage({
        type: 'mark_session_read_state',
        session_id: sessionId,
        unread,
    })
}

/**
 * Cancel any pending session_viewed throttle for a session.
 * Called when marking a session as unread to prevent a trailing
 * throttle call from immediately resetting last_viewed_at.
 * @param {string} sessionId - The session ID
 */
export function cancelSessionViewedThrottle(sessionId) {
    __hmrState.throttledViewedNotifications.delete(sessionId)
    __hmrState.cancelledViewedThrottles.add(sessionId)
}

/**
 * Remove a session from the active user_turn toast tracking.
 * Called by SessionToastContent when the toast is dismissed (auto or manual).
 * @param {string} sessionId - The session ID
 */
export function clearUserTurnToast(sessionId) {
    __hmrState.activeUserTurnToasts.delete(sessionId)
}

/**
 * Send synced settings to the backend for persistence in settings.json.
 * The backend broadcasts an accepted update to all connected clients.
 * @param {Object} settings - The synced settings key-value pairs
 * @param {number} baseVersion - The current settings version
 * @param {string} [requestId] - Correlation ID for one direct result
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function sendSyncedSettings(settings, baseVersion, requestId) {
    return sendWsMessage({
        type: 'update_synced_settings', settings, baseVersion, request_id: requestId,
    })
}

/**
 * Send workspaces to the backend for persistence.
 * The backend will broadcast the updated workspaces to all connected clients.
 * @param {Array} workspaces - The workspaces array
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function sendWorkspaces(workspaces) {
    sendWsMessage({ type: 'update_workspaces', workspaces })
}

/**
 * Send the named-layouts catalog to the backend for persistence.
 * The backend overwrites layouts.json and broadcasts the catalog to all clients.
 * @param {Array} layouts - The layouts array
 */
export function sendLayouts(layouts) {
    sendWsMessage({ type: 'update_layouts', layouts })
}

/**
 * Send the home-pages configuration to the backend for persistence.
 * The backend sanitizes it, overwrites homes.json and broadcasts it to all clients.
 * @param {Object} config - { homes, defaultHomeId, hiddenHomeIds, order }
 */
export function sendHomes(config) {
    sendWsMessage({ type: 'update_homes', config })
}

/**
 * Send terminal config to the backend for persistence.
 * The backend will broadcast the updated config to all connected clients.
 * @param {Object} config - The terminal config key-value pairs
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function sendTerminalConfig(config) {
    return sendWsMessage({ type: 'update_terminal_config', config })
}

/**
 * Send message snippets config to the backend for persistence.
 * The backend will broadcast the updated config to all connected clients.
 * @param {Object} config - The message snippets config
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function sendMessageSnippetsConfig(config) {
    return sendWsMessage({ type: 'update_message_snippets', config })
}

/**
 * Send the text-to-speech config to the backend for persistence.
 * The backend will broadcast the updated config to all connected clients.
 * @param {Object} config - ``{ active_id, configs }``
 * @returns {boolean} - True if message was sent, false if not connected
 */
export function sendTtsConfig(config) {
    return sendWsMessage({ type: 'update_tts_config', config })
}

/**
 * Push a provider's agent settings presets config to the backend for
 * persistence. The backend writes it to the per-provider presets file
 * (resolved via ``BaseProviderHelpers.get_settings_presets_path``) and
 * broadcasts ``agent_settings_presets_updated`` to every connected
 * client.
 * @param {string} provider - Provider wire key (e.g. ``"claude_code"``)
 * @param {Object} config - ``{ presets: [...] }``
 * @returns {boolean} True if message was sent, false if not connected.
 */
export function sendUpdateAgentSettingsPresets(provider, config) {
    return sendWsMessage({ type: 'update_agent_settings_presets', provider, config })
}

/**
 * Push the seen-tips state to the backend for persistence and broadcast.
 * @param {Object} seenTips - { <tip_key>: <ISO timestamp> }
 * @returns {boolean} True if message was sent, false if not connected.
 */
export function sendUpdateSeenTips(seenTips) {
    return sendWsMessage({ type: 'update_seen_tips', seen_tips: seenTips })
}

/**
 * Record the user's dismissal of a provider-status toast: the backend
 * persists it in providers-status.json and broadcasts the file, which clears
 * that toast on every tab and device.
 * @param {string} provider - Provider wire key.
 * @param {{ started_at: string, status: string }} episode - The dismissed episode.
 * @returns {boolean} True if the message was sent, false if not connected.
 */
export function sendAcknowledgeProviderStatus(provider, episode) {
    return sendWsMessage({ type: 'acknowledge_provider_status', provider, episode })
}

/**
 * Persist + broadcast the seen-help state (sibling of sendUpdateSeenTips).
 * @param {Object} seenHelp - { <help_key>: <ISO timestamp> }
 * @returns {boolean} True if message was sent, false if not connected.
 */
export function sendUpdateSeenHelp(seenHelp) {
    return sendWsMessage({ type: 'update_seen_help', seen_help: seenHelp })
}

/**
 * Acknowledge that the user has seen the forced changelog for a version.
 * @param {string} version - The version that was displayed
 * @returns {boolean} - True if message was sent
 */
export function sendChangelogSeen(version) {
    return sendWsMessage({
        type: 'changelog_seen',
        version
    })
}

// Pending resolve callbacks for path validation request-response round-trips.
// Kept on __hmrState so a Vite HMR reload of this module doesn't strand the
// WebSocket onMessage handler (captured in the old useWebSocket() closure)
// looking at a freshly-nulled resolver while sendValidate*() in the new
// module instance just wrote to a different one — the symptom is an Apply
// button stuck on its spinner because the response is dispatched but the
// matching Promise never resolves.
if (!('usageDumpPathValidateResolve' in __hmrState)) __hmrState.usageDumpPathValidateResolve = null
if (!('tmuxConfigPathValidateResolve' in __hmrState)) __hmrState.tmuxConfigPathValidateResolve = null
// Usage *file* (read mode) validation can run concurrently for several
// providers, so the resolver is keyed by provider rather than singular.
if (!('usageFileValidateResolvers' in __hmrState)) __hmrState.usageFileValidateResolvers = new Map()
if (!('telemetryPayloadResolve' in __hmrState)) __hmrState.telemetryPayloadResolve = null
if (!('telemetryInstanceIdResetResolve' in __hmrState)) __hmrState.telemetryInstanceIdResetResolve = null

/**
 * Validate a usage dump file path (write mode) on the backend.
 * @param {string} filePath - The file path to validate
 * @returns {Promise<{valid: boolean, message: string}>}
 */
export function sendValidateUsageDumpPath(filePath) {
    return new Promise((resolve) => {
        __hmrState.usageDumpPathValidateResolve = resolve
        const sent = sendWsMessage({ type: 'validate_usage_dump_path', file_path: filePath })
        if (!sent) {
            __hmrState.usageDumpPathValidateResolve = null
            resolve({ valid: false, message: i18n.global.t('session.notifications.notConnected') })
        }
    })
}

/**
 * Validate a usage *read* file path for a given provider on the backend.
 * The reply is dispatched back via ``usage_file_validated`` and routed
 * to this provider's pending resolver.
 * @param {string} provider - Provider wire key (e.g. ``"claude_code"``)
 * @param {string} filePath - The file path to validate
 * @returns {Promise<{valid: boolean, message: string}>}
 */
export function sendValidateUsageFile(provider, filePath) {
    return new Promise((resolve) => {
        __hmrState.usageFileValidateResolvers.set(provider, resolve)
        const sent = sendWsMessage({ type: 'validate_usage_file', provider, file_path: filePath })
        if (!sent) {
            __hmrState.usageFileValidateResolvers.delete(provider)
            resolve({ valid: false, message: i18n.global.t('session.notifications.notConnected') })
        }
    })
}

/**
 * Validate a tmux config file path on the backend.
 * @param {string} filePath - The file path to validate
 * @returns {Promise<{valid: boolean, message: string}>}
 */
export function sendValidateTmuxConfigPath(filePath) {
    return new Promise((resolve) => {
        __hmrState.tmuxConfigPathValidateResolve = resolve
        const sent = sendWsMessage({ type: 'validate_tmux_config_path', file_path: filePath })
        if (!sent) {
            __hmrState.tmuxConfigPathValidateResolve = null
            resolve({ valid: false, message: i18n.global.t('session.notifications.notConnected') })
        }
    })
}

/**
 * Request the last-sent (or a fresh preview, when telemetry has never sent
 * yet) anonymous telemetry payload from the backend.
 * @returns {Promise<{payload: Object|null, sent_at: string|null, preview: boolean}>}
 */
export function requestTelemetryPayload() {
    return new Promise((resolve) => {
        __hmrState.telemetryPayloadResolve = resolve
        const sent = sendWsMessage({ type: 'get_telemetry_payload' })
        if (!sent) {
            __hmrState.telemetryPayloadResolve = null
            resolve({ payload: null, sent_at: null, preview: false })
        }
    })
}

/**
 * Ask the backend to reset (regenerate) the anonymous telemetry instance id.
 * @returns {Promise<{instance_id: string|null}>}
 */
export function requestTelemetryInstanceIdReset() {
    return new Promise((resolve) => {
        __hmrState.telemetryInstanceIdResetResolve = resolve
        const sent = sendWsMessage({ type: 'reset_telemetry_instance_id' })
        if (!sent) {
            __hmrState.telemetryInstanceIdResetResolve = null
            resolve({ instance_id: null })
        }
    })
}

/**
 * Build a notification body string from the enriched WebSocket message.
 * Format: "Project: <name>\nSession: <title>" (both truncated).
 *
 * When the project is a git worktree, the backend also injects
 * project_parent_name; the project line then reads "<parent> › <worktree>"
 * — a plain-text stand-in for the code-branch badge shown in in-app toasts
 * (native OS notifications can't render icons). Each part is truncated
 * shorter so the combined line stays readable.
 *
 * Uses session_title / project_name / project_parent_name injected by the
 * backend so that notifications display correctly even when session data
 * isn't loaded in the frontend store (e.g. on the projects list page).
 *
 * @param {Object} msg - The WebSocket process_state message (with session_title / project_name / project_parent_name)
 * @returns {string}
 */
function buildNotificationBody(msg) {
    const sessionTitle = truncateTitle(msg.session_title, 50)
    let projectName
    if (isProjectlessProjectId(msg.project_id)) {
        // Localized here: the backend's `project_name` is the English name.
        projectName = truncateTitle(useDataStore().getProjectDisplayName(msg.project_id), 50)
    } else {
        projectName = msg.project_parent_name
            ? `${truncateTitle(msg.project_parent_name, 40)} › ${truncateTitle(msg.project_name, 40)}`
            : truncateTitle(msg.project_name, 50)
    }
    return i18n.global.t('session.notifications.body', { project: projectName, session: sessionTitle })
}

/**
 * Sound + browser notification for the single peer event (a message arrived,
 * or an instance asks to pair). The toast is fired by the caller: it is the
 * in-app surface and has no setting, while these two leave the app and do.
 *
 * `onClick` runs after the browser refocuses the tab — no URL is involved, so
 * it can open the inbox or the peers manager directly.
 *
 * @param {string} title
 * @param {string} body
 * @param {Function} onClick
 */
/** A project's text label for a peer notification: its display name, under
 *  its main repository's for a worktree (`main › worktree`), each cut at 40
 *  like the process-state notifications. */
function peerProjectLabel(projectId) {
    const store = useDataStore()
    const project = store.getProject(projectId)
    const name = truncateTitle(store.getProjectDisplayName(projectId), 40)
    const parentId = project?.worktree_of
    return parentId ? `${truncateTitle(store.getProjectDisplayName(parentId), 40)} › ${name}` : name
}

function notifyPeerEvent(title, body, onClick) {
    const settings = useSettingsStore()
    playNotificationSound(settings.notifPeerSound)
    if (settings.notifPeerBrowser) {
        sendBrowserNotification(title, body, onClick)
    }
}

/**
 * Show toast notification and trigger external notifications (sound + browser)
 * for process state changes.
 * @param {Object} msg - The WebSocket process_state message (enriched with session_title / project_name)
 * @param {Object|null} previousState - The previous process state (before update), null if new process
 * @param {Object} route - The current Vue route object (used to suppress toasts when viewing the session)
 */
function notifyProcessStateChange(msg, previousState, route) {
    const sessionId = msg.session_id
    const settings = useSettingsStore()
    const providerLabel = getProviderLabel(msg.provider)
    const ephemeral = msg.extra?.ephemeral === true
    const localSession = ephemeral ? useDataStore().getSession(sessionId) : null
    // A background shell left running turns "finished working"
    // into "finished its turn", plus a detail line counting what still runs.
    const { title: finishedTitle, detail: finishedDetail } = getUserTurnNotificationText({
        providerLabel,
        backgroundShells: msg.background_work_in_progress?.shells,
        ephemeral,
    })
    if (ephemeral && !localSession) return
    if (localSession) msg = { ...msg, session_title: localSession.title || i18n.global.t('session.notifications.ephemeralSession') }
    const isViewingSession = route?.params?.sessionId === sessionId
    const effects = getProcessStateNotificationEffects(msg, previousState, {
        isViewingSession,
        userTurnToastEnabled: settings.notifUserTurnToast,
        userTurnBrowserEnabled: settings.notifUserTurnBrowser,
        pendingRequestBrowserEnabled: settings.notifPendingRequestBrowser,
    })

    // --- Transition to user_turn: "<Provider> finished working" ---
    // If viewing the session, force-update last_viewed_at immediately.
    // This prevents stale state if the user locks their phone or switches
    // apps before the trailing throttle call fires. requirePresence: a
    // desktop left open+focused but unattended must not auto-mark read here.
    if (effects.markViewed && !ephemeral) {
        forceNotifySessionViewed(sessionId, 'process-user-turn', { requirePresence: true })
    }
    // In-app toast when the user is on TwiCC but not viewing this session
    if (effects.showUserTurnToast && !__hmrState.activeUserTurnToasts.has(sessionId)) {
        __hmrState.activeUserTurnToasts.add(sessionId)
        toast.session(sessionId, {
            type: 'info',
            title: localUiMessage(ephemeral ? 'session.notifications.ephemeral'
                : msg.background_work_in_progress?.shells > 0 ? 'session.notifications.turnFinished' : 'session.notifications.finished', { provider: providerLabel }),
            detail: finishedDetail,
            ...(finishedDetail ? { detailMessage: localUiMessage('session.notifications.shells',
                { count: msg.background_work_in_progress.shells }, msg.background_work_in_progress.shells) } : {}),
            duration: 15000,
            dismissOnVisit: true,
            dismissOnRead: true,
            userTurnToast: true,
            showActions: !ephemeral,
        })
    }
    // Sound notification
    if (effects.playUserTurnSound) {
        playNotificationSound(settings.notifUserTurnSound)
    }
    // Browser notification
    if (effects.sendUserTurnBrowser) {
        sendBrowserNotification(
            finishedTitle,
            finishedDetail ? `${buildNotificationBody(msg)}\n${finishedDetail}` : buildNotificationBody(msg),
        )
    }

    // --- Pending request: "<Provider> needs your attention" ---
    // Notify when at least one new pending request appeared (transition from
    // 0 → ≥1, or any growth in count for parallel concurrency-safe tools).
    if (effects.showPendingRequestToast) {
        // Use the freshest (last-arrived) request to title the toast.
        const latest = msg.pending_requests[effects.newPendingCount - 1]
        const pendingTitle = localUiMessage(latest?.request_type === 'ask_user_question'
            ? 'session.notifications.question' : 'session.notifications.approval', { provider: providerLabel })
        // dismissOnVisit only: reaching the session is enough to drop the toast,
        // even with the request still unanswered. Not dismissOnRead — a pending
        // request is not unread content, so that criterion would close the toast
        // at once whenever the session happens to be read.
        toast.session(sessionId, { type: 'warning', title: pendingTitle, dismissOnVisit: true })
    }

    // Sound notification
    if (effects.playPendingRequestSound) {
        playNotificationSound(settings.notifPendingRequestSound)
    }
    // Browser notification
    if (effects.sendPendingRequestBrowser) {
        sendBrowserNotification(
            i18n.global.t('session.notifications.attention', { provider: providerLabel }),
            buildNotificationBody(msg),
        )
    }

    // --- Process death notifications (toast only, unchanged) ---
    if (msg.state === 'dead' && !ephemeral) {
        // Only notify for errors and timeouts, not for normal lifecycle.
        // An error during an auto-resume series past its first failure (or of
        // the resumed turn itself) stays silent: same rule as the backend
        // ``mutes_user_turn`` (design 2026-12-02-provider-error-auto-resume, §4.10).
        // Only the toast is skipped: the failed-send handling below still runs.
        if (msg.kill_reason === 'error') {
            if (!autoResumeMutesNotifications(useDataStore().getSession(sessionId)?.auto_resume)) {
                toast.session(sessionId, {
                    type: 'error',
                    title: localUiMessage('session.notifications.terminated', { provider: providerLabel }),
                    errorMessage: msg.error || undefined,
                    ...(msg.error_ui_message ? { errorMessageDescriptor: remoteUiMessage(msg, msg.error) } : {}),
                    ...(!msg.error ? { errorMessageDescriptor: localUiMessage('session.notifications.unknownError') } : {}),
                })
            }
        } else if (msg.kill_reason === 'timeout_starting') {
            toast.session(sessionId, {
                type: 'error',
                title: localUiMessage('session.notifications.startTimeout', { provider: providerLabel }),
            })
        } else if (msg.kill_reason === 'timeout_assistant_turn') {
            toast.session(sessionId, {
                type: 'warning',
                title: localUiMessage('session.notifications.activityTimeout', { provider: providerLabel }),
            })
        }
        // No per-session toast for kill_reason === 'auth_required':
        // the global "Claude CLI not authenticated" toast and the sidebar
        // callout (driven by useClaudeCodeStore().authenticated) already
        // surface the state, and the dead session itself shows an inline error.

        // If a send was still awaiting its real user_message line when the
        // agent died, the message may never have been processed — offer a
        // manual restore through the composer callout. Late failures are
        // ambiguous (delivery cannot be ruled out), so never auto-restore.
        if (['error', 'startup-failed', 'timeout_starting'].includes(msg.kill_reason)) {
            useDataStore().failPendingSendsForSession(sessionId, {
                code: 'agent_died',
                message: i18n.global.t('session.notifications.agentStoppedBeforeAck'),
                messageKey: 'session.notifications.agentStoppedBeforeAck',
            })
        }
    }
}

/** Show upgrade instructions on an explicit Settings click. */
export function showUpdateToast(version) {
    updateReminder?.showManually(version)
}

// Instructions stay text nodes. The command remains code; translated text never becomes HTML.
const UpdateToastContent = {
    name: 'UpdateToastContent',
    setup() {
        return () => {
            const { before, command, after } = getUpdateInstructions()
            const instructions = [before]
            if (command) instructions.push(' ', h('code', {
                style: { background: 'var(--wa-color-neutral-fill-normal)', color: 'var(--wa-color-neutral-on-normal)',
                    padding: '0.1em 0.4em', borderRadius: '3px', fontSize: '0.9em', overflowWrap: 'anywhere' },
            }, command))
            if (after) instructions.push(' ', after)
            return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '0.4rem', marginTop: '0.25rem' } }, [
                h('span', instructions),
                h('div', { style: { display: 'flex', justifyContent: 'flex-end', marginTop: '0.25rem' } }, [
                    h('wa-button', { size: 'small', variant: 'brand',
                        onClick: () => window.dispatchEvent(new CustomEvent('open-changelog')),
                    }, i18n.global.t('session.notifications.viewChanges')),
                ]),
            ])
        }
    },
}

const ExtraUsageToastContent = {
    name: 'ExtraUsageToastContent',
    props: ['provider', 'extra'],
    setup(props) {
        return () => {
            const label = getProviderLabel(props.provider)
            const icon = getProviderIcon(props.provider)
            const detail = formatExtraUsageStartedDetail(props.extra)
            return h('div', { style: { display: 'flex', flexDirection: 'column', gap: '0.2rem' } }, [
                h('span', { style: { fontWeight: '600', display: 'inline-flex', alignItems: 'center' } }, [
                    ...(icon ? [h('wa-icon', { family: 'brands', name: icon,
                        style: { marginInlineEnd: '0.4em', color: getProviderIconColor(props.provider) || undefined } })] : []),
                    i18n.global.t('session.notifications.extraUsageTitle', { provider: label }),
                ]),
                h('span', i18n.global.t('session.notifications.extraUsageSentence', { provider: label })),
                ...(detail ? [h('span', detail)] : []),
            ])
        }
    },
}

function createUpdateToast(version, onDismiss) {
    return toast.custom(UpdateToastContent, {
        type: 'info',
        title: i18n.global.t('session.notifications.updateAvailable', { version }),
        titleKey: 'session.notifications.updateAvailable',
        titleParams: { version },
        duration: Infinity,
        onManualClear: onDismiss,
    })
}

/**
 * Format the credit-detail line of the "extra usage started" alert from the
 * backend ``extra_usage_started`` event payload.
 *
 * Two display modes, like the sidebar ring: Anthropic-style providers report
 * used/limit credits (``utilization`` set), Codex-style providers report only a
 * remaining balance. When the event carries a currency, the used/limit figures
 * are money rather than credits. Reads the snake_case fields the backend sends.
 *
 * @param {object|null|undefined} extra - The event's ``extra_usage`` block.
 * @returns {string} A short credit-detail line, or '' when no figure is available.
 */
function formatExtraUsageStartedDetail(extra) {
    if (!extra) return ''
    if (extra.utilization != null) {
        const usedAmount = extra.currency
            ? formatExtraUsageAmount(extra.used_credits ?? 0, extra.decimal_places)
            : null
        const numbers = new Intl.NumberFormat(i18n.global.locale.value)
        const used = usedAmount ?? numbers.format(extra.used_credits ?? 0)
        const limit = usedAmount != null
            ? formatExtraUsageAmount(extra.monthly_limit, extra.decimal_places)
            : extra.monthly_limit == null ? null : numbers.format(extra.monthly_limit)
        return i18n.global.t(usedAmount != null
            ? (limit != null ? 'session.notifications.moneyUsedOf' : 'session.notifications.moneyUsed')
            : (limit != null ? 'session.notifications.creditsUsedOf' : 'session.notifications.creditsUsed'),
        { used, limit, currency: extra.currency }, extra.monthly_limit ?? extra.used_credits ?? 0)
    }
    if (extra.remaining_credits != null) {
        return i18n.global.t('session.notifications.creditsRemaining', {
            count: new Intl.NumberFormat(i18n.global.locale.value).format(Math.round(extra.remaining_credits)),
        }, Math.round(extra.remaining_credits))
    }
    return ''
}

export function useWebSocket() {
    configureTelemetry({
        send: data => sendWsMessage(data, { buffer: false }),
        enabled: () => useSettingsStore().isTelemetryEnabled && useSettingsStore().isTelemetryNoticeSeen,
        metadataChanged: () => { if (isLocallyPresent()) reportClient({ locale: i18n.global.locale.value }) },
    })
    watch(() => i18n.global.locale.value, locale => { if (isLocallyPresent()) reportClient({ locale }) })
    const store = useDataStore()
    const route = useRoute()
    const { onReconnected, onResyncKept } = useReconciliation()

    const reminder = createUpdateReminder({
        storage: localStorage,
        locks: navigator.locks,
        getVersions: () => ({ current: store.currentVersion, latest: store.latestVersion?.version }),
        isVisible: () => document.visibilityState === 'visible',
        show: createUpdateToast,
    })
    updateReminder = reminder
    const checkUpdateReminder = () => reminder.check()
    const onReminderStorage = event => {
        if (event.key === UPDATE_REMINDER_KEY || event.key === null) reminder.check()
    }
    watch(() => [store.currentVersion, store.latestVersion?.version], checkUpdateReminder, { immediate: true })
    const reminderTimer = window.setInterval(checkUpdateReminder, 60_000)
    document.addEventListener('visibilitychange', checkUpdateReminder)
    window.addEventListener('focus', checkUpdateReminder)
    window.addEventListener('storage', onReminderStorage)
    onScopeDispose(() => {
        window.clearInterval(reminderTimer)
        document.removeEventListener('visibilitychange', checkUpdateReminder)
        window.removeEventListener('focus', checkUpdateReminder)
        window.removeEventListener('storage', onReminderStorage)
        reminder.dispose()
        if (updateReminder === reminder) updateReminder = null
    })

    // Mirror the current route's session id into module-level state so the
    // visibility listener (installed at module load, outside any composable)
    // can flush/mark the right session on tab focus/blur transitions.
    watch(
        () => route.params.sessionId,
        (id) => {
            __hmrState.currentRouteSessionId = id || null
            if (id && route.params.projectId) {
                store.loadAsyncQuestions(store.sessions[id]?.project_id || route.params.projectId, id).catch(error => console.warn('Failed to load async questions:', error))
            }
        },
        { immediate: true },
    )

    // Track if we've ever been connected (to distinguish first connect from reconnect)
    let wasConnected = false
    let senderSocket = null

    // Use wss:// for https, ws:// for http
    // immediate: false — connection is deferred until openWs() is called by App.vue
    // after authentication is confirmed. This prevents WebSocket errors when the
    // backend rejects unauthenticated connections.
    const wsProtocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const { status, send, open, close } = useVueWebSocket(`${wsProtocol}//${location.host}/ws/`, {
        immediate: false,
        // VueUse closes the socket for good on `beforeunload`. That event also
        // fires when the user cancels a "Leave site?" prompt (an upload is
        // running): the page stays, with no socket and no reconnection, so no
        // upload completion ever reaches it. The browser closes the socket
        // itself when the page really unloads.
        autoClose: false,
        autoReconnect: {
            // Don't reconnect if the last close was an auth failure.
            // For all other cases, always retry (equivalent to Infinity).
            retries: () => !__hmrState.lastCloseWasAuthFailure,
            delay: 1000,
        },
        heartbeat: {
            message: JSON.stringify({ type: 'ping' }),
            responseMessage: JSON.stringify({ type: 'pong' }),
            // VueUse 15 dropped the `interval` option: a custom scheduler sets
            // the period (its default pings every second).
            scheduler: (ping) => useIntervalFn(ping, 30000, { immediate: false }),
            pongTimeout: 5000
        },
        onConnected(ws) {
            // VueUse invokes this before flushing buffered send_message frames.
            senderSocket = ws
            ws.send(JSON.stringify({ type: 'resume_browser_sends', sender: __hmrState.browserSender }))
        },
        onDisconnected(ws, event) {
            if (ws === senderSocket) {
                store.localState.awaitingSendResume = true
                senderSocket = null
            }
            if (event.code === WS_CLOSE_AUTH_FAILURE) {
                console.warn('WebSocket closed with auth failure code (4001), stopping reconnection')
                __hmrState.lastCloseWasAuthFailure = true
                handleWsAuthFailure()
            }
        },
        onMessage(ws, event) {
            // Any inbound traffic proves the socket is alive (visibility probe).
            __hmrState.lastWsMessageAt = Date.now()
            let msg
            try {
                msg = JSON.parse(event.data)
            } catch (e) {
                console.warn('WebSocket received non-JSON message:', event.data)
                return
            }
            if (msg.type === 'browser_sends_resumed' && ws !== senderSocket) return
            try {
                handleMessage(msg)
            } catch (e) {
                console.error('Error handling WebSocket message:', e, '\nMessage was:', msg)
            }
        }
    })

    // Expose the live status ref and open/close functions to the module-level
    // visibility probe (re-assigned on every useWebSocket() call so they stay
    // fresh across HMR reloads of this module).
    __hmrState.wsStatusRef = status
    __hmrState.wsOpenFn = open
    __hmrState.wsCloseFn = close

    /**
     * Handle WebSocket authentication failure.
     * Re-checks auth state to confirm, then either redirects to login
     * or reconnects if the session is actually still valid.
     */
    async function handleWsAuthFailure() {
        const authStore = useAuthStore()
        // Re-check auth state — the session might still be valid
        // (e.g., transient WS issue, not a real auth problem)
        await authStore.checkAuthOnce()
        if (authStore.needsLogin) {
            await authStore.handleUnauthorized()
            // Lazy import to avoid circular dependency
            // (router imports views → views import components → components import useWebSocket)
            const { router } = await import('../router')
            const currentPath = router.currentRoute.value.fullPath
            if (router.currentRoute.value.name !== 'login') {
                router.replace({ name: 'login', query: { redirect: currentPath } })
            }
        } else {
            // Auth is actually fine, the WS close was spurious — reconnect
            __hmrState.lastCloseWasAuthFailure = false
            open()
        }
    }

    function handleMessage(msg) {
        // Synchronous invalidation precedes source updates and component rendering.
        useSummariesStore().invalidate(msg)
        switch (msg.type) {
            case 'server_version':
                console.log(`[TwiCC] Server version: ${msg.version}`)
                store.setCurrentVersion(msg.version)
                // Store previous changelog version for combined changelog entry
                if (msg.previous_last_changelog_version_seen) {
                    store.setPreviousChangelogVersion(msg.previous_last_changelog_version_seen)
                }
                // Auto-show changelog on version update (backend decides when)
                if (msg.show_changelog_for_version) {
                    store.setPendingChangelogVersion(msg.show_changelog_for_version)
                }
                if (__hmrState.serverVersion === null) {
                    // First connection — store the version
                    __hmrState.serverVersion = msg.version
                } else if (msg.version !== __hmrState.serverVersion) {
                    // Reconnection with different version — trigger reload
                    versionMismatchDetected.value = true
                }
                break
            case 'auth_failure':
                // Fallback for auth rejection: the backend sends this message
                // before closing with code 4001. Some proxies (e.g. Vite dev
                // proxy) strip the close code, so this message ensures we
                // detect auth failure even when the close code is lost.
                console.warn('WebSocket received auth_failure message, treating as auth rejection')
                __hmrState.lastCloseWasAuthFailure = true
                handleWsAuthFailure()
                break
            case 'project_added':
                store.addProject(msg.project)
                break
            case 'project_updated':
                store.updateProject(msg.project)
                break
            case 'projectless_folder_updated':
                store.updateProjectlessFolder(msg.path, msg.trusted)
                break
            case 'ephemeral_result':
                store.receiveEphemeralResult(msg)
                break
            case 'ephemeral_admission_failed':
                store.failEphemeralAdmission(msg)
                break
            case 'session_bound': {
                // The backend has confirmed the provider-side canonical id
                // bound to a local draft. If the canonical session is already
                // in the store, finalize immediately; otherwise arm a pending
                // draft binding that will fire when the watcher lands the
                // session via `session_updated` (handled in addSession /
                // updateSession). For providers that accept a client-supplied
                // id (Claude Code), draft_session_id === session_id and
                // bindDraftSession is a no-op.
                const draftId = msg.draft_session_id
                const sessionId = msg.session_id
                if (isLaunchedEphemeral(store.getSession(draftId)) || store.localState.ephemeralControls[draftId] || store.getSession(sessionId)) {
                    store.bindDraftSession(draftId, sessionId)
                } else if (!store.isEphemeralSessionId(draftId)) {
                    store.localState.pendingDraftBindings[draftId] = sessionId
                }
                break
            }
            case 'session_updated': {
                // A reconnect reread started before this frame must not overwrite it.
                noteRowFrame(msg.session.id)
                const existingSession = store.getSession(msg.session.id)
                if (isLaunchedEphemeral(existingSession)) {
                    console.warn('Unexpected server update for ephemeral session', msg.session.id)
                    break
                }
                if (existingSession?.draft) {
                    // Draft session confirmed by the backend — update with real data.
                    // Preserve locally-set title if it differs from what the backend has.
                    // This handles the race condition where the user sets a title via
                    // the rename dialog (needs-title flow) before the first session_updated
                    // arrives: the dialog stores the title locally, but the backend never
                    // received it (title wasn't in the send_message payload). We keep it
                    // in the store to avoid a visual flash, then persist it via API.
                    // Note: we compare against backend title (not just check for null)
                    // because the backend may already have a default title (first user message).
                    const localTitle = existingSession.title
                    const hasOrphanedLocalTitle = localTitle && localTitle !== msg.session.title
                    store.updateSession({
                        ...msg.session,
                        draft: false,
                        // Keep local title to avoid flashing null before renameSession restores it
                        ...(hasOrphanedLocalTitle ? { title: localTitle } : {}),
                    })
                    // Persist the local title to the backend (session now exists in DB)
                    if (hasOrphanedLocalTitle) {
                        store.renameSession(msg.session.project_id, msg.session.id, localTitle)
                    }

                } else if (existingSession) {
                    store.updateSession(msg.session)

                } else if (
                    store.areProjectSessionsFetched(msg.session.project_id)
                    || store.areAllProjectsSessionsFetched
                    || isProjectInFetchedWorkspace(msg.session.project_id, store)
                ) {
                    // Session not yet in store but sessions for this project have been
                    // fetched — add it (new session or missed earlier update). The
                    // workspace check covers the case where the user is browsing a
                    // workspace and the cascade in loadSessions hasn't yet marked the
                    // session's project (e.g. project auto-added after the load).
                    store.addSession(msg.session)
                } else {
                    store.noteIgnoredSessionDetailPlacement(msg.session)
                }
                break
            }
            case 'artifacts_available': {
                // The ArtifactsWatcher detected the session's first artifact on
                // disk. Flip has_artifacts on (monotonic) so an open session view
                // reveals its Artifacts tab live. Ignored if the session isn't in
                // the store yet — a later fetch carries has_artifacts via the
                // serializer.
                const s = store.getSession(msg.session_id)
                if (s && !s.has_artifacts) {
                    store.updateSession({ ...s, has_artifacts: true, artifacts_dir: msg.artifacts_dir })
                }
                break
            }
            case 'artifact_files_changed': {
                // The ArtifactsWatcher relayed file change(s) under a session
                // whose Artifacts tab is already known. Forward to the matching
                // SessionView (which filters on its own session_id) so an open
                // Artifacts tab can live-refresh its tree and reload a rendered
                // HTML page. Paths are relative to the session's artifacts dir.
                window.dispatchEvent(new CustomEvent('twicc:artifact-files-changed', {
                    detail: { sessionId: msg.session_id, paths: msg.paths || [] },
                }))
                // Refresh shares so an artifact edit re-marks its links as outdated
                // (badge + warning-tinted share button) without a reconnect.
                refreshSharesOnArtifactChange()
                break
            }
            case 'plan_available': {
                // The provider's plans watcher saw the session's plan file
                // appear. Flip has_plan on so an open session view reveals its
                // Plan tab live. Ignored if the session isn't in the store yet —
                // a later fetch carries has_plan via the serializer. NOT
                // monotonic (see plan_gone).
                const s = store.getSession(msg.session_id)
                if (s && !s.has_plan) {
                    store.updateSession({ ...s, has_plan: true })
                }
                break
            }
            case 'plan_gone': {
                // The plan file was deleted — drop has_plan so the Plan tab
                // disappears (the SessionView absent-tab redirect navigates away
                // if it was active). Unlike artifacts, plan presence is two-way.
                const s = store.getSession(msg.session_id)
                if (s && s.has_plan) {
                    store.updateSession({ ...s, has_plan: false })
                }
                break
            }
            case 'plan_changed': {
                // The plan file's content changed. Forward to the matching
                // PlanPane (which filters on its own session_id) so an open Plan
                // tab live-refreshes.
                window.dispatchEvent(new CustomEvent('twicc:plan-changed', {
                    detail: { sessionId: msg.session_id },
                }))
                break
            }
            case 'artifact_bookmarks_updated': {
                // Full snapshot pushed on every WS connect (incl. reconnects):
                // replace the whole set so changes missed while disconnected
                // (incl. removals) are reflected. Singular *_updated/_removed
                // below handle the incremental live case.
                store.setArtifactBookmarks(msg.bookmarks || [])
                break
            }
            case 'artifact_bookmark_updated': {
                store.upsertArtifactBookmark(msg.bookmark)
                break
            }
            case 'artifact_bookmark_removed': {
                store.removeArtifactBookmark(msg.bookmark_id)
                // The bookmark's shares cascaded away server-side; drop them locally
                // too (only the bookmark removal is broadcast).
                useSharesStore().removeForBookmark(msg.bookmark_id)
                break
            }
            case 'artifact_bookmark_denials_updated': {
                // Denial rows changed for this bookmark; an open bookmark dialog
                // refetches its Network access list (nothing stored globally).
                window.dispatchEvent(new CustomEvent('twicc:network-denials-updated', {
                    detail: { bookmarkId: msg.bookmark_id },
                }))
                break
            }
            case 'shares_updated': {
                useSharesStore().setShares(msg.shares || [])
                break
            }
            case 'share_updated': {
                useSharesStore().upsertShare(msg.share)
                break
            }
            case 'share_removed': {
                useSharesStore().removeShare(msg.share_id)
                break
            }
            case 'resync_required':
                // The server's WebSocket layer had to discard updates for this
                // client and flushed whatever was still queued. We cannot know
                // what was lost, so the local state is torn in an undescribable
                // way — the policy (reload, defer to a visible tab, or ask)
                // lives in utils/resync.js. "Ask" keeps the page open: run the
                // repairs of a reconnect (sweep, tool states, subagent rows).
                if (handleResyncRequired(msg.reason) === 'ask') {
                    onResyncKept().catch(error => console.error('Resync reconciliation failed:', error))
                }
                break
            case 'hidden_sessions':
                // Sent on every connect: the full set of hidden session ids.
                // Hiding a session emits a single `session_removed` frame and
                // then nothing — no REST listing returns a hidden session, so a
                // client that missed that one frame would keep the row forever,
                // reconciliation included. This is the server stating the fact
                // rather than the client inferring it from an absence.
                for (const id of msg.session_ids || []) {
                    if (store.getSession(id)) store.removeSession(id)
                    // A read may still be in flight for a row absent from the store.
                    else noteRowRemoval(id)
                }
                break
            case 'mcp_updated':
                window.dispatchEvent(new CustomEvent('twicc:mcp-updated'))
                break
            case 'timeline_changed':
                // Timeline readers fetch new events and exact final-message resolutions themselves.
                // Resolution IDs also reach waiting readers when latest_id stays unchanged.
                window.dispatchEvent(new CustomEvent('twicc:timeline-changed', { detail: {
                    latestId: msg.latest_id,
                    ...(msg.finalized_ending_ids ? { finalizedEndingIds: msg.finalized_ending_ids } : {}),
                } }))
                break
            case 'upload_state': {
                // One upload's server record (spec §6.3). Lazy import: the
                // uploads store never imports useWebSocket.
                import('../stores/uploads').then(({ useUploadsStore }) => {
                    useUploadsStore().applyServerRecord(msg.upload, { fromWs: true })
                })
                break
            }
            case 'peers_updated': {
                // Full snapshot pushed on WS connect (share precedent).
                // Lazy import to avoid a useWebSocket ↔ store cycle.
                import('../stores/peers').then(({ usePeersStore }) => {
                    usePeersStore().applyPeers(msg.peers || [])
                })
                break
            }
            case 'peer_messages_updated': {
                import('../stores/peers').then(({ usePeersStore }) => {
                    usePeersStore().applyMessages(msg.messages || [])
                })
                break
            }
            case 'peer_updated': {
                import('../stores/peers').then(({ usePeersStore }) => {
                    const peersStore = usePeersStore()
                    // Held-accept transition (security-relevant — must be visible
                    // outside the manager): the peer accepted our request but our
                    // own code verification hasn't completed yet.
                    const stored = peersStore.getPeerById(msg.peer?.id)
                    const becameHeld = stored
                        && stored.state === 'pending_sent' && !stored.remote_accepted_at
                        && msg.peer?.state === 'pending_sent'
                        && msg.peer?.remote_accepted_at && !msg.peer?.code_confirmed_at
                    peersStore.upsertPeer(msg.peer)
                    if (becameHeld) {
                        const peerName = peersStore.peerLabel(msg.peer.id)
                        toast.custom(PeerToastContent, {
                            type: 'warning',
                            title: localUiMessage('session.notifications.peerVerification', { peer: peerName }),
                            duration: 15000,
                            props: { mode: 'request', peer: msg.peer },
                        })
                    }
                })
                break
            }
            case 'peer_removed': {
                import('../stores/peers').then(({ usePeersStore }) => {
                    usePeersStore().removePeer(msg.peer_id)
                })
                break
            }
            case 'peer_request_received': {
                import('../stores/peers').then(({ usePeersStore }) => {
                    usePeersStore().upsertPeer(msg.peer)
                    toast.custom(PeerToastContent, {
                        type: 'info',
                        title: localUiMessage('session.notifications.peerRequest'),
                        duration: 15000,
                        props: { mode: 'request', peer: msg.peer },
                    })
                    // Same notification event as an incoming message: another
                    // human waits on you, and the pairing cannot advance until
                    // you read your code to them.
                    notifyPeerEvent(
                        i18n.global.t('session.notifications.peerRequestFrom', { peer: msg.peer?.name || msg.peer?.remote_display_name || i18n.global.t('session.notifications.instance') }),
                        msg.peer?.base_url || '',
                        () => window.dispatchEvent(new CustomEvent('twicc:open-peers-manager')),
                    )
                })
                break
            }
            case 'peer_accepted': {
                import('../stores/peers').then(({ usePeersStore }) => {
                    const peersStore = usePeersStore()
                    peersStore.upsertPeer(msg.peer)
                    // Pairing toasts always carry the address: it is what the
                    // two users verify, and a name alone can name the wrong
                    // instance. The body holds it, the title names the peer.
                    toast.info(msg.peer?.base_url || '', {
                        title: localUiMessage('session.notifications.peerAccepted', { peer: peersStore.peerLabel(msg.peer?.id) }),
                    })
                })
                break
            }
            case 'peer_message_received': {
                import('../stores/peers').then(({ usePeersStore }) => {
                    const peersStore = usePeersStore()
                    peersStore.upsertMessage(msg.message)
                    const peerName = peersStore.peerLabel(msg.message?.peer_id)
                    // Auto-dismissing, like the extra-usage alert above: the
                    // persistent surface is the peer inbox badge, which
                    // counts this message for as long as it awaits review.
                    // A toast cannot hold that role — it is per-tab, so an
                    // infinite one survives on every other device long after
                    // the message was answered somewhere else. 30s is short
                    // enough that no cross-tab dismissal is needed: both of
                    // the toast's buttons are local-only anyway (open the
                    // review dialog, or just close), so a stale copy elsewhere
                    // costs nothing.
                    const heading = i18n.global.t(msg.message?.reply_to_ref ? 'session.notifications.peerReply' : 'session.notifications.peerMessage', { peer: peerName })
                    toast.custom(PeerToastContent, {
                        type: 'info',
                        title: localUiMessage(msg.message?.reply_to_ref ? 'session.notifications.peerReply' : 'session.notifications.peerMessage', { peer: peerName }),
                        duration: 30000,
                        props: { mode: 'message', message: msg.message },
                    })
                    // The one peer event worth leaving the app for: their agent
                    // — and their user — stay blocked until you deliver it.
                    // Ends with where it counts (session, project) when known.
                    notifyPeerEvent(
                        heading,
                        [
                            msg.message?.title ? `"${msg.message.title}"` : '',
                            msg.message?.text_preview || '',
                            peerRoutingText(peerMessageRouting(msg.message), peerProjectLabel),
                        ].filter(Boolean).join('\n'),
                        () => window.dispatchEvent(new CustomEvent('twicc:open-peer-inbox', {
                            detail: { messageId: msg.message?.id },
                        })),
                    )
                })
                break
            }
            case 'peer_message_updated': {
                import('../stores/peers').then(({ usePeersStore }) => {
                    const peersStore = usePeersStore()
                    const stored = peersStore.messages.find(m => m.id === msg.message?.id)
                    const resolvedNow = stored
                        && stored.direction === 'out' && stored.status === 'pending'
                        && ['delivered', 'done', 'refused'].includes(msg.message?.status)
                    peersStore.upsertMessage(msg.message)
                    if (resolvedNow) {
                        const peerName = peersStore.peerLabel(msg.message.peer_id)
                        // The title says WHICH message: several can await the
                        // same peer at once. 40 characters keep the sentence on
                        // one line (a title is capped at 100 server-side).
                        const excerpt = truncateTitle(msg.message.title, 40, '')
                        const quoted = excerpt ? ` "${excerpt}"` : ''
                        // "done": their user dealt with it themselves, no agent
                        // received it — "was done" would not read as a sentence.
                        // The body is where the message counts (session,
                        // project), nothing else: no buttons on a 5s toast.
                        toast.custom(PeerToastContent, {
                            type: 'info',
                            title: msg.message.status === 'done'
                                ? localUiMessage('session.notifications.peerDone', { peer: peerName, title: quoted })
                                : localUiMessage(msg.message.status === 'delivered' ? 'session.notifications.peerDelivered' : 'session.notifications.peerRefused', { peer: peerName, title: quoted }),
                            props: { mode: 'status', message: msg.message },
                        })
                    }
                })
                break
            }
            case 'summary_saved':
                break
            case 'session_removed':
                store.removeSession(msg.session_id)
                break
            case 'sessions_bulk_archived':
                store.applyBulkArchiveFromBroadcast(msg.session_ids)
                break
            case 'session_items_added':
                if (!applySessionItemsAdded(store, msg)) break
                // If user is currently viewing this session, mark as viewed (throttled
                // with trailing edge, so last_viewed_at stays fresh as content arrives).
                // requirePresence: without it, an unattended desktop would mark read via
                // the final streamed item, defeating the unattended-device guard.
                if (route.params.sessionId === msg.session_id) {
                    notifySessionViewed(msg.session_id, 'items-added', { requirePresence: true })
                }
                break
            case 'process_state': {
                if (msg.extra?.ephemeral) {
                    store.localState.ephemeralIds[msg.session_id] = true
                    if (msg.extra.ephemeral_draft_id) store.localState.ephemeralIds[msg.extra.ephemeral_draft_id] = true
                    store.bindEphemeralSession(msg.extra.ephemeral_draft_id || msg.session_id, msg.session_id)
                    if (msg.state === 'dead') store.clearEphemeralControl(msg.session_id)
                    if (!store.getSession(msg.session_id)) {
                        if (msg.state === 'dead') delete store.processStates[msg.session_id]
                        break
                    }
                }
                // Capture previous state before updating (needed for transition detection)
                const previousProcessState = store.processStates[msg.session_id]
                    ? { ...store.processStates[msg.session_id] } : null
                // When leaving assistant_turn, optimistically set last_new_content_at
                // to ensure the session appears unread immediately. The process_state
                // message (from SDK) and session_updated (from file watcher) travel
                // independent async paths — process_state can arrive first, before the
                // store has the updated last_new_content_at. This optimistic value will
                // be overwritten by the watcher's session_updated with the real JSONL
                // timestamp, which is also after last_viewed_at, so the session stays unread.
                if (previousProcessState?.state === 'assistant_turn' && msg.state !== 'assistant_turn') {
                    const session = store.getSession(msg.session_id)
                    if (session && !isLaunchedEphemeral(session)) {
                        store.updateSession({ ...session, last_new_content_at: new Date().toISOString() })
                    }
                }
                // Update process state for a session
                store.setProcessState(msg.session_id, msg.project_id, msg.state, {
                    provider: msg.provider,
                    started_at: msg.started_at,
                    state_changed_at: msg.state_changed_at,
                    memory: msg.memory,
                    error: msg.error,
                    error_ui_message: msg.error_ui_message,
                    pending_requests: msg.pending_requests,
                    active_crons: msg.active_crons,
                    session_title: msg.session_title,
                    project_name: msg.project_name,
                    extra: msg.extra,
                    stopping: msg.stopping,
                    label: msg.label,
                    label_ui_message: msg.label_ui_message,
                    background_work_in_progress: msg.background_work_in_progress,
                    spawn_ancestors: msg.spawn_ancestors,
                    ...(Object.hasOwn(msg, 'active_tools') ? { active_tools: msg.active_tools } : {}),
                    ...(Object.hasOwn(msg, 'last_started_tool_id') ? { last_started_tool_id: msg.last_started_tool_id } : {}),
                })
                // Ensure the session is present in data.sessions so the cross-filter
                // active block (sessions with a running process) can surface it
                // regardless of the current scope or whether its project has been
                // fetched. loadSessionById is a no-op when the session is already
                // loaded, so this is cheap on repeated process_state messages.
                if (!store.getSession(msg.session_id)) {
                    store.loadSessionById(msg.session_id).catch(err => {
                        console.warn(`Failed to hydrate session ${msg.session_id} from process_state`, err)
                    })
                }
                // Show toast + sound + browser notifications for process state changes.
                // A resync (a session made visible again mid-run) restores a state the
                // client dropped: it is no transition, so it notifies nothing.
                if (shouldNotifyProcessState(msg)) notifyProcessStateChange(msg, previousProcessState, route)
                break
            }
            case 'process_label': {
                if (isLaunchedEphemeral(store.getSession(msg.session_id))) break
                // Transient label override for WorkingAssistantMessage (e.g. "compacting")
                const ps = store.processStates[msg.session_id]
                if (ps) {
                    ps.label = msg.label || null
                    ps.label_ui_message = msg.label_ui_message || null
                    store.recomputeVisualItems(msg.session_id)
                }
                break
            }
            case 'process_background_work':
                // Recompute only when the USER_TURN bottom status line
                // changes, and only for a rendered list (a recompute would
                // otherwise materialise an empty entry).
                if (applyBackgroundWork(store.processStates, msg)
                    && store.localState.sessionVisualItems[msg.session_id]) {
                    store.recomputeVisualItems(msg.session_id)
                }
                break
            case 'manual_compaction_done': {
                // Codex finished a manually-triggered /compact. No real
                // user_message JSONL line is ever produced for the command, so
                // the optimistic "/compact" bubble would otherwise stay stuck —
                // drop it here. (The "compacting" placeholder itself clears via
                // the accompanying process_state → USER_TURN.) The agent only
                // emits this for a compaction it triggered while gating input,
                // so any pending optimistic message is necessarily the command.
                store.clearOptimisticMessage(msg.session_id)
                break
            }
            case 'goal_command_done': {
                // Codex applied a user /goal command (set or clear) via the
                // app-server goal RPCs. Like /compact, no user_message JSONL
                // line is written for it, so the optimistic "/goal …" bubble
                // would otherwise stay stuck — drop it. (A cold-woken session's
                // STARTING placeholder clears via the paired process_state →
                // USER_TURN.)
                store.clearOptimisticMessage(msg.session_id)
                break
            }
            case 'plan_command_done': {
                // Codex applied a bare /plan (Plan collaboration mode switch)
                // via thread/settings/update. The durable "/plan" transcript
                // marker is only best-effort injected, so like /goal the
                // optimistic bubble is retired explicitly here.
                store.clearOptimisticMessage(msg.session_id)
                break
            }
            case 'process_tools': {
                if (isLaunchedEphemeral(store.getSession(msg.session_id))) break
                // Active-tool list for the WorkingAssistantMessage status line. The line
                // reads a copy of it (syncWorkingTools): no visual-item rebuild, which would
                // re-render the whole list for this one row at each tool event.
                const ps = store.processStates[msg.session_id]
                if (!ps) break
                ps.tools = Array.isArray(msg.tools) ? msg.tools : []
                ps.lastStartedToolId = msg.last_started_id || null
                store.syncWorkingTools(msg.session_id)
                break
            }
            case 'agent_link_created':
            case 'agent_stopped':
            case 'agent_interaction':
            case 'agent_run_state': {
                handleAgentEvent(store, msg)
                break
            }
            case 'workflow_link_created': {
                // A Workflow tool_use paired with its run → show "View Workflow".
                if (msg.session_id && msg.tool_use_id && msg.run_id) {
                    store.setWorkflowLink(msg.session_id, msg.tool_use_id, msg.run_id)
                }
                break
            }
            case 'activity_updated': {
                // The store reads the weekly activity only while it is displayed,
                // then tells the daily graphs (`twicc:activity-updated`). An older
                // backend sends no `project_ids`: null, so every graph is concerned.
                store.onActivityUpdated(msg.project_ids ?? null)
                break
            }
            case 'statistics_updated': {
                // The payload carries the changed costs: apply them, read nothing.
                store.applyStatisticsCosts(msg.sessions || [])
                break
            }
            case 'session_rehomed':
                store.applySessionRehomed(msg)
                window.dispatchEvent(new CustomEvent('twicc:session-rehomed', { detail: msg }))
                break

            case 'subagents_changed': {
                // Subagent rows that `session_updated` skips: re-read the ones in the store.
                store.refreshSubagentRows(msg.session_ids || [])
                    .catch(error => console.error('Failed to refresh subagent rows:', error))
                break
            }
            case 'workflow_changed': {
                // A wf_*.json was created/updated → let an open Workflows tab refetch.
                window.dispatchEvent(new CustomEvent('twicc:workflow-changed', { detail: { sessionId: msg.session_id } }))
                break
            }
            case 'tool_state': {
                // Update tool state for spinner/running display. No agent decision
                // here any more: run state comes from agent_run_state (§8.1).
                store.setToolState(msg.session_id, msg.tool_use_id, msg.result_count, msg.completed_at, msg.error || null, msg.extra || null, Array.isArray(msg.tool_result_line_nums) ? msg.tool_result_line_nums : [])
                break
            }
            case 'active_processes':
                // Bind synchronously before any later live frames can target canonical ids.
                store.setActiveProcesses(msg.processes)
                store.reconcileEphemeralProcesses(msg.processes, msg.ephemeral_starting || [])
                break
            case 'invalid_title':
                // Show error toast for invalid session title
                toast.session(msg.session_id, {
                    type: 'error',
                    title: localUiMessage('session.notifications.invalidTitle'),
                    errorMessage: msg.error || undefined,
                    ...(msg.ui_message ? { errorMessageDescriptor: remoteUiMessage(msg, msg.error) } : {}),
                    ...(!msg.error ? { errorMessageDescriptor: localUiMessage('session.notifications.unknownError') } : {}),
                })
                // The whole send was aborted with the title — restore the
                // message into the composer too.
                if (msg.request_id) {
                    store.failInflightSend(msg.request_id, {
                        code: 'invalid_title',
                        ui_message: msg.ui_message,
                        message: i18n.global.t('session.notifications.invalidTitleDetail', { error: msg.error || i18n.global.t('session.notifications.unknownError') }),
                        messageKey: msg.error ? 'session.notifications.invalidTitleDetail' : 'session.notifications.invalidTitleUnknown',
                        messageParams: msg.error ? { error: msg.error } : {},
                    })
                }
                break
            case 'title_suggested':
                // Handle title suggestion response
                store.handleTitleSuggested(msg)
                break
            case 'usage_updated': {
                // Handle usage quota update — dispatched to the matching provider's
                // store so the data lives next to the rest of that provider's state.
                const provider = msg.provider ?? msg.usage?.provider
                if (!provider) break
                const computed = msg.usage ? computeUsageData(msg.usage) : null
                getProviderStore(provider)?.setUsage(msg.success, msg.reason, msg.usage, computed)
                break
            }
            case 'extra_usage_started': {
                // Backend-detected rising edge of extra-usage consumption. The
                // backend already gated on the master ``notifyOnExtraUsageStart``
                // switch, so the event's mere arrival means "notify". Show an
                // auto-dismissing toast (the persistent surface is the sidebar
                // ring) plus the per-device sound / browser notification. Built
                // via toast.custom html so the title can carry the provider's
                // brand icon (the plain title field is rendered as text).
                const provider = msg.provider
                if (!provider) break
                const settings = useSettingsStore()
                const label = getProviderLabel(provider)
                const detail = formatExtraUsageStartedDetail(msg.extra_usage)
                const sentence = i18n.global.t('session.notifications.extraUsageSentence', { provider: label })
                toast.custom(ExtraUsageToastContent, {
                    type: 'warning',
                    duration: 60000,
                    props: { provider, extra: msg.extra_usage },
                })
                playNotificationSound(settings.notifExtraUsageStartSound)
                if (settings.notifExtraUsageStartBrowser) {
                    sendBrowserNotification(
                        i18n.global.t('session.notifications.extraUsageTitle', { provider: label }),
                        detail ? `${sentence}\n${detail}` : sentence,
                    )
                }
                break
            }
            case 'usage_dump_path_validated':
                // Intentionally provider-agnostic: this is a write-target validation
                // (directory exists/writable). Unlike a read file (which has a
                // provider-specific format and goes through ``usage_file_validated``),
                // a dump just writes the raw payload back, so the check has no
                // provider-specific content to verify. Do not move under a provider
                // handler.
                if (__hmrState.usageDumpPathValidateResolve) {
                    __hmrState.usageDumpPathValidateResolve({ valid: msg.valid, message: remoteUiMessage(msg, msg.message) })
                    __hmrState.usageDumpPathValidateResolve = null
                }
                break
            case 'usage_file_validated': {
                // Cross-provider read-mode validation reply. The backend
                // delegates the format check to the provider's helper but
                // the wire envelope is generic — keyed resolvers let
                // simultaneous validations for different providers coexist.
                const provider = msg.provider
                if (!provider) break
                const resolver = __hmrState.usageFileValidateResolvers.get(provider)
                if (resolver) {
                    __hmrState.usageFileValidateResolvers.delete(provider)
                    resolver({ valid: msg.valid, message: remoteUiMessage(msg, msg.message) })
                }
                break
            }
            case 'tmux_config_path_validated':
                if (__hmrState.tmuxConfigPathValidateResolve) {
                    __hmrState.tmuxConfigPathValidateResolve({ valid: msg.valid, message: remoteUiMessage(msg, msg.message) })
                    __hmrState.tmuxConfigPathValidateResolve = null
                }
                break
            case 'telemetry_payload':
                if (__hmrState.telemetryPayloadResolve) {
                    __hmrState.telemetryPayloadResolve({ payload: msg.payload, sent_at: msg.sent_at, preview: msg.preview })
                    __hmrState.telemetryPayloadResolve = null
                }
                break
            case 'telemetry_instance_id_reset':
                if (__hmrState.telemetryInstanceIdResetResolve) {
                    __hmrState.telemetryInstanceIdResetResolve({ instance_id: msg.instance_id })
                    __hmrState.telemetryInstanceIdResetResolve = null
                }
                break
            case 'telemetry_collection_updated':
                setTelemetryEpoch(msg.telemetry_epoch)
                if (isLocallyPresent()) reportClient({ locale: i18n.global.locale.value })
                break
            case 'synced_settings_updated':
                setTelemetryEpoch(msg.telemetry_epoch)
                // Apply synced settings from backend (on connect or when another client updates)
                // Lazy import to avoid circular dependency (useWebSocket.js → settings.js)
                import('../stores/settings').then(({ useSettingsStore }) => {
                    useSettingsStore().applySyncedSettings(msg.settings, msg.version)
                    if (isLocallyPresent()) reportClient({ locale: i18n.global.locale.value })
                })
                break
            case 'synced_settings_result':
                window.dispatchEvent(new CustomEvent('twicc:synced-settings-result', {
                    detail: msg,
                }))
                break
            case 'provider_state_changed':
                // Live transition of a provider's lifecycle state (stopped /
                // starting / running / stopping). Used by isProviderAvailable
                // to gate runtime UI and by the Settings switch UX.
                if (msg.provider && msg.state) {
                    useDataStore().setProviderState(msg.provider, msg.state)
                }
                break
            case 'workspaces_updated':
                // Apply workspaces from backend (on connect or when another client updates)
                // Lazy import to avoid circular dependency (useWebSocket.js → workspaces.js)
                import('../stores/workspaces').then(({ useWorkspacesStore }) => {
                    useWorkspacesStore().applyWorkspaces(msg.workspaces)
                })
                break
            case 'layouts_updated':
                // Apply the named-layouts catalog from backend (connect push / another client's update)
                import('../stores/layouts').then(({ useLayoutsStore }) => {
                    useLayoutsStore().applyLayouts(msg.layouts)
                })
                break
            case 'homes_updated':
                // Apply the home-pages configuration from backend (connect push / another client's update)
                import('../stores/homes').then(({ useHomesStore }) => {
                    useHomesStore().applyConfig(msg.config)
                })
                break
            case 'terminal_config_updated':
                // Apply terminal config from backend (on connect or when another client updates)
                // Lazy import to avoid circular dependency (useWebSocket.js → terminalConfig.js)
                import('../stores/terminalConfig').then(({ useTerminalConfigStore }) => {
                    useTerminalConfigStore().applyConfig(msg.config)
                })
                break
            case 'message_snippets_updated':
                // Apply message snippets config from backend (on connect or when another client updates)
                // Lazy import to avoid circular dependency (useWebSocket.js → messageSnippets.js)
                import('../stores/messageSnippets').then(({ useMessageSnippetsStore }) => {
                    useMessageSnippetsStore().applyConfig(msg.config)
                })
                break
            case 'tts_config_updated':
                // Apply text-to-speech config from backend (on connect or when another client updates).
                // The whole message: key_present and env_path sit next to config.
                // Lazy import to avoid circular dependency (useWebSocket.js → textToSpeech.js)
                import('../stores/textToSpeech').then(({ useTextToSpeechStore }) => {
                    useTextToSpeechStore().applyConfig(msg)
                })
                break
            case 'agent_settings_presets_updated':
                // Cross-provider preset update — the on-disk format is identical
                // for every provider, the ``provider`` field selects the bucket
                // in the per-provider keyed store. Mirrors ``usage_updated``.
                if (msg.provider) {
                    import('../stores/agentSettingsPresets').then(({ useAgentSettingsPresetsStore }) => {
                        useAgentSettingsPresetsStore().applyConfig(msg.provider, msg.config)
                    })
                }
                break
            case 'tips_manifest_pushed':
                // Read-only manifest pushed by the backend on connect.
                import('../stores/tips').then(({ useTipsStore }) => {
                    useTipsStore().applyManifest(msg.manifest)
                })
                break
            case 'seen_tips_updated':
                // Multi-device sync : another client (or this one's last write)
                // updated the seen-state.
                import('../stores/tips').then(({ useTipsStore }) => {
                    useTipsStore().applySeenTips(msg.seen_tips)
                })
                break
            case 'providers_status_updated': {
                // The whole providers-status file (current status, incident and
                // acknowledgment per provider), on connect and after every write.
                // The store keeps it — App.vue derives the status toasts from it —
                // and each provider's own store gets the bare status value for the
                // Settings footer.
                const providersStatus = msg.providers_status ?? {}
                import('../stores/providersStatus').then(({ useProvidersStatusStore }) => {
                    useProvidersStatusStore().applyProvidersStatus(providersStatus)
                })
                for (const [provider, record] of Object.entries(providersStatus)) {
                    getProviderHelpers(provider)?.applyServiceStatus(record?.status)
                }
                break
            }
            case 'help_manifest_pushed':
                // Read-only help manifest pushed by the backend on connect.
                import('../stores/help').then(({ useHelpStore }) => {
                    useHelpStore().applyManifest(msg.manifest)
                })
                break
            case 'seen_help_updated':
                // Multi-device sync of the help seen-state.
                import('../stores/help').then(({ useHelpStore }) => {
                    useHelpStore().applySeenHelp(msg.seen_help)
                })
                break
            case 'terminal_list':
                import('../stores/terminalTabs').then(({ useTerminalTabsStore }) => {
                    const store = useTerminalTabsStore()
                    store.setIndices(msg.terminal_context, msg.terminals)
                    if (msg.labels) {
                        store.setLabels(msg.terminal_context, msg.labels)
                    }
                    store.setAutoAttachMap(msg.terminal_context, msg.autoAttach || {})
                })
                break
            case 'terminal_created':
                import('../stores/terminalTabs').then(({ useTerminalTabsStore }) => {
                    useTerminalTabsStore().addIndex(msg.terminal_context, msg.terminal_index)
                })
                break
            case 'terminal_killed':
                import('../stores/terminalTabs').then(({ useTerminalTabsStore }) => {
                    useTerminalTabsStore().removeIndex(msg.terminal_context, msg.terminal_index)
                })
                break
            case 'terminal_renamed':
                import('../stores/terminalTabs').then(({ useTerminalTabsStore }) => {
                    useTerminalTabsStore().setLabel(msg.terminal_context, msg.terminal_index, msg.label)
                })
                break
            case 'terminal_autoattach_changed':
                import('../stores/terminalTabs').then(({ useTerminalTabsStore }) => {
                    useTerminalTabsStore().setAutoAttach(msg.terminal_context, msg.terminal_index, !!msg.enabled)
                })
                break
            case 'stream_block_start':
                if (store.isEphemeralSessionId(msg.session_id) || store.processStates[msg.session_id]?.extra?.ephemeral) break
                store.streamBlockStart(msg.session_id, msg.message_id, msg.block_index, msg.block_type)
                break
            case 'stream_block_delta':
                if (store.isEphemeralSessionId(msg.session_id) || store.processStates[msg.session_id]?.extra?.ephemeral) break
                store.streamBlockDelta(msg.session_id, msg.message_id, msg.block_index, msg.text)
                break
            case 'stream_block_stop':
                if (store.isEphemeralSessionId(msg.session_id) || store.processStates[msg.session_id]?.extra?.ephemeral) break
                store.streamBlockStop(msg.session_id, msg.message_id, msg.block_index)
                break
            case 'stream_block_end':
                if (store.isEphemeralSessionId(msg.session_id) || store.processStates[msg.session_id]?.extra?.ephemeral) break
                store.streamBlockEnd(msg.session_id, msg.message_id, msg.block_index, msg.uuid)
                break
            case 'startup_progress':
                store.setStartupProgress(msg.provider, msg.phase, msg.current, msg.total, msg.completed,
                    remoteUiMessage(msg, msg.detail, 'detail_ui_message'))
                if (msg.provider === 'codex' && msg.phase === 'initial_sync' && msg.completed) {
                    store.reconcileAsyncQuestionExistence().catch(error => console.warn('Failed to check question draft sessions:', error))
                }
                break
            case 'update_available':
                store.setLatestVersion(msg.latest_version, msg.release_url)
                break
            case 'session_move_result':
                window.dispatchEvent(new CustomEvent('twicc:session-move-result', { detail: msg }))
                break
            case 'browser_sends_resumed':
                store.resumeBrowserSends(msg.sends)
                break
            case 'session_move_send_status':
                if (['move_send_retained', 'move_send_uncertain'].includes(msg.code)) {
                    store.retainMoveSends(msg.session_id, [{ origin: 'browser', request_id: msg.request_id }])
                } else {
                    store.setMoveSendFailure(msg.session_id, msg.request_id, { code: msg.code, messageKey: 'session.sendFailure.notDelivered' })
                }
                break
            case 'send_ack': {
                // Positive delivery acknowledgement for a send: the message
                // reached the agent. Drop its in-flight snapshot (and heal any
                // failed bubble produced by a lost/premature failure signal).
                // For a message Claude Code accepts mid-turn, it is the first
                // confirmation: its user_message line only appears when the
                // agent takes it, at the end of the current step (a slash
                // command never gets one).
                if (msg.request_id) {
                    store.acknowledgeInflightSend(msg.session_id, msg.request_id).catch(error => console.warn('Failed to persist accepted async question send:', error))
                }
                break
            }
            case 'error': {
                if (msg.request_id) store.failAsyncQuestionDismissal(msg.request_id).catch(error => console.warn('Failed to reconcile async question dismissal:', error))
                if (msg.request_id && store.getFailedSend(msg.session_id, msg.request_id)?.messageKey === 'session.move.heldSnapshot') {
                    store.setMoveSendFailure(msg.session_id, msg.request_id, msg)
                    store.reconcileAsyncQuestionDraft(msg.session_id).catch(error => console.warn('Failed to reconcile async question send:', error))
                    break
                }
                // A send_message failure matching an in-flight send: the store
                // drops the optimistic ghosts and surfaces the composer callout
                // (with draft restoration) — no toast needed on top.
                if (msg.request_id && store.failInflightSend(msg.request_id, msg)) {
                    store.reconcileAsyncQuestionDraft(msg.session_id).catch(error => console.warn('Failed to reconcile async question send:', error))
                    break
                }
                if (msg.code === 'provider_disabled') {
                    const providerLabel = getProviderLabel(msg.provider) || msg.provider
                    toast.error(localUiMessage('session.notifications.providerDisabled', { provider: providerLabel }))
                } else if (msg.code === 'invalid_synced_settings') {
                    toast.error(remoteUiMessage(msg, msg.message || localUiMessage('session.notifications.settingsInvalid')))
                } else {
                    console.warn('[ws] Server error message:', msg)
                }
                break
            }
            case 'async_questions_updated':
                store.applyAsyncQuestionSnapshot(msg.session_id, msg.snapshot).catch(error => console.warn('Failed to persist async questions:', error))
                break
            case 'async_question_dismissed':
                store.handleAsyncQuestionDismissed(msg).catch(error => console.warn('Failed to persist async question dismissal:', error))
                break
            default: {
                // Provider-prefixed message? ``<provider>:<action>`` is delegated
                // to the provider's WS handler. Generic dispatcher is unaware of
                // any specific provider key.
                const colonIdx = msg.type.indexOf(':')
                if (colonIdx > 0) {
                    const provider = msg.type.slice(0, colonIdx)
                    const action = msg.type.slice(colonIdx + 1)
                    const handler = getProviderWsHandler(provider)
                    if (handler) {
                        handler.handle(action, msg)
                        break
                    }
                }
                if (msg.type !== "pong") {
                    console.warn('[ws] Unknown message type:', msg.type)
                }
                break
            }
        }
    }

    // Detect WebSocket connection/reconnection and trigger reconciliation
    // We reconcile on EVERY connection (not just reconnections) because:
    // - Initial data is loaded via API before WebSocket connects
    // - If WebSocket connects late, we may have missed updates
    watch(status, (newStatus, oldStatus) => {
        if (newStatus === 'OPEN') {
            // Store send function at module level for global access
            __hmrState.wsSendFn = send
            store.wsConnected = true

            const currentProjectId = route.params.projectId || null
            const currentSessionId = route.params.sessionId || null
            // A reconnection is any OPEN once we'd already connected before. NOT
            // `oldStatus === 'CLOSED'`: VueUse's socket goes CLOSED → CONNECTING →
            // OPEN, and `onopen` (which sets OPEN) fires a tick after CONNECTING,
            // so at this OPEN transition oldStatus is always 'CONNECTING', never
            // 'CLOSED'. The old check left isReconnection permanently false,
            // silently disabling every reconnect-only path (pane refresh, and the
            // outage-edit auto-open). `wasConnected` (false only on the very first
            // connect) is the correct, robust signal.
            const isReconnection = wasConnected
            console.log(`WebSocket ${isReconnection ? 'reconnected' : 'connected'}, starting reconciliation...`)
            onReconnected(currentProjectId, currentSessionId, isReconnection)
            store.refreshActiveAsyncQuestions()
            // Uploads: reconcile with the server list, then restart the
            // network-paused uploads (spec §6.3, §6.5). Every connection, the
            // first one included. Lazy import (no useWebSocket ↔ store cycle).
            // Then the composer attachments this tab is not uploading itself
            // ask the server their state (spec 2026-10-03 §9.2).
            import('../stores/uploads')
                .then(({ useUploadsStore }) => useUploadsStore().reconnected())
                .then(() => useDataStore().reconcileAttachmentStatuses())
                .catch(error => console.warn('Upload reconciliation failed', error))
            // After a real reconnection, the reconciliation re-syncs session
            // payloads (so presence flags like has_artifacts / has_plan are
            // fresh), but the transient tool-pane content events
            // (artifact_files_changed / plan_changed) emitted during the outage
            // are gone. Signal open panes to refresh their content. Not on the
            // first connect — panes load on mount, and there was no outage.
            if (isReconnection) {
                window.dispatchEvent(new CustomEvent('twicc:ws-reconnected'))
            } else {
                // `twicc:ws-reconnected` never fires on the first connect: a Timeline page that loaded before
                // the socket opened asks for what it missed.
                window.dispatchEvent(new CustomEvent('twicc:ws-first-open'))
            }
            wasConnected = true
        } else if (newStatus === 'CLOSED') {
            // Clear send function when disconnected
            __hmrState.wsSendFn = null
            store.wsConnected = false
            // Freeze the mtimes the next reconciliation compares against. From
            // here on, every frame is one of the reopened socket — and those
            // refresh the local mtimes to the server value before the
            // reconciliation's fetches land, hiding what the outage lost.
            store.captureSyncBaseline()
        }
    })

    /**
     * Open WebSocket, resetting the auth failure flag.
     * Called by App.vue when authentication is confirmed.
     */
    function openWs() {
        __hmrState.lastCloseWasAuthFailure = false
        open()
    }

    return { wsStatus: status, send, openWs, closeWs: close }
}
