import { i18n } from '../i18n/index.js'
import { localUiError } from '../i18n/uiMessages.js'
import { remoteUiMessage, remoteUiError } from '../i18n/remoteMessages.js'
import { createSessionEventHistoryActions } from '../utils/chatEvents/historyActions.js'
import { buildTimelineUrl } from '../utils/timeline/feed.js'
import { normalizeChatTimestamp, placeSessionEvents } from '../utils/chatEvents/placement.js'
import { projectEventSegments } from '../utils/chatEvents/segments.js'
import { mergeSessionEventRows, insertEventDaySeparators } from '../utils/chatEvents/rows.js'
import { setEventSegmentExpanded } from '../utils/chatEvents/segments.js'
import { orderCompactItems } from '../utils/chatEvents/placement.js'
import { createStatisticsRefresh, refreshStatisticsHome } from '../composables/statisticsRefresh.js'
import { createReaderKind } from '../utils/statisticsReaders.js'
import { metricsCosts, recordStatisticsCosts, recordedCostsFor, rowCosts } from '../utils/statisticsCosts.js'
import {
    buildProjectActivityIndex,
    computeProjectDisplayName,
    createProjectActivityComparator,
    createProjectListComparator,
} from '../utils/projectActivity.js'
import { getScopeSessionList, getStableSessionList } from '../utils/sessionLists.js'
import { getRootSessions } from '../utils/rootSessions.js'
import { getUnreadMemos } from '../utils/unreadMemos.js'
import { getTreeRootWindows } from '../utils/treeRootWindows.js'
import { getArchivedProjectIds, getWorktreeIdsByParent } from '../utils/projectScopes.js'
import { getProjectLists } from '../utils/projectLists.js'
import { agentLinkState, setAgentLink as cacheAgentLink, clearAgentLinks as clearAgentLinkCache, markAgentStopped as cacheAgentStop, markAgentIdle, beginAgentFetch, applyAgentSnapshot, rootAgentToolLine, staleSyntheticAgentIds, buildAgentTree, hasTreeAgents, runStateFromPayload, interactionFromPayload, setAgentRunState as cacheAgentRunState, setAgentInteraction as cacheAgentInteraction, dropRootAgentState, effectiveAgentRun, patchAgentCosts } from '../utils/agentLinkIndex'
// frontend/src/stores/data.js

import { createEphemeralActions, isLaunchedEphemeral } from '../utils/ephemeralSessions'
import { ephemeralFields, serializeDraftSession } from '../utils/draftSessions'
import { createSendFailureActions } from '../utils/sendFailureActions'
import { addPeerMessageLink, removePeerMessageLink, restorePeerMessageIds } from '../utils/peerDraftLinks'
import { saveEphemeralControl, deleteEphemeralControl, loadEphemeralControls } from '../utils/ephemeralStorage'
import { defineStore, acceptHMRUpdate } from 'pinia'
import { toRaw, watch } from 'vue'
import { jsonValuesEqual } from '../utils/jsonValuesEqual.js'
import { getProjectActivityIndex } from '../utils/projectProcessActivity.js'
import { getPrefixSuffixBoundaries } from '../utils/contentVisibility'
import { markMessageBlocks, sameTextBlockRole, visualTurnIndex } from '../utils/chatBlocks.js'
import { computeVisualItems, visualItemEqual, insertDaySeparators, makeBackgroundWorkStatusItem, markLiveTimestampAnchor } from '../utils/visualItems'
import { backgroundWorkStatusKey, buildBackgroundWorkStatusLines } from '../utils/backgroundWork'
import { ALL_PROJECTS_ID, DISPLAY_LEVEL, DISPLAY_MODE, INITIAL_ITEMS_COUNT, PROCESS_STATE, PROJECTLESS_PROJECT_ID, SYNTHETIC_ITEM } from '../constants'
import { hasActiveStartupPhase } from '../utils/startupPhase.js'
import { getProviderHelpers, getProviderStore } from '../providers'
import { getSessionCutoffMs, isSessionUnread } from '../utils/sessions'
import { descendantActiveProcessStates } from '../utils/orchestrationActivity'
import { dropsProcessStateOnRemoval } from '../composables/wsProcessState'
import { summarizeProcessActivity } from '../utils/processActivity'
import {
    resolveDraftProvider,
    resolveProjectDefaultProvider,
    resolveProjectAgentDefaults,
} from '../utils/projectAgentDefaults'
import { resolveProjectLayoutId } from '../utils/layoutDefaults'
import { resolveProjectIconUrl } from '../utils/projectIcon'
import { resolveProjectTrust } from '../utils/trust'
import { isProjectlessProjectId, isProjectlessSession } from '../utils/projectless.js'
import { useSettingsStore } from './settings'
import { useLayoutsStore } from './layouts'
import {
    saveDraftMessage,
    getDraftMessage,
    deleteDraftMessage,
    getAllDraftMessages,
    saveDraftSession,
    rekeyDraftSession,
    getDraftSession,
    deleteDraftSession as deleteDraftSessionFromDb,
    getAllDraftSessions,
    saveDraftMedia,
    getDraftMedia,
    deleteDraftMedia,
    getDraftMediasBySession,
    deleteAllDraftMediasForSession,
    getAllDraftMedias,
    saveDraftAttachment,
    saveDraftAttachments,
    deleteDraftAttachment,
    deleteDraftAttachmentsBySession,
    getAllDraftAttachments,
    getDraftAttachmentsBySession,
    getAllAsyncQuestionDrafts,
    deleteAsyncQuestionRecovery,
    saveAsyncQuestionRecovery,
    stageAsyncQuestionSend,
    markAsyncQuestionSendDispatched,
    restoreStagedAsyncQuestionSend,
} from '../utils/draftStorage'
import { createAsyncQuestionActions } from '../utils/asyncQuestionState'
import {
    applyUnavailableRefusal, captureRefusalTarget, getSessionUnavailableReason, noteUnavailableReasonUpdate,
} from '../utils/sessionAvailability.js'
import { carriesAsyncQuestionAnswers, retainsAsyncQuestionSend } from '../utils/asyncQuestions'
import { saveInflightSend, updateInflightSend, deleteInflightSend, getAllInflightSends, reconcileStoredInflightSend } from '../utils/inflightStorage'
import { liveDraftKey, sweepPendingRequestDrafts } from '../utils/pendingRequestDraftStorage'
import { withAutoDenyDeadlines } from '../utils/autoDeny'
import { mediasToSdkFormat } from '../utils/fileUtils'
import {
    addLegacyFailures,
    clearLegacyFailure,
    composerRecordsFor,
    createAttachmentRefCollector,
    createComposerAttachments,
    legacyFailedCount,
    optimisticAttachmentFields,
    snapshotAttachmentRefs,
    snapshotAttachments,
    toAttachmentRefs,
    uniqueRefs,
} from '../utils/composerAttachments'
import { attachmentCountForMessage, attachmentMatchKey, inflightAttachmentCount, matchableUserMessage } from '../utils/attachmentStrip'
import { groupLegacyMedias } from '../utils/attachmentMigration'
import { randomHexFromUUID } from '../utils/uploads/ids'
import { generateUUID } from '../utils/crypto'
import { debounce } from '../utils/debounce'
import { apiFetch } from '../utils/api'
import { useCodeCommentsStore } from './codeComments.js'
import { hasFreshRootProject, noteRowRead, noteRowRemoval, rereadRootRows, ROOT_ROWS_PER_READ, rowReadPredatesRemoval } from '../utils/rootRowsReread.js'
import { applyNewerSidebarPlacement, mergeSidebarPlacement } from '../utils/sidebarPlacement.js'
import { applySessionMuteOnUserTurn } from '../utils/sessionMute'
import { isWorkspaceProjectId, extractWorkspaceId } from '../utils/workspaceIds'
import { syncBaseline } from '../utils/syncBaseline'
import { getParsedContent, setParsedContent, clearParsedContent, hasContent } from '../utils/parsedContent'
import { createStreamPublicationIdentity } from '../utils/streamPublicationRegistry'
import { initBuffer, feedDelta, flushBuffer, destroySessionBuffers, destroyAllBuffers, isBufferActive } from '../utils/streamingBuffer'
import { visualItemsViews } from '../utils/visualItemsViews.js'
import { failedSendHealsWith, matchMidTurnBubbles, MID_TURN_NOT_TAKEN_CODE, MID_TURN_ORPHAN_GRACE_MS, midTurnLineNum, showsMidTurnBubble } from '../utils/midTurnBubbles.js'
import { createSendAnchor, followSendAnchor, moveSessionKeyed } from '../utils/sendAnchor.js'

/**
 * The local preview URLs the optimistic bubbles show (`attachmentItems[].src`,
 * always `blob:` object URLs): the idle bubbles and the mid-turn bubbles.
 * Reactive on both maps.
 *
 * @param {object} optimisticMessages - `sessionId → item`
 * @param {object} [midTurnMessages] - `sessionId → item[]`
 * @returns {string[]}
 */
function optimisticPreviewUrls(optimisticMessages, midTurnMessages = {}) {
    const urls = []
    for (const item of [...Object.values(optimisticMessages), ...Object.values(midTurnMessages || {}).flat()]) {
        for (const attachment of getParsedContent(item)?.attachmentItems || []) {
            if (attachment?.src) urls.push(attachment.src)
        }
    }
    return urls
}

// Composer attachment actions (utils/composerAttachments.js), built once on
// first use. The uploads store is imported lazily (no static store ↔ store
// import); `composerAttachmentsInstance` is set once it is built.
let composerAttachmentsPromise = null
let composerAttachmentsInstance = null

/**
 * The composer attachment actions over this store's state.
 *
 * @param {object} store - the data store
 * @returns {Promise<ReturnType<typeof createComposerAttachments>>}
 */
function composerAttachmentsFor(store) {
    if (!composerAttachmentsPromise) {
        composerAttachmentsPromise = import('./uploads').then(({ useUploadsStore }) => {
            composerAttachmentsInstance = createComposerAttachments({
                records: store.localState.attachmentRecords,
                runtime: store.localState.attachmentRuntime,
                aliases: store.localState.draftAliases,
                storage: {
                    saveDraftAttachment,
                    saveDraftAttachments,
                    deleteDraftAttachment,
                    deleteLegacyMedia: id => store._deleteLegacyMediaRow(id),
                },
                uploads: useUploadsStore(),
                fetch: apiFetch,
                uuid: generateUUID,
                randomHex: randomHexFromUUID,
                // A sent attachment's local preview stays alive while its
                // optimistic bubble shows it (spec 2026-10-03 §9.4).
                previewUrlsInUse: () => optimisticPreviewUrls(store.localState.optimisticMessages, store.localState.midTurnMessages),
            })
            return composerAttachmentsInstance
        }).catch(error => {
            composerAttachmentsPromise = null
            throw error
        })
    }
    return composerAttachmentsPromise
}

// Map of debounced save functions per session (to avoid mixing debounces)
const debouncedSaves = new Map()

// In-flight loadSessions promise per projectId. Concurrent callers await the
// in-flight load instead of getting a silently-empty changed set — the
// reconciliation relies on the returned ids to know which sessions to reload.
const sessionsLoadInFlight = new Map() // projectId -> Promise<Set<sessionId>>

// An ignored WebSocket row can reveal newer placement during an explicit detail read.
const sessionDetailReadsInFlight = new Map() // sessionId -> { count, ignoredPlacementRevision }

// Size of the first page of a scope never fetched yet: enough to fill the sidebar.
// The rest of a normal page (the server's default size) follows in a second request.
const FIRST_SESSIONS_PAGE_SIZE = 30

// `subagents_changed` (design 2026-11-28-statistics-refresh-traffic §4.5): the
// announced subagent ids, with the `performance.now()` time of their last
// announcement. A row that enters the store within SUBAGENT_CHANGE_MEMORY_MS is
// read once more: a read in flight when the change landed was built before it.
// Not reactive: nothing displays it.
const SUBAGENT_CHANGE_MEMORY_MS = 60 * 1000
const subagentChangeTimes = new Map() // sessionId -> performance.now() of the last announcement
// Subagent row reads (`_readSubagentRow`): one coalescer per id
// (`createStatisticsRefresh`), at most SUBAGENT_ROW_READS_MAX GETs in flight
// over all ids. A read beyond the limit waits in `queue` for a free slot.
const SUBAGENT_ROW_READS_MAX = 4
const subagentRowReads = { coalescers: new Map(), active: 0, queue: [] }

// The weekly activity readers (design 2026-11-28-statistics-refresh-traffic §6-7):
// one lazy kind per store, like `homeRefreshes` in composables/statisticsRefresh.js.
// Displayed while `HomeView` is mounted or a `ProjectDetailPanel` is active and
// visible, and the document is visible. On show with a stale signal: one `loadHomeData()`.
// The visibility watcher of utils/statisticsReaders.js holds a kind only while it
// has registered readers: a store without readers stays collectable.
const weeklyReaderKinds = new WeakMap()
function weeklyReaderKind(store) {
    if (!weeklyReaderKinds.has(store)) {
        // `loadHomeData()` never rejects (`_fetchHomeData` catches every error).
        weeklyReaderKinds.set(store, createReaderKind(() => store.loadHomeData()))
    }
    return weeklyReaderKinds.get(store)
}

// Shared by the conversation's first load and reconnect recovery.
const sessionHistoryInFlight = new Map() // sessionId -> Promise<boolean>
const sessionHistoryControllers = new Map() // sessionId -> AbortController of the opening load in flight
// A dead connection must end in an error, not hang forever: the opening load fails after this long
// WITHOUT receiving a single byte. A slow download that keeps receiving data is never cut off.
const SESSION_HISTORY_STALL_TIMEOUT_MS = 30000
/**
 * Parse a JSON response while it downloads, reporting each received chunk (`onBytes(length)`).
 * Falls back to `res.json()` where the body is not a stream.
 */
async function readJsonWithProgress(res, onBytes) {
    if (!res.body?.getReader) return res.json()
    const reader = res.body.getReader()
    const chunks = []
    for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        chunks.push(value)
        onBytes?.(value.length)
    }
    return JSON.parse(await new Blob(chunks).text())
}

/**
 * Short human reason for a failed fetch, shown under the error panels.
 * The stall timeout rejects with a `TimeoutError`, or with an `AbortError` in Firefox (also for a body
 * cut off mid-download); a retry superseding a load never reaches here. `fetch` rejects with a
 * `TypeError` when the network is unreachable.
 */
function fetchFailureDescriptor(error) {
    if (error?.uiMessage) return error.uiMessage
    if (error?.name === 'TimeoutError' || error?.name === 'AbortError') return { key: 'session.data.errors.noData' }
    if (error instanceof TypeError) return { key: 'session.data.errors.network' }
    if (error?.uiMessageKey) return { key: error.uiMessageKey, params: error.uiMessageParams }
    return error?.message ? null : { key: 'session.data.errors.unexpected' }
}

function localizedFetchError(key, params) {
    return Object.assign(new Error(i18n.global.t(key, params || {})), { uiMessageKey: key, uiMessageParams: params })
}

function describeFetchFailure(error) {
    if (error?.name === 'TimeoutError' || error?.name === 'AbortError') return i18n.global.t('session.data.errors.noData')
    if (error instanceof TypeError) return i18n.global.t('session.data.errors.network')
    return error?.message || i18n.global.t('session.data.errors.unexpected')
}
const itemsCoverageInFlight = new Map() // sessionId -> Promise<boolean>
// Sessions whose last recompute allows a DEBUG_ONLY-only append to skip the next one.
const debugAppendSafeSessions = new Set()

/** A session item built from an items metadata row (no content yet). */
function metadataItem(m) {
    return {
        line_num: m.line_num,
        display_level: m.display_level,
        group_head: m.group_head,
        group_tail: m.group_tail,
        kind: m.kind,
        timestamp: m.timestamp ?? null,  // ISO 8601; available before content loads
        content: null,  // Will be filled by content fetch
    }
}

/**
 * A line the items metadata leaves out: the endpoint omits DEBUG_ONLY lines,
 * most of a session. Same shape as a metadata row, so every display-level
 * check treats it as the real line. Only the per-session debug view shows it;
 * its content, kind and timestamp then arrive with the items range endpoint.
 */
function debugOnlyStub(lineNum) {
    return { line_num: lineNum, display_level: DISPLAY_LEVEL.DEBUG_ONLY, group_head: null, group_tail: null,
        kind: null, timestamp: null, content: null }
}

/**
 * Coalesce ascending 1-based line numbers into [min, max] ranges.
 * @param {number[]} lineNums - Sorted ascending line numbers
 * @returns {Array<[number, number]>}
 */
function lineNumsToRanges(lineNums) {
    const ranges = []
    for (const n of lineNums) {
        const last = ranges[ranges.length - 1]
        if (last && n === last[1] + 1) {
            last[1] = n
        } else {
            ranges.push([n, n])
        }
    }
    return ranges
}

// ---- Dockable-layout persistence (Session.layout) -------------------------------------------------
// Per-session debounced PATCH of the layout intention to the backend; mirrors `debouncedSaves`. The
// `pending` set guards against the echoed `session_updated` re-hydrating (clobbering) a layout we just
// changed locally — our working copy is authoritative until the PATCH settles.
// Drafts have no backend row: instead of a PATCH, their edits are mirrored straight onto the in-memory
// `session.layout` (so any re-hydrate — e.g. the optimistic `updateSession` from a throttled
// `session_viewed` — is a no-op) and snapshotted to IndexedDB so they survive a reload.
const layoutPersistDebouncers = new Map() // sessionId -> debounced fn
const layoutPersistPending = new Set()    // sessionIds with an unsaved / in-flight layout change
const layoutHydrationSnapshots = new WeakMap() // working copy -> last reconciled persisted snapshot
const LAYOUT_PERSIST_DEBOUNCE_MS = 500

/** A fresh empty intention — single pane. Matches EMPTY_INTENTION in useSessionLayout.js. */
function emptyLayoutIntention() {
    return { assignment: {}, collapsed: [], activeSide: 'left', activeResize: 'left',
             activeByGroup: {}, resizeFractions: {}, tabOrder: [], maximized: null }
}

/** The persisted subset, in a FIXED key order (so echo / cross-device compares are stable). Everything
 *  except the transient `maximized`, which is never persisted. */
function stripLayoutForPersist(intention) {
    const i = intention || {}
    return {
        assignment: { ...(i.assignment || {}) },
        collapsed: [...(i.collapsed || [])],
        activeSide: i.activeSide === 'right' ? 'right' : 'left',
        activeResize: i.activeResize === 'right' ? 'right' : 'left',
        activeByGroup: { ...(i.activeByGroup || {}) },
        resizeFractions: { ...(i.resizeFractions || {}) },
        tabOrder: [...(i.tabOrder || [])],
    }
}

/** Tolerant merge of a persisted blob into a fresh working copy (fill defaults, drop unknown keys).
 *  This is the no-version migration strategy; `maximized` always resets to null (never persisted). */
function hydrateLayoutIntention(persisted) {
    const e = emptyLayoutIntention()
    const p = persisted && typeof persisted === 'object' ? persisted : {}
    if (p.assignment && typeof p.assignment === 'object') e.assignment = { ...p.assignment }
    if (Array.isArray(p.collapsed)) e.collapsed = [...p.collapsed]
    if (p.activeSide === 'left' || p.activeSide === 'right') e.activeSide = p.activeSide
    if (p.activeResize === 'left' || p.activeResize === 'right') e.activeResize = p.activeResize
    if (p.activeByGroup && typeof p.activeByGroup === 'object') e.activeByGroup = { ...p.activeByGroup }
    if (p.resizeFractions && typeof p.resizeFractions === 'object') e.resizeFractions = { ...p.resizeFractions }
    if (Array.isArray(p.tabOrder)) e.tabOrder = [...new Set(p.tabOrder.filter((id) => typeof id === 'string'))]
    return e
}

/** The catalog template subset (structure only) of an intention — what a named layout stores, and
 *  what is applied when loading one (runtime fields / maximized are session-only). */
function layoutTemplate(intention) {
    const i = intention || {}
    return {
        assignment: { ...(i.assignment || {}) },
        collapsed: [...(i.collapsed || [])],
        resizeFractions: { ...(i.resizeFractions || {}) },
        tabOrder: [...(i.tabOrder || [])],
    }
}

// How long a ``text`` streaming block can stay quiet before we flip its
// ``stopped`` flag and let the WorkingAssistantMessage placeholder reappear.
// Used by streamBlockDelta below. Codex's ``item/completed`` event can lag
// the last actual ``agentMessage/delta`` by several seconds (15+ observed),
// during which the SDK has nothing more to say but the agent is technically
// still working — without this nudge the UI looks frozen with no indicator.
// Kept deliberately long: the placeholder is appended below the streaming
// text, so every appearance/disappearance shifts the whole block. Short
// natural pauses between deltas are common on both providers, and a tighter
// delay made the indicator flicker in and out while the text jumped with it.
const STREAM_BLOCK_INACTIVITY_MS = 2000

// Max number of sessions surfaced by the Ctrl+` session switcher (the MRU
// itself keeps up to 100 entries; the switcher panel shows the most recent
// slice of it).
const MRU_SWITCHER_LIMIT = 20

// Cancel any pending inactivity timer attached to a streaming block. Safe
// to call when no timer is set. Called from streamBlockStop / start /
// retire / process-state-dead paths so we never leak a setTimeout.
function clearBlockInactivityTimer(block) {
    if (block?._inactivityTimer) {
        clearTimeout(block._inactivityTimer)
        block._inactivityTimer = null
    }
}

// In-flight send registry: one snapshot per send_message frame, kept between
// "the frame left the socket" and "the real user_message line arrived" (or an
// error frame consumed it). Powers the send-failure recovery flow: restoring
// the composer draft and dropping the optimistic chat message. Module-level
// and non-reactive on purpose — only programmatic lookups, never rendered.
// Snapshots hold the ORIGINAL draft-format medias (not the SDK conversion),
// so restoring is conversion-free.
//
// The registry is mirrored to IndexedDB (utils/inflightStorage.js) and
// hydrated at boot: an error frame only reaches the socket that sent the
// message, so a snapshot whose error was lost with the WebSocket (frozen or
// killed tab) must survive until the audit (auditInflightSends) can check it
// against the session's persisted items — the JSONL user_message line being
// the ground truth for "this send was delivered".
const inflightSends = new Map()
// Retention for unresolved snapshots: long on purpose — a tab killed days
// ago should still surface its lost message when the session is reopened.
const INFLIGHT_SEND_TTL_MS = 7 * 24 * 60 * 60 * 1000
// Minimum snapshot age before the audit may call it undelivered: younger
// sends may simply not have their user_message line written yet.
const INFLIGHT_AUDIT_MIN_AGE_MS = 60 * 1000
// Max metadata-only user_message lines whose content the audit fetches
// before concluding (recent-most kept — see auditInflightSends).
const INFLIGHT_AUDIT_FETCH_CAP = 300
// Monotonic counter giving each failed-send bubble a unique, stable
// synthetic lineNum (FAILED_USER_MESSAGE.baseLineNum - seq) for the
// visual-item cache. Display order is by sentAt, not by lineNum.
let failedSendSeq = 0
// Monotonic counter giving each mid-turn bubble its synthetic lineNum
// (midTurnLineNum, wrapping inside SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE).
let midTurnSeq = 0
// Pending orphan check of each session's mid-turn bubbles, after its turn ended
// (sessionId → timeout id, see _scheduleMidTurnOrphanCheck).
const midTurnOrphanTimers = new Map()
// Monotonic counter giving each send anchor its `seq` (see _setSendAnchor).
let sendAnchorSeq = 0

// Identity of a user message for "is this the same send?" comparisons
// (utils/attachmentStrip.js): its text when there is any, else its TOTAL
// attachment count — the extracted `twicc_attachments` entries, the bubble's
// `attachmentCount`, else the provider's own block count (legacy, CLI, MCP and
// peer sends). Returns null when the message carries neither. The text leaves
// out the placeholder blocks of failed images the manifest binds (media, not
// user text — matchableUserMessage).
function userMessageMatchKey(providerHelpers, parsed) {
    return attachmentMatchKey(
        providerHelpers.extractUserMessageText(matchableUserMessage(parsed)),
        attachmentCountForMessage(parsed, providerHelpers.extractUserMessageAttachmentCount(parsed)),
    )
}

// Same key, computed from an in-flight send snapshot (composer side) rather
// than from a parsed JSONL item: its staged refs, else its legacy medias
// (``mediaCount`` survives medias too big to persist).
function inflightSendMatchKey(entry) {
    return attachmentMatchKey(entry?.text, inflightAttachmentCount(entry))
}

function userMessageMatchesOptimistic(providerHelpers, optimistic, item) {
    if (!providerHelpers || !optimistic || item?.kind !== 'user_message') return false

    const optimisticKey = userMessageMatchKey(providerHelpers, getParsedContent(optimistic))
    if (!optimisticKey) return false

    const parsed = getParsedContent(item)
    const createdAtMs = optimistic._optimisticCreatedAtMs
    const itemTimestampMs = typeof parsed?.timestamp === 'string'
        ? Date.parse(parsed.timestamp)
        : Number.NaN
    if (createdAtMs && Number.isFinite(itemTimestampMs) && itemTimestampMs < createdAtMs - 1000) {
        return false
    }

    return userMessageMatchKey(providerHelpers, parsed) === optimisticKey
}

// Aggregate per-provider startup-progress entries for a single phase into the
// flat ``{ current, total, completed }`` shape consumed by the UI. Returns
// null when no provider has reported yet so callers can stay falsy-aware.
function aggregatePhase(byProvider) {
    if (!byProvider) return null
    const entries = Object.values(byProvider)
    if (entries.length === 0) return null
    let current = 0
    let total = 0
    let completed = true
    // Free-text per-provider status lines (e.g. the Codex rollout-migration
    // tally), in the order the providers reported.
    const details = []
    for (const entry of entries) {
        current += entry.current ?? 0
        total += entry.total ?? 0
        if (!entry.completed) completed = false
        if (entry.detail) details.push(remoteUiMessage(entry, entry.detail, 'detail_ui_message'))
    }
    return { current, total, completed, details }
}

// Keep the existing exports for consumers of the data store module.
export { ALL_PROJECTS_ID }
export { sessionSortComparator } from '../utils/sessionSort.js'

/**
 * Compute display metadata for a streaming synthetic item.
 *
 * Decides display_level / group_head / group_tail based on the block's type
 * and surrounding context, so the synthetic item participates in the existing
 * grouping/visibility logic in visualItems.js.
 *
 * Rules:
 *   - text block:
 *       display_level = ALWAYS, no group.
 *   - thinking block:
 *       display_level = COLLAPSIBLE.
 *       group_head:
 *         - if the last real item is in an open group (COLLAPSIBLE with
 *           group_head set, OR ALWAYS with group_tail set), join it.
 *         - otherwise, become own group head (group_head = self.line_num).
 *       group_tail = null (a streaming thinking is never a suffix anchor).
 *
 * Note on conversation mode: streaming items are always hidden in conversation
 * mode unless the current block is in detailed mode. That filtering happens
 * in visualItems.js, not here.
 *
 * @param {Object} block - a streaming block: { blockIndex, blockType, ... }
 * @param {Object|null} lastRealItem - last DISPLAYABLE item (display_level
 *   ALWAYS or COLLAPSIBLE) in sessionItems before streaming was injected.
 *   Caller must scan past DEBUG_ONLY items and items with null display_level
 *   so the anchor reflects the last item the user actually sees.
 * @param {number} streamingLineNum - the synthetic line_num for this block
 *   (= SYNTHETIC_ITEM.STREAMING_BLOCK.baseLineNum - block.blockIndex).
 * @returns {{display_level: number, group_head: number|null, group_tail: number|null}}
 */
function getStreamingItemMetadata(block, lastRealItem, streamingLineNum) {
    if (block.blockType === 'text') {
        return {
            display_level: DISPLAY_LEVEL.ALWAYS,
            group_head: null,
            group_tail: null,
        }
    }

    // Thinking block.
    let groupHead = streamingLineNum  // default: own fake group
    if (lastRealItem) {
        if (
            lastRealItem.display_level === DISPLAY_LEVEL.COLLAPSIBLE &&
            lastRealItem.group_head != null
        ) {
            // Join the existing COLLAPSIBLE group.
            groupHead = lastRealItem.group_head
        } else if (
            lastRealItem.display_level === DISPLAY_LEVEL.ALWAYS &&
            lastRealItem.group_tail != null
        ) {
            // Continue the ALWAYS-suffix group started by lastRealItem.
            groupHead = lastRealItem.line_num
        }
    }
    return {
        display_level: DISPLAY_LEVEL.COLLAPSIBLE,
        group_head: groupHead,
        group_tail: null,
    }
}

/**
 * Whether the tool card the working-message would point to is actually visible
 * on screen, given the current display mode and expansion state.
 *
 * The working-message component drops the parenthesised target (e.g. the file
 * path) when there's a single active tool and its card sits right above. That
 * shortcut assumes the card is visible; in simplified mode the tool may live
 * inside a collapsed group, and in conversation mode the whole non-user block
 * is hidden unless "show details" is open.
 *
 * @param {Array} items - real session items (no synthetic).
 * @param {string|null} lastStartedToolId - id of the most recently started tool.
 * @param {string} mode - effective DISPLAY_MODE.
 * @param {Array<number>} expandedGroups - line_nums of expanded group heads.
 * @param {boolean} isCurrentBlockDetailed - conversation mode: whether the
 *   current user block has its detail toggle open.
 * @returns {boolean}
 */
function computeLastToolVisible(items, lastStartedToolId, mode, expandedGroups, isCurrentBlockDetailed) {
    if (mode === DISPLAY_MODE.NORMAL || mode === DISPLAY_MODE.DEBUG) return true
    if (!lastStartedToolId) return false
    for (let i = items.length - 1; i >= 0; i--) {
        const it = items[i]
        if (it.kind !== 'assistant_message') continue
        const parsed = getParsedContent(it)
        const blocks = parsed?.message?.content
        if (!Array.isArray(blocks)) continue
        const hasTool = blocks.some(b => b?.type === 'tool_use' && b?.id === lastStartedToolId)
        if (!hasTool) continue
        if (it.display_level === DISPLAY_LEVEL.DEBUG_ONLY) return false
        if (mode === DISPLAY_MODE.CONVERSATION) return isCurrentBlockDetailed
        if (mode === DISPLAY_MODE.SIMPLIFIED) {
            if (it.display_level === DISPLAY_LEVEL.ALWAYS) return true
            const head = it.group_head ?? it.line_num
            return expandedGroups.includes(head)
        }
        return true
    }
    return false
}

// The working line's tool-card visibility, published by recomputeVisualItems for the state of one
// rebuild: the line asks it for the id of the tool that started last. A process_tools message
// changes that id and the tools, but no rebuild input (items, mode, groups, detail toggles), so the
// line asks again without a rebuild. Each answer is kept for the probe's lifetime (one rebuild).
function createToolVisibilityProbe(items, mode, expandedGroups, isCurrentBlockDetailed) {
    const known = new Map()
    return toolId => {
        if (!known.has(toolId)) known.set(toolId, computeLastToolVisible(items, toolId, mode, expandedGroups, isCurrentBlockDetailed))
        return known.get(toolId)
    }
}

// The tools the working line shows, per session: a copy of the process's tools, refreshed only
// where the working row used to be rebuilt with them. A deferred session (no view shows it, or
// the page is hidden) keeps its copy until the catch-up rebuild, so a tool that started while
// hidden still waits its 500 ms on return (WorkingAssistantMessage, TOOL_STATUS_DELAY_MS).
// A launched ephemeral session never shows tools. Writes only on a real change.
function writeWorkingTools(localState, sessionId, processState, session) {
    const ephemeral = isLaunchedEphemeral(session)
    const tools = ephemeral ? [] : processState?.tools || []
    const lastStartedToolId = ephemeral ? null : processState?.lastStartedToolId || null
    const copies = (localState.workingTools ??= {})
    const current = copies[sessionId]
    if (current && current.lastStartedToolId === lastStartedToolId && jsonValuesEqual(current.tools, tools)) return
    copies[sessionId] = { tools, lastStartedToolId }
}

// Whether the debug view is forced for a session: its own override or the one of
// any ancestor (a subagent inherits the override of the session that spawned it).
function isDebugForced(localState, sessions, sessionId) {
    const seen = new Set()
    for (let id = sessionId; id && !seen.has(id); id = sessions[id]?.parent_session_id) {
        if (localState.sessionDebugOverride[id]) return true
        seen.add(id)
    }
    return false
}

/**
 * Base MRU eligibility: the session exists in the store, isn't hidden, and isn't
 * a subagent (subagents are reached through their parent, never standalone).
 * Archived state is intentionally NOT considered here — the two MRU consumers
 * diverge on it: the Ctrl+` switcher keeps archived sessions (this predicate),
 * the post-archive fallback drops them (`isSwitchableSession`).
 * @param {object|undefined} session
 * @returns {boolean}
 */
function isMruEligible(session) {
    return !!session && !session.hidden && !session.parent_session_id
}

/**
 * Whether a session is a valid target for the post-archive auto-navigation
 * fallback (`getNextMruPath`). Like `isMruEligible` but archived sessions are
 * excluded: after archiving the current session we must land on a *non*-archived
 * one, never bounce onto another archived session. The Ctrl+` switcher
 * deliberately uses the looser `isMruEligible` instead — it lets you jump back
 * to a session you just archived (MRU = the last sessions you were on, whatever
 * their state).
 * @param {object|undefined} session
 * @returns {boolean}
 */
function isSwitchableSession(session) {
    return isMruEligible(session) && !session.archived
}

export const useDataStore = defineStore('data', {
    state: () => ({
        // Server data
        projects: {},       // { id: { id, sessions_count, mtime, stale, worktree_of } } — worktree_of: parent project id when this project is a git worktree, else null
        // True once loadHomeData has run to its end (success or not): the projects that map a
        // worktree to its main repository are in. The artifacts list's arrival waits for it.
        projectsLoaded: false,
        sessions: {},       // { id: { id, project_id, provider, last_line, mtime, stale } }
        // Projectless sessions (docs/plans/2026-12-05-projectless-sessions-design.md).
        // `root`: the projectless root from `/api/bootstrap/`, fixed for the page life.
        // `trustedFolders`: the session folders whose trust decision is "trusted",
        // from `/api/home/`, then kept current by `projectless_folder_updated` frames.
        projectless: { root: null, trustedFolders: new Set() },
        artifactBookmarks: {},      // { id: { id, name, scope, session_id, project_id, relative_path, root, file_ext, available? } } — artifact bookmarks
        artifactBookmarksLoaded: false,
        // Session items indexed by session ID.
        // { sessionId: [{ line_num, content, display_level, ... }] } - line_num is 1-based
        //
        // ⚠️  IMPORTANT: Never access item.content directly for parsing.
        // Use getParsedContent(item) from utils/parsedContent.js instead.
        // Use hasContent(item) to check if content is available.
        sessionItems: {},

        // Process state for active Claude processes
        // { sessionId: { state: 'starting'|'assistant_turn'|'user_turn'|'dead', error?: string } }
        processStates: {},

        // Bumped once each reconnect refresh (``refreshAllLoadedToolStates``) has
        // settled: a card whose last fetch failed during the outage retries on it.
        connectionEpoch: 0,

        // Lifecycle state of each provider's orchestrator (mirrors backend
        // `twicc.providers.state.ProviderState`). Updated from the bootstrap
        // payload and live `provider_state_changed` WS messages. Used by
        // `isProviderAvailable` (provider must be both intent-enabled AND
        // in 'running' state) to gate runtime UI (callouts, pickers, ...).
        // Default fallback when a provider is missing from the map: 'stopped'.
        // { 'claude_code': 'running', 'codex': 'stopped' }
        providerStates: {},

        // Weekly activity data (from /api/home/ endpoint)
        // { _global: [...], projectId: [...] } — each value is Array of { date, user_message_count }
        weeklyActivity: {},

        // Message turns of each project over its whole history (from
        // /api/home/; the weekly series stop at 52 weeks). { projectId: N },
        // a project without any turn is absent.
        projectTotalTurns: {},

        // WebSocket connection state (updated by useWebSocket composable)
        wsConnected: false,

        // Startup progress (from WebSocket startup_progress messages).
        // Indexed by phase, then by provider key — so the per-phase total
        // displayed in the UI is the sum of every provider that emitted
        // progress for that phase. Provider-agnostic phases (e.g.
        // ``search_index``) bucket under ``__global__``.
        // Shape: { [phase]: { [provider | '__global__']: { current, total, completed } } }
        startupProgress: {},

        // Server info (from WebSocket messages)
        currentVersion: null,           // string, from server_version message
        pendingChangelogVersion: null,  // string, version to show in changelog dialog after app is ready
        previousChangelogVersion: null, // string, previousLastChangelogVersionSeen from backend
        // True while the startup hybrid-mode announcement (App.vue) is pending or
        // open. The changelog auto-open waits for this to clear so the two dialogs
        // never stack on launch — the announcement takes priority.
        hybridAnnouncementActive: false,
        // Same purpose as hybridAnnouncementActive, but for the telemetry notice
        // (App.vue). Kept as its own flag rather than folded into the hybrid one —
        // the two can be pending independently (e.g. hybrid holds the floor first,
        // then releases into a still-pending telemetry notice) and a shared name
        // would read as hybrid-specific everywhere else it's referenced.
        telemetryNoticeActive: false,
        // Same purpose again, for the initial provider-activation dialog
        // (App.vue). That dialog is modal and refuses to close until the user
        // picks providers, so it must hold the floor. A first install no longer
        // gets a forced changelog at all, but the dialog also serves as recovery
        // when disabledProviders is empty or corrupted — which can happen on an
        // upgrade, where a forced changelog IS pending.
        providerActivationActive: false,
        latestVersion: null,            // { version, releaseUrl } or null, from update_available message

        // Local UI state (separate from server data to avoid being overwritten)
        localState: {
            awaitingSendResume: false,
            ephemeralControls: {},
            ephemeralIds: {},
            projectsList: {
                loading: false,
                loadingError: false
            },
            projects: {},   // { projectId: { sessionsFetched, sessionsLoading, sessionsLoadingError, hasMoreSessions, oldestSessionMtime } }
            sessions: {},   // { sessionId: { itemsFetched, itemsLoading, itemsLoadingError, itemsLoadingErrorReason } }

            // Expanded groups - per session (session-level groups)
            // { sessionId: [groupHeadLineNum, ...] }
            // Using array instead of Set for Vue reactivity
            sessionExpandedGroups: {},
            sessionEventHistory: {},
            sessionEventSegments: {},
            sessionEventRetired: {},

            // Expanded internal groups - per session, per item (content-level groups within ALWAYS items)
            // { sessionId: { lineNum: [startIndex, ...] } }
            // Two-level structure allows easy invalidation of entire session
            sessionInternalExpandedGroups: {},

            // Blocks expanded to detailed mode in conversation view.
            // { sessionId: [userMessageLineNum, ...] }
            // Each entry is the line_num of the last user_message before a non-user block.
            // When present, all non-user items following that user_message (up to the next
            // user_message) are rendered in detailed/normal mode instead of conversation mode.
            // Using array instead of Set for Vue reactivity (same pattern as sessionExpandedGroups).
            // Ephemeral: not persisted, lost on page refresh.
            sessionDetailedBlocks: {},

            // Debug display override — per session (dev-mode "force debug view"
            // toggle in the session header). When set, the session renders in
            // DISPLAY_MODE.DEBUG regardless of the global display mode.
            // { sessionId: true }. Ephemeral: not persisted, lost on page refresh.
            sessionDebugOverride: {},

            // Visual items - computed from sessionItems, display mode, and expanded groups
            // { sessionId: [{ lineNum, isGroupHead?, isExpanded? }, ...] }
            sessionVisualItems: {},

            // Visual item reference cache - used to stabilize object references
            // across recomputes so Vue skips re-renders for unchanged items.
            // { sessionId: Map<lineNum, visualItem> }
            // Internal reactive Pinia state. Map access returns row proxies shared
            // with the visual list; templates do not read the cache directly.
            visualItemCache: {},

            // Tool-card visibility of the working line, per session with a working row:
            // { sessionId: (toolId) => boolean }, replaced by every rebuild that has the row
            // (createToolVisibilityProbe). A function, so Vue stores it as is (no proxy).
            workingToolVisibility: {},

            // Tools shown by the working line, per session: { sessionId: { tools,
            // lastStartedToolId } }, a copy of processStates refreshed by syncWorkingTools and by
            // the rebuilds that have the working row (writeWorkingTools).
            workingTools: {},

            // Open tabs per session - for tab restoration when returning to a session
            // { sessionId: { tabs: ['main', 'agent-xxx', ...], activeTab: 'agent-xxx' } }
            // Note: 'main' is always implicitly open, but included for consistency
            sessionOpenTabs: {},

            // Dockable layout intention per session (ephemeral; persistence deferred).
            // { sessionId: { assignment: { tabId: dockId }, collapsed: [dockId], activeSide,
            //                activeResize, activeByGroup: { groupKey: tabId },
            //                resizeFractions: { configKey: number }, tabOrder: [tabId],
            //                maximized: [dockId] | null } }
            // Geometry is NOT stored here — only the user's drag intention (fractions). The pure
            // layout resolver recomputes px from these (clamped) on every render. `maximized` is a
            // transient view state (a region's dockIds, or ['center']) — excluded from persistence.
            sessionLayout: {},

            // Agent links cache - maps tool_id to agent_id for Task tool_use items
            // { sessionId: { toolId: agentId } }
            // Only caches found agents (not-found triggers polling, not caching)
            ...agentLinkState(),
            // rootSessionId -> generation of the newest ``/subagents/`` fetch started
            // for it. ``agentFetches`` is also bumped by ``clearAgentLinks``: this
            // tells a discard by a newer fetch (never re-issued) from one by a clear.
            agentFetchStarts: {},
            // { subagentId: true } — subagent rows without loaded items that a
            // reconnect could not re-read (their root is not in ``agentLoaded``).
            // A marked row is read once when its root enters ``agentLoaded`` or its
            // subagent tab opens, then the mark clears (``markSubagentRowsAfterReconnect``).
            staleSubagentRows: {},
            sessionProjectMoves: {},
            // sessionId -> { tool_use_id: run_id } for the in-chat "View Workflow" button.
            workflowLinks: {},

            // Tool states - maps tool_use_id to { resultCount, completedAt, error, extra, toolResultLineNums }
            // { sessionId: { toolUseId: { resultCount, completedAt, error, extra, toolResultLineNums } } }
            // Populated by fetchToolStates on session load and WS tool_state
            toolStates: {},

            // Live items - tracks which session items arrived via WebSocket (real-time).
            // { sessionId: Set<lineNum> }
            // Used by auto-open live edit diffs feature: only items received in real-time
            // should auto-open, not historical items loaded from the API.
            liveItems: {},

            // Open wa-details state - persists open/close across virtual scroller mount/unmount.
            // { sessionId: { key: true, ... } }
            // Keys: toolId for tool_use details, `result:${toolId}` for tool result details.
            // Only open items are stored (sparse map). Ephemeral: not persisted, lost on refresh.
            openDetails: {},

            // Project display names cache - computed from name, directory, or id
            // { projectId: displayName }
            // Updated when project data changes
            projectDisplayNames: {},

            // Draft messages - unsent messages/titles per session
            // { sessionId: { message?: string, title?: string } }
            // Persisted to IndexedDB with debounce
            draftMessages: {},
            draftMessageEdits: {},
            asyncQuestionSnapshots: {},
            asyncQuestionDrafts: {},
            asyncQuestionNotices: {},
            asyncQuestionSendLocks: {},

            // Monotonic per-session counters bumped by appendDraftMessage.
            // A mounted composer watches its counter to resync its textarea:
            // its draft watcher deliberately ignores non-empty textareas, so
            // a programmatic append needs this explicit side channel.
            // { sessionId: number }. Ephemeral: not persisted.
            draftAppendSignals: {},

            // Title suggestions by session ID
            // Format: { sessionId: { suggestion: string, sourcePrompt?: string } }
            titleSuggestions: {},

            // Map { draftId: canonicalId } populated by ``bindDraftSession`` so
            // any backend message that still carries the draft id (e.g. a
            // ``title_suggested`` whose ``suggest_title`` was sent before the
            // bind) can be redirected to the canonical key. Lives for the
            // session's lifetime; entries don't go stale because the canonical
            // id is what every consumer now uses.
            draftAliases: {},

            // Ephemeral sessions waiting on a local automatic title. The
            // module-level watcher applies the matching suggestion through
            // setDraftTitle. Real sessions use backend title automation.
            // Keep projectId in the registration API's existing entry shape.
            // Format: { sessionId: { projectId: string } }
            pendingTitleAutoApply: {},

            // Draft attachments - media files pending send per session
            // { sessionId: Map<mediaId, DraftMedia> }
            // Stored separately from draftMessages to avoid rewriting large blobs on each keystroke
            attachments: {},

            // Composer attachment records (spec 2026-10-03 §9.1), persisted in
            // IndexedDB `draftAttachments`: references to staged uploads, no
            // file content. { sessionId: { attachmentId: {id, sessionId,
            // bucket, position, name, size, mimeType, kind} } }
            attachmentRecords: {},

            // Memory-only state of each composer attachment (§9.2): display
            // state ('uploading' | 'ready' | 'failed' | 'missing'), progress,
            // whether chip Retry is possible, the controller pause reason, the
            // current upload attempt (`clientId`) and its upload key.
            // { attachmentId: {state, progress, retryable, pauseReason, clientId, uploadKey} }
            attachmentRuntime: {},

            // Legacy medias (drafts saved before staged uploads) that cannot be
            // decoded (§9.6): they stay legacy chips and block Send until the
            // user removes them. Memory only (the next start decodes again).
            // { sessionId: [mediaId, ...] }
            legacyFailedIds: {},

            // MRU (Most Recently Used) navigation tracking
            // Ordered array of { path, sessionId } entries, most recent first
            // path: the full route path (e.g. /project/abc/session/xyz/files)
            // sessionId: the session ID from the route, or null if no session selected
            // Used to navigate back when archiving the current session
            mruPaths: [],

            // Ordered ids of the sessions currently shown in the sidebar list,
            // published by SessionList.vue (its already-filtered `sessions`
            // computed). The Ctrl+Shift+` switcher reads this to offer the
            // on-screen list — pushing the rendered result guarantees parity
            // (filters, scope, search) far more simply than recomputing it.
            displayedSessionIds: [],

            // Count of artifact bookmarks currently shown in the sidebar list,
            // published by ArtifactBookmarkList.vue (its already-filtered `list`
            // computed). The mirror of `displayedSessionIds` for the artifacts
            // sidebar mode — read to drive the `data-has-items` presence flag on
            // `.sidebar-sessions`. A count (not ids) since no consumer needs the
            // ids yet.
            displayedArtifactBookmarkCount: 0,

            // Optimistic messages - user messages displayed immediately after an
            // idle send, before the backend confirms with a real user_message item.
            // One per session, line SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.
            // { sessionId: { syntheticKind, content, kind } }
            // Cleared when any real user_message arrives live (addSessionItems),
            // when an API-loaded user_message matches it
            // (clearOptimisticMessageIfMatched), and by the command completions
            // (compaction, goal, plan) that write no matching line.
            optimisticMessages: {},
            // Mid-turn bubbles - messages sent while the agent works, shown at
            // once until their real user_message line arrives (several per
            // session, in send order, lines SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE).
            // { sessionId: [item] }, each item carrying `_midTurn`
            // ({ requestId, sendPoint, matchKey, text, entry }). Cleared per
            // bubble by a matching real line (resolveMidTurnMessages) or by a
            // send failure (_applySendFailure).
            midTurnMessages: {},
            // Send anchors - with the anchorSentMessage setting on, the message
            // the user last sent from this tab, kept at the top of the chat view
            // (utils/sendAnchor.js). { sessionId: SendAnchor }. The anchor follows
            // its message's row (idle or mid-turn bubble → real line, → failed
            // bubble) and ends when that row disappears with no replacement
            // (checked by recomputeVisualItems), at the unload of the session,
            // or when the setting is turned off.
            sendAnchors: {},
            // Failed sends, rendered in the conversation flow as red
            // user-message bubbles with Retry/Edit/Delete actions (messaging
            // pattern). Set when a send_message error frame matches an
            // in-flight send or when the audit declares a snapshot lost.
            // { sessionId: { requestId: { requestId, text, medias,
            //   mediasDropped, code, message, sentAt, item } } }
            // ``item`` is the materialized synthetic session item (built once,
            // injected by recomputeVisualItems like the optimistic message).
            failedSends: {},

            // Staged (pending, not-yet-committed) hybrid switch for an existing
            // SDK session, keyed by sessionId. A startup-type change: chosen via
            // the toggle dialog but only committed (`set_session_hybrid`) on the
            // next Send / Apply. Deliberately volatile — NOT persisted to
            // IndexedDB — so a page reload before applying drops the staged
            // choice (the switch is irreversible only once committed).
            // { sessionId: true }
            stagedHybrid: {},

            // Streaming blocks - live text/thinking deltas from the SDK stream.
            // { sessionId: { messageId, blocks: [{ blockIndex, blockType, text, stopped, uuid }] } }
            // Each block is rendered as a synthetic visual item until the real
            // SessionItem (matched by message_id + uuid) arrives from the watcher.
            // `stopped` is set to true when content_block_stop fires (text is final
            // but uuid not yet known). While any block has stopped=false, the
            // WorkingAssistantMessage is hidden (streaming is actively showing content).
            streamingBlocks: {},

            // Pending draft → canonical session bindings, armed when a
            // `session_bound` WS message arrives before the canonical
            // session is in the store (i.e. before the watcher's
            // `session_updated`). { draftSessionId: sessionId }
            // Drained by tryFinalizePendingBinding() the moment the
            // canonical session lands in the store.
            pendingDraftBindings: {},

            // Peer messages delivered to a draft (a new session, or a draft
            // picked in the review dialog), waiting for that session to exist.
            // { sessionId: [peerMessageId, …] } — a draft can receive several
            // messages. Keyed by the draft id, rekeyed to the canonical one on
            // bind. Drained by `_tryLinkPeerDelivery` when the real session
            // lands in the store, which is what finally records each delivery
            // target backend-side. Mirrored on the draft's IndexedDB record
            // (`peerMessageIds`), so the links survive a reload between the
            // delivery and the first send.
            pendingPeerDeliveries: {},
        }
    }),

    getters: {
        /**
         * Find an artifact bookmark by its (session, relative path) — used by the
         * artifact action bar to reflect the bookmarked state of the shown file.
         */
        artifactBookmarkFor: (state) => (sessionId, relativePath) =>
            Object.values(state.artifactBookmarks).find(
                b => b.session_id === sessionId && b.relative_path === relativePath,
            ) || null,
        /**
         * Display-ready list for the Ctrl+` session switcher: the most-recently
         * visited sessions, newest first, one entry per session (the MRU is
         * already deduped by session, keeping the latest sub-route visited).
         * Project-page entries (no sessionId) are dropped — this is a session
         * switcher — and ineligible sessions are filtered via isMruEligible
         * (vanished / hidden / subagents). Archived sessions are kept on purpose:
         * the MRU is state-agnostic, so you can switch straight back to a session
         * you just archived. Capped at MRU_SWITCHER_LIMIT. Each item is
         * { session, path }, where `path` is the exact URL to restore (so
         * committing lands on the last tab visited within that session).
         */
        mruSwitcherSessions: (state) => {
            const out = []
            for (const entry of state.localState.mruPaths) {
                if (!entry.sessionId) continue
                const session = state.sessions[entry.sessionId]
                if (!isMruEligible(session)) continue
                out.push({ session, path: entry.path })
                if (out.length >= MRU_SWITCHER_LIMIT) break
            }
            return out
        },
        /**
         * Display-ready list for the "displayed sessions" mode of the switcher:
         * the sidebar's currently-rendered sessions, in order. Sourced from the
         * ids SessionList publishes (already filtered/scoped/searched), so no
         * re-filtering here — we trust the published list and just resolve each
         * id to its session, dropping any that vanished. Each item is
         * { session }; the navigation target is built at commit time.
         */
        displayedSwitcherSessions: (state) => {
            const out = []
            for (const id of state.localState.displayedSessionIds) {
                const session = state.sessions[id]
                if (!session) continue
                out.push({ session })
            }
            return out
        },
        // Data getters: derived activity keeps raw mtimes intact for synchronization.
        projectActivityById: (state) => buildProjectActivityIndex(Object.values(state.projects)),
        getProjectActivity() {
            const activityById = this.projectActivityById
            return (projectId) => activityById.get(projectId) ?? 0
        },
        projectActivityComparator() {
            return createProjectActivityComparator(this.projectActivityById)
        },
        // Order of every project list: by activity, or alphabetical when the setting is on.
        projectListComparator() {
            return createProjectListComparator(useSettingsStore().isSortProjectsAlphabetically, this.projectActivityById)
        },
        // The three ordered project lists keep their array while the order and the
        // membership do not change (utils/projectLists.js): an activity update that
        // moves no project re-renders none of their consumers. Shared arrays: never mutate.
        // Includes every raw project object for aggregates and uniqueness checks.
        getProjects() {
            return getProjectLists(this).all()
        },
        // Top-level lists inherit cached worktree activity before UI visibility filters.
        getListableProjects() {
            return getProjectLists(this).listable()
        },
        // Worktree rows retain their own activity; ordered like the project lists.
        // The function itself is stable: it reads nothing until called.
        getWorktreesOf() {
            const lists = getProjectLists(this)
            return (projectId) => lists.worktreesOf(projectId)
        },
        // Ids of the archived projects; reads `archived` only, never activity (retained `Set`).
        archivedProjectIds: (state) => getArchivedProjectIds(state),
        // Parent project id -> its worktree ids in project-id order; reads `worktree_of`
        // only, never activity (retained `Map`). Use `getWorktreesOf` to display worktrees.
        worktreeIdsByParent: (state) => getWorktreeIdsByParent(state),
        // Session scope of a project: the project itself plus its own git
        // worktrees. A worktree's sessions/cost/activity belong to its main
        // repository's whole, so viewing a main repo aggregates its worktrees'
        // sessions too — like a workspace aggregates its members, one level
        // down. Worktrees are kept regardless of archived state: the
        // session-level archive filter hides their sessions when "show archived"
        // is off, so toggling the flag needs no refetch. Returns [projectId] for
        // the All-Projects / workspace pseudo-ids (they scope sessions their own
        // way), or [] when no project id is given.
        getProjectScopeIds: (state) => (projectId) => {
            if (!projectId || projectId === ALL_PROJECTS_ID || isWorkspaceProjectId(projectId)) {
                return projectId ? [projectId] : []
            }
            const ids = [projectId]
            for (const p of Object.values(state.projects)) {
                if (p.worktree_of === projectId) ids.push(p.id)
            }
            return ids
        },
        // Indicator/badge scope of a project: the project itself plus its
        // *visible* git worktrees, respecting the "show archived projects"
        // setting. Mirrors `getProjectScopeIds` but archived-aware — process /
        // unread badges and unread counts reflect what the user can see, while
        // `getProjectScopeIds` (archived-blind) drives session fetching and
        // whole-project stats. This is the single definition of a project
        // badge's scope: `AggregatedProcessIndicator` expands every project id
        // it receives through it, so a project's badge aggregates its worktrees
        // exactly like a workspace aggregates its members one level down.
        // Returns [projectId] for the All-Projects / workspace pseudo-ids (they
        // scope their own way), or [] when no project id is given.
        getProjectIndicatorScopeIds: (state) => (projectId) => {
            if (!projectId || projectId === ALL_PROJECTS_ID || isWorkspaceProjectId(projectId)) {
                return projectId ? [projectId] : []
            }
            const showArchived = useSettingsStore().isShowArchivedProjects
            const ids = [projectId]
            for (const p of Object.values(state.projects)) {
                if (p.worktree_of === projectId && (showArchived || !p.archived)) ids.push(p.id)
            }
            return ids
        },
        getProject: (state) => (id) => state.projects[id],
        // Effective icon URL per project id, resolved by walking the inheritance
        // chain (utils/projectIcon.js) so a manual override cascades to
        // descendants. Memoized as a map — recomputed only when `projects`
        // changes — so per-render lookups (session lists, palette, …) are O(1).
        resolvedProjectIcons: (state) => {
            const out = {}
            for (const id in state.projects) {
                out[id] = resolveProjectIconUrl(id, state.projects)
            }
            return out
        },
        // Set of project ids whose *effective* trust is NOT trusted — i.e.
        // explicitly untrusted (`trust === false`) OR unknown (no own decision
        // and nothing resolvable up the chain). Drives the untrusted-project
        // indicator shown on project/worktree badges and in the command palette.
        // Computed once and cached by Pinia; thanks to Vue's fine-grained
        // reactivity it only recomputes when a trust-relevant field
        // (`trust`/`trust_propagation`/`worktree_of`/`directory`) of some project
        // changes value or a project is added/removed — never on a plain `mtime`
        // bump (the resolver reads none of those churny fields).
        // The projectless project never appears here: its own `trust` is always null,
        // and each of its session folders carries its own decision (see `isSessionUntrusted`).
        untrustedProjectIds: (state) => {
            const ids = new Set()
            for (const id in state.projects) {
                if (isProjectlessProjectId(id)) continue
                if (resolveProjectTrust(id, state.projects).state !== true) ids.add(id)
            }
            return ids
        },
        // The special project of projectless sessions, or null before the home read.
        projectlessProject: (state) => state.projects[PROJECTLESS_PROJECT_ID] ?? null,
        // Whether a new session can start in `project`. False only for the ordinary
        // project whose directory is the projectless root (read-only). The archived
        // and stale rules of each picker stay their own.
        isSessionTargetProject: () => (project) => !!project && project.projectless_root !== true,
        // Whether `session` runs untrusted. A projectless session reads the decision
        // of its session folder; one with no folder yet (a draft, or a row that has
        // not arrived) reads the global initial decision. Any other session reads its
        // project's effective trust (a project absent from the store stays untrusted).
        isSessionUntrusted: (state) => (session) => {
            if (isProjectlessSession(session)) {
                const folder = session.projectless_folder
                if (folder) return !state.projectless.trustedFolders.has(folder)
                return useSettingsStore().isProjectlessTrustByDefault !== true
            }
            return resolveProjectTrust(session?.project_id, state.projects).state !== true
        },
        // Resolve a project id to its main repository's project id: if the
        // project is a git worktree (`worktree_of` set), return the parent's id,
        // else the id itself. Used to display snippet/preset lists based on the
        // main repo while in a worktree session — a worktree has no workspaces or
        // project-scoped snippets of its own, so it borrows the main
        // repository's. Falls back to the id as-is when the project is unknown.
        getMainRepoProjectId: (state) => (projectId) =>
            (projectId && state.projects[projectId]?.worktree_of) || projectId,
        getProjectSessions: (state) => (projectId) =>
            getStableSessionList(state, projectId, ALL_PROJECTS_ID),
        getAllSessions: (state) =>
            getStableSessionList(state, ALL_PROJECTS_ID, ALL_PROJECTS_ID),
        // Stable session list of a scope from `resolveSessionScope` (`utils/sessionLists.js`):
        // `{ members, ordered }`, one object per scope key.
        getScopeSessionList: (state) => (scope) => getScopeSessionList(state, scope),
        // Root sessions (no `parent_session_id`), reactive records in store order.
        rootSessions: (state) => getRootSessions(state),
        // Memoized `hasUnreadContent(session)`: a timestamp change that does not flip it stops at the memo.
        hasUnreadContentMemo: (state) => (session) => getUnreadMemos(state).unreadContent(session),
        getSession: (state) => (id) => state.sessions[id],
        getSessionProvider: (state) => (sessionId) => state.sessions[sessionId]?.provider ?? null,
        getSessionItems: (state) => (sessionId) => state.sessionItems[sessionId] || [],
        /**
         * Latest task/todo/plan snapshot for a session, normalised across
         * providers (Claude Code ``TodoWrite`` / ``Task*``, Codex
         * ``update_plan``). Returns ``null`` when the session has no task state
         * (backend default ``{}``), so consumers can ``v-if`` on the result.
         * Shape: ``{provider, source, line, updated_at, explanation, items:
         * [{status, content?, activeForm?}]}``. Carried on the serialized
         * Session like every other field (see ``serialize_session`` backend +
         * ``updateSession``), so it stays reactive through ``session_updated``.
         * Not rendered anywhere yet — exposed for future consumers.
         */
        getSessionTasks: (state) => (sessionId) => {
            const tasks = state.sessions[sessionId]?.tasks
            return tasks && tasks.items ? tasks : null
        },
        /**
         * Plan-like documents the session touched (``Session.plan_paths``),
         * sorted newest-first by ``updated_at``. Entries: ``{path, exists,
         * created_at, updated_at, source}`` — ``path`` is relative to the
         * session's project directory when the doc lives under it (resolve
         * with the ``worktree_of`` parent as fallback), absolute otherwise
         * (e.g. the native Claude plan). ``[]`` when none. Carried on the
         * serialized Session, so it stays reactive through ``session_updated``.
         * Drives the Plan tab (``PlanPane.vue``).
         */
        getSessionPlanDocs: (state) => (sessionId) => {
            const docs = state.sessions[sessionId]?.plan_paths
            if (!Array.isArray(docs) || docs.length === 0) return []
            return [...docs].sort(
                (a, b) => String(b.updated_at || '').localeCompare(String(a.updated_at || '')),
            )
        },
        /**
         * The session's current goal — the last entry of the goal lifecycle
         * history (``Session.goals``, see the backend ``providers/goals.py``
         * docstring for the shape), or ``null`` when the session never had a
         * goal or the user dismissed the latest one. Shape: ``{objectives:
         * [str], state: 'active'|'completed', cleared, raw_state, created_at,
         * updated_at, dismissed?}``. Carried on the serialized Session, so it
         * stays reactive through ``session_updated``.
         */
        getSessionCurrentGoal: (state) => (sessionId) => {
            const goals = state.sessions[sessionId]?.goals
            const last = goals?.length ? goals[goals.length - 1] : null
            return last && !last.dismissed ? last : null
        },

        /**
         * What recovery (if any) to offer on a terminal API-error item — returns
         * ``'resend' | 'retry' | null``:
         *  - ``'resend'`` — the turn errored at its very start: the displayed
         *    item RIGHT BEFORE it is a real ``user_message``, so re-send that
         *    prompt (the original text; attachments are already in context).
         *  - ``'retry'`` — the error hit MID-turn: the item before it is
         *    anything else (assistant output, a tool result, …), so there is no
         *    clean message to re-send — ask the agent to resume the interrupted
         *    turn instead.
         *  - ``null`` — a displayed item follows this api_error (not the last
         *    turn), there is no recoverable predecessor, a send is already in
         *    flight, or the agent is already starting/working.
         * Purely DB-derived (survives reload, identical SDK/hybrid). The caller
         * gates on ``isApiErrorMessage`` (terminal shape) first; intermediate
         * retry-progress items never reach here.
         * @param {string} sessionId
         * @param {number} lineNum - this api_error item's line number
         */
        apiErrorRecovery: (state) => (sessionId, lineNum) => {
            // A send/recovery already in progress (optimistic bubble, failed-send
            // bubble, or the agent already starting/working) → offer nothing.
            if (state.localState.optimisticMessages[sessionId]) return null
            if (state.localState.midTurnMessages?.[sessionId]?.length) return null
            const failed = state.localState.failedSends[sessionId]
            if (failed && Object.keys(failed).length) return null
            const procState = state.processStates[sessionId]?.state
            if (procState === PROCESS_STATE.STARTING || procState === PROCESS_STATE.ASSISTANT_TURN) {
                return null
            }
            const items = state.sessionItems[sessionId]
            if (!items) return null
            // Walk the DISPLAYED items (ALWAYS / COLLAPSIBLE — debug-only and
            // not-yet-computed lines don't count) from the tail: nothing
            // displayed may follow this api_error, and the displayed item right
            // before it decides the affordance (user_message → resend, anything
            // else → retry).
            for (let i = items.length - 1; i >= 0; i--) {
                const it = items[i]
                if (it.display_level !== DISPLAY_LEVEL.ALWAYS
                    && it.display_level !== DISPLAY_LEVEL.COLLAPSIBLE) continue
                if (it.line_num > lineNum) return null
                if (it.line_num === lineNum) continue
                return it.kind === 'user_message' ? 'resend' : 'retry'
            }
            return null
        },

        /**
         * Line number of the error card that carries the auto-resume notice
         * (design 2026-12-02-provider-error-auto-resume, §4.11): the last
         * DISPLAYED item (ALWAYS / COLLAPSIBLE, same rule as
         * ``apiErrorRecovery``) when it is an ``api_error``, else null. Null
         * also when the session has no series: the session header then shows
         * the notice instead (a hybrid failure can lack a card).
         */
        autoResumeErrorCardLine: (state) => (sessionId) => {
            if (!state.sessions[sessionId]?.auto_resume) return null
            const items = state.sessionItems[sessionId]
            if (!items) return null
            for (let i = items.length - 1; i >= 0; i--) {
                const it = items[i]
                if (!it) continue  // read-only shares back a sparse (line_num-keyed) array
                if (it.display_level !== DISPLAY_LEVEL.ALWAYS
                    && it.display_level !== DISPLAY_LEVEL.COLLAPSIBLE) continue
                return it.kind === 'api_error' ? it.line_num : null
            }
            return null
        },

        // Process state getter - returns { state, error?, pending_requests? } or null if no active process
        getProcessState: (state) => (sessionId) => state.processStates[sessionId] || null,

        // Whether the tool card of `toolId` shows in the chat, as the working line needs it
        // (computeLastToolVisible). It reads the probe of the last rebuild, so the line
        // re-evaluates when a rebuild replaces it, and on its own when the tool id changes.
        isWorkingToolVisible: (state) => (sessionId, toolId) => {
            const probe = state.localState.workingToolVisibility?.[sessionId]
            return probe ? probe(toolId) : true
        },

        // The tools the working line shows ({ tools, lastStartedToolId }), or null.
        getWorkingTools: (state) => (sessionId) => state.localState.workingTools?.[sessionId] || null,

        // Effective context max for a session — provider-specific rules (such
        // as Claude Code's auto-promote-to-1M when usage > 85% of the 200K
        // window) live in the provider helpers. Single source of truth used by
        // the settings selector, the header progress ring, and the value sent
        // to the backend so they stay in sync. ``overrideModel`` lets callers
        // preview the value for a model not yet persisted on the session.
        getEffectiveContextMax: (state) => (sessionId, overrideModel = undefined) => {
            const session = state.sessions[sessionId]
            if (!session) return null
            const helpers = getProviderHelpers(session.provider)
            return helpers ? helpers.getEffectiveContextMax(session, overrideModel) : (session.context_max ?? null)
        },

        /**
         * Whether a stop request has been sent for this session and we're
         * waiting for the backend to confirm the process has died.
         * Used by UI components to show a spinner / disabled state on stop buttons.
         */
        isSessionStopping: (state) => (sessionId) =>
            state.processStates[sessionId]?.stopping === true,

        // Whether a session has active (non-stopped) streaming blocks
        hasActiveStreaming: (state) => (sessionId) => {
            const streaming = state.localState.streamingBlocks[sessionId]
            return streaming?.blocks.some(b => !b.stopped) ?? false
        },

        // Pending requests getter - returns an array (oldest first) of pending requests,
        // or an empty array if none. Multiple permission asks can be concurrent within
        // a single session (parallel concurrency-safe tools like Read + Glob).
        getPendingRequests: (state) => (sessionId) =>
            state.processStates[sessionId]?.pending_requests || [],

        /**
         * Count sessions with unread content for a project's badge — its own
         * sessions plus those of its visible git worktrees (a project's badge
         * aggregates its worktrees like a workspace aggregates its members).
         * Uses the canonical `isSessionUnread` predicate. Membership is tested
         * against the scope set, so a worktree counted once never double-counts.
         * @param {string} projectId - The project ID
         * @returns {number} The number of unread sessions
         */
        getProjectUnreadCount() {
            return (projectId) => {
                return getProjectActivityIndex(this).unread(this.getProjectIndicatorScopeIds(projectId))
            }
        },
        getProjectActivitySummary() {
            const index = getProjectActivityIndex(this)
            return (projectIds, previous) => index.summary(projectIds, previous)
        },

        /**
         * Whether any session globally is in assistant_turn state.
         * Used by the dynamic favicon to make the robot nod.
         * Synthetic subagent states are skipped (a subagent is not a session,
         * and a stale synthetic must not pin the favicon "active"), as are
         * hidden sessions (kept out of every user-facing indicator).
         * @returns {boolean}
         */
        hasGlobalAssistantTurn: (state) => {
            for (const [sessionId, ps] of Object.entries(state.processStates)) {
                if (ps.synthetic || state.sessions[sessionId]?.hidden) continue
                if (ps.state === 'assistant_turn') return true
            }
            return false
        },

        /**
         * Whether at least one session of the given provider has a live (non-dead) process.
         * Dead processes are removed from processStates entirely, so any entry means alive.
         * Synthetic subagent states are skipped: they are display plumbing, not
         * real processes (hidden sessions DO count here — this is a safety guard,
         * not a user-facing counter, and their processes are just as live).
         * Used by the Settings panel to prevent disabling a provider that is still in use.
         * @returns {function(string): boolean}
         */
        hasActiveSessionForProvider: (state) => (provider) => {
            for (const ps of Object.values(state.processStates)) {
                if (ps?.synthetic) continue
                if (ps?.provider === provider) return true
            }
            return false
        },

        /**
         * Return the lifecycle state of the given provider, falling back to
         * ``'stopped'`` if absent from the map (a provider missing from the
         * snapshot is treated as not yet started, never as undefined).
         */
        getProviderState: (state) => (provider) => state.providerStates[provider] || 'stopped',

        /**
         * Whether the given provider is usable for runtime calls right now.
         * Combines the intent layer (settings store: enabledProviders) with
         * the runtime layer (this store: providerStates === 'running').
         * Used by every UI surface that pilots a provider's SDK/agent:
         * the in-session callout, the agent-settings picker, the rename
         * action, etc. Choices-of-intent UI (default-provider select,
         * settings sections) keep using settings.enabledProviders directly.
         */
        isProviderAvailable() {
            return (provider) => {
                if (!provider) return false
                const settings = useSettingsStore()
                return settings.enabledProviders.includes(provider)
                    && this.getProviderState(provider) === 'running'
            }
        },

        /**
         * Count sessions with unread content across all visible projects
         * (archived ones only when "show archived projects" is on). Feeds the favicon.
         * @returns {number} The number of unread sessions
         */
        getGlobalUnreadCount() {
            // Archived projects are out of sight unless the user chose to show
            // them: their sessions must not light the favicon nobody can trace.
            const showArchived = useSettingsStore().isShowArchivedProjects
            return getProjectActivityIndex(this).totalUnread(
                id => showArchived || !this.projects[id]?.archived
            )
        },

        // Startup progress getters — aggregate per-phase across every
        // provider that has reported progress. ``current`` and ``total``
        // are summed; ``completed`` is true only when every provider in
        // the phase has reported completion.
        initialSyncProgress: (state) => aggregatePhase(state.startupProgress.initial_sync),
        backgroundComputeProgress: (state) => aggregatePhase(state.startupProgress.background_compute),
        searchIndexProgress: (state) => aggregatePhase(state.startupProgress.search_index),
        isStartupInProgress: (state) => hasActiveStartupPhase(state.startupProgress),
        // The same probe as a function: each call reads `startupProgress`, so a
        // calling computed reruns on each progress message (sidebar block stages).
        inStartupPhase: (state) => () => hasActiveStartupPhase(state.startupProgress),
        isInitialSyncInProgress: (state) => {
            const byProvider = state.startupProgress.initial_sync
            if (!byProvider) return false
            return Object.values(byProvider).some(p => p && !p.completed)
        },

        // Local state getters - loading
        isProjectsListLoading: (state) => state.localState.projectsList.loading,
        areSessionsLoading: (state) => (projectId) =>
            state.localState.projects[projectId]?.sessionsLoading ?? false,
        areSessionItemsLoading: (state) => (sessionId) =>
            state.localState.sessions[sessionId]?.itemsLoading ?? false,

        // Local state getters - errors
        didProjectsListFailToLoad: (state) => state.localState.projectsList.loadingError,
        didSessionsFailToLoad: (state) => (projectId) =>
            state.localState.projects[projectId]?.sessionsLoadingError ?? false,
        didSessionItemsFailToLoad: (state) => (sessionId) =>
            state.localState.sessions[sessionId]?.itemsLoadingError ?? false,
        getSessionItemsLoadingErrorReason: (state) => (sessionId) => {
            const local = state.localState.sessions[sessionId]
            const descriptor = local?.itemsLoadingErrorMessage
            return descriptor ? i18n.global.t(descriptor.key, descriptor.params || {}) : local?.itemsLoadingErrorReason ?? null
        },

        // Local state getters - fetched
        areProjectSessionsFetched: (state) => (projectId) =>
            state.localState.projects[projectId]?.sessionsFetched ?? false,
        areAllProjectsSessionsFetched: (state) =>
            state.localState.projects[ALL_PROJECTS_ID]?.sessionsFetched ?? false,
        areSessionItemsFetched: (state) => (sessionId) =>
            state.localState.sessions[sessionId]?.itemsFetched ?? false,

        // Local state getters - pagination
        hasMoreSessions: (state) => (projectId) =>
            state.localState.projects[projectId]?.hasMoreSessions ?? true,

        // Get expanded groups for a session (returns array)
        getExpandedGroups: (state) => (sessionId) =>
            state.localState.sessionExpandedGroups[sessionId] || [],

        // Check if a group is expanded
        isGroupExpanded: (state) => (sessionId, groupHeadLineNum) => {
            const groups = state.localState.sessionExpandedGroups[sessionId]
            return groups ? groups.includes(groupHeadLineNum) : false
        },

        // Get expanded internal groups for a specific item in a session
        getInternalExpandedGroups: (state) => (sessionId, lineNum) => {
            const sessionGroups = state.localState.sessionInternalExpandedGroups[sessionId]
            if (!sessionGroups) return []
            return sessionGroups[lineNum] || []
        },

        // Check if an internal group is expanded
        isInternalGroupExpanded: (state) => (sessionId, lineNum, startIndex) => {
            const sessionGroups = state.localState.sessionInternalExpandedGroups[sessionId]
            if (!sessionGroups) return false
            const itemGroups = sessionGroups[lineNum]
            return itemGroups ? itemGroups.includes(startIndex) : false
        },

        // Get a single item by lineNum (handles 1-based to 0-based conversion)
        getSessionItem: (state) => (sessionId, lineNum) => {
            const items = state.sessionItems[sessionId]
            if (!items || lineNum < 1) return null
            return items[lineNum - 1] || null
        },

        // Get visual items for a session
        getSessionVisualItems: (state) => (sessionId) =>
            state.localState.sessionVisualItems[sessionId] || [],

        // Check if a conversation block is in detailed mode
        isBlockDetailed: (state) => (sessionId, userMessageLineNum) => {
            const blocks = state.localState.sessionDetailedBlocks[sessionId]
            return blocks ? blocks.includes(userMessageLineNum) : false
        },

        // Effective display mode for a session: a debug override (dev-mode header
        // toggle) on the session or any of its ancestors wins over the global display mode.
        getEffectiveDisplayMode: (state) => (sessionId) =>
            isDebugForced(state.localState, state.sessions, sessionId)
                ? DISPLAY_MODE.DEBUG
                : useSettingsStore().getDisplayMode,

        // Whether the session has its own debug override (drives the header toggle's active state).
        isSessionDebugForced: (state) => (sessionId) =>
            !!state.localState.sessionDebugOverride[sessionId],

        // Get open tabs for a session
        getSessionOpenTabs: (state) => (sessionId) =>
            state.localState.sessionOpenTabs[sessionId] || null,

        // Get the dockable layout intention for a session (or null if untouched)
        getSessionLayout: (state) => (sessionId) =>
            state.localState.sessionLayout[sessionId] || null,

        // The catalog template (structure only) of a session's current layout — for "Save layout".
        getSessionLayoutTemplate: (state) => (sessionId) =>
            layoutTemplate(state.localState.sessionLayout[sessionId]),

        getAgentLinkInfo: (state) => (agentId) => state.localState.agentLinkIndex[agentId] || null,
        /** The backend's run state of an agent (``agentRunStates`` entry), or null. */
        getAgentRunState: (state) => (agentId) => state.localState.agentRunStates[agentId] || null,
        /** The control call ``toolId`` of ``sessionId`` targeting an agent (``agentInteractions`` entry), or null. */
        getAgentInteraction: (state) => (sessionId, toolId) => state.localState.agentInteractions[sessionId]?.[toolId] || null,
        /** Whether an agent runs now: its synthetic process state (run state + root cutoff, ``applyAgentRunState``). */
        isAgentRunning: (state) => (agentId) => !!state.processStates[agentId]?.synthetic,
        /** Always true in the app; the share shim's twin is a state field (design §7.3). */
        runStatesAvailable: () => true,
        getRootAgentToolUseLineNum: (state) => (root, agentId) => rootAgentToolLine(state.localState, root, agentId),

        /** True once the session's ``/subagents/`` snapshot has landed (or failed to). */
        areSubagentsLoaded: (state) => (rootSessionId) => !!state.localState.agentLoaded[rootSessionId],
        /** Whether a session spawned at least one agent, at any depth. */
        hasSubagents: (state) => (rootSessionId) => hasTreeAgents(state.localState, rootSessionId),
        /** The session's agent tree, nested by launcher — see ``buildAgentTree``. */
        getAgentTree: (state) => (rootSessionId, previous) => buildAgentTree(state.localState, rootSessionId, previous),
        /** Whether at least one of the session's subagents (any depth) runs now — see ``isAgentRunning``. */
        hasRunningSubagent: (state) => (rootSessionId) => Object.values(state.localState.agentLinkIndex).some(
            entry => entry.rootSessionId === rootSessionId && entry.agentId !== rootSessionId
                && !!state.processStates[entry.agentId]?.synthetic,
        ),
        /**
         * Live process states of the visible sessions spawned under this one, at
         * any depth, outside user_turn — see ``descendantActiveProcessStates``.
         */
        getDescendantActiveProcessStates: (state) => (sessionId) =>
            descendantActiveProcessStates(state.processStates, state.sessions, sessionId),
        /**
         * What the Orchestration indicators of a session show: ``sessions`` is the
         * badge summary of its active descendant sessions (null when none), and
         * ``subagentsRunning`` whether one of its subagents runs. Shared by the
         * tab label and the panel's view switch.
         */
        getOrchestrationActivity() {
            const activities = new Map()
            return (sessionId) => {
                const descendants = this.getDescendantActiveProcessStates(sessionId)
                const sessions = descendants.length ? summarizeProcessActivity(descendants) : null
                const subagentsRunning = this.hasRunningSubagent(sessionId)
                const previous = activities.get(sessionId)
                const sameSessions = previous?.sessions === sessions || (previous?.sessions && sessions
                    && Object.keys(sessions).every(key => sessions[key] === previous.sessions[key]))
                if (previous && previous.subagentsRunning === subagentsRunning && sameSessions) {
                    return previous
                }
                const activity = { sessions, subagentsRunning }
                activities.set(sessionId, activity)
                return activity
            }
        },

        // Get cached agent link for a tool_id in a session
        // Returns: { agentId, isBackground } or undefined (not in cache)
        getAgentLink: (state) => (sessionId, toolId) => {
            const sessionLinks = state.localState.agentLinks[sessionId]
            if (!sessionLinks) return undefined
            return sessionLinks[toolId]
        },

        /** run_id for a Workflow tool_use, or undefined until its link is known. */
        getWorkflowLink: (state) => (sessionId, toolId) => {
            const sessionLinks = state.localState.workflowLinks[sessionId]
            if (!sessionLinks) return undefined
            return sessionLinks[toolId]
        },

        /** Reverse lookup: find the agent link in the parent session that spawned a given subagent. */
        getAgentLinkByAgentId: (state) => (parentSessionId, subagentSessionId) => {
            const sessionLinks = state.localState.agentLinks[parentSessionId]
            if (!sessionLinks) return null
            for (const link of Object.values(sessionLinks)) {
                if (link.agentId === subagentSessionId) return link
            }
            return null
        },

        /** Reverse lookup: find the tool_use line number in the parent session that spawned a given subagent. */
        getAgentToolUseLineNum: (state) => (parentSessionId, subagentSessionId) => {
            const sessionLinks = state.localState.agentLinks[parentSessionId]
            if (!sessionLinks) return null
            for (const link of Object.values(sessionLinks)) {
                if (link.agentId === subagentSessionId) return link.toolUseLineNum ?? null
            }
            return null
        },

        // Get tool state for a tool_use_id in a session
        // Returns: { resultCount, completedAt, error, extra, toolResultLineNums } or null
        getToolState: (state) => (sessionId, toolUseId) => {
            const sessionStates = state.localState.toolStates[sessionId]
            if (!sessionStates) return null
            return sessionStates[toolUseId] || null
        },

        // Check if an item arrived via WebSocket (live, real-time)
        isItemLive: (state) => (sessionId, lineNum) => {
            return !!state.localState.liveItems[sessionId]?.has(lineNum)
        },

        // Check if a wa-details panel is open (persisted across virtual scroller cycles)
        isDetailOpen: (state) => (sessionId, key) => {
            return !!state.localState.openDetails[sessionId]?.[key]
        },

        // Get draft message for a session
        getDraftMessage: (state) => (sessionId) =>
            state.localState.draftMessages[sessionId] || null,

        getAsyncQuestionSnapshot: (state) => (sessionId) =>
            state.localState.asyncQuestionSnapshots[sessionId] || null,

        getAsyncQuestionDraft: (state) => (sessionId) =>
            state.localState.asyncQuestionDrafts[sessionId] || null,

        // Get the append signal for a session (see draftAppendSignals)
        getDraftAppendSignal: (state) => (sessionId) =>
            state.localState.draftAppendSignals[sessionId] || 0,

        // Get stored title suggestion for a session
        getTitleSuggestion: (state) => (sessionId) =>
            state.localState.titleSuggestions[sessionId]?.suggestion || null,

        // Get the full title suggestion entry (to distinguish "no response yet" from "failed")
        getTitleSuggestionEntry: (state) => (sessionId) =>
            state.localState.titleSuggestions[sessionId] || null,

        // Get the source prompt used for a suggestion (for draft invalidation)
        getTitleSuggestionSourcePrompt: (state) => (sessionId) =>
            state.localState.titleSuggestions[sessionId]?.sourcePrompt || null,

        // Get attachments for a session as an array (preserving order from Map)
        getAttachments: (state) => (sessionId) => {
            const map = state.localState.attachments[sessionId]
            return map ? Array.from(map.values()) : []
        },

        // Get attachment count for a session
        getAttachmentCount: (state) => (sessionId) => {
            const map = state.localState.attachments[sessionId]
            return map ? map.size : 0
        },

        // Legacy chips of a session whose media cannot be decoded (Remove only)
        getLegacyFailedCount: (state) => (sessionId) =>
            legacyFailedCount(state.localState.legacyFailedIds, sessionId, state.localState.attachments[sessionId]?.keys()),

        // Composer attachment records of a session, in display order. A bound
        // draft id and its canonical id show the same list (draft aliases),
        // before and after its unsent records move (`rebindDraftAttachments`).
        getComposerAttachments: (state) => (sessionId) =>
            composerRecordsFor(state.localState.attachmentRecords, state.localState.draftAliases, sessionId),

        // Memory-only state of one composer attachment (or null)
        getAttachmentRuntime: (state) => (attachmentId) =>
            state.localState.attachmentRuntime[attachmentId] || null,

        // A failed send entry (red bubble in the conversation flow)
        getFailedSend: (state) => (sessionId, requestId) =>
            state.localState.failedSends[sessionId]?.[requestId] || null,

        // Whether an existing SDK session has a staged (pending, not-yet-applied)
        // hybrid switch — committed on the next Send/Apply, droppable until then.
        isHybridStaged: (state) => (sessionId) =>
            state.localState.stagedHybrid[sessionId] === true,

        // Get display name for a project (uses cache, computes if missing)
        getProjectDisplayName: (state) => (projectId) => {
            // Localized and never cached: the cache is not cleared on a locale change.
            // The projectless project groups the sessions without a project: it is
            // named as that group everywhere ("Projectless sessions").
            if (isProjectlessProjectId(projectId)) return i18n.global.t('project.projectless.sessions')

            // Return from cache if available
            if (state.localState.projectDisplayNames[projectId]) {
                return state.localState.projectDisplayNames[projectId]
            }

            // Compute and cache
            const project = state.projects[projectId]
            if (!project) return projectId // Fallback to raw ID if project not loaded

            // User-defined name, else last directory segment, else id tail.
            const displayName = computeProjectDisplayName(project)

            // Cache it
            state.localState.projectDisplayNames[projectId] = displayName
            return displayName
        },
    },

    actions: {
        ...createSessionEventHistoryActions({ fetchPage: async ({ sessionId, before, afterId, signal }) => {
            // Opening a session keeps its full event history, independently of timeline display preferences.
            const response = await apiFetch(buildTimelineUrl({ query: { session: sessionId, view: 'without_turns', include_muted: '1' }, limit: 100, before, afterId }), { signal })
            if (!response.ok) throw localUiError('session.data.errors.events', { status: response.status })
            return response.json()
        } }),

        ...createSendFailureActions(inflightSends, { deleteInflight: deleteInflightSend }),
        ...createAsyncQuestionActions({
            saveMessage: saveDraftMessage,
            getAll: getAllAsyncQuestionDrafts,
            getAllMessages: getAllDraftMessages,
            recover: saveAsyncQuestionRecovery,
            stageSend: stageAsyncQuestionSend,
            markDispatched: markAsyncQuestionSendDispatched,
            restoreStaged: restoreStagedAsyncQuestionSend,
            remove: deleteAsyncQuestionRecovery,
            fetch: apiFetch,
            uuid: generateUUID,
            send: async frame => {
                const { sendWsMessage } = await import('../composables/useWebSocket')
                return sendWsMessage(frame, { buffer: !frame.async_questions })
            },
            pendingSends: (sessionId, store) => {
                const records = Object.fromEntries([...inflightSends].filter(([, entry]) => entry.sessionId === sessionId))
                for (const [id, entry] of Object.entries(store.localState.failedSends[sessionId] || {})) {
                    records[id] = { ...entry, status: entry.code === 'send_uncertain' ? 'uncertain' : 'rejected' }
                }
                return records
            },
            cancelDraftSave: sessionId => {
                debouncedSaves.get(sessionId)?.cancel()
                debouncedSaves.delete(sessionId)
            },
        }),
        ...createEphemeralActions({
            uuid: generateUUID,
            rekeySession: rekeyDraftSession,
            saveControl: saveEphemeralControl,
            deleteControl: deleteEphemeralControl,
            deleteSession: deleteDraftSessionFromDb,
            clearContent: id => {
                debouncedSaves.get(id)?.cancel()
                debouncedSaves.delete(id)
                layoutPersistDebouncers.get(id)?.cancel()
                layoutPersistDebouncers.delete(id)
                layoutPersistPending.delete(id)
                destroySessionBuffers(id)
                // Forget only (the explicit discard releases before this):
                // the loaded records, then any stored row not hydrated yet.
                return Promise.all([
                    deleteDraftMessage(id), deleteAllDraftMediasForSession(id), sweepPendingRequestDrafts(new Set(), Infinity, id),
                    useDataStore().forgetAttachments(id).then(() => deleteDraftAttachmentsBySession(id)),
                ])
            },
            collectAttachmentRefs: ids => useDataStore()._collectAttachmentRefs(ids),
            releaseAttachmentRefs: refs => useDataStore().releaseAttachments(refs),
            stop: async id => {
                const { killProcess } = await import('../composables/useWebSocket')
                return killProcess(id)
            },
            navigate: async (oldId, newId, projectId) => {
                const { router } = await import('../router')
                const route = router.currentRoute.value
                if (route.params.sessionId !== oldId) return
                if (newId) {
                    await router.replace({ name: route.name, params: { ...route.params, sessionId: newId }, query: route.query })
                    return
                }
                // Discarded: leave as an archive does (ProjectView's archive watcher), to the
                // previous MRU session. With none, the session is gone, so go to the home of the
                // current filter, as the Discard of a draft does (SessionView): never change the filter.
                const nextPath = useDataStore().getNextMruPath(oldId)
                if (nextPath) await router.replace(nextPath)
                else if (route.name?.startsWith('projects-')) {
                    await router.replace({ name: 'projects-all', query: route.query.workspace ? { workspace: route.query.workspace } : {} })
                } else await router.replace({ name: 'project', params: { projectId: route.params.projectId || projectId } })
            },
            buildPrompt: (session, prompt) => {
                const { lineNum, kind: syntheticKind } = SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE
                const item = { line_num: lineNum, content: null, kind: 'user_message', syntheticKind, timestamp: session.ephemeralStartedAt,
                    display_level: DISPLAY_LEVEL.ALWAYS, group_head: null, group_tail: null }
                setParsedContent(item, getProviderHelpers(session.provider).buildEphemeralUserMessageContent(prompt.text, prompt.attachments, session.ephemeralStartedAt))
                return item
            },
        }),
        _rekeyEphemeralInflight(oldId, newId) {
            for (const [requestId, entry] of inflightSends) {
                if (entry.sessionId !== oldId) continue
                entry.sessionId = newId
                saveInflightSend(requestId, entry).catch(console.warn)
            }
            const failed = this.localState.failedSends[newId]
            for (const entry of Object.values(failed || {})) {
                entry.sessionId = newId
                entry.item = this._materializeFailedSendItem(entry)
            }
        },
        _clearEphemeralInflight(id) {
            for (const [requestId, entry] of inflightSends) {
                if (entry.sessionId === id) this._dropInflightSend(requestId)
            }
            for (const requestId of Object.keys(this.localState.failedSends[id] || {})) this._dropInflightSend(requestId)
        },

        // Provider lifecycle state — written from bootstrap (snapshot) and
        // from `provider_state_changed` WS pushes (live transitions).
        applyProviderStates(providerStates) {
            if (!providerStates || typeof providerStates !== 'object') return
            this.providerStates = { ...providerStates }
        },
        setProviderState(provider, state) {
            if (!provider || !state) return
            this.providerStates = { ...this.providerStates, [provider]: state }
        },

        // Server info
        setCurrentVersion(version) {
            this.currentVersion = version
        },
        setPreviousChangelogVersion(version) {
            this.previousChangelogVersion = version
        },
        setPendingChangelogVersion(version) {
            this.pendingChangelogVersion = version
        },
        clearPendingChangelogVersion() {
            this.pendingChangelogVersion = null
        },
        setHybridAnnouncementActive(active) {
            this.hybridAnnouncementActive = active
        },
        setTelemetryNoticeActive(active) {
            this.telemetryNoticeActive = active
        },
        setProviderActivationActive(active) {
            this.providerActivationActive = active
        },
        setLatestVersion(version, releaseUrl) {
            this.latestVersion = { version, releaseUrl }
        },

        // Startup progress
        setStartupProgress(provider, phase, current, total, completed, detail = null) {
            const key = provider ?? '__global__'
            this.startupProgress = {
                ...this.startupProgress,
                [phase]: {
                    ...(this.startupProgress[phase] || {}),
                    [key]: { current, total, completed, detail: detail || null },
                },
            }
        },

        // Projects
        addProject(project) {
            // Upsert via updateProject so a project_created that happens to target
            // an already-known project replaces fields instead of deep-merging
            // (see updateProject's note on removed nested keys).
            this.updateProject(project)
        },
        updateProject(project) {
            // Replace fields wholesale — do NOT $patch here. $patch DEEP-merges,
            // which keeps keys that were REMOVED from a nested object. Concretely:
            // setting a default_agent_settings field back to "inherit" drops it
            // from the bundle, but as long as another field keeps the bundle
            // non-null, the deep-merge would preserve the removed key with its
            // old value — so the project edit dialog re-shows it instead of
            // "Inherit". Object.assign replaces each top-level key (nested objects
            // by reference, so removals propagate), while preserving any
            // client-only keys the payload doesn't carry.
            const existing = this.projects[project.id]
            const previousName = existing?.name
            const previousDirectory = existing?.directory
            if (existing) Object.assign(existing, project)
            else this.projects[project.id] = project
            // Activity updates must preserve the cached name and its consumers.
            // Compare after merging so partial payloads retain omitted fields.
            if (!existing || existing.name !== previousName || existing.directory !== previousDirectory) {
                delete this.localState.projectDisplayNames[project.id]
            }
        },
        /**
         * Projectless sessions: the root (from `/api/bootstrap/`, set once by
         * `main.js`) and the trusted session folders (from `/api/home/`, then
         * `projectless_folder_updated` frames). A frame missed during a socket gap
         * is repaired by the next home read only.
         */
        setProjectlessRoot(root) {
            this.projectless.root = root || null
        },
        setProjectlessTrustedFolders(paths) {
            this.projectless.trustedFolders = new Set(paths || [])
        },
        updateProjectlessFolder(path, trusted) {
            if (!path) return
            if (trusted) this.projectless.trustedFolders.add(path)
            else this.projectless.trustedFolders.delete(path)
        },
        /**
         * Set the session folder of a projectless draft, just before its first send,
         * so the promoted row reads the folder decision until the server row arrives.
         * Not persisted: `serializeDraftSession` keeps a fixed field list. No-op for a
         * session that is not a projectless draft. A draft that joins a folder cannot be
         * ephemeral (the server refuses it): the persisted ephemeral flag turns off.
         */
        setDraftProjectlessFolder(sessionId, folder) {
            const session = this.sessions[sessionId]
            if (!session?.draft || !isProjectlessSession(session)) return
            session.projectless_folder = folder || null
            if (session.projectless_folder && session.ephemeral) {
                session.ephemeral = false
                this._saveDraftToIndexedDB(sessionId)
            }
        },
        /**
         * Put the draft's creation settings on the frame that creates its session
         * (`MessageInput.vue`, `FailedSendBanner.vue`): `hybrid`, `layout`, `title`
         * and `projectless_folder` (plus `ephemeral`, which drops the layout).
         * No-op for a session that is not a draft.
         * @param {Object} payload - The `send_message` frame, changed in place.
         * @returns {Object} The same payload.
         */
        applyCreationSendMode(payload) {
            const session = this.sessions[payload.session_id]
            if (!session?.draft) return payload
            payload.hybrid = session.hybrid === true
            payload.ephemeral = session.ephemeral === true
            if (payload.ephemeral) delete payload.layout
            else payload.layout = session.layout || {}
            if (session.title) payload.title = session.title
            // A projectless draft that joins an existing folder (plan implementation) keeps it on
            // every creation frame, retries included. Without it the server gives a new folder.
            if (session.projectless_folder) payload.projectless_folder = session.projectless_folder
            return payload
        },
        /**
         * Set the archived state of a project.
         * @param {string} projectId - The project ID
         * @param {boolean} archived - Whether to archive or unarchive
         * @throws {Error} If the update fails
         */
        async setProjectArchived(projectId, archived) {
            // Optimistic update
            const project = this.projects[projectId]
            const oldArchived = project?.archived

            if (project) {
                project.archived = archived
            }

            try {
                const response = await apiFetch(
                    `/api/projects/${projectId}/`,
                    {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ archived })
                    }
                )

                if (!response.ok) {
                    const data = await response.json()
                    throw remoteUiError(data, data.error || i18n.global.t('session.data.errors.updateProject'))
                }

                const updatedProject = await response.json()
                this.updateProject(updatedProject)

            } catch (error) {
                // Rollback on error
                if (project && oldArchived !== undefined) {
                    project.archived = oldArchived
                }
                throw error
            }
        },

        // Sessions
        addSession(session) {
            this.updateSession(session)
        },
        updateSession(session) {
            // When lifecycle timestamps change, clean up stale synthetic process states
            // for child agents that predate the new cutoff
            const prev = this.sessions[session.id]
            session = mergeSidebarPlacement(prev, session)
            if (prev?.project_id && session.project_id && prev.project_id !== session.project_id) {
                this.localState.sessionProjectMoves[session.id] = { projectId: session.project_id, at: performance.now() }
            }
            const startedAt = Object.hasOwn(session, 'last_started_at') ? session.last_started_at : prev?.last_started_at
            const stoppedAt = Object.hasOwn(session, 'last_stopped_at') ? session.last_stopped_at : prev?.last_stopped_at
            const parentId = Object.hasOwn(session, 'parent_session_id') ? session.parent_session_id : prev?.parent_session_id
            const wasComputePending = prev?.compute_version_up_to_date === false
            if (parentId && (!prev || prev.last_stopped_at !== stoppedAt)) {
                // Display only (the agent's idle time); an idle/wake event also
                // outranks a pending tree snapshot's link fields.
                markAgentIdle(this.localState, session.id, stoppedAt)
            }
            if (prev && (prev.last_started_at !== startedAt || prev.last_stopped_at !== stoppedAt)) {
                this._cleanStaleChildSynthetics({ ...session, last_started_at: startedAt, last_stopped_at: stoppedAt })
            }
            const rootCutoffChanged = !parentId && getSessionCutoffMs(prev) !== getSessionCutoffMs({
                last_started_at: startedAt, last_stopped_at: stoppedAt,
            })
            // Never let last_new_content_at regress — an optimistic value (set when
            // process_state exits assistant_turn) can be overwritten by a stale
            // session_updated broadcast from the file watcher.
            if (prev?.last_new_content_at && session.last_new_content_at &&
                session.last_new_content_at < prev.last_new_content_at) {
                session = { ...session, last_new_content_at: prev.last_new_content_at }
            }
            // Nested fields are complete JSON snapshots. Preserve equal values,
            // replace changed values (including removed keys), and retain the
            // session object so unrelated metadata does not wake its consumers.
            this.$patch(state => {
                const current = state.sessions[session.id] ||= {}
                for (const [key, value] of Object.entries(session)) {
                    if (!jsonValuesEqual(current[key], value)) current[key] = value
                }
            })
            // After the patch: the read the entry may start needs the row.
            if (!prev) this._noteSessionEntered(session.id)
            // A refusal read in flight is older than this reason: it must not overwrite it.
            if (Object.hasOwn(session, 'unavailable_reason')) noteUnavailableReasonUpdate(this.sessions[session.id])
            if (session.hidden && this.localState.sessionEventHistory?.[session.id]) this.clearSessionEventHistory(session.id)
            // A root cutoff change re-applies its agents' run states. After the
            // patch: ``applyAgentRunState`` reads the cutoff from ``sessions[root]``.
            if (rootCutoffChanged) {
                for (const [agentId, entry] of Object.entries(this.localState.agentRunStates)) {
                    if (entry.rootSessionId === session.id) this.applyAgentRunState(agentId)
                }
            }
            // A session that finishes (re)computing AFTER its items were already
            // loaded now carries its ToolResultLink / AgentLink / workflow rows,
            // but the tool_state / agent_link broadcasts that stop the spinners
            // were dropped (emitted before the rows existed, or never emitted by
            // the batch compute). Re-pull the link caches so spinners settle.
            // Edge-guarded (false→true) + items already loaded: fires once, only
            // where a spinner can show, and never overlaps SessionItemsList's
            // first-load fetch (which runs only when items are NOT yet fetched).
            if (wasComputePending &&
                session.compute_version_up_to_date === true &&
                this.localState.sessions[session.id]?.itemsFetched) {
                this.refreshSessionToolStates(session.project_id, session.id).catch(() => {})
            }
            // Re-seed the live layout working copy from the persisted Session.layout (initial load /
            // cross-device sync), unless we have an unsaved local edit in flight (guarded inside).
            this._hydrateSessionLayoutFromPersisted(session.id, this.sessions[session.id].layout)
            this.tryFinalizePendingBinding(session.id)
            this._tryLinkPeerDelivery(session)
        },
        // Backend rows are authoritative evidence that a browser draft is real.
        // Local partial updates retain draft state through updateSession instead.
        // `requestStartedAt` is the `performance.now()` time taken just before
        // the HTTP request of this row. A `statistics_updated` payload applied
        // after that time holds newer costs than the response: its three cost
        // values replace the row's (row rule), the other fields apply. Without
        // a start time (no HTTP request), the row's own costs apply.
        // The start time is also noted per row (`noteRowRead`): a reconnect reads
        // again the root rows not read since (`rereadRootRowsReadBefore`).
        updateSessionFromServer(session, { requestStartedAt } = {}) {
            if (rowReadPredatesRemoval(session.id, requestStartedAt)) return
            const moves = this.localState?.sessionProjectMoves
            let move = moves?.[session.id]
            const parentMove = session.provider === 'claude_code' && moves?.[session.parent_session_id]
            if (parentMove && (!move || parentMove.at > move.at)) move = parentMove
            const staleProject = move && requestStartedAt != null && requestStartedAt <= move.at &&
                session.project_id && session.project_id !== move.projectId
            if (staleProject) {
                const current = this.sessions[session.id]
                if (current?.project_id === move.projectId) {
                    applyNewerSidebarPlacement(current, session)
                    return
                }
                // The old request can be the first sight of this row. Keep it visible
                // in the destination and read its current metadata there.
                session = { ...session, project_id: move.projectId, project_directory: this.projects[move.projectId]?.directory ?? null }
            }
            const recorded = requestStartedAt != null ? recordedCostsFor(session.id, requestStartedAt) : null
            this.updateSession({ ...session, ...(recorded ? rowCosts(recorded) : {}), draft: false })
            if (requestStartedAt != null) noteRowRead(session.id, requestStartedAt)
            if (staleProject) this.refreshSessionRecord(session.id)
        },
        /**
         * Apply the costs of a `statistics_updated` payload.
         *
         * Records every row (in the store or not) for `updateSessionFromServer`,
         * then patches the three cost fields of the rows already in the store,
         * with the row rule (0 shown as null). Never creates a row and never
         * sends a partial row through `updateSession` (its side effects, and its
         * `||= {}` would create a phantom row).
         *
         * Also patches the cost metrics of the agents of the orchestration view
         * (`patchAgentCosts`), with the snapshot rule (0 stays 0): a snapshot
         * agent id is a Session id.
         * @param {Array<{id: string, self_cost: ?number, subagents_cost: ?number, total_cost: ?number}>} rows
         */
        applyStatisticsCosts(rows) {
            recordStatisticsCosts(rows)
            const agentCosts = new Map()
            for (const row of rows) {
                if (row?.id && this.localState.agentLinkIndex[row.id]) agentCosts.set(row.id, metricsCosts(row))
            }
            if (agentCosts.size) patchAgentCosts(this.localState, agentCosts)
            const present = rows.filter(row => this.sessions[row?.id])
            if (!present.length) return
            this.$patch(state => {
                for (const row of present) {
                    Object.assign(state.sessions[row.id], rowCosts(row))
                }
            })
        },
        /**
         * Remove a session from the store by id.
         * Called when the backend emits ``session_removed`` (e.g. a session
         * was hidden and the REST API no longer serves it). Delegates the
         * derived-state cleanup (sessionItems, expandedGroups, agentLinks,
         * etc.) to ``unloadSession`` so the same teardown logic is shared
         * with reconciliation-driven unloads; then drops the row itself
         * from ``sessions`` and removes it from the MRU.
         *
         * Also drops the session's real process state (see
         * ``dropsProcessStateOnRemoval``): every aggregated badge (projects,
         * workspaces, favicon, Orchestration tab) would otherwise keep counting
         * a frozen entry. Unhiding a live session re-sends its state (``resync``).
         * @param {string} sessionId
         */
        removeSession(sessionId) {
            noteRowRemoval(sessionId)
            this.reconcileAsyncQuestionExistence([sessionId]).catch(error => console.warn('Failed to check removed session:', error))
            this.unloadSession(sessionId)
            if (dropsProcessStateOnRemoval(this.processStates, sessionId)) {
                this._dropProcessState(sessionId)
            }
            delete this.sessions[sessionId]
            this.removeMruSession(sessionId)
        },
        /**
         * Resolve a project's inherited agent-settings defaults into a CONCRETE
         * 7-field bundle to FREEZE onto a new draft (the snapshot taken at draft
         * creation — see docs/archives/plans/2026-06-09-project-agent-defaults-design.md).
         * Field by field: the project chain's value (worktree / path ancestors)
         * wins, else the provider's global default. The model is the alias (e.g.
         * "opus"), never a pinned version, so version auto-upgrade is preserved.
         * Fields the provider's global store doesn't expose resolve to null (e.g.
         * thinking / chrome / fast for Codex) — the backend treats those as
         * unsupported anyway.
         * @param {string} projectId
         * @param {string} provider - Wire key of the session's provider
         * @param {boolean|null} [trustState] - authoritative trust from the gate
         * @param {Object|null} [session] - the draft, when it exists: a projectless
         *   draft with a session folder reads that folder's decision
         * @returns {Object} the 7 agent-settings fields, all concrete or null
         */
        _resolveDraftAgentSettings(projectId, provider, trustState = undefined, session = null) {
            const chain = resolveProjectAgentDefaults(projectId, provider, this.projects)
            const pStore = getProviderStore(provider)
            // Trust-dependent permission seed (trust design §13.3): a project
            // whose effective trust is NOT trusted (untrusted or unknown) seeds
            // from the `permission_mode_if_untrusted` chain — same inheritance,
            // different field — falling back to the global untrusted default.
            // `trustState` (from the trust gate) is AUTHORITATIVE when provided:
            // the store may not have caught up with a backend seed yet (the
            // project_updated broadcast races this call). Without it, a projectless
            // draft reads its folder decision, else the global initial decision.
            const untrusted = trustState !== undefined
                ? trustState !== true
                : this.isSessionUntrusted(session ?? { project_id: projectId })
            const permissionMode = untrusted
                ? (chain.permission_mode_if_untrusted ?? pStore?.defaultUntrustedPermissionMode ?? null)
                : (chain.permission_mode ?? pStore?.defaultPermissionMode ?? null)
            return {
                selected_model: chain.selected_model ?? pStore?.defaultModel ?? null,
                permission_mode: permissionMode,
                effort: chain.effort ?? pStore?.defaultEffort ?? null,
                thinking_enabled: chain.thinking_enabled ?? pStore?.defaultThinking ?? null,
                claude_in_chrome: chain.claude_in_chrome ?? pStore?.defaultClaudeInChrome ?? null,
                fast_mode: chain.fast_mode ?? pStore?.defaultFastMode ?? null,
                context_max: chain.context_max ?? pStore?.defaultContextMax ?? null,
            }
        },

        /** Pick the 7 agent-settings fields off a (draft) session object. */
        _pickAgentSettings(session) {
            return {
                selected_model: session.selected_model ?? null,
                permission_mode: session.permission_mode ?? null,
                effort: session.effort ?? null,
                thinking_enabled: session.thinking_enabled ?? null,
                claude_in_chrome: session.claude_in_chrome ?? null,
                fast_mode: session.fast_mode ?? null,
                context_max: session.context_max ?? null,
            }
        },

        /** Single writer for a draft's IndexedDB record. ``saveDraftSession`` does a whole-record
         *  ``put`` (overwrites), so every field that must survive a reload — metadata, agent settings,
         *  and the dockable ``layout`` — is snapshotted here from the in-memory session, the single
         *  source of truth. No-op for non-draft sessions. */
        _saveDraftToIndexedDB(sessionId) {
            const s = this.sessions[sessionId]
            if (!s?.draft && !isLaunchedEphemeral(s)) return
            // A virtual draft (the home composer's empty slot) is never stored.
            if (s.virtual) return
            saveDraftSession(sessionId, serializeDraftSession(s)).catch((err) =>
                console.warn('Failed to save draft session to IndexedDB:', err),
            )
        },

        /**
         * Create a draft session for a project.
         * Draft sessions exist only in the frontend until the first message is sent.
         * @param {string} projectId - The project ID
         * @param {boolean|null} [trustState] - The project's effective trust as
         *   settled by the trust gate (`ensureProjectTrust(...).state`).
         *   Authoritative over the store's local resolution when provided.
         * @param {string|null} [initialProvider] - Explicit initial provider.
         *   When absent, the project chain and global default select it.
         * @param {Object} [options]
         * @param {boolean} [options.virtual] - A virtual draft (the home
         *   composer's empty slot): in the store only, never stored, out of the
         *   session lists. `materializeDraft` makes it a real draft.
         * @returns {string} The generated session ID (UUID)
         */
        createDraftSession(projectId, trustState = undefined, initialProvider = null, { virtual = false } = {}) {
            const id = generateUUID()
            const now = Date.now() / 1000  // Unix timestamp in seconds
            this.sessions[id] = {
                id,
                project_id: projectId,
                title: null,  // null = user hasn't set a title yet, UI will display "New session"
                mtime: now,
                last_line: 0,
                draft: true,
                ...(virtual ? { virtual: true } : {}),
                ...this._resolveDraftFields(projectId, trustState, initialProvider),
            }
            // Persist to IndexedDB (settings + layout included so the seeded default survives a reload)
            this._saveDraftToIndexedDB(id)
            return id
        },

        /**
         * The project-dependent fields of a new draft: provider, agent settings,
         * hybrid flag and layout, resolved from the project chain and the global
         * defaults (a snapshot: later default changes never touch the draft).
         * @param {string} projectId
         * @param {boolean|null} [trustState] - see `createDraftSession`
         * @param {string|null} [initialProvider] - see `createDraftSession`
         * @returns {Object}
         */
        _resolveDraftFields(projectId, trustState = undefined, initialProvider = null) {
            // Provider preselect: an explicit caller choice, else the project's
            // inherited default provider, else the global default.
            const provider = resolveDraftProvider(
                projectId,
                this.projects,
                useSettingsStore().defaultProvider,
                initialProvider,
            )
            // Snapshot the resolved agent settings onto the draft (concrete), so
            // launching the session freezes today's project → global defaults
            // regardless of later default changes (option A).
            const settings = this._resolveDraftAgentSettings(projectId, provider, trustState)
            // Hybrid-by-default (synced setting): new Claude Code sessions start in
            // hybrid mode when enabled. Claude Code only — the flag is meaningless
            // for other providers. Existing sessions are never touched. Also gated by
            // the server hybrid feature flag: never seed a hybrid draft while off, or
            // it could never be sent (the backend refuses to launch it).
            const hybrid = provider === 'claude_code'
                && useSettingsStore().isClaudeHybridEnabled
                && useSettingsStore().isClaudeHybridDefault
            // Seed the dockable layout from the resolved project → global default (snapshot at
            // creation, like the agent settings). The draft renders with it immediately; on send it
            // rides the create payload and is frozen onto Session.layout. {} = single pane.
            const layoutId = resolveProjectLayoutId(projectId, this.projects, useSettingsStore().getDefaultLayoutId)
            const layout = useLayoutsStore().intentionForId(layoutId)
            return { provider, hybrid, layout, ...settings }
        },

        /**
         * Make a virtual draft (see `createDraftSession`) a real one: stored and
         * listed like any draft. No-op for any other session.
         * @param {string} sessionId
         */
        materializeDraft(sessionId) {
            const session = this.sessions[sessionId]
            if (!session?.draft || !session.virtual) return
            delete session.virtual
            this._saveDraftToIndexedDB(sessionId)
        },

        /**
         * Drop a virtual draft (see `createDraftSession`): it was never stored,
         * so only the store entry goes. No-op for any other session.
         * @param {string} sessionId
         */
        discardVirtualDraft(sessionId) {
            if (this.sessions[sessionId]?.virtual) delete this.sessions[sessionId]
        },

        /**
         * Move a draft to another project. Its text, title and attachments stay
         * (keyed by the session id; staged uploads do not depend on the project);
         * its provider, agent settings, hybrid flag and layout are resolved again
         * for the new project, as for a new draft. An ephemeral draft stays out of
         * hybrid mode: the two modes exclude each other (`setDraftEphemeral`).
         * @param {string} sessionId
         * @param {string} projectId
         */
        moveDraftToProject(sessionId, projectId) {
            const session = this.sessions[sessionId]
            if (!session?.draft || session.project_id === projectId) return
            const fields = this._resolveDraftFields(projectId)
            if (session.ephemeral) fields.hybrid = false
            Object.assign(session, { project_id: projectId, ...fields })
            this._saveDraftToIndexedDB(sessionId)
        },

        /**
         * Remember that this draft received a peer message: delivered "to a
         * new session" (the draft was created for it), or to a draft picked in
         * the review dialog. The message joins the draft's list: a draft can
         * receive several messages, each linked on its own.
         *
         * The delivery is recorded backend-side with no target: the session
         * has no DB row yet — the provider creates it when the user sends the
         * prefilled composer, and may never (a discarded draft). The link is
         * therefore completed later, by `_tryLinkPeerDelivery`, once the real
         * session lands in the store.
         *
         * @param {string} draftId
         * @param {number|string} peerMessageId - `PeerMessage.id` (REST pk).
         */
        setDraftPeerMessage(draftId, peerMessageId) {
            const session = this.sessions[draftId]
            if (!session?.draft || peerMessageId == null) return
            // A redelivery moves the message: no other draft may link it.
            this.releasePeerMessageLinks(peerMessageId, { exceptId: draftId })
            session.peerMessageIds = addPeerMessageLink(session.peerMessageIds, peerMessageId)
            this.localState.pendingPeerDeliveries[draftId] = addPeerMessageLink(
                this.localState.pendingPeerDeliveries[draftId], peerMessageId,
            )
            this._saveDraftToIndexedDB(draftId)
        },

        /**
         * Drop every waiting link of a peer message, except the one of
         * `exceptId`. Called when the message is (re)delivered: to a draft
         * (`setDraftPeerMessage`) or to an existing session (the review
         * dialog). Without it, an older draft that received the same message
         * would, once sent first, fill the backend's empty link with the
         * wrong session.
         *
         * The waiting links are exactly the keys of `pendingPeerDeliveries`:
         * a draft's `peerMessageIds` are re-armed there on hydrate, and the
         * entry only leaves with the draft or once linked. A draft that loses
         * a link is persisted again.
         *
         * @param {number|string} peerMessageId - `PeerMessage.id` (REST pk).
         * @param {Object} [options]
         * @param {?string} [options.exceptId] - the session that keeps its link.
         */
        releasePeerMessageLinks(peerMessageId, { exceptId = null } = {}) {
            if (peerMessageId == null) return
            const pending = this.localState.pendingPeerDeliveries
            for (const [sessionId, messageIds] of Object.entries(pending)) {
                if (sessionId === exceptId) continue
                const kept = removePeerMessageLink(messageIds, peerMessageId)
                if (kept.length === messageIds.length) continue
                if (kept.length) pending[sessionId] = kept
                else delete pending[sessionId]
                const session = this.sessions[sessionId]
                if (session?.draft) {
                    session.peerMessageIds = removePeerMessageLink(session.peerMessageIds, peerMessageId)
                    this._saveDraftToIndexedDB(sessionId)
                }
            }
        },

        /**
         * Record the delivery target of the peer messages whose session
         * finally exists: one request per message (the endpoint links one
         * message). No-op unless that exact session was awaited.
         *
         * Fire-and-forget: the backend fills an EMPTY link only, so a failure
         * (offline, message redelivered elsewhere meanwhile) costs nothing but
         * a blank target in the inbox — never a wrong one.
         *
         * @param {Object} session - The session that just landed in the store.
         */
        _tryLinkPeerDelivery(session) {
            if (!session || session.draft || isLaunchedEphemeral(session)) return
            const messageIds = this.localState.pendingPeerDeliveries[session.id]
            if (!messageIds?.length) return
            delete this.localState.pendingPeerDeliveries[session.id]
            for (const messageId of messageIds) {
                apiFetch(`/api/peer-messages/${messageId}/link-session/`, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ session_id: session.id }),
                }).catch((err) =>
                    console.warn('[peer] could not record the delivery target:', err),
                )
            }
        },

        /**
         * Toggle the hybrid CLI mode flag on a draft session (free both ways
         * while still a draft — it only becomes one-way once the session is
         * created). No-op for non-draft sessions: existing sessions switch
         * through the one-way `set_session_hybrid` WS command instead.
         * @param {string} sessionId
         * @param {boolean} value
         */
        setDraftHybrid(sessionId, value) {
            const session = this.sessions[sessionId]
            if (!session?.draft) return
            session.hybrid = !!value
            if (value) session.ephemeral = false
            this._saveDraftToIndexedDB(sessionId)
        },

        /**
         * Change the provider of an existing draft session, re-snapshotting the
         * agent settings to the new provider's resolved defaults (project chain →
         * global). No-op if the session is not a draft. Persists provider +
         * settings to IndexedDB so they survive reloads. The popover additionally
         * re-pins its live refs via ``resetAllToDefaults`` for an immediate update.
         * @param {string} sessionId
         * @param {string} provider - Wire key of the new provider
         */
        setDraftProvider(sessionId, provider) {
            const session = this.sessions[sessionId]
            if (!session?.draft) return
            if (session.provider === provider) return
            session.provider = provider
            // Re-snapshot the agent settings for the NEW provider (the previous
            // bundle held the old provider's resolved defaults).
            const settings = this._resolveDraftAgentSettings(session.project_id, provider, undefined, session)
            Object.assign(session, settings)
            // Re-resolve the hybrid flag for the new provider: it is Claude Code
            // only, so switching to another provider clears it; switching to
            // Claude Code applies the hybrid-by-default setting (when the server
            // hybrid feature flag is on).
            session.hybrid = provider === 'claude_code'
                && useSettingsStore().isClaudeHybridEnabled
                && useSettingsStore().isClaudeHybridDefault
            this._saveDraftToIndexedDB(sessionId)
        },

        /**
         * Write the closed agent-settings bundle onto a draft session and persist it to IndexedDB.
         * Drafts have no "Apply" step — every popover change is live — and unlike real sessions (whose
         * choices ride the WS Send/Apply payload) a draft must persist them itself, or they reset to the
         * creation-time snapshot on reload. No-op for non-draft sessions.
         * @param {string} sessionId
         * @param {Object} settings - The 7-field bundle (extra keys ignored by ``_pickAgentSettings``).
         */
        setDraftAgentSettings(sessionId, settings) {
            const session = this.sessions[sessionId]
            if (!session?.draft) return
            Object.assign(session, this._pickAgentSettings(settings))
            this._saveDraftToIndexedDB(sessionId)
        },

        /**
         * Delete a draft session from IndexedDB, and optionally from store.
         * Only deletes if the session exists and has draft: true.
         * @param {string} sessionId - The session ID to delete
         * @param {Object} options - Options
         * @param {boolean} options.keepInStore - If true (the draft is being
         *   promoted to a real session on send), only drop the IndexedDB record:
         *   keep the live session in the store AND its MRU slot — it stays a
         *   valid navigation target. Its composer attachments are untouched
         *   (the sender forgets the sent ones itself).
         * @param {boolean} options.releaseAttachments - Only for a draft the USER
         *   abandons (Discard, Cancel, list and bulk delete, a web peer delivery
         *   rollback of the draft it created): release its attachments' staged
         *   entries on the server. Default: forget them locally only (spec
         *   2026-10-03 §6.1.4), the server reaper drops the entries.
         */
        deleteDraftSession(sessionId, { keepInStore = false, releaseAttachments = false } = {}) {
            if (this.sessions[sessionId]?.draft) {
                // A discarded draft never becomes a session, so a peer delivery
                // waiting on it waits forever: drop it. `keepInStore` is the
                // opposite case — the draft was just SENT and is about to
                // become the very session we are waiting for.
                if (!keepInStore) {
                    delete this.localState.pendingPeerDeliveries[sessionId]
                    // Removing the MRU entry is the navigational half of "this
                    // session leaves the store" — keep it paired with the delete
                    // (same as removeSession). When keepInStore promotes the draft
                    // to a real session, the slot must survive, so it is NEVER
                    // dropped here; the canonical-id rekey happens in
                    // bindDraftSession for providers that reassign the id (Codex).
                    delete this.sessions[sessionId]
                    this.removeMruSession(sessionId)
                    // A discarded draft keeps no attachments. `keepInStore` is
                    // excluded: a sent draft's medias are already cleared by the
                    // sender, and the failed-send recovery keeps its own copy.
                    this.clearAttachmentsForSession(sessionId).catch(err =>
                        console.warn('Failed to delete draft medias from IndexedDB:', err)
                    )
                    // The draft's own records only (never an alias view).
                    const done = releaseAttachments ? this.releaseAttachments(this._ownAttachmentRefs(sessionId)) : this.forgetAttachments(sessionId)
                    done.catch(err => console.warn('Failed to drop draft attachments:', err))
                }
                // Delete from IndexedDB
                deleteDraftSessionFromDb(sessionId).catch(err =>
                    console.warn('Failed to delete draft session from IndexedDB:', err)
                )
            }
        },

        /**
         * Bind a local draft session to its canonical id, once both the
         * `session_bound` WS message and the canonical session itself are
         * available in the store. Decisions are taken at this point, not when
         * `session_bound` arrived: if the user has navigated away from the
         * draft in the meantime, no redirect happens.
         *
         * No-op when `draftId === sessionId`: the provider accepted the
         * client-supplied id (Claude Code) and the existing `session_updated`
         * path will upgrade the draft entry in place.
         *
         * @param {string} draftId - The local draft session id (URL key).
         * @param {string} sessionId - The provider's canonical session id.
         */
        async bindDraftSession(draftId, sessionId) {
            if (isLaunchedEphemeral(this.sessions[draftId]) || this.localState.ephemeralControls[draftId]) {
                return this.bindEphemeralSession(draftId, sessionId)
            }
            delete this.localState.pendingDraftBindings[draftId]
            // Automatic intent never follows a draft into a real session.
            // Manual draft titles keep the existing explicit-title bridge.
            this.clearPendingTitleAutoApply(draftId)

            // The peer deliveries waiting on this draft (a list) follow it to
            // the canonical id. When the canonical session is ALREADY in the
            // store, no addSession/updateSession will fire again — link them
            // right here.
            const pendingPeer = this.localState.pendingPeerDeliveries[draftId]
            if (pendingPeer != null && draftId !== sessionId) {
                delete this.localState.pendingPeerDeliveries[draftId]
                this.localState.pendingPeerDeliveries[sessionId] = pendingPeer
            }
            this._tryLinkPeerDelivery(this.sessions[sessionId])

            if (draftId === sessionId) {
                return
            }

            // Carry the optimistic user message over to the canonical key so
            // it stays visible across the router.replace below. Without this
            // migration, the bubble would disappear the moment the URL flips
            // (optimisticMessages is keyed by sessionId, so the draft entry
            // becomes orphan) and reappear only when the watcher catches the
            // real user_message from the JSONL — a short flicker we want to
            // avoid. ``addSessionItems`` clears the entry as soon as the real
            // message arrives, so this is purely about closing the gap.
            // The send anchor and the mid-turn bubbles follow too: the anchor
            // survives the draft → real id switch (spec §B2).
            moveSessionKeyed(this.localState.sendAnchors, draftId, sessionId)
            moveSessionKeyed(this.localState.midTurnMessages, draftId, sessionId)
            const optimistic = this.localState.optimisticMessages[draftId]
            if (optimistic) {
                this.localState.optimisticMessages[sessionId] = optimistic
                delete this.localState.optimisticMessages[draftId]
            }
            if (optimistic || this.localState.midTurnMessages?.[sessionId]?.length) this.recomputeVisualItems(sessionId)

            // Rehome the optimistic ``starting`` process state onto the canonical
            // key. The send path sets it under the only id it has — the draft id
            // (see ``setProcessState(sessionId, …, STARTING)`` in the send flow) —
            // but the backend broadcasts every real state (starting → … → dead)
            // under the canonical id the provider mints. When the two differ
            // (Codex), the draft-keyed entry is never updated nor removed: no
            // ``dead`` ever arrives for it, and nothing else here touches
            // ``processStates``. It then lingers as a phantom that inflates every
            // active-process count until the next full reload. Move it to the
            // canonical key if the backend's own entry has not landed yet (keeps
            // the "starting" feedback flicker-free), else just drop it — the
            // backend entry is authoritative.
            const draftProcessState = this.processStates[draftId]
            if (draftProcessState) {
                if (!this.processStates[sessionId]) {
                    this.processStates[sessionId] = { ...draftProcessState }
                }
                delete this.processStates[draftId]
            }

            // Same rekey for an already-arrived title suggestion. The
            // ``suggest_title`` request was sent under the draft id (only id
            // known at request time), so a fast response can have landed in
            // ``titleSuggestions[draftId]`` before this bind runs. Move it to
            // the canonical key so the rename dialog can use it after the
            // router.replace below.
            const titleSuggestion = this.localState.titleSuggestions[draftId]
            if (titleSuggestion) {
                this.localState.titleSuggestions[sessionId] = titleSuggestion
                delete this.localState.titleSuggestions[draftId]
            }

            // Late ``title_suggested`` messages may still arrive with the
            // draft id long after this bind has finished, so register a
            // forwarding alias that ``handleTitleSuggested`` will resolve.
            this.localState.draftAliases[draftId] = sessionId

            // Rehome the composer attachments added since the send (unsent)
            // onto the canonical id BEFORE the old draft is deleted below,
            // which only forgets what is left. The move is published in memory
            // at once; both ids already show the same list through the alias,
            // so the composer is never empty in between. An attachment added
            // while this bind awaits joins the canonical composer through the
            // alias, with the draft id as bucket.
            const rebinding = this.rebindDraftAttachments(draftId, sessionId)

            // Carry the draft's MRU slot over to the canonical id (the id segment
            // is rewritten inside the stored path) so the freshly-created session
            // stays reachable in the Ctrl+` switcher no matter where the user is.
            // The router.replace below only re-touches the MRU while still on the
            // draft, so without this a navigated-away session would be orphaned.
            // Runs before the replace: touchMruPath dedups by id, collapsing the
            // two into a single canonical entry in the on-draft case.
            this.rekeyMruSession(draftId, sessionId)

            const { router } = await import('../router')
            const onDraft = router.currentRoute.value.params.sessionId === draftId

            if (onDraft) {
                const currentRoute = router.currentRoute.value
                await router.replace({
                    name: currentRoute.name,
                    params: { ...currentRoute.params, sessionId },
                    query: currentRoute.query,
                })
            }

            await rebinding
            this.deleteDraftSession(draftId)
        },

        /**
         * Check whether a pending draft binding targets the given session id
         * and, if so, finalize it. Called from `addSession` / `updateSession`
         * after the store patch so the canonical session is already visible
         * to `bindDraftSession`.
         * @param {string} sessionId - The session that just landed in the store.
         */
        tryFinalizePendingBinding(sessionId) {
            const pending = this.localState.pendingDraftBindings
            for (const draftId of Object.keys(pending)) {
                if (pending[draftId] === sessionId) {
                    this.bindDraftSession(draftId, sessionId)
                    return
                }
            }
        },

        /**
         * Initialize session items array with placeholders.
         * Placeholders are objects with only line_num (no content).
         * @param {string} sessionId
         * @param {number} lastLine - Total number of lines (session.last_line)
         */
        initSessionItems(sessionId, lastLine) {
            if (this.sessionItems[sessionId]) return // Already initialized

            this.sessionItems[sessionId] = Array.from(
                { length: lastLine },
                (_, index) => ({ line_num: index + 1 }) // line_num is 1-based
            )
        },

        /**
         * Add or update session items in the array.
         * Items are placed at their correct index (line_num - 1).
         * If items arrive beyond current array size, extends with placeholders.
         * @param {string} sessionId
         * @param {Array<{line_num: number, content: string}>} newItems
         * @param {Array<{line_num: number, display_level: number, group_head: number|null, group_tail: number|null, kind: string|null}>|null} updatedMetadata - Metadata of pre-existing items that were modified
         * @param {Object} [options]
         * @param {boolean} [options.recompute=true] - false when the caller recomputes the visual items itself
         */
        addSessionItems(sessionId, newItems, updatedMetadata = null, { recompute = true } = {}) {
            let targetArray = this.sessionItems[sessionId]

            // First, apply metadata updates to pre-existing items
            if (updatedMetadata?.length && targetArray) {
                for (const update of updatedMetadata) {
                    const index = update.line_num - 1
                    const existingItem = targetArray[index]
                    if (!existingItem) continue

                    // For user_message or assistant_message that acquires a group_tail,
                    // check if we need to migrate internal suffix expansion to external group
                    if (existingItem.kind === 'user_message' || existingItem.kind === 'assistant_message') {
                        const hadGroupTail = existingItem.group_tail != null
                        const willHaveGroupTail = update.group_tail != null
                        if (!hadGroupTail && willHaveGroupTail && hasContent(existingItem)) {
                            this._migrateInternalSuffixToExternal(sessionId, update.line_num, existingItem)
                        }
                    }

                    // Apply all metadata fields
                    existingItem.display_level = update.display_level
                    existingItem.group_head = update.group_head
                    existingItem.group_tail = update.group_tail
                    existingItem.kind = update.kind
                    if (update.timestamp !== undefined) {
                        existingItem.timestamp = update.timestamp
                    }
                }
            }

            // Then add new items
            if (!newItems?.length) {
                // Even with no new items, metadata updates may require recompute
                if (recompute && updatedMetadata?.length) {
                    this.recomputeVisualItems(sessionId)
                }
                return
            }

            const previousLength = targetArray?.length ?? 0
            if (!targetArray) {
                // Not initialized yet - create array from the items we have
                // Find max line_num to know array size
                const maxLineNum = Math.max(...newItems.map(item => item.line_num))
                targetArray = this.sessionItems[sessionId] = Array.from(
                    { length: maxLineNum },
                    (_, index) => ({ line_num: index + 1 })
                )
            }

            let extendedOverGap = false
            for (const item of newItems) {
                const index = item.line_num - 1 // line_num is 1-based, array is 0-based

                // Extending by MORE than the item's own slot means placeholders
                // are created for intermediate lines this iteration won't fill.
                if (targetArray.length < index) {
                    extendedOverGap = true
                }

                // Extend array with placeholders if needed
                while (targetArray.length <= index) {
                    targetArray.push({ line_num: targetArray.length + 1 })
                }

                // Place item at correct index
                targetArray[index] = item
            }

            // Extending jumped over lines this batch may not fill (typical after
            // a reconnect: the broadcasts for those lines were lost during the
            // outage). The bare placeholders created above carry no display_level,
            // so the scroller's gap-fill can never see them — heal in the
            // background (no-op if the batch itself filled every created slot).
            if (extendedOverGap) {
                this.ensureSessionItemsCoverage(sessionId).catch(() => {})
            }

            // Resolve in-flight send snapshots whose user_message line just
            // arrived (live deliveries come through here, not through
            // clearOptimisticMessageIfMatched — without this, successful
            // sends would keep their persisted snapshot until the audit
            // mistakes them for lost ones).
            this.resolveInflightSends(sessionId, newItems)
            // Mid-turn bubbles clear only on a matching line after their send point.
            this.resolveMidTurnMessages(sessionId, newItems)

            // Clear optimistic message when a real user_message arrives from the backend
            const optimistic = this.localState.optimisticMessages[sessionId]
            if (optimistic && newItems.some(item => item.kind === 'user_message')) {
                // The send anchor follows its message to the real line; an
                // unrelated line ends it (spec §B3). Content key only, like the
                // mid-turn bubbles: a live line is fresh, and a browser clock
                // ahead of the agent host must not end the anchor (no timestamp
                // guard of userMessageMatchesOptimistic here). The newest match
                // wins: a batch can carry older identical lines missed during a
                // WebSocket gap.
                let match = null
                if (this.localState.sendAnchors?.[sessionId]) {
                    const helpers = getProviderHelpers(this.getSession(sessionId)?.provider)
                    const key = helpers ? userMessageMatchKey(helpers, getParsedContent(optimistic)) : null
                    if (key) match = newItems.findLast(item => item.kind === 'user_message'
                        && userMessageMatchKey(helpers, getParsedContent(item)) === key)
                }
                this._followSendAnchor(sessionId, SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum, match ? match.line_num : null)
                delete this.localState.optimisticMessages[sessionId]
            }

            // Retire streaming blocks whose real items have arrived
            const retired = this._retireStreamingBlocks(sessionId, newItems)

            // DEBUG_ONLY lines appended after the last one (a big share of a live turn:
            // token counts, tool results) change no row outside the debug view; the last
            // recompute recorded whether their times can move an event.
            const debugOnlyAppend = previousLength > 0 && !extendedOverGap && !updatedMetadata?.length && !retired?.length
                && debugAppendSafeSessions.has(sessionId)
                && newItems.every(item => item.display_level === DISPLAY_LEVEL.DEBUG_ONLY && item.line_num > previousLength)
            if (recompute && !debugOnlyAppend) this.recomputeVisualItems(sessionId)
        },

        /**
         * Migrate internal suffix expansion state to external group expansion.
         *
         * When an ALWAYS item with an internal suffix acquires a group_tail (because
         * a COLLAPSIBLE item arrived after it), the suffix becomes external.
         * If the user had expanded that internal suffix, we need to migrate
         * that expansion state to the session-level expanded groups.
         *
         * @param {string} sessionId
         * @param {number} lineNum - The line_num of the ALWAYS item
         * @param {Object} item - The session item object
         * @private
         */
        _migrateInternalSuffixToExternal(sessionId, lineNum, item) {
            // Check if there are any internal expanded groups for this item
            const itemInternalGroups = this.localState.sessionInternalExpandedGroups[sessionId]?.[lineNum]
            if (!itemInternalGroups?.length) return

            // Parse content to find the suffix boundaries
            const parsed = getParsedContent(item)
            if (!parsed) return

            const content = parsed?.message?.content
            if (!Array.isArray(content) || content.length === 0) return

            // Use getPrefixSuffixBoundaries with groupTail=true to find where suffix would start
            // (we pass a truthy value for groupTail since we're checking what WILL become external)
            const { suffixStartIndex } = getPrefixSuffixBoundaries(content, null, true)
            if (suffixStartIndex == null) return

            // Check if the suffix was expanded as an internal group
            if (itemInternalGroups.includes(suffixStartIndex)) {
                // Migrate: add to session-level expanded groups
                if (!this.localState.sessionExpandedGroups[sessionId]) {
                    this.localState.sessionExpandedGroups[sessionId] = []
                }
                if (!this.localState.sessionExpandedGroups[sessionId].includes(lineNum)) {
                    this.localState.sessionExpandedGroups[sessionId].push(lineNum)
                }

                const segments = this.localState.sessionEventSegments?.[sessionId]
                if (segments) this.localState.sessionEventSegments[sessionId] = setEventSegmentExpanded(segments, lineNum, true)

                // Remove from internal groups
                const idx = itemInternalGroups.indexOf(suffixStartIndex)
                if (idx >= 0) {
                    itemInternalGroups.splice(idx, 1)
                }
            }
        },

        // Initial loading from API

        /**
         * Load all projects from the API.
         * @param {Object} options
         * @param {boolean} options.isInitialLoading - If true, enables UI feedback (loading states, error handling)
         * @returns {Promise<Set<string>>} Set of project IDs that have changed
         *          (projects where sessionsFetched=true AND mtime changed or new)
         */
        async loadProjects({ isInitialLoading = false } = {}) {
            const changedIds = new Set()
            // Same rule as loadHomeData: the flag drives the home page spinner, which
            // unmounts every card. Only raise it when no project is shown yet — the
            // reconciliation of every WebSocket connect (the first one included) would
            // otherwise flash "Loading projects..." and replay the card cascade.
            const isInitialLoad = Object.keys(this.projects).length === 0
            if (isInitialLoad) {
                this.localState.projectsList.loading = true
            }
            try {
                const res = await apiFetch('/api/projects/')
                if (!res.ok) {
                    console.error('Failed to load projects:', res.status, res.statusText)
                    if (isInitialLoading) {
                        this.localState.projectsList.loadingError = true
                    }
                    return changedIds
                }
                const freshProjects = await res.json()
                for (const fresh of freshProjects) {
                    const local = this.projects[fresh.id]
                    const wasSessionsFetched = this.localState.projects[fresh.id]?.sessionsFetched

                    // Project changed if: sessionsFetched AND (new OR mtime different).
                    // Compared against the pre-outage baseline when one is pending:
                    // the live project_updated frames the reopened socket delivers
                    // while this fetch is in flight overwrite `local.mtime` with the
                    // server value, which would hide the outage (utils/syncBaseline.js).
                    const knownMtime = syncBaseline.projectMtime(fresh.id, local?.mtime)
                    if (wasSessionsFetched && (!local || knownMtime !== fresh.mtime)) {
                        changedIds.add(fresh.id)
                    }

                    // Update store
                    this.projects[fresh.id] = fresh
                }
                // Success: clear any previous error
                this.localState.projectsList.loadingError = false
                return changedIds
            } catch (error) {
                console.error('Failed to load projects:', error)
                if (isInitialLoading) {
                    this.localState.projectsList.loadingError = true
                }
                throw error  // Re-throw for reconciliation retry logic
            } finally {
                if (isInitialLoad) {
                    this.localState.projectsList.loading = false
                }
            }
        },
        /**
         * Load home page data: projects with weekly activity.
         * Calls /api/home/ which returns projects and weekly activity in one request.
         * Weekly activity is stored separately in weeklyActivity (not on project objects).
         */
        loadHomeData() {
            return refreshStatisticsHome(this)
        },
        async _fetchHomeData() {
            // Only show loading indicator on initial load, not on background
            // refreshes (e.g. startup polling) — otherwise the project list
            // flashes away and back on every poll tick.
            const isInitialLoad = Object.keys(this.projects).length === 0
            if (isInitialLoad) {
                this.localState.projectsList.loading = true
            }
            try {
                const res = await apiFetch('/api/home/')
                if (!res.ok) {
                    console.error('Failed to load home data:', res.status, res.statusText)
                    if (isInitialLoad) {
                        this.localState.projectsList.loadingError = true
                    }
                    return
                }
                const data = await res.json()

                // Trusted projectless session folders (replaces the whole set, which
                // also repairs a `projectless_folder_updated` frame missed in a gap).
                if (data.projectless) this.setProjectlessTrustedFolders(data.projectless.trusted_folders)

                // Update projects and weekly activity (strip weekly_activity
                // from project objects, compare before updating to avoid
                // unnecessary re-renders of chart components).
                for (const fresh of data.projects) {
                    const { weekly_activity, ...projectData } = fresh
                    this.projects[projectData.id] = projectData
                    const activity = weekly_activity || []
                    if (JSON.stringify(activity) !== JSON.stringify(this.weeklyActivity[projectData.id])) {
                        this.weeklyActivity[projectData.id] = activity
                    }
                }

                // Store global weekly activity (compare before updating)
                const globalActivity = data.global_weekly_activity || []
                if (JSON.stringify(globalActivity) !== JSON.stringify(this.weeklyActivity._global)) {
                    this.weeklyActivity._global = globalActivity
                }

                // Whole-history turn totals (compare before updating)
                const totalTurns = data.project_total_turns || {}
                if (JSON.stringify(totalTurns) !== JSON.stringify(this.projectTotalTurns)) {
                    this.projectTotalTurns = totalTurns
                }

                this.localState.projectsList.loadingError = false
            } catch (error) {
                console.error('Failed to load home data:', error)
                if (isInitialLoad) {
                    this.localState.projectsList.loadingError = true
                }
            } finally {
                if (isInitialLoad) {
                    this.localState.projectsList.loading = false
                }
                this.projectsLoaded = true
            }
        },
        /**
         * Register one weekly activity reader (`HomeView`, a displayed
         * `ProjectDetailPanel`). Design 2026-11-28-statistics-refresh-traffic §6.
         * @returns {() => void} unregisters it (once).
         */
        registerWeeklyReader() {
            return weeklyReaderKind(this).register()
        },
        /**
         * `activity_updated`: read `/api/home/` now if a weekly reader is
         * displayed, else on show. Then tell the daily graphs
         * (`twicc:activity-updated`, `detail.projectIds`: the projects of the batch,
         * or null when unknown — an older backend — which concerns every graph).
         * @param {?string[]} projectIds
         */
        onActivityUpdated(projectIds) {
            // No `.catch`: `_fetchHomeData` catches every error, so `loadHomeData()` never rejects.
            weeklyReaderKind(this).onSignal(() => this.loadHomeData())
            window.dispatchEvent(new CustomEvent('twicc:activity-updated', { detail: { projectIds } }))
        },
        /**
         * A real reconnect or a kept resync: an `activity_updated` may have been
         * lost. Displayed weekly readers read at once, the others on show. Then
         * tell the daily graphs (`twicc:statistics-stale`).
         */
        markStatisticsStale() {
            // No `.catch`: `_fetchHomeData` catches every error, so `loadHomeData()` never rejects.
            weeklyReaderKind(this).onSignal(() => this.loadHomeData())
            window.dispatchEvent(new CustomEvent('twicc:statistics-stale'))
        },
        /**
         * Ensure localState.projects[projectId] exists with all pagination fields.
         * @param {string} projectId - Project ID or ALL_PROJECTS_ID
         * @returns {Object} The project's local state object
         * @private
         */
        _ensureProjectLocalState(projectId) {
            if (!this.localState.projects[projectId]) {
                this.localState.projects[projectId] = {
                    sessionsFetched: false,
                    sessionsLoading: false,
                    sessionsLoadingError: false,
                    hasMoreSessions: true,
                    oldestSessionMtime: null,
                }
            }
            return this.localState.projects[projectId]
        },

        /**
         * Fetch a page of sessions from the API.
         * @param {string} projectId - Project ID or ALL_PROJECTS_ID
         * @param {Object} options
         * @param {number|null} options.beforeMtime - Pagination cursor (null = from the most recent)
         * @param {number|null} options.limit - Page size (null = the server's default page size)
         * @returns {Promise<{sessions: Array, has_more: boolean, requestStartedAt: number}>}
         *          `requestStartedAt`: `performance.now()` just before the request,
         *          for `updateSessionFromServer`.
         * @private
         */
        async _fetchSessionsPage(projectId, { beforeMtime = null, limit = null } = {}) {
            // Build URL based on project type. A single real project always uses
            // its own endpoint, which already returns the project's sessions AND
            // its git worktrees' in one response (their sessions belong to the
            // whole — like a workspace aggregates its members, one level down);
            // the worktree scope is resolved server-side, so no scope routing or
            // second call is needed here. The all-projects / workspace pseudo-ids
            // use the multi-project endpoint with an explicit id list.
            const isMultiProject = projectId === ALL_PROJECTS_ID || isWorkspaceProjectId(projectId)
            const baseUrl = isMultiProject
                ? '/api/sessions/'
                : `/api/projects/${projectId}/sessions/`

            // Add cursor if we have one (for pagination)
            const params = new URLSearchParams()
            if (beforeMtime != null) {
                params.set('before_mtime', beforeMtime)
            }
            if (limit != null) {
                params.set('limit', limit)
            }

            // For workspace mode, filter by the workspace's visible project IDs
            if (isWorkspaceProjectId(projectId)) {
                const wsId = extractWorkspaceId(projectId)
                // Lazy import to avoid circular dependency
                const { useWorkspacesStore } = await import('./workspaces')
                const wsStore = useWorkspacesStore()
                const visibleIds = wsStore.getVisibleProjectIds(wsId)
                if (visibleIds.length) {
                    params.set('project_ids', visibleIds.join(','))
                }
            }

            const url = params.toString() ? `${baseUrl}?${params}` : baseUrl
            const requestStartedAt = performance.now()
            const res = await apiFetch(url)

            if (!res.ok) {
                throw localUiError('session.data.errors.sessions', { status: res.status })
            }

            return { ...(await res.json()), requestStartedAt }
        },

        /**
         * Load sessions for a project or all projects (with pagination support).
         * Handles both initial load and "load more" for infinite scroll.
         *
         * @param {string} projectId - Project ID or ALL_PROJECTS_ID for all projects
         * @param {Object} options
         * @param {boolean} options.force - Reset pagination and reload from beginning
         * @param {boolean} options.isInitialLoading - If true, enables UI feedback (loading states, error handling)
         * @returns {Promise<Set<string>>} Set of session IDs that have changed
         *          (sessions where itemsFetched=true AND mtime changed or new)
         */
        async loadSessions(projectId, { force = false, isInitialLoading = false } = {}) {
            // Serialize concurrent loads of the same project. The previous
            // "skip if already loading" guard returned an EMPTY set to the
            // second caller — the reconciliation then believed nothing had
            // changed and skipped sessions whose items DID change. Instead,
            // await the in-flight load: a non-force caller is satisfied by its
            // result; a force caller runs its own load once the line is free.
            while (sessionsLoadInFlight.has(projectId)) {
                const inflightResult = await sessionsLoadInFlight.get(projectId).catch(() => new Set())
                if (!force) return inflightResult
            }

            const promise = this._doLoadSessions(projectId, { force, isInitialLoading })
            sessionsLoadInFlight.set(projectId, promise)
            try {
                return await promise
            } finally {
                sessionsLoadInFlight.delete(projectId)
            }
        },
        async _doLoadSessions(projectId, { force = false, isInitialLoading = false } = {}) {
            const changedIds = new Set()
            const state = this._ensureProjectLocalState(projectId)

            // Skip if fully loaded (unless force)
            if (!force && state.sessionsFetched && !state.hasMoreSessions) {
                return changedIds
            }

            // A scope never fetched yet shows nothing: load a small first page so the
            // most recent sessions appear after one short round trip, then the rest of
            // a normal page in a second request.
            const splitFirstPage = !state.sessionsFetched

            // Reset pagination state if force
            if (force) {
                state.oldestSessionMtime = null
                state.hasMoreSessions = true
            }

            // Merge a page into the store and track changes.
            const mergePage = async (data) => {
                for (const fresh of data.sessions) {
                    const local = this.sessions[fresh.id]
                    const wasItemsFetched = this.localState.sessions[fresh.id]?.itemsFetched

                    // Session changed if: itemsFetched AND (new OR mtime different).
                    // Same pre-outage baseline as loadProjects: a session_updated
                    // frame received during this fetch would otherwise make the
                    // session read as unchanged while its outage lines are missing.
                    const knownMtime = syncBaseline.sessionMtime(fresh.id, local?.mtime)
                    if (wasItemsFetched && (!local || knownMtime !== fresh.mtime)) {
                        changedIds.add(fresh.id)
                    }

                    // Update store
                    this.updateSessionFromServer(fresh, { requestStartedAt: data.requestStartedAt })
                }

                state.sessionsFetched = true

                // Cascade: when fetching a workspace scope, mark each member project
                // as fetched too. Without this, the `areProjectSessionsFetched` guard
                // in useWebSocket.js `session_updated` would drop new sessions for
                // projects the user has never opened individually, even though we
                // just loaded them collectively via the workspace endpoint.
                if (isWorkspaceProjectId(projectId)) {
                    const wsId = extractWorkspaceId(projectId)
                    const { useWorkspacesStore } = await import('./workspaces')
                    const wsStore = useWorkspacesStore()
                    for (const realProjectId of wsStore.getVisibleProjectIds(wsId)) {
                        this._ensureProjectLocalState(realProjectId).sessionsFetched = true
                    }
                } else if (Array.isArray(data.scope_project_ids)) {
                    // Same cascade for a single real project: its endpoint returns
                    // its own sessions plus its git worktrees', and reports the full
                    // covered scope. Mark every covered project fetched — including
                    // worktrees with no sessions yet — so their live session_updated
                    // pushes aren't dropped by the areProjectSessionsFetched guard.
                    // Sourced from the response (not getProjectScopeIds) so it is
                    // reliable on cold load, before the projects list has populated.
                    for (const id of data.scope_project_ids) {
                        this._ensureProjectLocalState(id).sessionsFetched = true
                    }
                }

                // Oldest mtime received, the cursor of the next page
                return data.sessions.length > 0 ? Math.min(...data.sessions.map(s => s.mtime)) : null
            }

            state.sessionsLoading = true
            let firstPageMerged = false

            try {
                let data = await this._fetchSessionsPage(projectId, {
                    beforeMtime: state.oldestSessionMtime,
                    limit: splitFirstPage ? FIRST_SESSIONS_PAGE_SIZE : null,
                })
                let cursor = (await mergePage(data)) ?? state.oldestSessionMtime
                firstPageMerged = true

                // The cursor and has-more flag are published once the whole first page
                // is merged: while they keep their previous values, the session lists
                // apply no cursor bound, so sessions already in the store stay visible
                // during the second request.
                if (splitFirstPage && data.has_more) {
                    try {
                        data = await this._fetchSessionsPage(projectId, { beforeMtime: cursor })
                    } catch (error) {
                        // Keep the small page: the next loadSessions resumes after it.
                        state.oldestSessionMtime = cursor
                        state.hasMoreSessions = true
                        throw error
                    }
                    cursor = (await mergePage(data)) ?? cursor
                }

                // Update pagination state
                state.hasMoreSessions = data.has_more
                state.oldestSessionMtime = cursor

                state.sessionsLoadingError = false
                return changedIds
            } catch (error) {
                console.error('Failed to load sessions:', error)
                // A failed second request leaves the small page on screen: it is not
                // a failed initial load.
                if (isInitialLoading && !firstPageMerged) {
                    state.sessionsLoadingError = true
                }
                throw error  // Re-throw for reconciliation retry logic
            } finally {
                state.sessionsLoading = false
            }
        },
        /**
         * Load all "sticky" sessions across every project into the store. A
         * sticky session is one that the sidebar may need to render even when
         * a different project/workspace is filtered: pinned sessions (any pin
         * mode), sessions with unread content, or sessions that currently have
         * an active Claude SDK process.
         *
         * The single-project `loadSessions(projectId)` call only populates
         * `this.sessions` with sessions belonging to that project, so without
         * this preload a cross-filter session would be missing from the store
         * and invisible to the sidebar. Subsequent updates are covered by the
         * existing `session_updated` / process-state WebSocket broadcasts.
         */
        async loadStickySessions() {
            try {
                const requestStartedAt = performance.now()
                const res = await apiFetch('/api/sessions/?pinned=1&unread=1&has_process=1')
                if (!res.ok) {
                    console.error('Failed to load sticky sessions:', res.status, res.statusText)
                    return
                }
                const data = await res.json()
                for (const session of data.sessions) {
                    this.updateSessionFromServer(session, { requestStartedAt })
                }
            } catch (error) {
                console.error('Failed to load sticky sessions:', error)
            }
        },
        /** Keep the newest placement hint for an ignored row while its detail is loading. */
        noteIgnoredSessionDetailPlacement(session) {
            const pending = sessionDetailReadsInFlight.get(session.id)
            if (!pending || session.hidden || session.parent_session_id) return
            if (session.tree_placement_revision > pending.ignoredPlacementRevision) {
                pending.ignoredPlacementRevision = session.tree_placement_revision
            }
        },
        /**
         * Fetch a single session by ID when its project is not known ahead of time.
         * Populates `this.sessions[sessionId]` on success so reactive consumers
         * (SessionView, SessionList fallback) can proceed. Used when opening a
         * session whose project was not pre-loaded via `loadSessions` — e.g. a
         * cross-filter deep link where the URL's projectId is the sidebar filter
         * rather than the session's real project.
         * @param {string} sessionId
         * @returns {Promise<Object|null>} The session object, or null if not found.
         */
        async loadSessionById(sessionId) {
            if (this.sessions[sessionId]) {
                return this.sessions[sessionId]
            }
            let pending = sessionDetailReadsInFlight.get(sessionId)
            if (!pending) {
                pending = { count: 0, ignoredPlacementRevision: 0 }
                sessionDetailReadsInFlight.set(sessionId, pending)
            }
            pending.count++
            try {
                for (let attempt = 0; attempt < 2; attempt++) {
                    const requestStartedAt = performance.now()
                    const response = await fetch(`/api/sessions/${sessionId}/`)
                    const notFound = response.status === 404
                    if (!response.ok && !notFound) {
                        throw localUiError('session.data.errors.session', { status: response.status })
                    }
                    const session = notFound ? null : await response.json()
                    // The sidebar caches a 404. Retry when a removal could have made
                    // either a row or a 404 obsolete, unless a newer row is already here.
                    if (rowReadPredatesRemoval(sessionId, requestStartedAt)) {
                        const current = this.sessions[sessionId]
                        if (current) return current
                        continue
                    }
                    if (notFound) return null
                    if ((session.tree_placement_revision ?? 0) < pending.ignoredPlacementRevision) continue
                    this.updateSessionFromServer(session, { requestStartedAt })
                    return this.sessions[session.id]
                }
                throw new Error('Session visibility or placement changed during both reads')
            } catch (error) {
                console.error(`Failed to load session ${sessionId}:`, error)
                throw error
            } finally {
                pending.count--
                if (pending.count === 0) sessionDetailReadsInFlight.delete(sessionId)
            }
        },
        // --- Artifact bookmarks ---
        async loadArtifactBookmarks() {
            try {
                const res = await apiFetch('/api/artifact-bookmarks/')
                if (!res.ok) {
                    console.error('Failed to load artifact bookmarks:', res.status, res.statusText)
                    return
                }
                const data = await res.json()
                this.setArtifactBookmarks(data.bookmarks)
            } catch (error) {
                console.error('Failed to load artifact bookmarks:', error)
            } finally {
                this.artifactBookmarksLoaded = true
            }
        },
        // Replace the whole bookmark set from a full snapshot (boot REST load and
        // the `artifact_bookmarks_updated` WS message pushed on every connect).
        // A wholesale replace — not a merge — so removals that happened while
        // disconnected are reflected. The transient per-open `available` flag set
        // by fetchArtifactBookmarkDetail is intentionally dropped; it is re-fetched lazily.
        setArtifactBookmarks(list) {
            const next = {}
            for (const b of list || []) next[b.id] = b
            this.artifactBookmarks = next
            this.artifactBookmarksLoaded = true
        },
        async fetchArtifactBookmarkDetail(id) {
            // Always GET the detail (fresh server-side `available` flag), upsert
            // metadata, and return the full payload incl. `available`, or null on 404.
            try {
                const res = await apiFetch(`/api/artifact-bookmarks/${id}/`)
                if (res.status === 404) { delete this.artifactBookmarks[id]; return null }
                if (!res.ok) throw localUiError('session.data.errors.bookmark', { status: res.status })
                const b = await res.json()
                this.artifactBookmarks[b.id] = b
                return b
            } catch (error) {
                console.error(`Failed to fetch artifact bookmark ${id}:`, error)
                return null
            }
        },
        upsertArtifactBookmark(bookmark) { this.artifactBookmarks[bookmark.id] = bookmark },
        removeArtifactBookmark(id) { delete this.artifactBookmarks[id] },
        async createArtifactBookmark({ sessionId, relativePath, name, scope }) {
            const res = await apiFetch('/api/artifact-bookmarks/', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ session_id: sessionId, relative_path: relativePath, name, scope }),
            })
            if (!res.ok) {
                const err = await res.json().catch(() => ({}))
                throw err?.error ? remoteUiError(err) : localUiError('session.data.errors.createBookmark')
            }
            const b = await res.json()
            // Through the live entry point: the artifacts list plays the new row's entrance.
            this.upsertArtifactBookmark(b)
            return b
        },
        async updateArtifactBookmark(id, patch) {
            const res = await apiFetch(`/api/artifact-bookmarks/${id}/`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(patch),
            })
            if (!res.ok) throw localUiError('session.data.errors.updateBookmark')
            const b = await res.json()
            this.artifactBookmarks[b.id] = b
            return b
        },
        async deleteArtifactBookmark(id) {
            const res = await apiFetch(`/api/artifact-bookmarks/${id}/`, { method: 'DELETE' })
            if (!res.ok) throw localUiError('session.data.errors.deleteBookmark')
            delete this.artifactBookmarks[id]
        },
        /**
         * Load complete metadata and the opening content window. Both the
         * conversation and reconnect recovery await this same initial load.
         * Subagents open at the top; parent sessions open at the bottom.
         * `force` (user retry) supersedes a load already in flight: the old one is
         * aborted and its outcome discarded, so a stalled request can never block a retry.
         * An unavailable session loads nothing and reports no error, including
         * when the backend refusal is how the store learns of it.
         * @returns {Promise<boolean>} false when either request failed, or the session is unavailable.
         */
        async loadSessionHistory(projectId, sessionId, lastLine, parentSessionId = null, { force = false } = {}) {
            const existing = sessionHistoryInFlight.get(sessionId)
            if (existing && !force) return existing
            // Before any abort: a forced retry of an unavailable session leaves the load in flight alone.
            const isUnavailable = () => !!getSessionUnavailableReason(id => this.sessions?.[id], sessionId, parentSessionId)
            if (isUnavailable()) return false
            if (existing) sessionHistoryControllers.get(sessionId)?.abort()
            if (!lastLine || isLaunchedEphemeral(this.sessions[sessionId])) return true

            this.localState.sessions[sessionId] ||= {}
            // Read back through Vue: the assignment above returns the raw
            // object on a first visit, while later store reads return its proxy.
            const local = this.localState.sessions[sessionId]
            const wasFetched = !!local.itemsFetched
            const controller = new AbortController()
            // Separate from `controller` (a superseding retry): only a stalled connection trips it.
            const stall = new AbortController()
            const signal = AbortSignal.any([controller.signal, stall.signal])
            let stallTimer = null
            const armStallTimer = () => {
                clearTimeout(stallTimer)
                stallTimer = setTimeout(() => stall.abort(new DOMException('No data received', 'TimeoutError')),
                    SESSION_HISTORY_STALL_TIMEOUT_MS)
            }
            const onBytes = () => armStallTimer()
            sessionHistoryControllers.set(sessionId, controller)
            // Register before publishing loading state: a watcher or live item
            // may start coverage while this opening request is still pending.
            const pending = Promise.resolve().then(async () => {
                local.itemsFetched = true
                local.itemsLoading = true
                armStallTimer()
                const first = parentSessionId ? 1 : Math.max(1, lastLine - INITIAL_ITEMS_COUNT + 1)
                const last = parentSessionId ? Math.min(lastLine, INITIAL_ITEMS_COUNT) : lastLine
                const baseUrl = parentSessionId
                    ? `/api/projects/${projectId}/sessions/${parentSessionId}/subagent/${sessionId}`
                    : `/api/projects/${projectId}/sessions/${sessionId}`
                let metadataFailure = null
                const refusal = captureRefusalTarget(id => this.sessions?.[id], sessionId)
                try {
                    const [metadata, items] = await Promise.all([
                        this.loadSessionMetadata(projectId, sessionId, parentSessionId,
                            { signal, onBytes, onFailure: error => { metadataFailure = error } }),
                        apiFetch(`${baseUrl}/items/?range=${first}:${last}`, { signal })
                            .then(async res => {
                                onBytes(0)
                                if (!res.ok) {
                                    await applyUnavailableRefusal(res, refusal)
                                    throw localizedFetchError('session.data.errors.server', { status: res.status })
                                }
                                return readJsonWithProgress(res, onBytes)
                            }),
                    ])
                    // An unloaded session, or a load superseded by a retry, must not be populated by an old load.
                    if (controller.signal.aborted || this.localState.sessions[sessionId] !== local
                        || !local.itemsFetched) return false
                    if (!metadata) throw metadataFailure || localizedFetchError('session.data.errors.structure')

                    // Keep live lines delivered during a first load, including
                    // lines beyond the REST snapshots' bounds.
                    const liveItems = wasFetched ? [] : (this.sessionItems[sessionId] || []).filter(hasContent)
                    // One recompute for the three steps: they run in the same tick, so only
                    // the last result is ever rendered, and each one costs a full pass.
                    this.initSessionItemsFromMetadata(sessionId, metadata, { recompute: false, lastLine })
                    this.updateSessionItemsContent(sessionId, items, { recompute: false })
                    if (liveItems.length) this.addSessionItems(sessionId, liveItems, null, { recompute: false })
                    this.recomputeVisualItems(sessionId)
                    local.itemsLoadingError = false
                    local.itemsLoadingErrorReason = null
                    local.itemsLoadingErrorMessage = null
                    this.auditInflightSends(sessionId)
                    return true
                } catch (error) {
                    // Refused as unavailable: the reason is now on the session and
                    // shows the unavailable view, not the error panel.
                    if (isUnavailable()) {
                        if (!controller.signal.aborted && this.localState.sessions[sessionId] === local) {
                            local.itemsFetched = wasFetched
                        }
                        return false
                    }
                    console.error('Failed to load session history:', error)
                    if (controller.signal.aborted) return false
                    if (this.localState.sessions[sessionId] === local && local.itemsFetched) {
                        local.itemsFetched = wasFetched
                        local.itemsLoadingError = true
                        local.itemsLoadingErrorReason = describeFetchFailure(error)
                        local.itemsLoadingErrorMessage = fetchFailureDescriptor(error)
                    }
                    return false
                } finally {
                    clearTimeout(stallTimer)
                    // A superseded load leaves the loading state to its successor.
                    if (!controller.signal.aborted && this.localState.sessions[sessionId] === local) {
                        local.itemsLoading = false
                    }
                }
            })
            sessionHistoryInFlight.set(sessionId, pending)
            try {
                return await pending
            } finally {
                if (sessionHistoryInFlight.get(sessionId) === pending) {
                    sessionHistoryInFlight.delete(sessionId)
                    sessionHistoryControllers.delete(sessionId)
                }
            }
        },

        /**
         * Load specific ranges of session items.
         * @param {string} projectId
         * @param {string} sessionId
         * @param {Array<number|[number, number|null]>} ranges - Array of ranges (line_num is 1-based):
         *   - number: exact line (e.g., 5)
         *   - [min, max]: range (e.g., [10, 20])
         *   - [min, null]: from min onwards (e.g., [10, null])
         *   - [null, max]: up to max (e.g., [null, 10])
         * @param {string|null} parentSessionId - If provided, this is a subagent request
         * @returns {Promise<boolean>} true on success (or nothing to do), false if the fetch failed —
         *   callers like the reconciliation need to know the lines are still missing.
         */
        async loadSessionItemsRanges(projectId, sessionId, ranges, parentSessionId = null) {
            if (isLaunchedEphemeral(this.sessions[sessionId])) return
            if (!ranges?.length) return true
            // The backend refuses the content of an unavailable session.
            if (getSessionUnavailableReason(id => this.sessions?.[id], sessionId, parentSessionId)) return false

            // Initialize localState for this session if needed
            if (!this.localState.sessions[sessionId]) {
                this.localState.sessions[sessionId] = {}
            }

            // Coerce a value to an integer string ('' if missing/invalid).
            const toIntStr = (v) => {
                if (v == null || v === '') return ''
                const n = Number(v)
                return Number.isInteger(n) ? String(n) : null
            }

            // Build query params
            const params = new URLSearchParams()
            for (const range of ranges) {
                if (typeof range === 'number' || typeof range === 'string') {
                    const s = toIntStr(range)
                    if (s) {
                        params.append('range', s)
                    } else {
                        console.warn('loadSessionItemsRanges: skipping invalid range', range)
                    }
                } else if (Array.isArray(range)) {
                    const [min, max] = range
                    const minStr = toIntStr(min)
                    const maxStr = toIntStr(max)
                    if (minStr === null || maxStr === null || (minStr === '' && maxStr === '')) {
                        console.warn('loadSessionItemsRanges: skipping invalid range', range)
                        continue
                    }
                    params.append('range', `${minStr}:${maxStr}`)
                } else {
                    console.warn('loadSessionItemsRanges: skipping invalid range', range)
                }
            }

            // Refuse to call without any range — would fetch the entire session.
            if ([...params].length === 0) {
                console.error('loadSessionItemsRanges: no valid range provided, aborting', ranges)
                return false
            }

            // Build URL (handle subagent case)
            const baseUrl = parentSessionId
                ? `/api/projects/${projectId}/sessions/${parentSessionId}/subagent/${sessionId}`
                : `/api/projects/${projectId}/sessions/${sessionId}`

            const refusal = captureRefusalTarget(id => this.sessions?.[id], sessionId)
            try {
                const res = await apiFetch(`${baseUrl}/items/?${params}`)
                if (!res.ok) {
                    if (!await applyUnavailableRefusal(res, refusal)) {
                        console.error('Failed to load session items ranges:', res.status, res.statusText)
                    }
                    return false
                }
                const items = await res.json()
                this.addSessionItems(sessionId, items)
                // Success: clear any previous error
                this.localState.sessions[sessionId].itemsLoadingError = false
                return true
            } catch (error) {
                console.error('Failed to load session items ranges:', error)
                return false
            }
        },

        /**
         * Ensure the loaded items of a session cover everything the server has,
         * healing the holes left by WebSocket broadcasts lost while disconnected.
         *
         * Two kinds of missing coverage are handled:
         * - Missing lines in the tail window (the last INITIAL_ITEMS_COUNT lines
         *   up to session.last_line): fetched WITH content — that is what the
         *   user is looking at.
         * - Bare placeholders before the tail window ({ line_num } only, created
         *   when a live item extended the array over a gap): they carry no
         *   display_level, so computeVisualItems drops them and the scroller's
         *   gap-fill can never see them. Healed by re-fetching the metadata and
         *   merging it in; the scroller then loads their content on demand like
         *   any other metadata-only item.
         *
         * Deliberately NOT based on "server last_line vs our last item": a live
         * item received right after a reconnect extends the array over the gap,
         * making that comparison read as up-to-date while the outage lines are
         * still missing.
         *
         * Concurrent calls await the same result. After success, a waiting
         * caller checks again in case last_line advanced during the fetch.
         *
         * @param {string} sessionId
         * @param {Object} options
         * @param {boolean} options.loadUnfetched - Recover the focused session's
         *   initial load. Other known sessions remain lazy.
         * @returns {Promise<boolean>} false if a needed fetch failed (lines are still missing).
         */
        async ensureSessionItemsCoverage(sessionId, { loadUnfetched = false } = {}) {
            const existing = itemsCoverageInFlight.get(sessionId)
            if (existing) {
                if (!await existing) return false
                return this.ensureSessionItemsCoverage(sessionId, { loadUnfetched })
            }
            const session = this.sessions[sessionId]
            // An unavailable session has nothing to cover. A refusal met on the way
            // stores its reason: that ending is not a failure either.
            const isUnavailable = () => !!getSessionUnavailableReason(id => this.sessions?.[id], sessionId,
                session?.parent_session_id || null)
            if (!session || isLaunchedEphemeral(session) || isUnavailable()) return true

            const pending = Promise.resolve().then(async () => {
                const opening = sessionHistoryInFlight.get(sessionId)
                if (opening && !await opening) return false
                if (!this.localState.sessions[sessionId]?.itemsFetched) {
                    if (!loadUnfetched || session.draft || session.compute_version_up_to_date === false) return true
                    if (!await this.loadSessionHistory(session.project_id, sessionId, session.last_line,
                        session.parent_session_id || null)) return false
                }
                const serverLastLine = session.last_line || 0
                if (!serverLastLine) return true
                const projectId = session.project_id
                const parentSessionId = session.parent_session_id || null
                // Read the raw array: this scan only reads, and on a big session a proxy read
                // per line costs more than a hundred ms (it runs on every return to the session
                // and, for every loaded session, on every reconnect).
                const items = toRaw(this.sessionItems[sessionId]) || []
                // "Bare" = neither content nor metadata (placeholder or absent).
                const isBare = (item) => !item || (item.display_level == null && !hasContent(item))

                // Tail window: collect missing lines, to fetch with content.
                const windowStart = Math.max(1, serverLastLine - INITIAL_ITEMS_COUNT + 1)
                const missingTail = []
                for (let line = windowStart; line <= serverLastLine; line++) {
                    if (isBare(items[line - 1])) missingTail.push(line)
                }

                // Before the window: bare placeholders only need their metadata back.
                let hasBareBeforeWindow = false
                const beforeEnd = Math.min(items.length, windowStart - 1)
                for (let idx = 0; idx < beforeEnd; idx++) {
                    if (isBare(items[idx])) {
                        hasBareBeforeWindow = true
                        break
                    }
                }

                let ok = true
                if (missingTail.length) {
                    const loaded = await this.loadSessionItemsRanges(
                        projectId, sessionId, lineNumsToRanges(missingTail), parentSessionId,
                    )
                    ok = loaded && ok
                }
                if (hasBareBeforeWindow) {
                    const metadata = await this.loadSessionMetadata(projectId, sessionId, parentSessionId)
                    if (metadata) {
                        this.mergeSessionItemsMetadata(sessionId, metadata, { lastLine: serverLastLine })
                    } else {
                        ok = false
                    }
                }
                return ok
            }).then(ok => ok || isUnavailable())
            itemsCoverageInFlight.set(sessionId, pending)
            try {
                return await pending
            } finally {
                itemsCoverageInFlight.delete(sessionId)
            }
        },

        /**
         * Flag the session's currently-missing tail-window lines as "live", so
         * the auto-open-diffs setting opens edits that landed while the socket
         * was down — those come back via reconciliation, not the live stream
         * that normally sets the flag, so without this they stay collapsed.
         *
         * Computed up-front from the bare tail (same window as
         * ``ensureSessionItemsCoverage``) and INDEPENDENT of it: a concurrent
         * gap-heal (``ensureSessionItemsCoverage`` triggered by a post-reconnect
         * live item extending over the outage gap) coalesces the coverage call,
         * so tying the flag to "the lines this coverage loaded" would race and
         * silently drop it. Marking the bare set here, before the load, is
         * race-proof: the content fills in afterwards and the freshly-mounted
         * edit cards read the flag as true.
         *
         * Only edits actually auto-open — ``isLive``'s sole consumer is the
         * auto-open gate. The CALLER scopes this to the active session (auto-open
         * fires only for the session on screen), and only on a real reconnect
         * (never first connect, which would open every historical diff).
         */
        markNewTailItemsLive(sessionId) {
            const session = this.sessions[sessionId]
            if (!session || !this.localState.sessions[sessionId]?.itemsFetched) return
            const serverLastLine = session.last_line || 0
            if (!serverLastLine) return
            const items = this.sessionItems[sessionId] || []
            const isBare = (item) => !item || (item.display_level == null && !hasContent(item))
            const windowStart = Math.max(1, serverLastLine - INITIAL_ITEMS_COUNT + 1)
            const newLines = []
            for (let line = windowStart; line <= serverLastLine; line++) {
                if (isBare(items[line - 1])) newLines.push(line)
            }
            if (newLines.length) this.markItemsLive(sessionId, newLines)
        },

        /**
         * Re-fetch one session's record from the server and merge it in
         * (``updateSession``), so ``last_line`` / ``mtime`` are authoritative
         * before a coverage scan — ``ensureSessionItemsCoverage`` is bounded by
         * the local ``last_line`` and silently finds nothing when that value
         * is stale. Used by the post-reconnect sweep (composables/reconcileSweep.js).
         * @param {string} sessionId
         * @returns {Promise<boolean>} false if the fetch failed (record unchanged).
         */
        async refreshSessionRecord(sessionId) {
            const session = this.sessions[sessionId]
            if (!session) return false
            const parentSessionId = session.parent_session_id || null
            const projectId = this.sessions[parentSessionId]?.project_id ?? session.project_id
            const url = parentSessionId
                ? `/api/projects/${projectId}/sessions/${parentSessionId}/subagent/${sessionId}/`
                : `/api/sessions/${sessionId}/`
            try {
                const requestStartedAt = performance.now()
                const res = await apiFetch(url)
                if (!res.ok) {
                    console.error('Failed to refresh session record:', sessionId, res.status, res.statusText)
                    return false
                }
                this.updateSessionFromServer(await res.json(), { requestStartedAt })
                return true
            } catch (error) {
                console.error('Failed to refresh session record:', sessionId, error)
                return false
            }
        },

        /** Keep an existing live process in its session's current project. */
        applySessionRehomed({ session_id, new_project_id }) {
            this.localState.sessionProjectMoves[session_id] = { projectId: new_project_id, at: performance.now() }
            const root = this.sessions[session_id]
            if (root) root.project_id = new_project_id
            const process = this.processStates[session_id]
            if (process) process.project_id = new_project_id
            useCodeCommentsStore().rekeySessionComments(session_id, new_project_id)
        },

        /** A synchronous result lets startup use its just-hydrated IndexedDB snapshot. */
        readCommentSessionProjects(ids, since) {
            const fresh = []
            const missing = []
            for (const id of ids) {
                const row = this.sessions[id]
                if (hasFreshRootProject(row, since)) fresh.push(row)
                else missing.push(id)
            }
            if (!missing.length) return fresh
            return this.readSessionRowsById(missing, true).then(rows => fresh.concat(rows))
        },

        /** Read visible session rows without adding them to the store. */
        async readSessionRowsById(ids, projectsOnly = false) {
            const rows = []
            for (let start = 0; start < ids.length; start += ROOT_ROWS_PER_READ) {
                const response = await apiFetch('/api/sessions/rows/', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ ids: ids.slice(start, start + ROOT_ROWS_PER_READ), projects_only: projectsOnly }),
                })
                if (!response.ok) throw new Error(`HTTP ${response.status}`)
                const data = await response.json()
                rows.push(...data.sessions)
            }
            return rows
        },

        /**
         * Re-read the subagent rows a `subagents_changed` frame announces
         * (design 2026-11-28-statistics-refresh-traffic §4.5.1). Only the ids
         * with a row in the store are read (`_readSubagentRow`: coalesced per
         * id, at most SUBAGENT_ROW_READS_MAX in flight). Every id is remembered
         * for SUBAGENT_CHANGE_MEMORY_MS: a row that enters the store in that
         * time is read once more (`_noteSessionEntered`).
         * @param {string[]} ids
         * @returns {Promise<void>} settles when the reads it started settle (never rejects).
         */
        refreshSubagentRows(ids) {
            const now = performance.now()
            // Oldest first (re-announced ids move to the end): stop at the first fresh one.
            for (const [id, at] of subagentChangeTimes) {
                if (now - at < SUBAGENT_CHANGE_MEMORY_MS) break
                subagentChangeTimes.delete(id)
            }
            const reads = []
            for (const id of new Set(ids)) {
                subagentChangeTimes.delete(id)
                subagentChangeTimes.set(id, now)
                if (this.sessions[id]) reads.push(this._readSubagentRow(id))
            }
            return Promise.all(reads).then(() => {})
        },

        /**
         * Called by `updateSession` when it creates a row, after its patch. A row
         * announced by `subagents_changed` within SUBAGENT_CHANGE_MEMORY_MS (a
         * read in flight was built before the change) is read once more, through
         * the per-id read: `refreshSubagentRows` would remember the id again.
         * @param {string} sessionId
         */
        _noteSessionEntered(sessionId) {
            const at = subagentChangeTimes.get(sessionId)
            if (at === undefined) return
            subagentChangeTimes.delete(sessionId)
            if (performance.now() - at < SUBAGENT_CHANGE_MEMORY_MS) this._readSubagentRow(sessionId)
        },

        /**
         * Read one subagent row (`refreshSessionRecord`) with the house
         * coalescing rule (`createStatisticsRefresh`): one read in flight per
         * id, one trailing read when a request lands during it. A request that
         * lands while the read still waits for a slot (its GET has not started)
         * arms no trailing read: the queued GET will see the change. The
         * coalescer of an id is dropped once no caller waits on it.
         * @param {string} sessionId
         * @returns {Promise<void>} never rejects (`refreshSessionRecord` catches).
         */
        _readSubagentRow(sessionId) {
            let entry = subagentRowReads.coalescers.get(sessionId)
            if (!entry) {
                entry = { waiting: 0, queued: false, promise: null }
                entry.refresh = createStatisticsRefresh(async () => {
                    entry.queued = true
                    const ok = await this._limitSubagentRowRead(() => {
                        // The GET starts now (synchronously, in `refreshSessionRecord`).
                        entry.queued = false
                        delete this.localState.staleSubagentRows[sessionId]
                        return this.refreshSessionRecord(sessionId)
                    })
                    if (!ok && this.sessions[sessionId]) this.localState.staleSubagentRows[sessionId] = true
                })
                subagentRowReads.coalescers.set(sessionId, entry)
            }
            if (!entry.queued) entry.promise = entry.refresh()
            entry.waiting++
            return entry.promise.finally(() => {
                if (--entry.waiting === 0 && subagentRowReads.coalescers.get(sessionId) === entry) {
                    subagentRowReads.coalescers.delete(sessionId)
                }
            })
        },

        /**
         * Run `read` when one of the SUBAGENT_ROW_READS_MAX slots is free. A
         * finished read hands its slot to the oldest waiting read directly, so
         * no new read can take it in between.
         * @param {() => Promise<*>} read
         */
        async _limitSubagentRowRead(read) {
            if (subagentRowReads.active < SUBAGENT_ROW_READS_MAX) subagentRowReads.active++
            else await new Promise(resolve => subagentRowReads.queue.push(resolve))
            try {
                return await read()
            } finally {
                const next = subagentRowReads.queue.shift()
                if (next) next()
                else subagentRowReads.active--
            }
        },

        /**
         * After a reconnect (or a `resync_required` that keeps the page open),
         * repair the subagent rows without loaded items: the reconnect sweep
         * re-reads only the rows with loaded items (design §4.5.2). A row whose
         * root (`parent_session_id`) is in `agentLoaded` is read now
         * (`refreshSubagentRows`); the others are marked in
         * `localState.staleSubagentRows`, read later by
         * `readStaleSubagentRowsOfRoot` or `readStaleSubagentRow`.
         * @returns {Promise<void>} settles when the reads it started settle.
         */
        markSubagentRowsAfterReconnect(failedIds = []) {
            const failed = new Set(failedIds)
            const stale = this.localState.staleSubagentRows
            const reads = []
            for (const [id, session] of Object.entries(this.sessions)) {
                const rootId = session?.parent_session_id
                if (!rootId) continue
                if (failed.has(rootId) || failed.has(id)) {
                    stale[id] = true
                    continue
                }
                if (this.localState.sessions[id]?.itemsFetched) continue
                if (this.localState.agentLoaded[rootId]) {
                    reads.push(id)
                    delete stale[id]
                } else {
                    stale[id] = true
                }
            }
            return reads.length ? this.refreshSubagentRows(reads) : Promise.resolve()
        },

        /**
         * Read again, in one request, the root rows whose last REST read started
         * before `since` (`utils/rootRowsReread.js`): after a reconnect or a kept
         * `resync_required`, the rows the reconciliation did not read (no loaded
         * items, project `mtime` unchanged) missed every frame of the outage.
         * @param {number} since - `performance.now()` of the reconnect.
         * @returns {Promise<string[]>} the ids whose read failed (never rejects).
         */
        rereadRootRowsReadBefore(since) {
            return rereadRootRows({
                sessions: this.sessions, since, apiFetch,
                merge: (row, requestStartedAt) => this.updateSessionFromServer(row, { requestStartedAt }),
            })
        },

        /**
         * Read once the rows of `rootId`'s subagents marked by
         * `markSubagentRowsAfterReconnect`, then clear their marks. Called when
         * the root enters `agentLoaded` (`fetchSubagentsState`).
         * @param {string} rootId
         * @returns {Promise<void>}
         */
        readStaleSubagentRowsOfRoot(rootId) {
            const stale = this.localState.staleSubagentRows
            const reads = []
            for (const id of Object.keys(stale)) {
                if (this.sessions[id]?.parent_session_id !== rootId) continue
                delete stale[id]
                reads.push(this._readSubagentRow(id))
            }
            return Promise.all(reads).then(() => {})
        },

        /**
         * Read once a subagent row marked by `markSubagentRowsAfterReconnect`,
         * then clear its mark. Called when its subagent tab opens.
         * @param {string} sessionId
         * @returns {Promise<void>}
         */
        readStaleSubagentRow(sessionId) {
            const stale = this.localState.staleSubagentRows
            if (!stale[sessionId]) return Promise.resolve()
            delete stale[sessionId]
            return this._readSubagentRow(sessionId)
        },

        /**
         * Freeze the projects' and sessions' current mtimes as the comparison
         * point of the next reconciliation (utils/syncBaseline.js). Called when
         * the WebSocket closes, BEFORE any frame of the reopened socket can
         * refresh those mtimes. No-op while a baseline is already pending.
         */
        captureSyncBaseline() {
            syncBaseline.capture({ projects: this.projects, sessions: this.sessions })
        },

        /** Drop the pending baseline once the reconciliation has settled. */
        clearSyncBaseline() {
            syncBaseline.clear()
        },

        /**
         * Merge freshly-fetched metadata into the items array without touching
         * loaded content. Fills bare placeholders (no display_level, no content)
         * so they become visible to the scroller's gap-fill; items that already
         * have metadata or content are left alone (live updates keep them fresher
         * than this snapshot). Like initSessionItemsFromMetadata, a line number the
         * metadata leaves out is a DEBUG_ONLY line: its bare placeholder gets a stub,
         * otherwise it would stay bare and every coverage check would refetch.
         * @param {string} sessionId
         * @param {Array} metadata - Same shape as initSessionItemsFromMetadata's input
         * @param {Object} [options]
         * @param {number} [options.lastLine=0] - The session's last line when the metadata was requested
         */
        mergeSessionItemsMetadata(sessionId, metadata, { lastLine = 0 } = {}) {
            const targetArray = this.sessionItems[sessionId]
            if (!targetArray) return

            let changed = false
            const fill = (lineNum, item) => {
                while (targetArray.length < lineNum) {
                    targetArray.push({ line_num: targetArray.length + 1 })
                }
                const existing = targetArray[lineNum - 1]
                if (existing.display_level != null || hasContent(existing)) return
                targetArray[lineNum - 1] = item
                changed = true
            }
            let next = 1
            for (const m of metadata) {
                for (; next < m.line_num; next++) fill(next, debugOnlyStub(next))
                fill(m.line_num, metadataItem(m))
                next = m.line_num + 1
            }
            for (; next <= lastLine; next++) fill(next, debugOnlyStub(next))
            if (changed) {
                this.recomputeVisualItems(sessionId)
            }
        },

        // Unload actions (for reconciliation failures or cache cleanup)

        /**
         * Unload a session's items data.
         * Resets itemsFetched to false and clears the items array.
         * Does NOT remove the session itself from the store.
         * @param {string} sessionId
         */
        unloadSession(sessionId) {
            this.clearSessionEventHistory?.(sessionId)
            // Read before the cleanup: an agent's own run state outlives its unload.
            const ownRun = this.localState.agentRunStates[sessionId]
            if (this.localState.sessions[sessionId]) {
                this.localState.sessions[sessionId].itemsFetched = false
                this.localState.sessions[sessionId].itemsLoading = false
            }
            delete this.sessionItems[sessionId]
            debugAppendSafeSessions.delete(sessionId)
            visualItemsViews.clearStale(sessionId)
            delete this.localState.sessionEventSegments?.[sessionId]
            delete this.localState.sessionEventRetired?.[sessionId]
            delete this.localState.sessionExpandedGroups[sessionId]
            delete this.localState.sessionDebugOverride[sessionId]
            delete this.localState.sessionInternalExpandedGroups[sessionId]
            delete this.localState.sessionVisualItems[sessionId]
            delete this.localState.visualItemCache[sessionId]
            delete this.localState.workingToolVisibility?.[sessionId]
            delete this.localState.workingTools?.[sessionId]
            delete this.localState.optimisticMessages[sessionId]
            delete this.localState.midTurnMessages?.[sessionId]
            delete this.localState.sendAnchors?.[sessionId]
            clearTimeout(midTurnOrphanTimers.get(sessionId))
            midTurnOrphanTimers.delete(sessionId)
            this.clearAgentLinks(sessionId)
            delete this.localState.workflowLinks[sessionId]
            delete this.localState.toolStates[sessionId]
            delete this.localState.liveItems[sessionId]
            delete this.localState.openDetails[sessionId]
            // Remove synthetic process state if this is a subagent
            if (this.processStates[sessionId]?.synthetic) {
                delete this.processStates[sessionId]
            }
            // Remove synthetic process states for all subagents of this session
            for (const [id, ps] of Object.entries(this.processStates)) {
                if (ps.synthetic && this.sessions[id]?.parent_session_id === sessionId) {
                    delete this.processStates[id]
                }
            }
            // Run states and interactions live as long as their root. The loop
            // above only reaches agents whose session row is loaded.
            for (const agentId of dropRootAgentState(this.localState, sessionId)) {
                this.removeSyntheticProcessState(agentId)
            }
            if (ownRun && ownRun.rootSessionId !== sessionId) {
                // An unloaded agent keeps its robot and Stop button.
                this.applyAgentRunState(sessionId)
                // ``clearAgentLinks`` dropped the links this agent owns (its nested
                // spawns); only the root snapshot brings them back.
                const root = ownRun.rootSessionId
                const projectId = this.sessions[root]?.project_id
                if (projectId && this.localState.sessions[root]?.itemsFetched) {
                    this.fetchSubagentsState(projectId, root)
                }
            }
        },

        /**
         * Unload a project's sessions data.
         * Resets sessionsFetched to false, clears all sessions of this project,
         * and unloads all their items.
         * Does NOT remove the project itself from the store.
         * @param {string} projectId
         */
        unloadProject(projectId) {
            // First, unload all sessions of this project. Roots go first: an
            // agent unloaded after its root finds no run state and no loaded
            // root, so it re-fetches no ``/subagents/`` snapshot (see unloadSession).
            const sessionsToUnload = Object.values(this.sessions)
                .filter(s => s.project_id === projectId)
                .sort((a, b) => !!a.parent_session_id - !!b.parent_session_id)
                .map(s => s.id)

            for (const sessionId of sessionsToUnload) {
                this.unloadSession(sessionId)
                delete this.sessions[sessionId]
            }

            // Then reset the project's fetch state
            if (this.localState.projects[projectId]) {
                this.localState.projects[projectId].sessionsFetched = false
            }
        },

        // Visual items computation

        /**
         * Recompute visual items for a session based on current mode and expanded groups.
         * Should be called after:
         * - sessionItems changes (metadata loaded, content loaded, new item via WebSocket)
         * - Display mode changes
         * - Group is toggled
         *
         * @param {string} sessionId
         */
        recomputeVisualItems(sessionId) {
            // A session a chat view showed, and that none shows now (or the page is hidden),
            // waits: the view recomputes it when it shows again (registerVisualItemsView).
            // The rows wait, not always the event projection: a segment takes its state from
            // the previous projection (same key, a shared line, or whether one ran at all),
            // so a skipped projection could change a later one, and what a toggle or a
            // retired stream reads. Only a projection that keeps no state (no event, segment
            // or transfer: it returns at once) is skipped with the rows.
            const events = this.localState.sessionEventHistory?.[sessionId]?.snapshot?.events || []
            const deferred = visualItemsViews.defers(sessionId) && !!this.localState.sessionVisualItems[sessionId]
            if (deferred && !events.length && !this.localState.sessionEventSegments?.[sessionId]?.length
                && !this.localState.sessionEventRetired?.[sessionId]?.length) {
                visualItemsViews.markStale(sessionId)
                return
            }
            visualItemsViews.clearStale(sessionId)
            // Get effective display mode from settings store, unless this session
            // or one of its ancestors has the dev-mode debug override forced
            // (header toggle), which wins.
            const settingsStore = useSettingsStore()
            const mode = isDebugForced(this.localState, this.sessions, sessionId)
                ? DISPLAY_MODE.DEBUG
                : settingsStore.getDisplayMode
            // Read the raw array: this action tracks nothing, and every property read
            // through the reactive proxy costs a Vue trap (about 6x slower on a session
            // with tens of thousands of items). The only write here is the lazy
            // _parsedContent cache, filled without a trigger: the content change that
            // made it stale already triggered (and cleared it) through the proxy.
            const sourceItems = toRaw(this.sessionItems[sessionId]) || []
            // Outside the debug view, leave out the untimed DEBUG_ONLY lines (the metadata
            // stubs, most of a big session): such a line never becomes a row, never counts
            // in a block or a group, and never bounds an event (see placeSessionEvents), so
            // the result is the same for a fraction of the work. Timed ones stay: their
            // time can still place an event. So do the 9 lines after a compact_summary,
            // the window orderCompactItems counts in, one more per user message in it
            // (each move of a /compact command shifts the summary, and its window, by one).
            let items = sourceItems
            if (mode !== DISPLAY_MODE.DEBUG) {
                items = []
                let compactWindowEnd = -1
                for (let i = 0; i < sourceItems.length; i++) {
                    const item = sourceItems[i]
                    // Level first: most lines are DEBUG_ONLY, and one is never a compact_summary
                    // nor a user_message (the backend makes those ALWAYS), so only the others
                    // can move the window.
                    if (item.display_level !== DISPLAY_LEVEL.DEBUG_ONLY) {
                        if (item.kind === 'compact_summary') compactWindowEnd = i + 9
                        else if (item.kind === 'user_message' && i <= compactWindowEnd) compactWindowEnd++
                        items.push(item)
                    } else if (item.timestamp != null || i <= compactWindowEnd) items.push(item)
                }
            }
            const failedSends = this.localState.failedSends[sessionId]
            const hasFailedSends = !!failedSends && Object.keys(failedSends).length > 0
            const midTurnItems = this.localState.midTurnMessages?.[sessionId]
            if (!sourceItems.length && !events.length && !this.localState.optimisticMessages[sessionId] && !hasFailedSends
                && !midTurnItems?.length) {
                if (!this.localState.sessionVisualItems[sessionId] || this.localState.sessionVisualItems[sessionId].length) {
                    this.localState.sessionVisualItems[sessionId] = []
                }
                if (!this.localState.visualItemCache[sessionId] || this.localState.visualItemCache[sessionId].size) {
                    this.localState.visualItemCache[sessionId] = new Map()
                }
                debugAppendSafeSessions.delete(sessionId)
                // No row at all: a send anchor has lost its row (spec §B3).
                if (this.localState.sendAnchors?.[sessionId]) delete this.localState.sendAnchors[sessionId]
                return
            }

            const expandedGroups = this.localState.sessionExpandedGroups[sessionId] || []

            // Detect assistant_turn (used by computeVisualItems for conversation mode
            // filtering, and for the synthetic working assistant message)
            const processState = this.processStates[sessionId]
            const isAssistantTurn = processState?.state === PROCESS_STATE.ASSISTANT_TURN

            let allItems = items || []
            // Append failed-send bubbles (messaging pattern: undeliverable
            // messages stay in the flow, marked failed), oldest first,
            // before the current optimistic message. Items materialize
            // lazily: at boot, hydration may register entries before the
            // session (hence its provider-shaped content) is known.
            if (hasFailedSends) {
                const failedItems = Object.values(failedSends)
                    .sort((a, b) => a.sentAt - b.sentAt)
                    .map(failedSend => failedSend.item
                        || (failedSend.item = this._materializeFailedSendItem(failedSend)))
                    .filter(Boolean)
                allItems = [...allItems, ...failedItems]
            }
            // Append optimistic message if one exists for this session
            const optimistic = this.localState.optimisticMessages[sessionId]
            if (optimistic) {
                allItems = [...allItems, optimistic]
            }

            // Append a synthetic "starting" assistant message when in starting state.
            // Same structure as the working message but with a simpler content.
            const isStarting = processState?.state === PROCESS_STATE.STARTING
            let startingMessage = null
            if (isStarting) {
                const { lineNum, kind: syntheticKind } = SYNTHETIC_ITEM.STARTING_ASSISTANT_MESSAGE
                startingMessage = {
                    line_num: lineNum,
                    content: null,
                    kind: 'assistant_message',
                    syntheticKind,
                    display_level: DISPLAY_LEVEL.ALWAYS,
                    group_head: null,
                    group_tail: null,
                }
                setParsedContent(startingMessage, {
                    type: 'assistant',
                    syntheticKind,
                    message: { role: 'assistant', content: [] },
                })
                allItems = allItems === items ? [...items, startingMessage] : [...allItems, startingMessage]
            }

            // Inject streaming blocks as synthetic items (one per active block).
            // Streaming blocks appear BEFORE the working message in the list.
            const streaming = this.localState.streamingBlocks[sessionId]
            const streamingByLine = streaming?.blocks.length ? new Map() : null
            let hasActiveTextStreaming = false
            if (streamingByLine) {
                const { baseLineNum, kind: streamingSyntheticKind } = SYNTHETIC_ITEM.STREAMING_BLOCK
                // Last displayable item before streaming (used for group inheritance
                // decisions on streaming thinking blocks). Scans backward past
                // DEBUG_ONLY items and items whose metadata isn't computed yet,
                // so we anchor on the last item the user actually sees.
                let lastRealItem = null
                for (let i = items.length - 1; i >= 0; i--) {
                    const dl = items[i].display_level
                    if (dl === DISPLAY_LEVEL.ALWAYS || dl === DISPLAY_LEVEL.COLLAPSIBLE) {
                        lastRealItem = items[i]
                        break
                    }
                }
                for (const block of streaming.blocks) {
                    if (!block.stopped && block.blockType === 'text') hasActiveTextStreaming = true
                    const lineNum = baseLineNum - block.blockIndex
                    const displayText = isBufferActive(sessionId, streaming.messageId, block.blockIndex, block.publicationIdentity)
                        ? block.displayedText : block.text
                    const contentBlock = block.blockType === 'thinking'
                        ? { type: 'thinking', thinking: displayText, streaming: !block.stopped }
                        : { type: 'text', text: displayText }
                    const meta = getStreamingItemMetadata(block, lastRealItem, lineNum)
                    const streamItem = {
                        line_num: lineNum,
                        content: null,
                        kind: 'assistant_message',
                        syntheticKind: streamingSyntheticKind,
                        display_level: meta.display_level,
                        group_head: meta.group_head,
                        group_tail: meta.group_tail,
                    }
                    setParsedContent(streamItem, {
                        type: 'assistant',
                        syntheticKind: streamingSyntheticKind,
                        message: { role: 'assistant', content: [contentBlock] },
                    })
                    streamingByLine.set(lineNum, block)
                    allItems = allItems === items ? [...items, streamItem] : [...allItems, streamItem]
                }
            }

            // Append the mid-turn bubbles, in send order: after the streaming blocks
            // (the rest of the step in progress goes above them, where the agent
            // writes the real line) and before the working message, which stays last.
            if (midTurnItems?.length) {
                allItems = [...allItems, ...midTurnItems]
            }

            // Get detailed blocks for conversation mode (per-block detail toggle).
            // Computed early because the working-message gating below needs to know
            // whether streaming text is actually visible (it's hidden in conversation
            // mode unless the current block is in detailed mode).
            const detailedBlocksArray = this.localState.sessionDetailedBlocks[sessionId] || []
            const detailedBlocks = new Set(detailedBlocksArray)

            // In conversation mode, streaming items are hidden unless the current
            // block (= the latest user_message) is in detailed mode. When streaming
            // is hidden, we keep the working-message visible so the user has a
            // status indicator instead of a blank screen.
            let isCurrentBlockDetailed = false
            if (mode === DISPLAY_MODE.CONVERSATION && detailedBlocks.size > 0) {
                for (let i = items.length - 1; i >= 0; i--) {
                    if (items[i].kind === 'user_message') {
                        isCurrentBlockDetailed = detailedBlocks.has(items[i].line_num)
                        break
                    }
                }
            }
            const streamingTextWillBeVisible = hasActiveTextStreaming && (
                mode !== DISPLAY_MODE.CONVERSATION || isCurrentBlockDetailed
            )

            // Append a synthetic "working" assistant message when in assistant_turn.
            // Hidden when streaming text is actually visible to the user (which
            // depends on mode and detailed-block state).
            // Injected into allItems so computeVisualItems handles it like any other item.
            // computeVisualItems knows to always let synthetic items (line_num < 0) through,
            // even in conversation mode which normally filters assistant messages.
            let workingMessage = null
            if (isAssistantTurn && !streamingTextWillBeVisible) {
                const { lineNum, kind: syntheticKind } = SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE

                workingMessage = {
                    line_num: lineNum,
                    content: null,
                    kind: 'assistant_message',
                    syntheticKind,
                    display_level: DISPLAY_LEVEL.ALWAYS,
                    group_head: null,
                    group_tail: null,
                }
                setParsedContent(workingMessage, {
                    type: 'assistant',
                    syntheticKind,
                    label: isLaunchedEphemeral(this.sessions[sessionId]) ? null : processState?.label || null,
                    labelUiMessage: isLaunchedEphemeral(this.sessions[sessionId]) ? null : processState?.label_ui_message || null,
                    // No tools here: WorkingAssistantMessage reads its copy (workingTools), so a
                    // process_tools message needs no rebuild (see writeWorkingTools below).
                    message: {
                        role: 'assistant',
                        content: []
                    }
                })
                allItems = allItems === items ? [...items, workingMessage] : [...allItems, workingMessage]
            }

            const ephemeralSession = this.sessions[sessionId]
            if (isLaunchedEphemeral(ephemeralSession) && ephemeralSession.ephemeralResult?.text) {
                const { lineNum, kind: syntheticKind } = SYNTHETIC_ITEM.EPHEMERAL_RESULT
                const resultItem = { line_num: lineNum, content: null, kind: 'assistant_message', syntheticKind, timestamp: ephemeralSession.ephemeralResult.finished_at,
                    display_level: DISPLAY_LEVEL.ALWAYS, group_head: null, group_tail: null }
                setParsedContent(resultItem, {
                    ...getProviderHelpers(ephemeralSession.provider).buildEphemeralResultContent(ephemeralSession.ephemeralResult.text),
                    timestamp: ephemeralSession.ephemeralResult.finished_at,
                })
                allItems = [...allItems, resultItem]
            }
            const placementItems = orderCompactItems(allItems, this.sessions[sessionId]?.compacted)
            const eventBoundaries = placeSessionEvents(placementItems, events)
            // Whether a later append of DEBUG_ONLY lines alone may skip its recompute (see
            // addSessionItems). Outside the debug view such lines only add times, and a time
            // appended after every real line moves no event when each one is already bound
            // to a real line and a timed real line anchors the placement. (The events later than
            // every real line bind to the first synthetic row, or to none: the line check
            // leaves both cases unsafe, as such a time can bind them to the new line.)
            const lastBoundaryLine = eventBoundaries.at(-1)?.beforeLine
            if (mode !== DISPLAY_MODE.DEBUG && (!events.length || (typeof lastBoundaryLine === 'number' && lastBoundaryLine > 0
                && placementItems.some(item => item.line_num > 0 && normalizeChatTimestamp(item.timestamp) !== null)))) {
                debugAppendSafeSessions.add(sessionId)
            } else {
                debugAppendSafeSessions.delete(sessionId)
            }
            const projection = projectEventSegments({ items: allItems, boundaries: eventBoundaries,
                previous: this.localState.sessionEventSegments?.[sessionId] || [], expandedGroups,
                internalExpandedGroups: this.localState.sessionInternalExpandedGroups?.[sessionId] || {},
                retired: this.localState.sessionEventRetired?.[sessionId] || [] })
            if (projection.segments.length || this.localState.sessionEventSegments?.[sessionId]) {
                this.localState.sessionEventSegments[sessionId] = projection.segments
            }
            if (this.localState.sessionEventRetired?.[sessionId]) this.localState.sessionEventRetired[sessionId] = projection.retiredRemaining
            for (const { lineNum, startIndex } of projection.internalTransfers) {
                const groups = (this.localState.sessionInternalExpandedGroups[sessionId] ||= {})[lineNum] ||= []
                if (!groups.includes(startIndex)) groups.push(startIndex)
            }
            // Deferred: the segment state above is up to date, the rows wait for a view.
            if (deferred) {
                visualItemsViews.markStale(sessionId)
                return
            }
            if (workingMessage) {
                const status = getParsedContent(workingMessage)
                // The stabilizer skips parsed content. Include every mutable status field.
                workingMessage.workingStatusKey = JSON.stringify([status.label, status.labelUiMessage])
                // The line's tools live outside the row (process_tools needs no rebuild): bring
                // its copy up to date, and publish what tells whether a tool's card shows, for
                // this rebuild's items, mode and groups.
                writeWorkingTools(this.localState, sessionId, processState, this.sessions[sessionId])
                ;(this.localState.workingToolVisibility ??= {})[sessionId] = createToolVisibilityProbe(projection.items,
                    mode, projection.expandedHeads, isCurrentBlockDetailed)
            } else {
                // No working line: release the probe (it holds the items) and the tools copy.
                if (this.localState.workingToolVisibility?.[sessionId]) delete this.localState.workingToolVisibility[sessionId]
                if (this.localState.workingTools?.[sessionId]) delete this.localState.workingTools[sessionId]
            }
            let visualItems = computeVisualItems(projection.items, mode, projection.expandedHeads, isAssistantTurn, detailedBlocks)

            visualItems = orderCompactItems(visualItems, this.sessions[sessionId]?.compacted)

            // Propagate syntheticKind to visual items for synthetic messages.
            // computeVisualItems doesn't know about syntheticKind, so we add it here.
            for (let i = visualItems.length - 1; i >= 0; i--) {
                const vi = visualItems[i]
                if (vi.lineNum === SYNTHETIC_ITEM.EPHEMERAL_RESULT.lineNum) {
                    vi.syntheticKind = SYNTHETIC_ITEM.EPHEMERAL_RESULT.kind
                } else if (vi.lineNum <= SYNTHETIC_ITEM.FAILED_USER_MESSAGE.baseLineNum) {
                    vi.syntheticKind = SYNTHETIC_ITEM.FAILED_USER_MESSAGE.kind
                } else if (vi.lineNum === SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum && optimistic) {
                    vi.syntheticKind = optimistic.syntheticKind
                } else if (vi.lineNum <= SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE.baseLineNum
                    && vi.lineNum > SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE.baseLineNum - SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE.span) {
                    vi.syntheticKind = SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE.kind
                } else if (vi.lineNum === SYNTHETIC_ITEM.STARTING_ASSISTANT_MESSAGE.lineNum && startingMessage) {
                    vi.syntheticKind = startingMessage.syntheticKind
                } else if (vi.lineNum === SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE.lineNum && workingMessage) {
                    vi.syntheticKind = workingMessage.syntheticKind
                    // Carry the status signature onto the visual item so the
                    // stabilizer detects label changes (see above).
                    vi.workingStatusKey = workingMessage.workingStatusKey
                } else if (streamingByLine?.has(vi.lineNum)) {
                    const block = streamingByLine.get(vi.lineNum)
                    vi.syntheticKind = SYNTHETIC_ITEM.STREAMING_BLOCK.kind
                    vi.publicationIdentity = block.publicationIdentity
                    vi.streamBlockType = block.blockType
                }
                // Synthetic items are always at the end, stop as soon as we hit a real item
                if (vi.lineNum >= 0) break
            }

            const turn = markMessageBlocks(visualItems, { dockedActivity: settingsStore.isAnchorSentMessageEnabled })
            const lastTextRow = visualItems[turn.lastText]

            // While the agent works, the block-end is a live placeholder with no
            // time: the last real message of the block shows its own instead.
            if (settingsStore.areMessageTimestampsShown) markLiveTimestampAnchor(visualItems)

            // Insert per-block day separators (on calendar-day changes, only at
            // inter-block boundaries) when the message-timestamps setting is on.
            // Runs after the block flags are set (it relies on isBlockEnd) and
            // before stabilization so separators get stable references too.
            let renderItems = mergeSessionEventRows({ sourceItems: placementItems, messageRows: visualItems, boundaries: eventBoundaries })
            if (settingsStore.areMessageTimestampsShown) {
                renderItems = events.length ? insertEventDaySeparators(renderItems) : insertDaySeparators(renderItems)
            }

            // Static status line at the very bottom of a USER_TURN session: a
            // background shell the agent left running and/or
            // active crons. The turn is over, so no robot, no animation — just
            // what still runs. Appended last, after the flags and separators
            // (see makeBackgroundWorkStatusItem). Kept in sync by setProcessState,
            // setActiveProcesses and the process_background_work handler, which
            // recompute when backgroundWorkStatusKey changes. A deferred session builds
            // it at its catch-up time (its times can differ from an always-shown list's).
            const statusItem = isLaunchedEphemeral(this.sessions[sessionId])
                ? null
                : makeBackgroundWorkStatusItem(
                    buildBackgroundWorkStatusLines(processState, Date.now() / 1000),
                    renderItems[renderItems.length - 1] || null,
                )
            if (statusItem) renderItems = [...renderItems, statusItem]

            // Stabilize visual item references: reuse cached objects when properties
            // haven't changed, so Vue sees the same reference and skips re-render.
            // Compare on the raw cache (a proxy read per key of every row is most of a
            // recompute's cost), but write a cached row's parsed content through its
            // reactive proxy: a rendered row (a streaming block) re-renders on it.
            const cacheProxy = this.localState.visualItemCache[sessionId]
            const cache = toRaw(cacheProxy) || new Map()
            const newCache = new Map()

            const previousItems = toRaw(this.localState.sessionVisualItems[sessionId])
            const previousTurn = visualTurnIndex.get(previousItems)
            let block = previousTurn?.userLine === turn.userLine ? previousTurn?.block : null
            const stableItems = renderItems.map((vi, index) => {
                // Events and day separators can shift the text in the published list.
                if (vi === lastTextRow) turn.lastText = index
                // In the known block, the positional lookup also supplies the cached row.
                const previous = block && index >= block.boundary && index <= block.last ? previousItems[index] : null
                const cached = previous && previous.lineNum === vi.lineNum ? previous : cache.get(vi.lineNum)
                // Reuse equal projected control maps; source hydration can recreate their envelopes.
                for (const key of ['segmentRange', 'prefixSegmentRange', 'suffixSegmentRange', 'eventInternalControls']) {
                    if (cached?.[key] && vi[key] && jsonValuesEqual(cached[key], vi[key])) vi[key] = cached[key]
                }
                const reused = visualItemEqual(cached, vi)
                if (previous && (previous !== cached || !reused)) {
                    // A confirmed text may replace the stream at the same endpoint.
                    // Only a tool before that text can change where its block starts.
                    const sameEnd = index === block.last && vi === lastTextRow && !!previous.hasToolPrefix === !!vi.hasToolPrefix
                    if (!sameEnd && (previous !== cached || !sameTextBlockRole(previous, vi))) block = null
                }
                if (reused) {
                    // Properties identical — reuse old reference.
                    // Forward the parsed content from the new computation to the
                    // cached object in case items were re-parsed (e.g. content loaded).
                    // The working row's status key already covers its visible content.
                    const unchangedWorking = vi.syntheticKind === SYNTHETIC_ITEM.WORKING_ASSISTANT_MESSAGE.kind
                        && getParsedContent(cached) !== null
                    if (!unchangedWorking) {
                        const parsed = getParsedContent(vi)
                        if (parsed !== null && getParsedContent(cached) !== parsed) {
                            if (block && previous && !sameTextBlockRole(cached, vi)) block = null
                            setParsedContent(cacheProxy.get(vi.lineNum), parsed)
                        }
                    }
                    newCache.set(vi.lineNum, cached)
                    return cached
                }
                // Changed or new item — use the new object.
                // Forward parsed content so it's available on the visual item.
                const parsed = getParsedContent(vi)
                if (parsed !== null) setParsedContent(vi, parsed)
                newCache.set(vi.lineNum, vi)
                return vi
            })

            this.localState.visualItemCache[sessionId] = newCache
            // A later text can extend this block. Resolve the new suffix only on demand.
            if (block && block.last <= turn.lastText) turn.block = block
            // A hydrated content row can become a tool boundary while keeping its reference.
            if (!previousItems || previousItems.length !== stableItems.length || (previousTurn?.block && !turn.block)
                || (previousTurn && previousTurn.lastText !== turn.lastText)
                || stableItems.some((item, index) => item !== previousItems[index])) {
                visualTurnIndex.set(stableItems, turn)
                this.localState.sessionVisualItems[sessionId] = stableItems
            } else {
                visualTurnIndex.set(previousItems, turn)
            }
            // Safety net: a send anchor whose row disappeared with no replacement
            // ends, whatever removed the row (spec §B3). The actions that replace
            // a row carry the anchor over before they recompute.
            const anchor = this.localState.sendAnchors?.[sessionId]
            if (anchor && !newCache.has(anchor.rowLineNum)) delete this.localState.sendAnchors[sessionId]
        },

        /**
         * Recompute visual items for ALL sessions.
         * Called when display mode changes (affects all sessions).
         */
        refreshLocalizedSyntheticContent() {
            for (const [sessionId, session] of Object.entries(this.sessions)) {
                const prompt = session.ephemeralPrompt
                const item = this.localState.optimisticMessages[sessionId]
                if (!isLaunchedEphemeral(session) || !prompt || !item) continue
                setParsedContent(item, getProviderHelpers(session.provider).buildEphemeralUserMessageContent(
                    prompt.text, prompt.attachments, session.ephemeralStartedAt,
                ))
            }
        },

        recomputeAllVisualItems() {
            for (const sessionId of new Set([...Object.keys(this.sessionItems), ...Object.keys(this.localState.sessionEventHistory || {}), ...Object.keys(this.localState.optimisticMessages || {}),
                ...Object.keys(this.localState.midTurnMessages || {})])) {
                this.recomputeVisualItems(sessionId)
            }
        },

        /**
         * The process's tools changed (process_tools, a same-state process refresh): refresh
         * the working line's copy, where a rebuild used to refresh the working row. A deferred
         * session only goes stale, as its rebuild did: the catch-up rebuild brings the copy.
         * Two cases still rebuild, as the process_tools rebuild did: a stale session that is no
         * longer deferred (it owes that rebuild), and a rendered list without a working row yet
         * (no probe: e.g. a turn that started while the socket was down), so the row appears
         * at this message, as before.
         * @param {string} sessionId
         */
        syncWorkingTools(sessionId) {
            if (visualItemsViews.defers(sessionId) && this.localState.sessionVisualItems[sessionId]) {
                visualItemsViews.markStale(sessionId)
                return
            }
            if (visualItemsViews.isStale(sessionId)
                || (this.localState.sessionVisualItems[sessionId] && !this.localState.workingToolVisibility?.[sessionId])) {
                this.recomputeVisualItems(sessionId)
                return
            }
            writeWorkingTools(this.localState, sessionId, this.processStates[sessionId], this.sessions[sessionId])
        },

        /**
         * A chat view shows the session (on screen, KeepAlive-active): count it, so the
         * session's recomputes run again, and bring its deferred rows up to date before the
         * view reads them. `view.onDeferredRecompute()` runs after a later catch-up (the page
         * shows again).
         * @param {string} sessionId
         * @param {Object} view - The view's handle, passed again to unregisterVisualItemsView
         * @returns {boolean} true when deferred rows were recomputed
         */
        registerVisualItemsView(sessionId, view) {
            visualItemsViews.register(sessionId, view, () => this.flushShownVisualItems())
            return this.flushDeferredVisualItems(sessionId)
        },

        /**
         * The view no longer shows the session (off screen, deactivated, unmounted).
         * @param {string} sessionId
         * @param {Object} view
         */
        unregisterVisualItemsView(sessionId, view) {
            visualItemsViews.unregister(sessionId, view)
        },

        /**
         * Recompute a session whose last recompute was deferred, whether a view shows it
         * or not (a cached view about to show it again).
         * @param {string} sessionId
         * @returns {boolean} true when deferred rows were recomputed
         */
        flushDeferredVisualItems(sessionId) {
            if (!visualItemsViews.isStale(sessionId)) return false
            visualItemsViews.undeferred(sessionId, () => this.recomputeVisualItems(sessionId))
            return true
        },

        /** The page shows again: recompute the deferred sessions a view shows, and tell their views. */
        flushShownVisualItems() {
            for (const sessionId of visualItemsViews.staleShown()) {
                if (!this.flushDeferredVisualItems(sessionId)) continue
                for (const view of visualItemsViews.viewsOf(sessionId)) view.onDeferredRecompute?.()
            }
        },

        // Optimistic message actions

        /**
         * Set an optimistic user message for a session.
         * Displayed immediately in the conversation while waiting for the backend
         * to confirm with a real user_message item.
         * @param {string} sessionId
         * @param {string} text - The message text
         * @param {Object} [attachments] - Optional attachments in SDK format
         * @param {Array} [attachments.images] - Image blocks ({ type: 'image', source: {...} })
         * @param {Array} [attachments.documents] - Document blocks ({ type: 'document', source: {...} })
         * @param {Array} [composerAttachments] - Composer attachment metadata
         *   ({id, name, kind, previewUrl?}): the bubble carries their total
         *   `attachmentCount` (matching) and `attachmentItems` (names, kinds,
         *   local object URLs only — never the staging content endpoint).
         */
        setOptimisticMessage(sessionId, text, attachments, composerAttachments) {
            const { lineNum, kind: syntheticKind } = SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE
            // Store as sessionItem format (snake_case) since it's injected into
            // the items array before computeVisualItems processes it.
            const optimisticItem = {
                line_num: lineNum,
                content: null,
                kind: 'user_message',
                syntheticKind,
                _optimisticCreatedAtMs: Date.now(),
                display_level: DISPLAY_LEVEL.ALWAYS,
                group_head: null,
                group_tail: null
            }
            // The parsed-content shape is provider-specific: each renderer in
            // ``SessionItem.vue`` expects its own native JSONL layout (Claude
            // Code reads ``message.content[]``, Codex reads
            // ``payload.item.content[]``). The provider's helpers own that mapping.
            const provider = this.getSession(sessionId)?.provider
            const helpers = getProviderHelpers(provider)
            const parsed = helpers.buildOptimisticUserMessageContent(text, attachments)
            if (composerAttachments?.length) Object.assign(parsed, optimisticAttachmentFields(composerAttachments))
            setParsedContent(optimisticItem, parsed)
            this.localState.optimisticMessages[sessionId] = optimisticItem
            this.recomputeVisualItems(sessionId)
        },

        /**
         * Clear the optimistic message for a session.
         * Called when the real user_message arrives from the backend.
         * @param {string} sessionId
         */
        clearOptimisticMessage(sessionId) {
            if (this.localState.optimisticMessages[sessionId]) {
                // No line replaces the bubble: its send anchor ends.
                this._followSendAnchor(sessionId, SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum, null)
                delete this.localState.optimisticMessages[sessionId]
                this.recomputeVisualItems(sessionId)
            }
        },

        /**
         * Clear the optimistic message when an API-loaded user_message matches it.
         *
         * Live WebSocket additions can clear on any new user_message because
         * they are causally tied to fresh backend lines. API loads can include
         * older user_messages, so they use content matching to avoid dropping
         * a just-sent placeholder before its real line has been persisted.
         * @param {string} sessionId
         * @param {Array<Object>} items
         */
        clearOptimisticMessageIfMatched(sessionId, items) {
            this.resolveInflightSends(sessionId, items)
            const optimistic = this.localState.optimisticMessages[sessionId]
            if (!optimistic || !items?.length) return

            const providerHelpers = getProviderHelpers(this.getSession(sessionId)?.provider)
            const matchedItem = items.find(item => userMessageMatchesOptimistic(providerHelpers, optimistic, item))
            if (matchedItem) {
                this._followSendAnchor(sessionId, SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum, matchedItem.line_num)
                delete this.localState.optimisticMessages[sessionId]
            }
        },

        /**
         * Show a message sent while the agent works as a mid-turn bubble, at once.
         * It stays at the end of the conversation (before the working message)
         * until its real user_message line arrives (resolveMidTurnMessages) or
         * the send fails (_applySendFailure). Bubbles keep send order.
         * @param {string} sessionId
         * @param {string} requestId - The send's request id
         * @param {Object} entry - The in-flight registry entry (snapshot + sentAt),
         *   with `midTurnSendPoint` (last source line at send time)
         * @param {Object} [sdkAttachments] - { images, documents } in SDK format
         * @param {Array} [composerAttachments] - Composer attachment metadata
         *   (see setOptimisticMessage)
         * @returns {number} The bubble's synthetic line number
         */
        addMidTurnMessage(sessionId, requestId, entry, sdkAttachments, composerAttachments) {
            const lineNum = midTurnLineNum(midTurnSeq++)
            const helpers = getProviderHelpers(this.getSession(sessionId)?.provider)
            // Same parsed content and match key as the idle bubble (setOptimisticMessage).
            const parsed = helpers.buildOptimisticUserMessageContent(entry.text, sdkAttachments)
            if (composerAttachments?.length) Object.assign(parsed, optimisticAttachmentFields(composerAttachments))
            const item = {
                line_num: lineNum,
                content: null,
                kind: 'user_message',
                syntheticKind: SYNTHETIC_ITEM.MID_TURN_USER_MESSAGE.kind,
                display_level: DISPLAY_LEVEL.ALWAYS,
                group_head: null,
                group_tail: null,
                _optimisticCreatedAtMs: Date.now(),
                _midTurn: {
                    requestId,
                    sendPoint: entry.midTurnSendPoint,
                    matchKey: userMessageMatchKey(helpers, parsed),
                    text: entry.text,
                    entry,
                },
            }
            setParsedContent(item, parsed)
            const bubbles = this.localState.midTurnMessages ??= {}
            bubbles[sessionId] = [...(bubbles[sessionId] ?? []), item]
            this.recomputeVisualItems(sessionId)
            return lineNum
        },

        /**
         * Remove the mid-turn bubble of a send. Does not recompute the visual
         * items: the caller does, after any follow-up on the removed row.
         * @param {string} sessionId
         * @param {string} requestId
         * @returns {number|null} The removed bubble's line number, or null when the send has none
         */
        _removeMidTurnMessage(sessionId, requestId) {
            const bubbles = this.localState.midTurnMessages?.[sessionId]
            const removed = bubbles?.find(item => item._midTurn.requestId === requestId)
            if (!removed) return null
            const remaining = bubbles.filter(item => item !== removed)
            if (remaining.length) this.localState.midTurnMessages[sessionId] = remaining
            else delete this.localState.midTurnMessages[sessionId]
            return removed.line_num
        },

        /**
         * Remove the mid-turn bubbles whose real user_message line is in `items`
         * (live additions and API loads alike): a line after the bubble's send
         * point that matches its content (utils/midTurnBubbles.js
         * matchMidTurnBubbles). An unrelated or older line never clears a bubble.
         * Does not recompute the visual items: the caller does.
         * @param {string} sessionId
         * @param {Array<Object>} items - Real session items just added or loaded
         */
        resolveMidTurnMessages(sessionId, items) {
            if (this.localState.awaitingSendResume) return
            const bubbles = this.localState.midTurnMessages?.[sessionId]
            if (!bubbles?.length || !items?.length) return
            const helpers = getProviderHelpers(this.getSession(sessionId)?.provider)
            if (!helpers) return
            // The matcher takes the first candidate in array order: give it source order.
            const sorted = items.every((item, index) => index === 0 || items[index - 1].line_num <= item.line_num)
                ? items : [...items].sort((a, b) => a.line_num - b.line_num)
            const matches = matchMidTurnBubbles({
                bubbles: bubbles.map(item => ({ lineNum: item.line_num, sendPoint: item._midTurn.sendPoint,
                    matchKey: item._midTurn.matchKey, text: item._midTurn.text })),
                items: sorted,
                keyOf: item => userMessageMatchKey(helpers, getParsedContent(item)),
                // Same normalisation as userMessageMatchKey.
                textOf: item => helpers.extractUserMessageText(matchableUserMessage(getParsedContent(item))) ?? '',
            })
            if (!matches.length) return
            const matched = new Set(matches.map(match => match.bubbleLineNum))
            const remaining = bubbles.filter(item => !matched.has(item.line_num))
            if (remaining.length) this.localState.midTurnMessages[sessionId] = remaining
            else delete this.localState.midTurnMessages[sessionId]
            // The message is visible: its in-flight send is done. Dropped here, the key-only
            // resolveInflightSends (a merged line carries another key) and the audit can never
            // fail it later. An async-question send stays: question evidence governs it.
            for (const bubble of bubbles) {
                if (!matched.has(bubble.line_num)) continue
                const requestId = bubble._midTurn.requestId
                const entry = inflightSends.get(requestId)
                if (entry && !entry.moveSend && !retainsAsyncQuestionSend(entry)) this._dropInflightSend(requestId)
            }
            for (const { bubbleLineNum, lineNum } of matches) this._followSendAnchor(sessionId, bubbleLineNum, lineNum)
        },

        /**
         * Check the session's mid-turn bubbles once its turn has ended (USER_TURN
         * or DEAD): after MID_TURN_ORPHAN_GRACE_MS, a bubble whose real line did
         * not arrive becomes a failed bubble (_convertMidTurnOrphans). One timer
         * per session: a new turn end restarts the delay.
         * @param {string} sessionId
         */
        _scheduleMidTurnOrphanCheck(sessionId) {
            clearTimeout(midTurnOrphanTimers.get(sessionId))
            midTurnOrphanTimers.delete(sessionId)
            // No bubble now, none later: a bubble only appears during an assistant turn.
            if (!this.localState.midTurnMessages?.[sessionId]?.length) return
            midTurnOrphanTimers.set(sessionId, setTimeout(() => {
                midTurnOrphanTimers.delete(sessionId)
                this._convertMidTurnOrphans(sessionId)
            }, MID_TURN_ORPHAN_GRACE_MS))
        },

        /**
         * Turn the session's remaining mid-turn bubbles into failed bubbles with
         * the dedicated "not taken" reason, in send order (spec §A5). Each keeps
         * its send point: only a matching line after it heals the failed bubble
         * (resolveInflightSends). A new assistant turn cancels the conversion:
         * the agent may take the queued messages in it. An async-question answer
         * stays pending: question-resolution evidence governs it. A plain send
         * converts whatever its ack state (an accepted send is still converted).
         * @param {string} sessionId
         */
        _convertMidTurnOrphans(sessionId) {
            if (this.localState.awaitingSendResume) return
            if (this.processStates[sessionId]?.state === PROCESS_STATE.ASSISTANT_TURN) return
            const bubbles = this.localState.midTurnMessages?.[sessionId]
            if (!bubbles?.length) return
            for (const bubble of [...bubbles]) {
                const { requestId, sendPoint, entry } = bubble._midTurn
                if (inflightSends.get(requestId)?.moveSend) continue
                if (carriesAsyncQuestionAnswers(entry)) continue
                // Consumed first, as failInflightSend does: a late error frame, the
                // audit or failPendingSendsForSession cannot fail it a second time.
                inflightSends.delete(requestId)
                // _applySendFailure removes the bubble. The raw entry: it is persisted.
                this._applySendFailure(requestId, { ...toRaw(entry), midTurnShown: true, midTurnSendPoint: sendPoint }, {
                    code: MID_TURN_NOT_TAKEN_CODE,
                    messageKey: 'session.sendFailure.midTurnNotTaken',
                })
            }
        },

        /**
         * Move the session's send anchor from a removed row to the row that
         * replaces it (utils/sendAnchor.js followSendAnchor). An anchor on
         * another row stays; `toLineNum === null` ends the anchor. Callers
         * follow before their recompute: the recompute ends an anchor whose
         * row is missing.
         * @param {string} sessionId
         * @param {number|null} fromLineNum - The removed row's line number
         * @param {number|null} toLineNum - The line number of the row that
         *   replaces it, or null when none does
         * @param {{ preservePosition?: boolean }} [options] - Failed sends use the normal reading-position restore
         */
        _followSendAnchor(sessionId, fromLineNum, toLineNum, options) {
            const anchor = this.localState.sendAnchors?.[sessionId]
            if (!anchor) return
            const next = followSendAnchor(anchor, fromLineNum, toLineNum, options)
            if (next === anchor) return
            if (next) this.localState.sendAnchors[sessionId] = next
            else delete this.localState.sendAnchors[sessionId]
        },

        /**
         * Anchor a send of this tab on its bubble row (spec §B2). Replaces the
         * session's previous anchor: it ends at the next anchoring send.
         * @param {string} sessionId
         * @param {number} rowLineNum - The bubble's line number
         * @param {string} requestId - The send's request id
         */
        _setSendAnchor(sessionId, rowLineNum, requestId) {
            const anchors = this.localState.sendAnchors ??= {}
            anchors[sessionId] = createSendAnchor(++sendAnchorSeq, rowLineNum, requestId)
        },

        /**
         * End the session's send anchor.
         * @param {string} sessionId
         */
        endSendAnchor(sessionId) {
            delete this.localState.sendAnchors?.[sessionId]
        },

        /**
         * End every send anchor (the anchorSentMessage setting was turned off).
         */
        clearAllSendAnchors() {
            this.localState.sendAnchors = {}
        },

        // Send-failure recovery actions (see registerInflightSend for the flow)

        /** Undo an undispatched send after its atomic draft restore commits. */
        cancelStagedOutgoingSend(sessionId, requestId) {
            const entry = inflightSends.get(requestId)
            if (entry?.optimisticShown) this.clearOptimisticMessage(sessionId)
            if (entry?.midTurnShown && this._removeMidTurnMessage(sessionId, requestId) !== null) this.recomputeVisualItems(sessionId)
            if (entry?.startingSet && this.processStates[sessionId]?.state === PROCESS_STATE.STARTING) delete this.processStates[sessionId]
            inflightSends.delete(requestId) // The restore transaction already deletes its durable record.
        },

        /**
         * Snapshot an outgoing send so it can be restored if the backend
         * cannot deliver it to the agent.
         *
         * Flow: MessageInput registers the snapshot (original draft-format
         * medias) right before clearing the composer; a backend ``send_ack``
         * frame echoing the request_id confirms delivery and drops it
         * (confirmInflightSend); an ``error`` frame consumes it instead
         * (failInflightSend → failed bubble + restore); failing those, the
         * arrival of the matching real user_message resolves it silently; a
         * TTL sweep drops forgotten entries.
         * @param {string} requestId
         * @param {Object} snapshot - { sessionId, text, attachments, medias, optimisticShown, startingSet, noLineExpected }
         */
        registerInflightSend(requestId, snapshot, { prePersisted = false } = {}) {
            delete this.localState.sharedSendChecks?.[requestId]
            const now = Date.now()
            for (const [id, entry] of inflightSends) {
                if (entry.moveSend || now - entry.sentAt <= INFLIGHT_SEND_TTL_MS) continue
                const shared = this.localState.sharedSendChecks?.[id]
                if (shared) {
                    shared.expired = true
                    this.checkSharedSend(entry.sessionId, id, false)
                } else this._dropInflightSend(id)
            }
            const entry = { ...snapshot, sentAt: snapshot.sentAt || now }
            inflightSends.set(requestId, entry)
            // Write-through to IndexedDB so the snapshot survives a killed
            // or frozen tab (the audit rediscovers it at the next boot).
            if (!prePersisted) saveInflightSend(requestId, entry).catch(err =>
                console.warn('Failed to persist in-flight send snapshot:', err)
            )
        },

        /**
         * Shared post-send bookkeeping for the composer and the failed-bubble
         * Retry: snapshot the outgoing send, show the optimistic bubble, and
         * set the optimistic "starting" process state when no process runs.
         * During an assistant turn the agent takes the message at the end of
         * its current step, and its user_message line only appears then: a
         * mid-turn bubble shows it meanwhile (addMidTurnMessage), except for a
         * slash command (no matching line would replace it).
         * @param {string} sessionId
         * @param {string} projectId
         * @param {string} requestId
         * @param {Object} send - { text, attachments, medias, images, documents }:
         *   attachments = composer attachment metadata ({bucket, id, name,
         *   size, mimeType, kind}, optional local `previewUrl`) in send order:
         *   the snapshot keeps their staged refs for Retry/Edit/Dismiss (no
         *   bytes, spec 2026-10-03 §9.5); legacy medias in original draft
         *   format (legacy Retry), images/documents in SDK format (for the
         *   optimistic bubble)
         */
        registerOutgoingSend(sessionId, projectId, requestId, {
            text, attachments, medias, images, documents, prePersisted = false, ...questionSend
        }) {
            const ephemeralSend = this.promoteEphemeralSession(sessionId, { text, attachments, medias })
            const state = this.processStates[sessionId]?.state
            const optimisticShown = state !== PROCESS_STATE.ASSISTANT_TURN
            const startingSet = optimisticShown && !state
            // A mid-turn bubble records the send point: the last source line at
            // send time. Only a matching line after it replaces the bubble.
            const midTurnShown = !ephemeralSend && showsMidTurnBubble({ state, text })
            const midTurnSendPoint = midTurnShown
                ? Math.max(this.sessionItems[sessionId]?.length ?? 0, this.sessions[sessionId]?.last_line ?? 0)
                : null
            // Claude Code (SDK) folds a message accepted mid-turn into the
            // running turn. Since commit ea16c1b27 the compute turns its
            // queued_command record into a user_message line (a slash command
            // or an empty prompt stays a debug-only system line), but that line
            // only appears when the agent takes the message, at the end of its
            // current step. The flag predates that change (hybrid CLI sessions,
            // which always wrote a line, are excluded) and stays: it keeps the
            // audit from flagging these sends as undelivered, and it only
            // matters until the backend send_ack confirms them.
            const session = this.getSession(sessionId)
            const noLineExpected = ephemeralSend || session?.provider === 'claude_code'
                && !session?.hybrid
                && state === PROCESS_STATE.ASSISTANT_TURN
            // Send order kept (never re-sorted by position); no preview URL.
            const sentAttachments = snapshotAttachments(attachments || [])
            this.registerInflightSend(requestId, {
                ...questionSend,
                sessionId,
                text,
                ...(sentAttachments.length ? { attachments: sentAttachments } : {}),
                medias: medias || [],
                optimisticShown,
                startingSet,
                noLineExpected,
                midTurnShown,
                midTurnSendPoint,
                ephemeral: ephemeralSend,
            }, { prePersisted })
            // A pre-persisted (staged) record predates these fields: save it
            // again, so a failed bubble rebuilt after a reload keeps its send point.
            if (prePersisted && midTurnShown) saveInflightSend(requestId, inflightSends.get(requestId)).catch(err =>
                console.warn('Failed to persist in-flight send snapshot:', err)
            )
            const sdkAttachments = (images?.length || documents?.length)
                ? { images, documents }
                : undefined
            // The registry entry carries sentAt: a failed bubble keeps send order.
            const bubbleLineNum = midTurnShown
                ? this.addMidTurnMessage(sessionId, requestId, inflightSends.get(requestId), sdkAttachments, attachments)
                : null
            if (optimisticShown) {
                if (!ephemeralSend) this.setOptimisticMessage(sessionId, text, sdkAttachments, attachments)
                // The backend broadcasts STARTING before spawning the
                // subprocess, but the SDK connect() blocks the event loop so
                // the frame only lands seconds later — this gives immediate
                // visual feedback.
                if (startingSet) {
                    this.setProcessState(sessionId, projectId, PROCESS_STATE.STARTING)
                }
            }
            // A send of this tab that shows a bubble anchors it (spec §B2). The
            // idle bubble and the ephemeral prompt bubble share the idle line.
            if ((midTurnShown || optimisticShown) && useSettingsStore().isAnchorSentMessageEnabled) {
                this._setSendAnchor(sessionId, midTurnShown ? bubbleLineNum : SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum, requestId)
            }
        },

        /**
         * Drop in-flight snapshots whose text matches a freshly arrived
         * user_message — the send demonstrably reached the agent.
         * @param {string} sessionId
         * @param {Array<Object>} items
         */
        resolveInflightSends(sessionId, items) {
            if (this.localState.awaitingSendResume) return
            const failed = this.localState.failedSends[sessionId]
            const hasFailed = !!failed && Object.keys(failed).length > 0
            if ((!inflightSends.size && !hasFailed) || !items?.length) return
            const providerHelpers = getProviderHelpers(this.getSession(sessionId)?.provider)
            if (!providerHelpers) return
            // Match key → the user_message items that carry it.
            const keys = new Map()
            for (const item of items) {
                if (item?.kind !== 'user_message') continue
                const key = userMessageMatchKey(providerHelpers, getParsedContent(item))
                if (!key) continue
                const matching = keys.get(key)
                if (matching) matching.push(item)
                else keys.set(key, [item])
            }
            if (!keys.size) return
            // A mid-turn send resolves only with a line after its send point
            // (failedSendHealsWith): an older identical line is not the sent message.
            for (const [id, entry] of inflightSends) {
                if (entry.sessionId !== sessionId) continue
                const key = inflightSendMatchKey(entry)
                if (!key || !keys.get(key)?.some(item => failedSendHealsWith(entry, item))) continue
                if (this.localState.sharedSendChecks?.[id]) this.checkSharedSend(sessionId, id, true)
                else if (!entry.moveSend) this._dropInflightSend(id)
            }
            // A failed bubble whose message finally arrived was delivered after
            // all (audited failures are best-effort guesses) — self-heal by
            // removing it from the flow. A failed bubble from a mid-turn send only
            // heals with a line after its send point: an older identical line is
            // not the sent message (spec §A5).
            if (hasFailed) {
                for (const entry of Object.values(failed)) {
                    // Identical text or attachment counts cannot settle a specific move ticket.
                    const key = inflightSendMatchKey(entry)
                    const healing = key && keys.get(key)?.find(item => failedSendHealsWith(entry, item))
                    if (healing && !retainsAsyncQuestionSend(entry)) {
                        if (this.localState.sharedSendChecks?.[entry.requestId]) {
                            this.checkSharedSend(sessionId, entry.requestId, true)
                            continue
                        }
                        if (entry.moveSend) continue
                        // The send anchor follows its message to the real line without applying it again (spec §B3).
                        this._followSendAnchor(sessionId, entry.item?.line_num, healing.line_num, { preservePosition: false })
                        this.removeFailedSend(sessionId, entry.requestId)
                    }
                }
            }
        },

        /**
         * Consume the in-flight snapshot matching a send_message error frame
         * and turn it into a failed bubble in the conversation flow.
         * @param {string} requestId
         * @param {Object} info - { code, message } from the error frame
         * @returns {boolean} true when a snapshot was found and handled
         */

        // Turn a failed in-flight send into a "failed message" bubble shown
        // in situ in the conversation flow (messaging pattern), with
        // Retry/Edit/Delete actions. The in-memory registry entry is
        // consumed but the IndexedDB copy is UPDATED (not deleted) with the
        // failure reason, so an unhandled bubble — including its precise
        // reason — survives a page reload. The persisted copy is deleted on
        // retry/edit/delete (and on resolution).
        _applySendFailure(requestId, entry, info) {
            let { sessionId } = entry
            sessionId = this.localState.draftAliases[sessionId] || sessionId
            const session = this.sessions[sessionId]
            if (this.dropDiscardedSendFailure(requestId, entry)) return
            if (isLaunchedEphemeral(session)) sessionId = this.recoverEphemeralDraft(sessionId)
            entry.sessionId = sessionId
            // Undo what the optimistic send did to the chat: the ghost user
            // message (idle, or this send's mid-turn bubble only, both removed
            // below, once the failed row exists), and the optimistic "starting"
            // process state (only if no real broadcast replaced it in the meantime).
            if (entry.startingSet && this.processStates[sessionId]?.state === PROCESS_STATE.STARTING) {
                delete this.processStates[sessionId]
            }
            const code = info.code || 'send_failed'
            if (code !== 'send_uncertain') this.releaseAsyncQuestionSendLock(sessionId, requestId)
            else this.lockAsyncQuestionSend(sessionId, requestId, entry.asyncQuestions || entry.async_questions)
            const messageKey = info.messageKey || (!info.message ? 'session.sendFailure.notDelivered' : null)
            const messageParams = info.messageParams || {}
            const message = messageKey ? i18n.global.t(messageKey, messageParams) : info.message
            const failedAt = info.failedAt || Date.now()
            const moveSend = entry.moveSend || info.moveSend || messageKey === 'session.move.heldSnapshot'
            const failedSend = {
                requestId,
                sessionId,
                text: entry.text,
                attachments: entry.attachments || [],
                medias: entry.medias || [],
                mediasDropped: !!entry.mediasDropped,
                code,
                message,
                messageKey,
                ...(moveSend ? { moveSend: true } : {}),
                ...(entry.switchToHybrid ? { switchToHybrid: true } : {}),
                messageParams,
                ui_message: info.ui_message || info.error_ui_message || null,
                sentAt: entry.sentAt || failedAt,
                asyncQuestions: entry.async_questions || entry.asyncQuestions,
                rawText: entry.rawText,
                sourceBatches: entry.sourceBatches,
                questionDraft: entry.questionDraft,
                projectId: entry.projectId,
                // Survives the hydration paths that rebuild the bubble from the stored snapshot.
                reconciledUncertain: !!entry.reconciledUncertain,
                // A send made mid-turn: only a line after this point heals the bubble.
                midTurnSendPoint: entry.midTurnSendPoint ?? null,
            }
            failedSend.item = this._materializeFailedSendItem(failedSend)
            // No recompute runs from here to the final one: it would end the
            // send anchor before the failed row exists (recomputeVisualItems).
            // _removeMidTurnMessage does not recompute.
            const bubbleLineNum = entry.midTurnShown ? this._removeMidTurnMessage(sessionId, requestId)
                : entry.optimisticShown ? SYNTHETIC_ITEM.OPTIMISTIC_USER_MESSAGE.lineNum : null
            // The send anchor follows its own message to the failed bubble,
            // without applying it again (spec §B3). Two quick idle sends share the
            // idle line: the request id tells whose anchor it is.
            if (this.localState.sendAnchors?.[sessionId]?.requestId === requestId) {
                this._followSendAnchor(sessionId, bubbleLineNum, failedSend.item?.line_num ?? null, { preservePosition: false })
            }
            if (!this.localState.failedSends[sessionId]) {
                this.localState.failedSends[sessionId] = {}
            }
            this.localState.failedSends[sessionId][requestId] = failedSend
            // The idle bubble goes without its own recompute (clearOptimisticMessage
            // recomputes): the final recompute below drops its row.
            if (entry.optimisticShown) delete this.localState.optimisticMessages[sessionId]
            const failed = { code, message, messageKey, messageParams, ui_message: failedSend.ui_message, failedAt }
            if (this.localState.sharedSendChecks?.[requestId]) {
                // A stale copy must never recreate a record the sender just acknowledged.
                if (moveSend) updateInflightSend(requestId, { moveSend: true }).catch(err => console.warn('Failed to persist move send:', err))
            } else {
                saveInflightSend(requestId, { ...entry, ...(moveSend ? { moveSend: true } : {}), failed })
                    .catch(err => console.warn('Failed to persist send failure:', err))
            }
            this.recomputeVisualItems(sessionId)
        },

        /** Install this page's request receipts before any missed chat line can heal a sibling. */
        resumeBrowserSends(sends) {
            for (const entry of inflightSends.values()) delete entry.movePending
            const checks = this.localState.sharedSendChecks
            for (const [id, check] of Object.entries(checks || {})) checks[id] = { ...check, reading: false, matched: false }
            for (const { session_id: session, request_id: id, state } of sends) {
                delete this.localState.sharedSendChecks?.[id]
                if (state === 'accepted') {
                    this.acknowledgeInflightSend(session, id).catch(error => console.warn('Failed to persist send acceptance:', error))
                } else if (state === 'held') {
                    this.retainMoveSends(session, [{ origin: 'browser', request_id: id }])
                } else if (state === 'pending') {
                    const entry = inflightSends.get(id)
                    if (entry) {
                        entry.moveSend = true
                        entry.movePending = true
                        updateInflightSend(id, { moveSend: true }).catch(error => console.warn('Failed to persist move send:', error))
                    } else if (this.getFailedSend(session, id)) {
                        this.retainMoveSends(session, [{ origin: 'browser', request_id: id }])
                    }
                }
            }
            if (!this.localState.awaitingSendResume) return
            this.localState.awaitingSendResume = false
            for (const [id, check] of Object.entries(checks || {})) {
                if (check.expired) this.checkSharedSend(check.session, id, false)
            }
            const sessions = new Set([...Object.keys(this.localState.midTurnMessages), ...Object.keys(this.localState.failedSends)])
            for (const entry of inflightSends.values()) sessions.add(entry.sessionId)
            for (const session of sessions) {
                const items = this.sessionItems[session]
                if (!items) continue
                this.resolveMidTurnMessages(session, items)
                this.auditInflightSends(session)
                if ([PROCESS_STATE.USER_TURN, PROCESS_STATE.DEAD].includes(this.processStates[session]?.state)) {
                    this._scheduleMidTurnOrphanCheck(session)
                }
                this.recomputeVisualItems(session)
            }
        },

        /** The full UI socket checks only this known request in a visible session. */
        async readSharedSendState(sessionId, id) {
            const { readSharedSendState } = await import('../composables/useWebSocket')
            return readSharedSendState(sessionId, id)
        },

        /** Another tab owns the live receipts. Check its exact request before a heuristic can change shared storage. */
        async checkSharedSend(session, id, matched) {
            const checks = this.localState.sharedSendChecks
            const check = checks[id]
            check.matched ||= matched
            if (check.reading) return
            check.reading = true
            try {
                let state = await this.readSharedSendState(session, id)
                // A provider can publish the line while admission still holds its ACK.
                // Only an actual delivery needs another read. A waiting move can stay parked.
                let delay = 250
                while (state === 'delivering' && checks[id] === check && !this.localState.awaitingSendResume) {
                    await new Promise(resolve => setTimeout(resolve, delay))
                    if (checks[id] !== check || this.localState.awaitingSendResume) return
                    state = await this.readSharedSendState(session, id)
                    delay = Math.min(delay * 2, 30000)
                }
                if (!state || checks[id] !== check || this.localState.awaitingSendResume) return
                if (state === 'accepted') {
                    delete checks[id]
                    await this.acknowledgeInflightSend(session, id)
                } else if (state === 'untracked' || state === 'held' || (state === 'pending' && this.getFailedSend(session, id))) {
                    const record = await reconcileStoredInflightSend(id, check.sentAt, () =>
                        state === 'untracked' && checks[id] === check && !this.localState.awaitingSendResume
                        && (check.matched || check.expired))
                    if (checks[id] !== check || this.localState.awaitingSendResume) return
                    if (!record || record.sentAt !== check.sentAt) {
                        delete checks[id]
                        inflightSends.delete(id)
                        this.removeFailedSend(session, id, { preserveSnapshot: true })
                    } else if (state !== 'untracked') {
                        this.retainMoveSends(session, [{ origin: 'browser', request_id: id }])
                    } else if (record.moveSend || record.failed?.messageKey === 'session.move.heldSnapshot') {
                        this.setMoveSendFailure(session, id, { code: 'delivery_unconfirmed', messageKey: 'session.sendFailure.unconfirmed' })
                    } else {
                        this.failInflightSend(id, { code: 'delivery_unconfirmed', messageKey: 'session.sendFailure.unconfirmed' })
                    }
                }
            } catch (error) {
                console.warn('Failed to check a shared send snapshot:', error)
            } finally {
                check.reading = false
                check.matched = false
            }
        },

        /** The gate still owns these payloads and refs. Only its original ticket can release them. */
        retainMoveSends(sessionId, entries, phase) {
            for (const entry of entries) {
                if (entry.origin !== 'browser' || !entry.request_id) continue
                this.setMoveSendFailure(sessionId, entry.request_id, {
                    code: 'send_uncertain', messageKey: 'session.move.heldSnapshot',
                })
            }
            // After a restart a volatile ticket can be gone. An explicit retry
            // probes the original ID, including when its ACK was lost.
            if (phase === 'targets') {
                for (const failed of Object.values(this.localState.failedSends[sessionId] || {})) {
                    if (failed.messageKey !== 'session.move.heldSnapshot' || retainsAsyncQuestionSend(failed)) continue
                    if (!entries.some(entry => entry.request_id === failed.requestId && entry.origin === 'browser')) {
                        this.setMoveSendFailure(sessionId, failed.requestId, {
                            code: 'delivery_unconfirmed', messageKey: 'session.sendFailure.unconfirmed',
                        })
                    }
                }
            }
        },

        /** An audit may already have turned this same snapshot into a failed bubble. */
        setMoveSendFailure(sessionId, requestId, info) {
            const reason = { messageKey: null, message: '', ui_message: null, ...info, moveSend: true }
            if (this.failInflightSend(requestId, reason)) return
            const failed = this.getFailedSend(sessionId, requestId)
            if (failed) {
                if (failed.messageKey === reason.messageKey && failed.code === reason.code) return
                Object.assign(failed, reason)
                if (failed.item) {
                    const content = getParsedContent(failed.item)
                    setParsedContent(failed.item, { ...content, failedSend: { ...content?.failedSend, ...reason } })
                }
                this.recomputeVisualItems(sessionId)
            }
            const patch = this.localState.sharedSendChecks?.[requestId] ? { moveSend: true } : { moveSend: true, failed: reason }
            updateInflightSend(requestId, patch).catch(err => console.warn('Failed to persist move send status:', err))
        },

        /**
         * Mark a question send that a reconcile answered `uncertain`: it is never
         * reconciled again, in this page or a later one. The backend reconciles
         * under `gate_for(session_id)`, and the send path holds that gate until its
         * outcome (accepted, rejected or uncertain) is written on every route (the
         * manager's `send_to_session`, and the scheduled route that awaits the
         * delivery future inside the gate). So an `uncertain` answer is never
         * followed by a late `rejected`: only the send's source line can change it,
         * and the resolutions of a load or broadcast show that (`request_id` /
         * `also_sent`). The mark goes on the registry entry, the failed bubble and
         * the stored snapshot, never on the copies that `pendingSends` returns.
         * @param {string} sessionId
         * @param {string} requestId
         * @returns {Promise<void>} Resolves when the stored snapshot is updated.
         */
        markReconciledUncertain(sessionId, requestId) {
            const entry = inflightSends.get(requestId)
            if (entry) entry.reconciledUncertain = true
            const failed = this.localState.failedSends[sessionId]?.[requestId]
            if (failed) failed.reconciledUncertain = true
            return updateInflightSend(requestId, { reconciledUncertain: true })
        },

        /**
         * Build the synthetic session item for a failed send. Same rendering
         * path as the optimistic user message (provider-shaped parsed
         * content); the failure banner reads the extra ``failedSend`` field.
         *
         * Returns ``null`` when the session (hence its provider) is not
         * known yet — at boot, hydration can run before the sessions arrive.
         * recomputeVisualItems retries lazily on every pass.
         */
        _materializeFailedSendItem(failedSend) {
            const helpers = getProviderHelpers(this.getSession(failedSend.sessionId)?.provider)
            if (!helpers) return null
            const { baseLineNum, kind: syntheticKind } = SYNTHETIC_ITEM.FAILED_USER_MESSAGE
            const item = {
                line_num: baseLineNum - failedSendSeq++,
                content: null,
                kind: 'user_message',
                syntheticKind,
                display_level: DISPLAY_LEVEL.ALWAYS,
                group_head: null,
                group_tail: null,
            }
            const { images, documents } = mediasToSdkFormat(failedSend.medias || [])
            const attachments = (images.length || documents.length)
                ? { images, documents }
                : undefined
            const parsed = helpers.buildOptimisticUserMessageContent(failedSend.text, attachments)
            // Composer attachments: names and kinds only (no File survives the
            // send, and the staging endpoint is not a bubble source).
            if (failedSend.attachments?.length) Object.assign(parsed, optimisticAttachmentFields(failedSend.attachments))
            parsed.syntheticKind = syntheticKind
            parsed.failedSend = {
                requestId: failedSend.requestId,
                text: failedSend.text,
                code: failedSend.code,
                message: failedSend.message,
                messageKey: failedSend.messageKey,
                messageParams: failedSend.messageParams,
                ui_message: failedSend.ui_message,
                mediasDropped: failedSend.mediasDropped,
                sentAt: failedSend.sentAt,
            }
            setParsedContent(item, parsed)
            return item
        },

        /**
         * Remove a failed bubble (after retry, edit, delete, or when its
         * user_message line finally arrived) and its persisted snapshot.
         * @param {string} sessionId
         * @param {string} requestId
         */
        removeFailedSend(sessionId, requestId, { preserveSnapshot = false } = {}) {
            const failed = this.localState.failedSends[sessionId]
            if (!failed?.[requestId]) return
            if (!preserveSnapshot) delete this.localState.sharedSendChecks?.[requestId]
            // No line replaces the failed bubble here: its send anchor ends.
            // (A heal carries the anchor to the real line first: resolveInflightSends.)
            this._followSendAnchor(sessionId, failed[requestId].item?.line_num, null)
            delete failed[requestId]
            if (!Object.keys(failed).length) {
                delete this.localState.failedSends[sessionId]
            }
            if (!preserveSnapshot) deleteInflightSend(requestId).catch(err =>
                console.warn('Failed to delete in-flight send snapshot:', err)
            )
            this.recomputeVisualItems(sessionId)
        },

        /**
         * Stage or un-stage a pending hybrid switch for an existing SDK session.
         * Local + volatile (never persisted): the switch is only committed via
         * ``set_session_hybrid`` on the next Send/Apply. Re-clicking the toggle
         * un-stages it silently.
         * @param {string} sessionId
         * @param {boolean} staged
         */
        setStagedHybrid(sessionId, staged) {
            if (staged) {
                this.localState.stagedHybrid[sessionId] = true
            } else {
                delete this.localState.stagedHybrid[sessionId]
            }
        },

        /**
         * Load persisted in-flight send snapshots into the registry.
         * Called at app startup: snapshots left behind by a killed or frozen
         * tab (whose error frame was lost with the WebSocket) become visible
         * to the audit again. Expired entries are swept on the way.
         */
        async hydrateInflightSends() {
            let stored
            try {
                stored = await getAllInflightSends()
            } catch (err) {
                console.warn('Failed to load in-flight sends from IndexedDB:', err)
                return
            }
            const now = Date.now()
            for (const [requestId, entry] of Object.entries(stored)) {
                if (entry?.sessionId) entry.sessionId = this.localState.draftAliases[entry.sessionId] || entry.sessionId
                if (entry?.sessionId && this.isEphemeralDiscarded(entry.sessionId)) {
                    deleteInflightSend(requestId).catch(() => {})
                    continue
                }
                // An attachments-only send (staged refs, no text) is kept.
                const retainsQuestions = retainsAsyncQuestionSend(entry)
                const retainsMove = entry?.moveSend || entry?.failed?.messageKey === 'session.move.heldSnapshot'
                const empty = !entry?.text && !entry?.medias?.length && !entry?.attachments?.length
                const shared = this.localState.awaitingSendResume && !retainsQuestions && !entry?.ephemeral
                    && !this.sessions?.[entry?.sessionId]?.draft
                const expired = !retainsQuestions && !retainsMove && now - (entry?.sentAt || 0) > INFLIGHT_SEND_TTL_MS
                if (!entry?.sessionId || (!retainsQuestions && empty) || (expired && !shared)) {
                    deleteInflightSend(requestId).catch(() => {})
                    continue
                }
                if (shared) {
                    this.localState.sharedSendChecks ??= Object.create(null)
                    this.localState.sharedSendChecks[requestId] = { session: entry.sessionId, sentAt: entry.sentAt, expired }
                }
                if (retainsAsyncQuestionSend(entry)) this.lockAsyncQuestionSend?.(entry.sessionId, requestId, entry.asyncQuestions || entry.async_questions)
                if (entry.failed && (['staged', 'dispatched'].includes(entry.status) || !(retainsAsyncQuestionSend(entry) && entry.failed.code === 'send_uncertain'))) {
                    // The failure (and its precise reason) was already known
                    // before the reload — re-materialize the bubble directly,
                    // no audit needed.
                    if (!this.localState.failedSends[entry.sessionId]?.[requestId]) {
                        this._applySendFailure(requestId, entry, entry.failed)
                    }
                    continue
                }
                if (retainsAsyncQuestionSend(entry) && ['staged', 'dispatched'].includes(entry.status)) {
                    this._applySendFailure(requestId, entry, { code: 'send_uncertain', message: i18n.global.t('session.sendFailure.waitingEvidence'), messageKey: 'session.sendFailure.waitingEvidence' })
                    continue
                }
                if (!inflightSends.has(requestId)) inflightSends.set(requestId, entry)
            }
            // Sessions opened before hydration finished never saw these
            // snapshots — audit them now (the reverse order is covered by
            // the audit call in loadSessionData).
            this.auditAllLoadedInflightSends()
        },

        /**
         * Audit the session's unresolved in-flight snapshots against its
         * loaded items — the recovery path for failures whose error frame
         * never reached us (WebSocket cut, tab frozen/killed).
         *
         * A snapshot whose text matches a user_message line was delivered:
         * resolved silently. The rest is genuinely unconfirmed and becomes
         * failed bubbles in the conversation flow — unless the send is
         * recent or the agent is mid-turn (a queued message only gets its
         * user_message line when the turn picks it up). Wrong guesses
         * self-heal: resolveInflightSends removes the bubble if the matching
         * line eventually arrives.
         * @param {string} sessionId
         */
        async auditInflightSends(sessionId) {
            if (this.localState.awaitingSendResume) return
            if (this.sessions[sessionId]?.ephemeral) return
            const items = this.sessionItems[sessionId]
            if (items?.length) this.resolveInflightSends(sessionId, items)
            // Without the full item list, absence of a match proves nothing.
            if (!this.localState.sessions[sessionId]?.itemsFetched) return
            const state = this.processStates[sessionId]?.state
            if (state === PROCESS_STATE.ASSISTANT_TURN || state === PROCESS_STATE.STARTING) return
            const now = Date.now()
            const candidates = []
            for (const [id, entry] of inflightSends) {
                if (entry.sessionId !== sessionId) continue
                if (!this.shouldAuditInflightSend(id)) continue
                // Claude Code mid-turn sends: their user_message line only
                // appears when the agent takes them (since commit ea16c1b27;
                // a slash command never gets one). The backend send_ack
                // confirms them: absence of a line here is not evidence of
                // failure — never declare them undelivered.
                if (entry.noLineExpected) continue
                if (now - entry.sentAt < INFLIGHT_AUDIT_MIN_AGE_MS) continue
                candidates.push(id)
            }
            if (!candidates.length) return

            // Session opening only loads content for the TAIL of the items
            // (virtual scroller): older user_message lines are metadata-only
            // and resolveInflightSends cannot match what it cannot read — a
            // delivered message whose line fell outside the window would be
            // wrongly declared lost. Fetch the content of those lines first
            // (recent-most capped; a recent send cannot have hundreds of
            // user messages written after its own line); addSessionItems
            // re-runs resolution with them.
            const missingLines = []
            for (const item of items || []) {
                if (item?.kind !== 'user_message' || hasContent(item)) continue
                missingLines.push(item.line_num)
            }
            const linesToFetch = missingLines.slice(-INFLIGHT_AUDIT_FETCH_CAP)
            if (linesToFetch.length) {
                const projectId = this.getSession(sessionId)?.project_id
                if (!projectId) return
                await this.loadSessionItemsRanges(projectId, sessionId, linesToFetch)
                // Some requested lines still have no content (fetch failed):
                // delivery cannot be ruled out — keep the snapshots for a
                // later audit instead of crying wolf.
                const itemsNow = this.sessionItems[sessionId] || []
                if (linesToFetch.some(n => itemsNow[n - 1] && !hasContent(itemsNow[n - 1]))) return
            }

            const messageKey = 'session.sendFailure.unconfirmed'
            const message = i18n.global.t(messageKey)
            for (const id of candidates) {
                const entry = inflightSends.get(id)
                if (this.localState.awaitingSendResume || !entry || !this.shouldAuditInflightSend(id)) continue
                if (this.localState.sharedSendChecks?.[id]) {
                    this.checkSharedSend(sessionId, id, false)
                    continue
                }
                inflightSends.delete(id)
                this._applySendFailure(id, entry, { code: 'delivery_unconfirmed', message, messageKey })
            }
        },

        /**
         * Run the audit for every session that has unresolved snapshots.
         * Sessions without loaded items are skipped by the per-session audit
         * (nothing to match against) and will be checked when opened.
         */
        auditAllLoadedInflightSends() {
            const sessionIds = new Set()
            for (const entry of inflightSends.values()) sessionIds.add(entry.sessionId)
            for (const sessionId of sessionIds) this.auditInflightSends(sessionId)
        },

        /**
         * Put snapshotted medias back into the session's draft attachments
         * (in-memory map + IndexedDB, draft `mediaIds`), the first step of
         * `restoreLegacyDraftMedias` (the migration then turns them into
         * staged records).
         * @param {string} sessionId
         * @param {Array<Object>} medias - original draft-format media objects
         */
        async restoreDraftAttachments(sessionId, medias, { strict = false } = {}) {
            if (!medias?.length) return
            if (!this.localState.attachments[sessionId]) {
                this.localState.attachments[sessionId] = new Map()
            }
            const map = this.localState.attachments[sessionId]
            const draft = await getDraftMessage(sessionId) || {}
            draft.mediaIds = draft.mediaIds || []
            for (const media of medias) {
                try {
                    await saveDraftMedia(media)
                } catch (err) {
                    if (strict) throw err
                    console.warn('Failed to re-save restored draft media:', err)
                }
                map.set(media.id, media)
                if (!draft.mediaIds.includes(media.id)) draft.mediaIds.push(media.id)
            }
            if (this.localState.asyncQuestionDrafts[sessionId]) {
                const current = this.localState.draftMessages[sessionId] ||= {}
                current.mediaIds = [...new Set([...(current.mediaIds || []), ...medias.map(media => media.id)])]
                await this.persistComposerDraft(sessionId)
                return
            }
            await saveDraftMessage(sessionId, draft).catch(err =>
                console.warn('Failed to save restored draft message:', err)
            )
        },

        // Expanded groups actions

        /**
         * Toggle expanded state of a group.
         * @param {string} sessionId
         * @param {number} groupHeadLineNum - line_num of the group head item
         */
        toggleEventSegment(sessionId, segmentKey) {
            const segments = this.localState.sessionEventSegments[sessionId] || []
            this.localState.sessionEventSegments[sessionId] = segments.map(segment => segment.key === segmentKey
                ? { ...segment, expanded: !segment.expanded } : segment)
            this.recomputeVisualItems(sessionId)
        },

        toggleExpandedGroup(sessionId, groupHeadLineNum) {
            const segments = this.localState.sessionEventSegments?.[sessionId]
            const segment = segments?.find(segment => segment.head === groupHeadLineNum && !segment.internal)
            if (segment) {
                this.localState.sessionEventSegments[sessionId] = setEventSegmentExpanded(segments, groupHeadLineNum, !segment.expanded)
                this.recomputeVisualItems(sessionId)
                return
            }
            // Ensure array exists for this session
            if (!this.localState.sessionExpandedGroups[sessionId]) {
                this.localState.sessionExpandedGroups[sessionId] = []
            }

            const groups = this.localState.sessionExpandedGroups[sessionId]
            const index = groups.indexOf(groupHeadLineNum)

            if (index >= 0) {
                // Collapse: remove from array
                groups.splice(index, 1)
            } else {
                // Expand: add to array
                groups.push(groupHeadLineNum)
            }

            this.recomputeVisualItems(sessionId)
        },

        /**
         * Expand a group (idempotent).
         * @param {string} sessionId
         * @param {number} groupHeadLineNum - line_num of the group head item
         */
        expandGroup(sessionId, groupHeadLineNum) {
            const segments = this.localState.sessionEventSegments?.[sessionId]
            if (segments?.some(segment => segment.head === groupHeadLineNum && !segment.internal)) {
                this.localState.sessionEventSegments[sessionId] = setEventSegmentExpanded(segments, groupHeadLineNum, true)
                return
            }
            if (!this.localState.sessionExpandedGroups[sessionId]) {
                this.localState.sessionExpandedGroups[sessionId] = []
            }
            const groups = this.localState.sessionExpandedGroups[sessionId]
            if (!groups.includes(groupHeadLineNum)) {
                groups.push(groupHeadLineNum)
            }
        },

        /**
         * Collapse a group (idempotent).
         * @param {string} sessionId
         * @param {number} groupHeadLineNum - line_num of the group head item
         */
        collapseGroup(sessionId, groupHeadLineNum) {
            const segments = this.localState.sessionEventSegments?.[sessionId]
            if (segments?.some(segment => segment.head === groupHeadLineNum && !segment.internal)) {
                this.localState.sessionEventSegments[sessionId] = setEventSegmentExpanded(segments, groupHeadLineNum, false)
                return
            }
            const groups = this.localState.sessionExpandedGroups[sessionId]
            if (groups) {
                const index = groups.indexOf(groupHeadLineNum)
                if (index >= 0) {
                    groups.splice(index, 1)
                }
            }
        },

        /**
         * Collapse all groups for a session.
         * @param {string} sessionId
         */
        collapseAllGroups(sessionId) {
            if (this.localState.sessionEventSegments?.[sessionId]) {
                this.localState.sessionEventSegments[sessionId] = this.localState.sessionEventSegments[sessionId].map(segment => ({ ...segment, expanded: false }))
            }
            this.localState.sessionExpandedGroups[sessionId] = []
        },

        // Detailed blocks actions (conversation mode per-block detail toggle)

        /**
         * Toggle a conversation block between conversation and detailed display mode.
         * @param {string} sessionId
         * @param {number} userMessageLineNum - line_num of the last user_message before the block
         */
        toggleBlockDetailedMode(sessionId, userMessageLineNum) {
            if (!this.localState.sessionDetailedBlocks[sessionId]) {
                this.localState.sessionDetailedBlocks[sessionId] = []
            }

            const blocks = this.localState.sessionDetailedBlocks[sessionId]
            const index = blocks.indexOf(userMessageLineNum)

            if (index >= 0) {
                // Collapse back to conversation mode: remove from array
                blocks.splice(index, 1)
            } else {
                // Expand to detailed mode: add to array
                blocks.push(userMessageLineNum)
            }

            this.recomputeVisualItems(sessionId)
        },

        /**
         * Toggle the per-session debug view override (dev-mode header button).
         * When on, the session and all its subagents (any level) render in
         * DISPLAY_MODE.DEBUG regardless of the global display mode; toggling off
         * restores the global mode.
         * @param {string} sessionId
         */
        toggleSessionDebug(sessionId) {
            if (this.localState.sessionDebugOverride[sessionId]) {
                delete this.localState.sessionDebugOverride[sessionId]
            } else {
                this.localState.sessionDebugOverride[sessionId] = true
            }
            this.recomputeVisualItems(sessionId)
            // Loaded descendants inherit the override: recompute them too.
            for (const id of Object.keys(this.sessionItems)) {
                if (id === sessionId) continue
                const seen = new Set()
                for (let cur = this.sessions[id]?.parent_session_id; cur && !seen.has(cur); cur = this.sessions[cur]?.parent_session_id) {
                    if (cur === sessionId) {
                        this.recomputeVisualItems(id)
                        break
                    }
                    seen.add(cur)
                }
            }
        },

        /**
         * Ensure a conversation block is in detailed mode (expand without toggling).
         * No-op if the block is already expanded.
         * @param {string} sessionId
         * @param {number} userMessageLineNum - line_num of the last user_message before the block
         * @returns {boolean} true if the block was expanded (visual items recomputed)
         */
        ensureBlockDetailed(sessionId, userMessageLineNum) {
            if (!this.localState.sessionDetailedBlocks[sessionId]) {
                this.localState.sessionDetailedBlocks[sessionId] = []
            }

            const blocks = this.localState.sessionDetailedBlocks[sessionId]
            if (blocks.includes(userMessageLineNum)) {
                return false  // Already expanded
            }

            blocks.push(userMessageLineNum)
            this.recomputeVisualItems(sessionId)
            return true
        },

        /**
         * Toggle expanded state of an internal group within an ALWAYS item's content.
         * @param {string} sessionId
         * @param {number} lineNum - line_num of the ALWAYS item containing the group
         * @param {number} startIndex - startIndex of the internal group within content array
         */
        toggleInternalExpandedGroup(sessionId, lineNum, startIndex) {
            // Ensure nested structure exists
            if (!this.localState.sessionInternalExpandedGroups[sessionId]) {
                this.localState.sessionInternalExpandedGroups[sessionId] = {}
            }
            if (!this.localState.sessionInternalExpandedGroups[sessionId][lineNum]) {
                this.localState.sessionInternalExpandedGroups[sessionId][lineNum] = []
            }

            const groups = this.localState.sessionInternalExpandedGroups[sessionId][lineNum]
            const index = groups.indexOf(startIndex)

            if (index >= 0) {
                // Collapse: remove from array
                groups.splice(index, 1)
            } else {
                // Expand: add to array
                groups.push(startIndex)
            }
        },

        /**
         * Load metadata for all items in a session (without content).
         * @param {string} projectId
         * @param {string} sessionId
         * @param {string|null} parentSessionId - If provided, this is a subagent request
         * @param {Object} [options]
         * @param {AbortSignal} [options.signal] - Aborts the request, body download included
         * @param {(error: Error) => void} [options.onFailure] - Receives the real cause when the result is null
         * @param {(length: number) => void} [options.onBytes] - Called with the size of each received chunk
         * @returns {Promise<Array|null>} Array of metadata objects or null on error
         */
        async loadSessionMetadata(projectId, sessionId, parentSessionId = null, { signal, onFailure, onBytes } = {}) {
            if (isLaunchedEphemeral(this.sessions[sessionId])) return
            // Build URL (handle subagent case)
            const baseUrl = parentSessionId
                ? `/api/projects/${projectId}/sessions/${parentSessionId}/subagent/${sessionId}`
                : `/api/projects/${projectId}/sessions/${sessionId}`

            const refusal = captureRefusalTarget(id => this.sessions?.[id], sessionId)
            try {
                const res = await apiFetch(`${baseUrl}/items/metadata/`, { signal })
                onBytes?.(0)
                if (!res.ok) {
                    if (!await applyUnavailableRefusal(res, refusal)) {
                        console.error('Failed to load session metadata:', res.status, res.statusText)
                    }
                    onFailure?.(localizedFetchError('session.data.errors.server', { status: res.status }))
                    return null
                }
                return await readJsonWithProgress(res, onBytes)
            } catch (error) {
                console.error('Failed to load session metadata:', error)
                onFailure?.(error)
                return null
            }
        },

        /**
         * Initialize sessionItems array from metadata (no content).
         * The metadata leaves out the DEBUG_ONLY lines: each missing line number gets
         * a stub (see debugOnlyStub), so the array stays indexed by line_num - 1.
         * @param {string} sessionId
         * @param {Array} metadata - Array of { line_num, display_level, group_head, group_tail }, ordered by line_num
         * @param {Object} [options]
         * @param {boolean} [options.recompute=true] - false when the caller recomputes the visual items itself
         * @param {number} [options.lastLine=0] - The session's last line: stubs also cover trailing DEBUG_ONLY lines
         */
        initSessionItemsFromMetadata(sessionId, metadata, { recompute = true, lastLine = 0 } = {}) {
            const items = []
            for (const m of metadata) {
                while (items.length < m.line_num - 1) items.push(debugOnlyStub(items.length + 1))
                items.push(metadataItem(m))
            }
            while (items.length < lastLine) items.push(debugOnlyStub(items.length + 1))
            this.sessionItems[sessionId] = items

            // Compute visual items after initialization
            if (recompute) this.recomputeVisualItems(sessionId)
        },

        /**
         * Update existing session items with fetched content.
         * @param {string} sessionId
         * @param {Array} items - Array of { line_num, content, display_level, group_head, group_tail, kind }
         * @param {Object} [options]
         * @param {boolean} [options.recompute=true] - false when the caller recomputes the visual items itself
         */
        updateSessionItemsContent(sessionId, items, { recompute = true } = {}) {
            const sessionItemsArray = this.sessionItems[sessionId]
            if (!sessionItemsArray) return

            const updatedItems = []
            for (const item of items) {
                const index = item.line_num - 1  // line_num is 1-based
                if (sessionItemsArray[index]) {
                    // Update content and invalidate parsed content cache
                    sessionItemsArray[index].content = item.content
                    clearParsedContent(sessionItemsArray[index])
                    // Also update metadata in case it was computed after initial load
                    if (item.display_level != null) {
                        sessionItemsArray[index].display_level = item.display_level
                    }
                    if (item.group_head != null) {
                        sessionItemsArray[index].group_head = item.group_head
                    }
                    if (item.group_tail != null) {
                        sessionItemsArray[index].group_tail = item.group_tail
                    }
                    if (item.kind !== undefined) {
                        sessionItemsArray[index].kind = item.kind
                    }
                    if (item.timestamp !== undefined) {
                        sessionItemsArray[index].timestamp = item.timestamp
                    }
                    updatedItems.push(sessionItemsArray[index])
                }
            }

            this.clearOptimisticMessageIfMatched(sessionId, updatedItems)
            this.resolveMidTurnMessages(sessionId, updatedItems)
            this._retireStreamingBlocks(sessionId, updatedItems)

            // Recompute visual items in case metadata changed
            if (recompute) this.recomputeVisualItems(sessionId)
        },

        // Tab management actions

        /**
         * Add a tab to a session's open tabs.
         * @param {string} sessionId - The session ID
         * @param {string} tabId - The tab ID to add (e.g., 'agent-xxx')
         */
        addSessionTab(sessionId, tabId) {
            if (!this.localState.sessionOpenTabs[sessionId]) {
                this.localState.sessionOpenTabs[sessionId] = {
                    tabs: ['main'],
                    activeTab: 'main'
                }
            }
            const state = this.localState.sessionOpenTabs[sessionId]
            if (!state.tabs.includes(tabId)) {
                state.tabs.push(tabId)
            }
        },

        /**
         * Remove a tab from a session's open tabs.
         * @param {string} sessionId - The session ID
         * @param {string} tabId - The tab ID to remove (e.g., 'agent-xxx')
         */
        removeSessionTab(sessionId, tabId) {
            const state = this.localState.sessionOpenTabs[sessionId]
            if (!state) return

            const index = state.tabs.indexOf(tabId)
            if (index > -1) {
                state.tabs.splice(index, 1)
            }
        },

        /**
         * Set the active tab for a session.
         * @param {string} sessionId - The session ID
         * @param {string} tabId - The active tab ID
         */
        setSessionActiveTab(sessionId, tabId) {
            if (!this.localState.sessionOpenTabs[sessionId]) {
                this.localState.sessionOpenTabs[sessionId] = {
                    tabs: ['main'],
                    activeTab: 'main'
                }
            }
            this.localState.sessionOpenTabs[sessionId].activeTab = tabId
        },

        /**
         * Clear saved tabs for a session.
         * @param {string} sessionId - The session ID
         */
        clearSessionOpenTabs(sessionId) {
            delete this.localState.sessionOpenTabs[sessionId]
        },

        // ---- Dockable layout (per-session intention; persisted to Session.layout, synced) ----

        /** Ensure a layout-intention record exists for a session, return it. Seeded once (tolerant
         *  merge) from the persisted ``Session.layout`` so a saved layout applies on load. */
        ensureSessionLayout(sessionId) {
            if (!this.localState.sessionLayout[sessionId]) {
                this.localState.sessionLayout[sessionId] = hydrateLayoutIntention(this.sessions[sessionId]?.layout)
            }
            return this.localState.sessionLayout[sessionId]
        },

        /** Assign a tab to a dock, or back to the center ('center' / null clears the entry). */
        setTabDock(sessionId, tabId, dest) {
            const layout = this.ensureSessionLayout(sessionId)
            if (!dest || dest === 'center') {
                delete layout.assignment[tabId]
            } else {
                layout.assignment[tabId] = dest
            }
            this.persistSessionLayoutDebounced(sessionId)
        },

        /** Atomically place and order a draggable tool tab. One global order is filtered by dock at
         *  render time, so it also orders merged regions, gutters and overlays. */
        moveLayoutTab(sessionId, { tabId, dest, tabOrder, restoreDestination = true }) {
            const layout = this.ensureSessionLayout(sessionId)
            if (!dest || dest === 'center') delete layout.assignment[tabId]
            else layout.assignment[tabId] = dest
            layout.tabOrder = [...tabOrder]
            // A drag onto a minimized destination is an explicit restore/create action: reveal it.
            if (restoreDestination && dest && dest !== 'center') {
                const collapsedIndex = layout.collapsed.indexOf(dest)
                if (collapsedIndex > -1) layout.collapsed.splice(collapsedIndex, 1)
            }
            this.persistSessionLayoutDebounced(sessionId)
        },

        /** Minimize a dock to its edge gutter. */
        minimizeDock(sessionId, dockId) {
            const layout = this.ensureSessionLayout(sessionId)
            if (!layout.collapsed.includes(dockId)) layout.collapsed.push(dockId)
            this.persistSessionLayoutDebounced(sessionId)
        },

        /** Restore a minimized dock from its gutter. */
        restoreDock(sessionId, dockId) {
            const layout = this.ensureSessionLayout(sessionId)
            const i = layout.collapsed.indexOf(dockId)
            if (i > -1) layout.collapsed.splice(i, 1)
            this.persistSessionLayoutDebounced(sessionId)
        },

        /** Which side wins under mutual exclusion (one column fits). */
        setLayoutActiveSide(sessionId, side) {
            this.ensureSessionLayout(sessionId).activeSide = side
            this.persistSessionLayoutDebounced(sessionId)
        },

        /** Which column has priority while resizing (the dragged side wins; the other is squeezed). */
        setLayoutActiveResize(sessionId, side) {
            this.ensureSessionLayout(sessionId).activeResize = side
            this.persistSessionLayoutDebounced(sessionId)
        },

        /** Set a draggable layout fraction (e.g. leftColFrac, bottomFrac) — fed to the resolver as a
         *  config override. Geometry stays computed; only the intention (the 0..1 fraction) is kept. */
        setLayoutResizeFraction(sessionId, key, value) {
            this.ensureSessionLayout(sessionId).resizeFractions[key] = value
            this.persistSessionLayoutDebounced(sessionId)
        },

        /** Remember the active tab within a region group (groupKey from groupKeyOf). */
        setLayoutGroupActiveTab(sessionId, groupKey, tabId) {
            this.ensureSessionLayout(sessionId).activeByGroup[groupKey] = tabId
            this.persistSessionLayoutDebounced(sessionId)
        },

        /** Maximize a region (the array of dockIds it holds, or ['center']) to fill the layout area,
         *  or pass null to restore. Transient view state — the only exit is restore. NOT persisted. */
        setLayoutMaximized(sessionId, dockIds) {
            this.ensureSessionLayout(sessionId).maximized = dockIds && dockIds.length ? dockIds : null
        },

        /** Schedule a debounced persist of the layout intention (Session.layout). Coalesces resize-drag
         *  bursts and discrete place/minimize edits. Real sessions PATCH the backend; drafts (no backend
         *  row) get the stripped intention mirrored onto the in-memory ``session.layout`` RIGHT NOW —
         *  before the debounce — so any layout re-hydrate (notably the optimistic ``updateSession`` from
         *  a throttled ``session_viewed``, which fires ~30s after the draft is first viewed and then
         *  every 30s) is a no-op instead of snapping the draft back to its frozen creation-time seed.
         *  The slower IndexedDB snapshot (reload durability) rides the debounced flush below. */
        persistSessionLayoutDebounced(sessionId) {
            const session = this.sessions[sessionId]
            if (!session || isLaunchedEphemeral(session)) return
            // A local edit invalidates the last hydration comparison, including
            // when persistence fails and the next snapshot must be retried.
            layoutHydrationSnapshots.delete(this.localState.sessionLayout[sessionId])
            if (session.draft) {
                const intention = this.localState.sessionLayout[sessionId]
                if (intention) session.layout = stripLayoutForPersist(intention)
            }
            layoutPersistPending.add(sessionId)
            if (!layoutPersistDebouncers.has(sessionId)) {
                layoutPersistDebouncers.set(
                    sessionId,
                    debounce((id) => this.persistSessionLayout(id), LAYOUT_PERSIST_DEBOUNCE_MS),
                )
            }
            layoutPersistDebouncers.get(sessionId)(sessionId)
        },

        /** Flush the stripped intention (no transient ``maximized``) to its store: a backend PATCH for a
         *  real session, the IndexedDB draft record for a draft (whose ``session.layout`` mirror is kept
         *  up to date synchronously in ``persistSessionLayoutDebounced``). */
        async persistSessionLayout(sessionId) {
            const session = this.sessions[sessionId]
            const intention = this.localState.sessionLayout[sessionId]
            if (!session || isLaunchedEphemeral(session) || !intention) {
                layoutPersistPending.delete(sessionId)
                return
            }
            const payload = stripLayoutForPersist(intention)
            if (session.draft) {
                // No backend row — re-affirm the mirror (in case the debounce coalesced several edits)
                // and snapshot the whole draft to IndexedDB so the customization survives a reload.
                session.layout = payload
                layoutPersistPending.delete(sessionId)
                this._saveDraftToIndexedDB(sessionId)
                return
            }
            if (!session.project_id) {
                layoutPersistPending.delete(sessionId)
                return
            }
            try {
                const response = await apiFetch(
                    `/api/projects/${session.project_id}/sessions/${sessionId}/`,
                    {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ layout: payload }),
                    },
                )
                if (response.ok) {
                    // Reflect locally so the echoed ``session_updated`` matches (no re-hydrate).
                    if (this.sessions[sessionId]) this.sessions[sessionId].layout = payload
                } else {
                    console.error('Failed to persist session layout', sessionId, response.status)
                }
            } catch (e) {
                console.error('Failed to persist session layout', sessionId, e)
            } finally {
                layoutPersistPending.delete(sessionId)
            }
        },

        /** Re-seed the working copy from a persisted ``Session.layout`` (initial load / cross-device
         *  sync), unless an unsaved local change is in flight (ours wins). Only acts on a session
         *  already being viewed (has a working copy); otherwise ensureSessionLayout seeds it lazily. */
        _hydrateSessionLayoutFromPersisted(sessionId, persisted) {
            if (persisted === undefined) return
            const cur = this.localState.sessionLayout[sessionId]
            if (!cur) return
            if (layoutPersistPending.has(sessionId)) {
                layoutHydrationSnapshots.delete(cur)
                return
            }
            if (layoutHydrationSnapshots.get(cur) === persisted) return
            const next = hydrateLayoutIntention(persisted)
            if (JSON.stringify(stripLayoutForPersist(cur)) !== JSON.stringify(stripLayoutForPersist(next))) {
                this.localState.sessionLayout[sessionId] = next
            }
            layoutHydrationSnapshots.set(this.localState.sessionLayout[sessionId], persisted)
        },

        /** Drop all layout intention for a session (cancel any pending persist). */
        clearSessionLayout(sessionId) {
            const d = layoutPersistDebouncers.get(sessionId)
            if (d) d.cancel()
            layoutPersistDebouncers.delete(sessionId)
            layoutPersistPending.delete(sessionId)
            delete this.localState.sessionLayout[sessionId]
        },

        /** Replace a session's live layout with a copy of a catalog layout's template intention
         *  (assignment / collapsed / resizeFractions / tabOrder). Runtime fields and maximized reset to defaults.
         *  ``intention`` = {} ⇒ single pane. Persists (debounced). */
        loadLayoutIntoSession(sessionId, intention) {
            const e = emptyLayoutIntention()
            const t = layoutTemplate(intention)
            e.assignment = t.assignment
            e.collapsed = t.collapsed
            e.resizeFractions = t.resizeFractions
            e.tabOrder = t.tabOrder
            this.localState.sessionLayout[sessionId] = e
            this.persistSessionLayoutDebounced(sessionId)
        },

        // Agent links cache actions

        /**
         * Set an agent link in the cache.
         * @param {string} sessionId - The session ID
         * @param {string} toolId - The tool_use_id
         * @param {string} agentId - The agent ID (only cache when found)
         * @param {boolean} isBackground - Whether the agent runs in background
         * @param {?number} toolUseLineNum - Line of the spawning tool_use
         * @param {?string} slug - Spawned subagent's nickname (Codex
         *   ``agent_nickname`` persisted as ``Session.slug``). Joined
         *   into the AgentLink payload at the API / WS boundary so
         *   downstream code can label tab headers / tool-card summaries
         *   without separately hydrating the subagent Session row.
         * @param {?string} displayName - What the launcher called this agent,
         *   resolved from the spawn call (see utils/agentLabel.js). Left
         *   ``undefined`` by callers that don't know it, which preserves a
         *   name a previous snapshot already learned.
         */
        setAgentLink(sessionId, toolId, agentId, isBackground = false, toolUseLineNum = null, slug = null, stoppedAt = null, startedAt = null, agentStoppedAt = null, rootSessionId = null, displayName = undefined) {
            return cacheAgentLink(this.localState, sessionId, toolId, {
                agentId, isBackground, toolUseLineNum, slug, stoppedAt, startedAt, agentStoppedAt, displayName,
                rootSessionId: rootSessionId || this.sessions[sessionId]?.parent_session_id || sessionId,
            })
        },
        /**
         * Record an agent's stop time (``agent_stopped``). Display only: the
         * running state comes from ``agent_run_state`` (``setAgentRunState``).
         * @param {string} agentId
         * @param {?string} stoppedAt - ISO time of the stop
         * @param {?string} rootSessionId
         */
        markAgentStopped(agentId, stoppedAt, rootSessionId = null) {
            cacheAgentStop(this.localState, agentId, stoppedAt, rootSessionId)
        },
        /**
         * Store an ``agent_run_state`` payload (design §7.3) with a live stamp,
         * whatever the root's load state, then apply it (``applyAgentRunState``).
         * @param {Object} msg - ``{root_session_id, agent_session_id, running, run_started_at, run_background, runs}``
         */
        setAgentRunState(msg) {
            cacheAgentRunState(this.localState, msg.agent_session_id, runStateFromPayload(msg, msg.root_session_id))
            this.applyAgentRunState(msg.agent_session_id)
        },
        /**
         * Store an ``agent_interaction`` payload (design §7.3) with a live stamp,
         * whatever the root's load state.
         * @param {Object} msg - ``{root_session_id, owner_session_id, agent_session_id, tool_use_id, tool_use_line_num, kind, opens_run, started_at}``
         */
        setAgentInteraction(msg) {
            cacheAgentInteraction(this.localState, interactionFromPayload(msg, msg.agent_session_id, msg.root_session_id))
        },
        /**
         * Set or remove an agent's synthetic process state from its stored run
         * state and its root's cutoff (design §8.2). Acts only while the root's
         * items are loaded and its real process is alive. Otherwise it removes
         * the synthetic state. Its ``started_at`` is the newest run's start, so
         * ``_cleanStaleChildSynthetics`` compares that run with the root cutoff.
         * @param {string} agentId
         */
        applyAgentRunState(agentId) {
            const entry = this.localState.agentRunStates[agentId]
            const root = entry?.rootSessionId
            const rootProcess = this.processStates[root]
            if (!entry || !this.localState.sessions[root]?.itemsFetched
                || !rootProcess || rootProcess.synthetic || rootProcess.state === PROCESS_STATE.DEAD) {
                this.removeSyntheticProcessState(agentId)
                return
            }
            const { running, startedAtUnix } = effectiveAgentRun(entry, getSessionCutoffMs(this.sessions[root]))
            if (running) {
                this.setSyntheticProcessState(agentId, root, this.sessions[root]?.project_id, startedAtUnix)
            } else {
                this.removeSyntheticProcessState(agentId)
            }
        },
        /**
         * Drop the agent links owned by a session (see ``clearAgentLinks`` in
         * ``utils/agentLinkIndex.js``). Run states and interactions are kept.
         * @param {string} sessionId
         */
        clearAgentLinks(sessionId) {
            clearAgentLinkCache(this.localState, sessionId)
        },

        setWorkflowLink(sessionId, toolId, runId) {
            if (!runId) return
            if (!this.localState.workflowLinks[sessionId]) {
                this.localState.workflowLinks[sessionId] = {}
            }
            this.localState.workflowLinks[sessionId][toolId] = runId
        },

        clearWorkflowLinks(sessionId) {
            delete this.localState.workflowLinks[sessionId]
        },

        /**
         * Set tool state for a tool_use_id in a session.
         * @param {string} sessionId - The session ID
         * @param {string} toolUseId - The tool_use_id
         * @param {number} resultCount - The number of tool_results received
         * @param {string|null} completedAt - ISO timestamp of the latest tool_result
         * @param {string|null} error - Error message if the tool errored
         * @param {string|null} extra - Extra JSON data (e.g., file change stats)
         * @param {number[]} toolResultLineNums - Line numbers of every tool_result row, ordered ASC
         */
        setToolState(sessionId, toolUseId, resultCount, completedAt, error = null, extra = null, toolResultLineNums = []) {
            if (!this.localState.toolStates[sessionId]) {
                this.localState.toolStates[sessionId] = {}
            }
            this.localState.toolStates[sessionId][toolUseId] = { resultCount, completedAt, error, extra, toolResultLineNums }
        },

        /**
         * Mark session items as live (arrived via WebSocket in real-time).
         * @param {string} sessionId - The session ID
         * @param {number[]} lineNums - Line numbers of items that arrived via WebSocket
         */
        markItemsLive(sessionId, lineNums) {
            if (!lineNums?.length) return
            if (!this.localState.liveItems[sessionId]) {
                this.localState.liveItems[sessionId] = new Set()
            }
            for (const ln of lineNums) {
                this.localState.liveItems[sessionId].add(ln)
            }
        },

        /**
         * Fetch tool states for a session from the API.
         * Populates the toolStates cache.
         *
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         */
        async fetchToolStates(projectId, sessionId) {
            // The backend refuses the content of an unavailable session.
            const parentSessionId = this.sessions[sessionId]?.parent_session_id || null
            if (getSessionUnavailableReason(id => this.sessions?.[id], sessionId, parentSessionId)) return
            const refusal = captureRefusalTarget(id => this.sessions?.[id], sessionId)
            try {
                const url = `/api/projects/${projectId}/sessions/${sessionId}/tool-states/`
                const response = await apiFetch(url)
                if (!response.ok) {
                    await applyUnavailableRefusal(response, refusal)
                    return
                }

                const data = await response.json()
                if (data.tools && Object.keys(data.tools).length > 0) {
                    const states = {}
                    for (const [toolUseId, state] of Object.entries(data.tools)) {
                        states[toolUseId] = {
                            resultCount: state.result_count,
                            completedAt: state.completed_at,
                            error: state.error ?? null,
                            extra: state.extra ?? null,
                            toolResultLineNums: Array.isArray(state.tool_result_line_nums)
                                ? state.tool_result_line_nums
                                : [],
                        }
                    }
                    this.localState.toolStates[sessionId] = states
                }
            } catch (error) {
                console.error('Failed to fetch tool states:', error)
            }
        },

        // Open details state actions (persisted across virtual scroller mount/unmount)

        /**
         * Set or clear the open state of a wa-details panel.
         * @param {string} sessionId - The session ID
         * @param {string} key - Unique key (toolId, `result:${toolId}`, etc.)
         * @param {boolean} open - Whether the panel is open
         */
        setDetailOpen(sessionId, key, open) {
            if (open) {
                if (!this.localState.openDetails[sessionId]) {
                    this.localState.openDetails[sessionId] = {}
                }
                this.localState.openDetails[sessionId][key] = true
            } else {
                if (this.localState.openDetails[sessionId]) {
                    delete this.localState.openDetails[sessionId][key]
                }
            }
        },

        // Subagent state actions

        /**
         * Set a synthetic process state for a subagent (assistant_turn). Only
         * writes: the running decision is ``applyAgentRunState``'s, its one caller.
         * Does not overwrite real (non-synthetic) process states.
         * Triggers recomputeVisualItems only if the session's items are loaded
         * and the assistant_turn status actually changed.
         *
         * @param {string} agentSessionId - The subagent session ID
         * @param {string} parentSessionId - The parent session that spawned the subagent
         *   (its ``provider`` is inherited by the synthetic state).
         * @param {string} projectId - The project ID
         * @param {number|null} startedAtUnix - Unix timestamp (seconds) of when the agent's newest run started
         */
        setSyntheticProcessState(agentSessionId, parentSessionId, projectId, startedAtUnix) {
            // Don't overwrite real process states (from ProcessManager)
            if (this.processStates[agentSessionId] && !this.processStates[agentSessionId].synthetic) {
                return
            }
            const provider = this.getSessionProvider(parentSessionId)
            if (!provider) {
                console.warn('[setSyntheticProcessState] no provider for parent session', parentSessionId)
                return
            }
            const wasAssistantTurn = this.processStates[agentSessionId]?.state === PROCESS_STATE.ASSISTANT_TURN
            this._patchProcessState(agentSessionId, {
                state: PROCESS_STATE.ASSISTANT_TURN,
                project_id: projectId,
                provider,
                started_at: startedAtUnix,
                state_changed_at: startedAtUnix,
                memory: null,
                error: null,
                pending_requests: [],
                session_title: null,
                project_name: null,
                synthetic: true,
            })
            if (!wasAssistantTurn && this.sessionItems[agentSessionId]) {
                this.recomputeVisualItems(agentSessionId)
            }
        },

        /**
         * Clean up synthetic process states for child agents that predate the session's
         * lifecycle cutoff (max of last_started_at, last_stopped_at)).
         * Called reactively when session lifecycle timestamps change in updateSession.
         *
         * @param {Object} session - The session object (with last_started_at, last_stopped_at)
         */
        _cleanStaleChildSynthetics(session) {
            if (session.parent_session_id) return
            const cutoff = getSessionCutoffMs(session)
            if (!cutoff) return
            for (const id of staleSyntheticAgentIds(this.localState, session.id, this.processStates, cutoff)) {
                this.removeSyntheticProcessState(id)
            }
        },

        /**
         * Remove a synthetic process state for a subagent.
         * Only removes if the process state is synthetic (not a real process).
         * Triggers recomputeVisualItems only if the session's items are loaded.
         *
         * @param {string} agentSessionId - The subagent session ID
         */
        removeSyntheticProcessState(agentSessionId) {
            const ps = this.processStates[agentSessionId]
            if (!ps?.synthetic) return
            const wasAssistantTurn = ps.state === PROCESS_STATE.ASSISTANT_TURN
            delete this.processStates[agentSessionId]
            if (wasAssistantTurn && this.sessionItems[agentSessionId]) {
                this.recomputeVisualItems(agentSessionId)
            }
        },

        /**
         * Fetch the ``{tool_use_id, run_id}`` couples of a session's Workflow
         * tool_uses into ``workflowLinks``.
         *
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         */
        async fetchWorkflowLinks(projectId, sessionId) {
            // Couples {tool_use_id, run_id} for Workflow tool_uses, so the chat
            // can show "View Workflow". Best-effort: a failure just defers the
            // button to the next load / the workflow_link_created WS event.
            const parentSessionId = this.sessions[sessionId]?.parent_session_id || null
            if (getSessionUnavailableReason(id => this.sessions?.[id], sessionId, parentSessionId)) return
            const refusal = captureRefusalTarget(id => this.sessions?.[id], sessionId)
            try {
                const url = `/api/projects/${projectId}/sessions/${sessionId}/workflow-links/`
                const response = await apiFetch(url)
                if (!response.ok) {
                    await applyUnavailableRefusal(response, refusal)
                    return
                }
                const links = await response.json()
                for (const link of links) {
                    this.setWorkflowLink(sessionId, link.tool_use_id, link.run_id)
                }
            } catch {
                // ignore
            }
        },

        /**
         * Fetch a root's ``/subagents/`` snapshot (design §7.2): its agent links,
         * run states and interactions, then apply the synthetic process states.
         *
         * A response discarded because the root's fetch generation changed is
         * re-issued once, only while the root's items are still loaded (a discard
         * caused by ``unloadSession(root)`` must not refill what it dropped) and
         * no newer fetch of the root started after this one (that fetch answers;
         * re-issuing would discard it in turn). In
         * every outcome that did not re-issue — applied, failed (HTTP or network
         * error), discarded again — every stored run state of the root is applied,
         * including the ones kept because their live stamp beat the snapshot.
         *
         * Costs (design 2026-11-28-statistics-refresh-traffic, §4.4): an agent
         * whose `statistics_updated` costs were recorded at or after the request
         * start takes the recorded values in the response (its other keys, turns
         * and context, still apply). On the `applied` outcome only, the existing
         * rows of every agent of the response get these costs (row rule), the
         * agents the snapshot skipped for a live stamp included.
         *
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The root session ID
         * @param {Object} [options]
         * @param {boolean} [options.reissued=false] - This call re-issues a discarded one
         */
        async fetchSubagentsState(projectId, sessionId, { reissued = false } = {}) {
            // A session whose history is unavailable has no agents to read (the
            // backend refuses): "known, none", so nothing waits on the answer.
            if (getSessionUnavailableReason(id => this.sessions?.[id], sessionId)) {
                this.localState.agentLoaded[sessionId] = true
                // The root enters `agentLoaded`: read its subagent rows a reconnect marked.
                this.readStaleSubagentRowsOfRoot(sessionId)
                return
            }
            const token = beginAgentFetch(this.localState, sessionId)
            this.localState.agentFetchStarts[sessionId] = token.generation
            const rootRunIds = () => Object.entries(this.localState.agentRunStates)
                .filter(([, entry]) => entry.rootSessionId === sessionId).map(([agentId]) => agentId)
            const previous = rootRunIds()
            let outcome = 'failed'
            let agents = []
            const refusal = captureRefusalTarget(id => this.sessions?.[id], sessionId)
            try {
                // One start per request: a re-issue takes its own.
                const requestStartedAt = performance.now()
                const response = await apiFetch(`/api/projects/${projectId}/sessions/${sessionId}/subagents/`)
                if (response.ok) {
                    agents = (await response.json()).map(agent => {
                        const recorded = recordedCostsFor(agent.agent_id, requestStartedAt)
                        return recorded ? { ...agent, ...recorded } : agent
                    })
                    // Checked here: ``applyAgentSnapshot`` returns [] for a discard
                    // and for an empty tree alike.
                    if (this.localState.agentFetches[sessionId] !== token.generation) {
                        outcome = 'discarded'
                    } else {
                        applyAgentSnapshot(this.localState, sessionId, agents, token)
                        outcome = 'applied'
                    }
                } else {
                    await applyUnavailableRefusal(response, refusal)
                }
            } catch (error) {
                console.error('Failed to fetch subagents state:', error)
            } finally {
                // The answer is in — including "this session has no agent", and
                // including a failed read (no link will ever arrive from it).
                // Gates the Orchestration tab's agent view against a redirect
                // that would fire before the tree is known.
                this.localState.agentLoaded[sessionId] = true
                // The root enters `agentLoaded`: read its subagent rows a reconnect marked.
                this.readStaleSubagentRowsOfRoot(sessionId)
            }
            if (
                outcome === 'discarded' && !reissued && this.localState.sessions[sessionId]?.itemsFetched
                && this.localState.agentFetchStarts[sessionId] === token.generation
            ) {
                return this.fetchSubagentsState(projectId, sessionId, { reissued: true })
            }
            if (outcome === 'applied') {
                // A run state the snapshot deleted leaves no phantom "working" state.
                for (const agentId of previous) {
                    if (!this.localState.agentRunStates[agentId]) this.removeSyntheticProcessState(agentId)
                }
                // A direct patch, like `applyStatisticsCosts`: never a partial row
                // through `updateSession`, never a new row. Only the cost keys the
                // entry carries: an older backend sends no `self_cost` /
                // `subagents_cost`, and a missing key must not null a correct row value.
                const costKeys = ['self_cost', 'subagents_cost', 'total_cost']
                const rows = agents.filter(agent => this.sessions[agent.agent_id]
                    && costKeys.some(key => Object.hasOwn(agent, key)))
                if (rows.length) {
                    this.$patch(state => {
                        for (const agent of rows) {
                            const costs = rowCosts(agent)
                            const row = state.sessions[agent.agent_id]
                            for (const key of costKeys) {
                                if (Object.hasOwn(agent, key)) row[key] = costs[key]
                            }
                        }
                    })
                }
            }
            for (const agentId of rootRunIds()) this.applyAgentRunState(agentId)
        },

        /**
         * Re-hydrate the derived link caches (tool states, subagent links,
         * workflow links) for a single already-loaded session.
         *
         * These caches are normally filled once on first load (SessionItemsList)
         * and then kept live by the WS ``tool_state`` / ``agent_link_created`` /
         * ``workflow_link_created`` broadcasts. Two situations leave them stale
         * with no live signal to fix them, so a tool spinner keeps spinning even
         * though the matching tool_result rows are present:
         *   - a WebSocket outage drops the broadcasts (the watcher never replays
         *     a line it already processed), and
         *   - a session whose compute lagged behind its items had its links built
         *     after the (dropped) broadcasts, or by the batch compute which does
         *     not broadcast at all.
         * Pulling the authoritative counts from the REST endpoints settles them.
         *
         * Tool states are refreshed first, then the subagent snapshot (it carries
         * each agent's run state; it does not read ``toolStates``).
         * Subagent / workflow links only exist on parent sessions — mirror the
         * first-load gating in ``SessionItemsList``.
         */
        async refreshSessionToolStates(projectId, sessionId) {
            await this.fetchToolStates(projectId, sessionId)
            const session = this.sessions[sessionId]
            if (session && !session.parent_session_id) {
                await this.fetchSubagentsState(projectId, sessionId)
                if (session.has_workflows) {
                    await this.fetchWorkflowLinks(projectId, sessionId)
                }
            }
        },

        /**
         * Refresh the link caches (see :meth:`refreshSessionToolStates`) for
         * EVERY session whose items are currently loaded — the only sessions
         * that can render a tool spinner. Called after a WebSocket reconnect so
         * the ``tool_state`` / ``agent_link_created`` broadcasts dropped during
         * the outage are recovered everywhere they matter, not just for the
         * focused session (other open panes, or sessions whose mtime read
         * unchanged because a concurrent ``session_updated`` refreshed it).
         */
        async refreshAllLoadedToolStates() {
            const refs = []
            for (const [sessionId, local] of Object.entries(this.localState.sessions)) {
                if (!local?.itemsFetched || isLaunchedEphemeral(this.sessions[sessionId])) continue
                const projectId = this.sessions[sessionId]?.project_id
                if (projectId) refs.push({ projectId, sessionId })
            }
            await Promise.allSettled(
                refs.map(({ projectId, sessionId }) => this.refreshSessionToolStates(projectId, sessionId)),
            )
            // Cards whose last fetch failed during the outage retry on this bump.
            this.connectionEpoch++
        },

        // Process state actions

        _patchProcessState(sessionId, snapshot) {
            const existing = this.processStates[sessionId]
            if (!existing) {
                this.processStates[sessionId] = snapshot
                return
            }
            // A real process replaces synthetic fields without replacing its identity.
            for (const key of Object.keys(existing)) {
                if (!Object.hasOwn(snapshot, key)) delete existing[key]
            }
            for (const [key, value] of Object.entries(snapshot)) {
                if (!jsonValuesEqual(existing[key], value)) existing[key] = value
            }
        },

        /**
         * Optimistically mark a session as "stopping" so the spinner reacts to
         * the click immediately, before the backend confirms. The backend is the
         * source of truth from here on: it carries the flag on every
         * `process_state` and in the `active_processes` snapshot, so the spinner
         * survives a WS reconnect / page refresh and only drops when the process
         * actually dies (entry removed). No-op if there is no active process.
         * @param {string} sessionId
         */
        setSessionStopping(sessionId) {
            const ps = this.processStates[sessionId]
            if (!ps) return
            ps.stopping = true
        },

        /**
         * Forget a session's process: its ``processStates`` entry, its streaming
         * blocks and buffers, and the drafts of answers to its pending requests.
         * Used when the process dies, and when the session goes hidden (no state
         * will ever arrive for it again). Does not recompute visual items: the
         * caller decides.
         * @param {string} sessionId
         */
        _dropProcessState(sessionId) {
            // Remove dead processes from the map
            delete this.processStates[sessionId]
            // A missing root process cannot keep its subagents alive.
            for (const [agentId, entry] of Object.entries(this.localState.agentRunStates)) {
                if (entry.rootSessionId === sessionId) this.applyAgentRunState(agentId)
            }
            // Clean up any lingering streaming blocks and buffers
            const lingering = this.localState.streamingBlocks[sessionId]
            if (lingering) {
                for (const block of lingering.blocks) {
                    clearBlockInactivityTimer(block)
                }
            }
            destroySessionBuffers(sessionId)
            delete this.localState.streamingBlocks[sessionId]
            // No working line without a process: release its tool-card probe (it holds the
            // items) and its tools copy now, even when the session's rebuild is deferred.
            delete this.localState.workingToolVisibility?.[sessionId]
            delete this.localState.workingTools?.[sessionId]
            // The process is gone, and so are its pending requests and the
            // forms that carried them — drop whatever answers the user had
            // started typing into them. Waiting for the next
            // ``active_processes`` sweep would leave them behind for as
            // long as this tab stays connected.
            sweepPendingRequestDrafts(new Set(), Date.now(), sessionId).catch(err =>
                console.warn('Failed to sweep pending request drafts from IndexedDB:', err)
            )
        },

        /**
         * Set process state for a session (from WebSocket process_state message).
         * Removes the entry when state is 'dead'.
         * @param {string} sessionId
         * @param {string} projectId - The project ID this session belongs to
         * @param {string} state - 'starting' | 'assistant_turn' | 'user_turn' | 'dead'
         * @param {object} extra - Additional fields: provider, started_at, state_changed_at, memory, error, pending_requests, session_title, project_name
         */
        setProcessState(sessionId, projectId, state, extra = {}) {
            const previousState = this.processStates[sessionId]?.state
            // Tools belong to one process/turn lifetime, not only to a state name.
            const sameTurn = state === previousState && !this.processStates[sessionId]?.synthetic
                && (extra.started_at || null) === this.processStates[sessionId]?.started_at
                && (extra.state_changed_at || null) === this.processStates[sessionId]?.state_changed_at
            // Signature of the USER_TURN bottom status line (background shells,
            // active crons) before the update — see the recompute at the end.
            const nowSeconds = Date.now() / 1000
            const previousBackgroundStatusKey = backgroundWorkStatusKey(this.processStates[sessionId], nowSeconds)
            const wasAssistantTurn = previousState === PROCESS_STATE.ASSISTANT_TURN
            const wasStarting = previousState === PROCESS_STATE.STARTING
            // Signature of what the working row carries, before the update (see the end), and of
            // the tools its line shows (a copy outside the row, see syncWorkingTools).
            const workingSignature = () => {
                const current = this.processStates[sessionId]
                return JSON.stringify([current?.label ?? null, current?.label_ui_message ?? null])
            }
            const workingToolsSignature = () => {
                const current = this.processStates[sessionId]
                return JSON.stringify([current?.tools ?? [], current?.lastStartedToolId ?? null])
            }
            const previousWorkingSignature = workingSignature()
            const previousWorkingToolsSignature = workingToolsSignature()
            // Keep an in-flight "stopping" flag across non-dead transitions so
            // the spinner reflects the whole kill, not just the first state
            // change the interrupt produces (e.g. assistant_turn → user_turn).
            // The backend carries `stopping` on the message; we OR it with the
            // optimistic local flag so neither a not-yet-confirmed click nor a
            // pre-kill broadcast can drop it. It only clears on `dead` below.
            const wasStopping = this.processStates[sessionId]?.stopping === true
            // Status-line override (WorkingAssistantMessage's text: "compacting",
            // "waiting for 2 subagents", …). The backend recomputes it on every
            // snapshot, so when it says something that value wins — including
            // right after a reconnect or a page load, where the one-shot
            // `process_label` message that carried it is long gone.
            //
            // It is omitted from the payload when there is none, which is also
            // what a plain state refresh looks like — so fall back to the label
            // already on screen when the state itself did not change. Wiping is
            // the intended behaviour on a real transition (that IS how a label
            // disappears at turn end), but a pending request landing, a memory
            // or title update, a `stopping` flag all re-broadcast the same state
            // mid-work and must not drop a label the agent still considers
            // current.
            const keptLabel = state === previousState
                ? this.processStates[sessionId]?.label ?? null
                : null

            if (state === 'dead') {
                // The turn ended with the process: check its mid-turn bubbles.
                if (wasAssistantTurn) this._scheduleMidTurnOrphanCheck(sessionId)
                this._dropProcessState(sessionId)
            } else {
                this._patchProcessState(sessionId, {
                    state,
                    project_id: projectId,
                    provider: extra.provider || null,
                    started_at: extra.started_at || null,
                    state_changed_at: extra.state_changed_at || null,
                    memory: extra.memory || null,
                    error: extra.error || null,
                    error_ui_message: extra.error_ui_message || null,
                    pending_requests: withAutoDenyDeadlines(
                        extra.pending_requests || [],
                        Date.now(),
                        this.processStates[sessionId]?.pending_requests,
                    ),
                    active_crons: extra.active_crons || null,
                    session_title: extra.session_title || null,
                    project_name: extra.project_name || null,
                    // Provider/mode-specific live bag (e.g. hybrid's
                    // {mode, terminal_blocked}). The options arg is itself
                    // named ``extra``; ``extra.extra`` is the serialized field.
                    extra: extra.extra || null,
                    tools: Array.isArray(extra.active_tools) ? extra.active_tools
                        : sameTurn ? this.processStates[sessionId]?.tools || [] : [],
                    lastStartedToolId: Object.hasOwn(extra, 'last_started_tool_id') ? extra.last_started_tool_id || null
                        : sameTurn ? this.processStates[sessionId]?.lastStartedToolId || null : null,
                    // Backend truth OR optimistic local flag (see `wasStopping`).
                    stopping: extra.stopping === true || wasStopping,
                    // Backend truth when it carries one, else the label already
                    // on screen (see `keptLabel`).
                    label: extra.label ?? keptLabel,
                    label_ui_message: extra.label != null ? extra.label_ui_message || null
                        : keptLabel ? this.processStates[sessionId]?.label_ui_message || null : null,
                    // Always recomputed by the backend for the snapshot, so its
                    // absence means "nothing runs in the background".
                    background_work_in_progress: extra.background_work_in_progress || null,
                    // The sessions that spawned this one, parent first, up to
                    // the spawn root (Orchestration tab). Absent = spawned by none.
                    // An optimistic state (no backend frame yet) keeps the known
                    // chain: spawned_by never changes.
                    spawn_ancestors: extra.spawn_ancestors ?? this.processStates[sessionId]?.spawn_ancestors ?? [],
                })

                // Auto-unarchive: running and archived are mutually exclusive.
                // But a stop-in-progress is NOT a start: the `stopping`
                // process_state broadcast before the (up-to-30s) kill must not
                // resurrect the session the user just archived (archiving stops
                // the process, which emits exactly this non-dead broadcast).
                // Only a genuine (re)start (stopping=false) un-archives.
                const session = this.sessions[sessionId]
                if (session?.archived && projectId && !this.processStates[sessionId].stopping) {
                    this.setSessionArchived(projectId, sessionId, false)
                }

                // A turn that ends without a clean stream end (soft interrupt,
                // turn error) strands its in-flight blocks: the SDK cuts the
                // stream mid-block, so neither stream_block_stop (the thinking
                // spinner keeps spinning) nor stream_block_end (uuid stays
                // null, so no real item can ever retire the block) will
                // arrive. Drop those orphans when the session leaves
                // assistant_turn. The recompute below always fires for this
                // transition, repainting without the synthetic block.
                // The mid-turn bubbles whose real line never comes become failed
                // bubbles after a grace delay (_scheduleMidTurnOrphanCheck).
                if (wasAssistantTurn && state !== PROCESS_STATE.ASSISTANT_TURN) {
                    this._dropOrphanedStreamingBlocks(sessionId)
                    this._scheduleMidTurnOrphanCheck(sessionId)
                }
            }

            // Run evidence can arrive before the root's process state. Apply it
            // again when that process becomes available, including USER_TURN.
            if (state !== PROCESS_STATE.DEAD) {
                for (const [agentId, entry] of Object.entries(this.localState.agentRunStates)) {
                    if (entry.rootSessionId === sessionId) this.applyAgentRunState(agentId)
                }
            }

            // Recompute visual items when isAssistantTurn or isStarting changes
            // (controls the synthetic working/starting messages and conversation mode filtering)
            const isStarting = state === PROCESS_STATE.STARTING
            const isAssistantTurn = state === PROCESS_STATE.ASSISTANT_TURN
            if (wasAssistantTurn !== isAssistantTurn || wasStarting !== isStarting) {
                this.recomputeVisualItems(sessionId)
            } else if (isAssistantTurn && this.localState.sessionVisualItems[sessionId]
                && workingSignature() !== previousWorkingSignature) {
                // A same-state refresh that changes the label must reach the working
                // row: no later recompute is due (DEBUG_ONLY appends skip theirs).
                this.recomputeVisualItems(sessionId)
            } else if (
                // Same for the USER_TURN bottom status line: a cron added or
                // removed, a stop (user_turn → dead) — only for a rendered list.
                this.localState.sessionVisualItems[sessionId]
                && backgroundWorkStatusKey(this.processStates[sessionId], nowSeconds) !== previousBackgroundStatusKey
            ) {
                this.recomputeVisualItems(sessionId)
            } else if (isAssistantTurn && this.localState.sessionVisualItems[sessionId]
                && workingToolsSignature() !== previousWorkingToolsSignature) {
                // A same-state refresh that changes only the tools reaches the working line
                // through its copy, without a rebuild.
                this.syncWorkingTools(sessionId)
            }
        },

        /**
         * Initialize process states from WebSocket active_processes message.
         * Called on connection to sync with backend.
         * @param {Array<{session_id: string, project_id: string, state: string, started_at?: number, state_changed_at?: number, memory?: number, session_title?: string, project_name?: string}>} processes
         */
        setActiveProcesses(processes) {
            // Stamped before anything else: the draft sweep at the bottom uses
            // it as the cut-off for "could this entry have been in the
            // snapshot?".
            const snapshotAt = Date.now()

            // Sessions showing synthetic/live UI before the rebuild. Neither
            // clearing streaming blocks nor ending an assistant turn recomputes
            // visual items on its own, so after a reconnect a session that was
            // streaming (or mid-turn) when the socket dropped keeps its stale
            // "thinking" block / working placeholder on screen until some
            // unrelated event recomputes it (the "frozen until manual reload"
            // reconnect bug). Collect them now; recompute after the rebuild.
            const sessionsToRecompute = new Set(Object.keys(this.localState.streamingBlocks))
            // Signatures of the USER_TURN bottom status lines (background
            // shells, active crons) before the rebuild: a session whose line
            // appears, changes or goes away is recomputed too.
            const nowSeconds = snapshotAt / 1000
            const previousBackgroundStatusKeys = new Map()
            // Sessions in an assistant turn before the rebuild: a turn that ended
            // while the socket was down schedules its mid-turn orphan check below.
            const previousAssistantTurns = []
            for (const [sid, st] of Object.entries(this.processStates)) {
                if (st.state === PROCESS_STATE.ASSISTANT_TURN || st.state === PROCESS_STATE.STARTING) {
                    sessionsToRecompute.add(sid)
                }
                if (st.state === PROCESS_STATE.ASSISTANT_TURN) previousAssistantTurns.push(sid)
                const key = backgroundWorkStatusKey(st, nowSeconds)
                if (key !== null) previousBackgroundStatusKeys.set(sid, key)
            }

            // Reconcile the authoritative snapshot without invalidating every consumer.
            const liveIds = new Set(processes.filter(p => p.state !== 'dead').map(p => p.session_id))
            for (const id of Object.keys(this.processStates)) {
                if (!liveIds.has(id) && !(this.processStates[id].synthetic && this.localState.agentRunStates[id])) {
                    delete this.processStates[id]
                }
            }
            // Clear stale streaming blocks and buffers from previous connection
            destroyAllBuffers()
            this.localState.streamingBlocks = {}
            for (const p of processes) {
                // Only add non-dead processes
                if (p.state !== 'dead') {
                    this._patchProcessState(p.session_id, {
                        state: p.state,
                        project_id: p.project_id,
                        provider: p.provider || null,
                        started_at: p.started_at || null,
                        state_changed_at: p.state_changed_at || null,
                        memory: p.memory || null,
                        error: p.error || null,
                        error_ui_message: p.error_ui_message || null,
                        pending_requests: withAutoDenyDeadlines(
                            p.pending_requests || [],
                            snapshotAt,
                            this.processStates[p.session_id]?.pending_requests,
                        ),
                        active_crons: p.active_crons || null,
                        session_title: p.session_title || null,
                        project_name: p.project_name || null,
                        // Provider/mode-specific live bag (hybrid's
                        // {mode, terminal_blocked}) — kept in the initial
                        // snapshot so a late-opened client sees it too.
                        extra: p.extra || null,
                        tools: Array.isArray(p.active_tools) ? p.active_tools : [],
                        lastStartedToolId: p.last_started_tool_id || null,
                        // Restore an in-flight stop from the snapshot so the
                        // spinner survives this (re)connect / page refresh.
                        stopping: p.stopping === true,
                        // Same for the status-line override: the agent
                        // recomputes it for every snapshot, so a client that
                        // arrives while a turn is held for background work
                        // learns why instead of showing a bare "thinking".
                        label: p.label || null,
                        label_ui_message: p.label_ui_message || null,
                        // What still runs behind the agent (subagents,
                        // background shells, …), whatever `state` says.
                        // Recomputed for every snapshot; null when nothing.
                        background_work_in_progress: p.background_work_in_progress || null,
                        // Parent first, up to the spawn root (Orchestration tab).
                        spawn_ancestors: p.spawn_ancestors || [],
                    })

                    // Auto-unarchive: running and archived are mutually exclusive.
                    // Skip a stopping process (see handleProcessState): a
                    // stop-in-progress snapshot landing during the kill window
                    // (or a reconnect mid-archive) must not undo a fresh archive.
                    const session = this.sessions[p.session_id]
                    if (session?.archived && p.project_id && p.stopping !== true) {
                        this.setSessionArchived(p.project_id, p.session_id, false)
                    }
                }
            }
            // Re-apply stored synthetic run states so they survive a reconnect
            // and an ``active_processes`` that
            // lands after the snapshot (a real process state is never overwritten).
            for (const agentId of Object.keys(this.localState.agentRunStates)) {
                this.applyAgentRunState(agentId)
            }
            // Turns that ended while the socket was down: the session left the
            // snapshot (dead) or its state was patched out of the assistant turn.
            for (const sid of previousAssistantTurns) {
                if (this.processStates[sid]?.state !== PROCESS_STATE.ASSISTANT_TURN) this._scheduleMidTurnOrphanCheck(sid)
            }

            // Recompute the sessions we touched now that streaming blocks are
            // gone and process states match the server: drops orphaned synthetic
            // streaming items and stale working/starting placeholders left over
            // from a turn that ended (or got cut) while the socket was down.
            // Only sessions with a cached visual list can be showing a stale
            // synthetic item, so skip the rest (recomputeVisualItems would
            // otherwise materialise an empty entry for never-rendered sessions).
            // Also recompute every session whose USER_TURN bottom status line
            // appeared, changed or went away with the rebuild.
            for (const sid of new Set([...previousBackgroundStatusKeys.keys(), ...Object.keys(this.processStates)])) {
                const key = backgroundWorkStatusKey(this.processStates[sid], nowSeconds)
                if (key !== (previousBackgroundStatusKeys.get(sid) ?? null)) sessionsToRecompute.add(sid)
            }
            for (const sid of sessionsToRecompute) {
                if (this.localState.sessionVisualItems[sid]) {
                    this.recomputeVisualItems(sid)
                }
            }

            // Garbage-collect the pending-request drafts (utils/
            // pendingRequestDraftStorage.js). This snapshot is the only moment
            // the client knows the COMPLETE set of live requests, so it is the
            // authoritative sweep: after a backend restart every process is
            // gone, the snapshot is empty, and the whole store is dropped.
            // ``snapshotAt`` keeps a draft written for a request that appeared
            // after the snapshot was built — it cannot be in ``liveKeys``, but
            // it is not stale either.
            const liveKeys = new Set()
            for (const p of processes) {
                if (p.state === 'dead') continue
                for (const request of p.pending_requests || []) {
                    liveKeys.add(liveDraftKey(p.session_id, request.request_id))
                }
            }
            sweepPendingRequestDrafts(liveKeys, snapshotAt).catch(err =>
                console.warn('Failed to sweep pending request drafts from IndexedDB:', err)
            )
        },

        // ── Streaming blocks ─────────────────────────────────────────────

        /**
         * Handle a stream_block_start event from the SDK.
         * Creates or resets the streaming state for this session/message,
         * then adds the new block entry.
         */
        streamBlockStart(sessionId, messageId, blockIndex, blockType) {
            const replacement = this._findStreamingReplacement(sessionId, messageId, { blockIndex, blockType, uuid: null })
            if (replacement) {
                const retired = this._retireStreamingBlocks(sessionId, [replacement])
                if (retired.length) this.recomputeVisualItems(sessionId)
                return
            }
            const existing = this.localState.streamingBlocks[sessionId]
            if (existing?.messageId === messageId && existing.blocks.some(block => block.blockIndex === blockIndex)) return
            const publicationIdentity = createStreamPublicationIdentity(sessionId, messageId, blockIndex)
            if (!existing || existing.messageId !== messageId) {
                // New message — start fresh (destroy any old buffers).
                // Before dropping the previous entry we close any of its
                // streaming detailKeys we may have left open: the next
                // synthetic block will land at the same negative ``lineNum``
                // and ``Reasoning.vue`` / ``ThinkingContent.vue`` initialize
                // ``isOpen`` from ``isDetailOpen``, so a stale ``true`` from
                // the previous reasoning would auto-open the next one.
                // ``_retireStreamingBlocks`` does the same reset when the
                // real SessionItem arrives — this branch handles the race
                // where the next stream starts before the previous JSONL
                // line lands (typical for back-to-back Codex reasonings).
                if (existing) {
                    const { baseLineNum } = SYNTHETIC_ITEM.STREAMING_BLOCK
                    for (const oldBlock of existing.blocks) {
                        clearBlockInactivityTimer(oldBlock)
                        this.setDetailOpen(
                            sessionId,
                            `line:${baseLineNum - oldBlock.blockIndex}:0`,
                            false,
                        )
                    }
                }
                destroySessionBuffers(sessionId)
                this.localState.streamingBlocks[sessionId] = {
                    messageId,
                    blocks: [{ blockIndex, blockType, text: '', displayedText: '', stopped: false, uuid: null, publicationIdentity }],
                }
            } else {
                // Same message, additional block (e.g. thinking then text)
                existing.blocks.push({ blockIndex, blockType, text: '', displayedText: '', stopped: false, uuid: null, publicationIdentity })
            }

            // Initialize the adaptive buffer for this block
            initBuffer(sessionId, blockIndex, (displayedText) => {
                const current = this.localState.streamingBlocks[sessionId]
                if (current?.messageId !== messageId ||
                    current.blocks.find(block => block.blockIndex === blockIndex)?.publicationIdentity !== publicationIdentity) return
                this._onBufferDrain(sessionId, blockIndex, displayedText)
            }, { messageId, publicationIdentity, active: false, visibilityManaged: true })

            this.recomputeVisualItems(sessionId)
        },

        /**
         * Handle a stream_block_delta event — append text to the current block.
         * Feeds the delta into the adaptive buffer which drains it smoothly
         * via requestAnimationFrame, patching the visual item on each frame.
         */
        streamBlockDelta(sessionId, messageId, blockIndex, text) {
            const streaming = this.localState.streamingBlocks[sessionId]
            if (!streaming || streaming.messageId !== messageId) return
            const block = streaming.blocks.find(b => b.blockIndex === blockIndex)
            if (!block) return

            block.text += text
            feedDelta(sessionId, blockIndex, text)

            // (Re)arm the inactivity timer for text blocks. If the SDK goes
            // quiet for STREAM_BLOCK_INACTIVITY_MS we'll flip ``stopped`` so
            // the WorkingAssistantMessage indicator reappears, even though
            // ``item/completed`` from Codex may still be seconds away. If a
            // delta arrives after the flip, we revert ``stopped`` back to
            // false so the indicator hides again while new content streams.
            // Thinking blocks are excluded: they don't gate the
            // WorkingAssistantMessage (``hasActiveTextStreaming`` only looks
            // at text blocks).
            if (block.blockType === 'text') {
                clearBlockInactivityTimer(block)
                if (block.stopped) {
                    block.stopped = false
                    this.recomputeVisualItems(sessionId)
                }
                block._inactivityTimer = setTimeout(() => {
                    block._inactivityTimer = null
                    if (block.stopped) return
                    block.stopped = true
                    this.recomputeVisualItems(sessionId)
                }, STREAM_BLOCK_INACTIVITY_MS)
            }
        },

        /**
         * Buffer drain callback — patches the streaming visual item with
         * the currently displayed text. Called from requestAnimationFrame
         * by the adaptive buffer.
         * @private
         */
        _onBufferDrain(sessionId, blockIndex, displayedText) {
            const streaming = this.localState.streamingBlocks[sessionId]
            if (!streaming) return
            const block = streaming.blocks.find(b => b.blockIndex === blockIndex)
            if (!block) return

            block.displayedText = displayedText

            const { baseLineNum, kind: streamingSyntheticKind } = SYNTHETIC_ITEM.STREAMING_BLOCK
            const targetLineNum = baseLineNum - blockIndex
            const row = this.localState.visualItemCache[sessionId]?.get(targetLineNum)
            if (!row || row.syntheticKind !== streamingSyntheticKind || row.publicationIdentity !== block.publicationIdentity) return

            const previousContent = getParsedContent(row)?.message?.content?.[0]
            if (block.blockType === 'thinking'
                ? previousContent?.thinking === displayedText && previousContent.streaming === !block.stopped
                : previousContent?.text === displayedText) return

            const contentBlock = block.blockType === 'thinking'
                ? { type: 'thinking', thinking: displayedText, streaming: !block.stopped }
                : { type: 'text', text: displayedText }
            const newParsed = {
                type: 'assistant',
                syntheticKind: streamingSyntheticKind,
                message: { role: 'assistant', content: [contentBlock] },
            }

            setParsedContent(row, newParsed)
        },

        /**
         * Handle a stream_block_stop event — mark the block as stopped (text
         * is final but uuid not yet known). Flushes the buffer then triggers
         * recompute because the WorkingAssistantMessage visibility depends
         * on this flag.
         */
        streamBlockStop(sessionId, messageId, blockIndex) {
            const streaming = this.localState.streamingBlocks[sessionId]
            if (!streaming || streaming.messageId !== messageId) return
            const block = streaming.blocks.find(b => b.blockIndex === blockIndex)
            if (block) {
                // Don't flush the buffer here — let it keep draining naturally.
                // The remaining chars will be displayed over the next few hundred ms
                // before the real item arrives and retires the block.
                clearBlockInactivityTimer(block)
                block.stopped = true
                this.recomputeVisualItems(sessionId)
            }
        },

        /**
         * Handle a stream_block_end event — record the uuid so we can match
         * the real SessionItem when it arrives from the watcher.
         *
         * Also handles a race condition: the watcher's session_items_added may
         * arrive BEFORE this end event. In that case, _retireStreamingBlocks
         * can retire Codex blocks through their durable ID. Claude completion
         * supplies the block UUID needed to match already-loaded content.
         */
        streamBlockEnd(sessionId, messageId, blockIndex, uuid) {
            const streaming = this.localState.streamingBlocks[sessionId]
            if (!streaming || streaming.messageId !== messageId) return
            const block = streaming.blocks.find(b => b.blockIndex === blockIndex)
            if (!block) return
            block.uuid = uuid

            const replacement = this._findStreamingReplacement(sessionId, messageId, block)
            if (replacement) {
                const retired = this._retireStreamingBlocks(sessionId, [replacement])
                if (retired.length) this.recomputeVisualItems(sessionId)
            }
        },

        /**
         * Find a persisted replacement during a stream start or end event.
         * Content hydration makes metadata-only placeholders eligible later.
         */
        _findStreamingReplacement(sessionId, messageId, block) {
            const provider = this.getSession(sessionId)?.provider ?? this.processStates[sessionId]?.provider
            const helpers = getProviderHelpers(provider)
            if (!helpers) return null
            // Read the raw array: at a block's start the real line does not exist yet, so the
            // scan usually covers every line, and through the reactive proxy that costs more
            // than a hundred ms on a big session. The item found is only read by the caller.
            const items = toRaw(this.sessionItems[sessionId]) ?? []
            for (let i = items.length - 1; i >= 0; i--) {
                const item = items[i]
                if (item && helpers.matchesStreamingBlock(getParsedContent(item), item.kind, messageId, block)) return item
            }
            return null
        },

        /**
         * Retire blocks through the provider's durable identity after content arrives.
         * Return line pairs before the caller recomputes the visual items.
         */
        _retireStreamingBlocks(sessionId, newItems) {
            const streaming = this.localState.streamingBlocks[sessionId]
            if (!streaming) return []

            // Retired (streamingLineNum, realLineNum) pairs, returned so the UI
            // can bridge the swap (carry the streamed item's measured height
            // over to the real item before the recompute renders it).
            const retired = []

            const provider = this.getSession(sessionId)?.provider ?? this.processStates[sessionId]?.provider
            const helpers = getProviderHelpers(provider)
            if (!helpers) return retired

            for (const item of newItems) {
                const parsed = getParsedContent(item)
                const idx = streaming.blocks.findIndex(block =>
                    helpers.matchesStreamingBlock(parsed, item.kind, streaming.messageId, block))
                if (idx !== -1) {
                    const block = streaming.blocks[idx]
                    retired.push({
                        streamingLineNum: SYNTHETIC_ITEM.STREAMING_BLOCK.baseLineNum - block.blockIndex,
                        realLineNum: item.line_num,
                    })

                    // Transfer wa-details open state from streaming to real item
                    if (block.blockType === 'thinking') {
                        const { baseLineNum } = SYNTHETIC_ITEM.STREAMING_BLOCK
                        const streamingDetailKey = `line:${baseLineNum - block.blockIndex}:0`
                        if (this.isDetailOpen(sessionId, streamingDetailKey)) {
                            // The real item's detailKey depends on the provider:
                            //   - Codex: the JSONL line itself *is* the reasoning
                            //     item (kind=reasoning), mono-block, ``:0`` suffix.
                            //   - Claude: the thinking sits inside an
                            //     assistant_message's content array; look up its
                            //     position to build ``line:${lineNum}:${idx}``.
                            let targetKey = null
                            if (item.kind === 'reasoning') {
                                targetKey = `line:${item.line_num}:0`
                            } else {
                                const content = parsed?.message?.content
                                if (Array.isArray(content)) {
                                    const thinkingIdx = content.findIndex(c => c.type === 'thinking')
                                    if (thinkingIdx !== -1) {
                                        targetKey = `line:${item.line_num}:${thinkingIdx}`
                                    }
                                }
                            }
                            if (targetKey) {
                                this.setDetailOpen(sessionId, targetKey, true)
                            }
                            this.setDetailOpen(sessionId, streamingDetailKey, false)
                        }
                        const eventSegment = this.localState.sessionEventSegments?.[sessionId]?.find(segment => segment.members.includes(
                            SYNTHETIC_ITEM.STREAMING_BLOCK.baseLineNum - block.blockIndex))
                        if (eventSegment) {
                            const content = parsed?.message?.content
                            const contentIndex = item.kind === 'reasoning' ? null
                                : Array.isArray(content) ? content.findIndex(part => part.type === 'thinking') : null
                            this.localState.sessionEventRetired[sessionId] ||= []
                            this.localState.sessionEventRetired[sessionId].push({
                                streamingLineNum: SYNTHETIC_ITEM.STREAMING_BLOCK.baseLineNum - block.blockIndex,
                                realLineNum: item.line_num, contentIndex, expanded: eventSegment.expanded,
                            })
                        }
                        // Transfer expandedGroups state for fake-group case.
                        // If this thinking block was its own group_head (fake group)
                        // and the user expanded it, migrate that entry to the real
                        // item's group_head so expansion persists across the swap.
                        const expanded = this.localState.sessionExpandedGroups[sessionId]
                        if (expanded && expanded.length > 0) {
                            const streamingLineNum = SYNTHETIC_ITEM.STREAMING_BLOCK.baseLineNum - block.blockIndex
                            const idxInExpanded = expanded.indexOf(streamingLineNum)
                            if (idxInExpanded !== -1) {
                                // Determine the real group_head this thinking block
                                // belongs to. Look at the real item's group_head; if
                                // null (no group), drop the entry; else add the real
                                // group_head if not already there.
                                const realGroupHead = item.group_head
                                expanded.splice(idxInExpanded, 1)
                                if (realGroupHead != null && !expanded.includes(realGroupHead)) {
                                    expanded.push(realGroupHead)
                                }
                            }
                        }
                    }

                    clearBlockInactivityTimer(block)
                    flushBuffer(sessionId, block.blockIndex)
                    streaming.blocks.splice(idx, 1)
                }
            }

            // If all blocks retired, clean up
            if (streaming.blocks.length === 0) {
                destroySessionBuffers(sessionId)
                delete this.localState.streamingBlocks[sessionId]
            }

            return retired
        },

        /**
         * Drop streaming blocks that never got their ``stream_block_end``
         * (``uuid`` still null) — orphans of a turn cut mid-stream (soft
         * interrupt, turn error). Nothing will ever stop or retire them.
         *
         * Blocks WITH a uuid are kept: stream events are ordered before the
         * process_state broadcast on the WS, so at turn end a properly ended
         * block already has its uuid and is awaiting normal retirement by
         * the real item — dropping it would flash the content away on every
         * turn end. Content hydration retires ended blocks through durable identity.
         *
         * Called from ``setProcessState`` when a session leaves
         * assistant_turn; the caller's recompute repaints the visual items.
         */
        _dropOrphanedStreamingBlocks(sessionId) {
            const streaming = this.localState.streamingBlocks[sessionId]
            if (!streaming) return

            const { baseLineNum } = SYNTHETIC_ITEM.STREAMING_BLOCK
            const expanded = this.localState.sessionExpandedGroups[sessionId]
            const remaining = []
            for (const block of streaming.blocks) {
                if (block.uuid === null) {
                    clearBlockInactivityTimer(block)
                    flushBuffer(sessionId, block.blockIndex)
                    // Close the streaming detail key and drop the
                    // expandedGroups entry, so a stale
                    // ``true`` doesn't auto-open the next block landing at
                    // the same synthetic lineNum.
                    if (block.blockType === 'thinking') {
                        const streamingLineNum = baseLineNum - block.blockIndex
                        this.setDetailOpen(sessionId, `line:${streamingLineNum}:0`, false)
                        if (this.localState.sessionEventSegments?.[sessionId]) {
                            this.localState.sessionEventSegments[sessionId] = this.localState.sessionEventSegments[sessionId]
                                .map(segment => segment.members.includes(streamingLineNum)
                                    ? { ...segment, members: segment.members.filter(line => line !== streamingLineNum) }
                                    : segment)
                                .filter(segment => segment.members.length > 0)
                            this.localState.sessionEventRetired[sessionId] = (this.localState.sessionEventRetired[sessionId] || []).filter(transfer => transfer.streamingLineNum !== streamingLineNum)
                        }
                        if (expanded && expanded.length > 0) {
                            const idx = expanded.indexOf(streamingLineNum)
                            if (idx !== -1) expanded.splice(idx, 1)
                        }
                    }
                } else {
                    remaining.push(block)
                }
            }
            if (remaining.length === streaming.blocks.length) return

            if (remaining.length === 0) {
                destroySessionBuffers(sessionId)
                delete this.localState.streamingBlocks[sessionId]
            } else {
                streaming.blocks = remaining
            }
        },

        // Session rename action

        /**
         * Rename a session.
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         * @param {string} newTitle - The new title
         * @throws {Error} If the rename fails
         */
        async renameSession(projectId, sessionId, newTitle) {
            // Optimistic update
            const session = this.sessions[sessionId]
            const oldTitle = session?.title

            if (session) {
                session.title = newTitle
            }

            try {
                const requestStartedAt = performance.now()
                const response = await apiFetch(
                    `/api/projects/${projectId}/sessions/${sessionId}/`,
                    {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ title: newTitle })
                    }
                )

                if (!response.ok) {
                    const data = await response.json()
                    throw remoteUiError(data, data.error || i18n.global.t('session.data.errors.rename'))
                }

                const updatedSession = await response.json()
                this.updateSessionFromServer({ id: sessionId, ...updatedSession }, { requestStartedAt })

            } catch (error) {
                // Rollback on error
                if (session && oldTitle !== undefined) {
                    session.title = oldTitle
                }
                throw error
            }
        },

        /**
         * Dismiss the session's current goal (hide its footer bar). One-way:
         * there is no un-dismiss; a new goal reopens the bar naturally. The
         * target's `created_at` pins the exact goal (the backend rejects a
         * stale target if a newer goal took the last slot meanwhile, and an
         * active goal — the UI only offers the cross on a closed one).
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         * @param {string} createdAt - `created_at` of the goal being dismissed
         * @throws {Error} If the update fails
         */
        async dismissSessionGoal(projectId, sessionId, createdAt) {
            // Optimistic update: hide the bar immediately.
            const session = this.sessions[sessionId]
            const goals = session?.goals
            const target = goals?.length ? goals[goals.length - 1] : null
            const applied = target && target.created_at === createdAt && !target.dismissed
            if (applied) {
                target.dismissed = true
            }

            try {
                const requestStartedAt = performance.now()
                const response = await apiFetch(
                    `/api/projects/${projectId}/sessions/${sessionId}/`,
                    {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ dismiss_goal: createdAt })
                    }
                )

                if (!response.ok) {
                    const data = await response.json()
                    throw remoteUiError(data, data.error || i18n.global.t('session.data.errors.dismissGoal'))
                }

                const updatedSession = await response.json()
                this.updateSessionFromServer({ id: sessionId, ...updatedSession }, { requestStartedAt })

            } catch (error) {
                // Rollback on error
                if (applied) {
                    target.dismissed = false
                }
                throw error
            }
        },

        /**
         * Cancel the session's auto-resume series after a provider error
         * (design 2026-12-02-provider-error-auto-resume, §4.7). Optimistic: the
         * notice disappears at once; the backend broadcasts `session_updated`
         * when a series existed. A failure restores the previous value.
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         * @returns {Promise<boolean>} Whether a series existed.
         * @throws {Error} If the request fails
         */
        async cancelSessionAutoResume(projectId, sessionId) {
            const session = this.sessions[sessionId]
            const previous = session?.auto_resume ?? null
            if (session) session.auto_resume = null

            try {
                const response = await apiFetch(
                    `/api/projects/${encodeURIComponent(projectId)}/sessions/${encodeURIComponent(sessionId)}/auto-resume/cancel/`,
                    { method: 'POST' },
                )
                if (!response.ok) {
                    const data = await response.json().catch(() => null)
                    throw data?.error ? remoteUiError(data) : localUiError('session.autoResume.cancelError')
                }
                const data = await response.json()
                return data.cancelled === true
            } catch (error) {
                // Rollback, unless a newer value arrived meanwhile.
                const current = this.sessions[sessionId]
                if (current && current.auto_resume == null) current.auto_resume = previous
                throw error
            }
        },

        /**
         * Ask the backend to re-probe the on-disk existence of the session's
         * tracked plan documents. An entry's `exists` flag is set at
         * write-detection time from the `tool_use` line — logged before the
         * tool flushes the file — so a doc written exactly once can be recorded
         * as `missing` and stay that way until the (rare) full recompute
         * re-probes. The Plan tab fires this on activation to clear such a
         * stale flag: the backend persists + broadcasts `session_updated` only
         * when a flag actually flipped. Best-effort — failures are swallowed
         * (the flags just stay as they were). We also merge `plan_paths` from
         * the HTTP response directly (covers the hidden-session case, which
         * skips the broadcast); merging only that field avoids clobbering any
         * in-flight optimistic layout/browser_url state.
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         */
        async refreshSessionPlanExistence(projectId, sessionId) {
            try {
                const response = await apiFetch(
                    `/api/projects/${projectId}/sessions/${sessionId}/`,
                    {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ refresh_plan_existence: true })
                    }
                )
                if (!response.ok) return
                const updatedSession = await response.json()
                const cur = this.sessions[sessionId]
                if (cur && Array.isArray(updatedSession.plan_paths)) {
                    this.updateSession({ id: sessionId, plan_paths: updatedSession.plan_paths })
                }
            } catch {
                // Best-effort re-probe; a failure leaves the flags unchanged.
            }
        },

        // --- MRU (Most Recently Used) navigation tracking ---

        /**
         * Publish the ordered ids of the sessions currently shown in the sidebar.
         * Called by SessionList.vue whenever its rendered list changes, so the
         * "displayed sessions" switcher mode mirrors the screen exactly.
         * @param {string[]} ids - Session ids, in display order.
         */
        setDisplayedSessionIds(ids) {
            const previous = this.localState.displayedSessionIds
            if (previous.length === ids.length && ids.every((id, i) => id === previous[i])) return
            this.localState.displayedSessionIds = ids
        },

        /**
         * Record how many artifact bookmarks the sidebar list currently renders.
         * Called by ArtifactBookmarkList.vue whenever its rendered list changes,
         * so the `data-has-items` presence flag tracks the artifacts mode too.
         * @param {number} count - Number of bookmarks shown (search-filtered).
         */
        setDisplayedArtifactBookmarkCount(count) {
            this.localState.displayedArtifactBookmarkCount = count
        },

        /**
         * Record the current route in the MRU stack.
         * Replaces the previous entry for the same path, or for the same sessionId
         * (so each session only has one entry — the latest URL visited within it).
         * Entries without a sessionId (project pages) are deduplicated by path.
         * @param {string} path - The full route path (e.g. /project/abc/session/xyz/files)
         * @param {string|null} sessionId - The session ID from the route, or null
         */
        touchMruPath(path, sessionId) {
            const mru = this.localState.mruPaths
            // Remove previous entry for the same session (or same path if no session)
            const index = sessionId
                ? mru.findIndex(entry => entry.sessionId === sessionId)
                : mru.findIndex(entry => entry.path === path)
            if (index > -1) {
                mru.splice(index, 1)
            }
            mru.unshift({ path, sessionId })
            // Cap length to avoid unbounded growth
            if (mru.length > 100) {
                mru.length = 100
            }
        },

        /**
         * Remove all MRU entries for a given session.
         * Called when a session is hidden/removed from the store or a draft is
         * deleted — NOT on archive: archived sessions stay in the MRU so the
         * Ctrl+` switcher can switch back to them.
         * @param {string} sessionId - The session ID to remove
         */
        removeMruSession(sessionId) {
            this.localState.mruPaths = this.localState.mruPaths.filter(
                entry => entry.sessionId !== sessionId
            )
        },

        /**
         * Rekey an MRU entry from one session id to another, rewriting the id
         * segment inside its stored path. Used when a draft is promoted to a
         * provider-assigned canonical id (Codex) so the session keeps its MRU
         * slot under the new id rather than being orphaned by the draft cleanup.
         * No-op when there is no entry for ``oldId``. If an entry for ``newId``
         * already exists (e.g. a router.replace has already touched it), the
         * stale ``oldId`` entry is dropped instead of duplicated.
         * @param {string} oldId - The draft (local) session id.
         * @param {string} newId - The canonical (provider) session id.
         */
        rekeyMruSession(oldId, newId) {
            if (oldId === newId) return
            const mru = this.localState.mruPaths
            const index = mru.findIndex(entry => entry.sessionId === oldId)
            if (index === -1) return
            if (mru.some(entry => entry.sessionId === newId)) {
                // A fresher canonical entry already exists — drop the stale one.
                mru.splice(index, 1)
                return
            }
            const entry = mru[index]
            mru.splice(index, 1, {
                path: entry.path.replaceAll(oldId, newId),
                sessionId: newId,
            })
        },

        /**
         * Find the next MRU path to navigate to.
         * Returns the path of the most recent entry whose session (if any)
         * is not archived and not a subagent.
         * @param {string|null} excludeSessionId - Session to exclude (typically the one being archived)
         * @returns {string|null} The path to navigate to, or null if none found
         */
        getNextMruPath(excludeSessionId = null) {
            for (const entry of this.localState.mruPaths) {
                if (entry.sessionId === excludeSessionId) continue
                // Entries without a session (project pages) are always valid
                if (!entry.sessionId) return entry.path
                // Entries with a session: check the session is still reachable
                // (shared predicate with the Ctrl+` switcher, see above).
                if (!isSwitchableSession(this.sessions[entry.sessionId])) continue
                return entry.path
            }
            return null
        },

        /**
         * Set the archived state of a session.
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         * @param {boolean} archived - Whether to archive or unarchive
         * @param {Object} [options]
         * @param {?string} [options.knownPinned] - Pin of the session when it is not in the store.
         * @throws {Error} If the update fails
         */
        async setSessionArchived(projectId, sessionId, archived, { knownPinned } = {}) {
            // Optimistic update
            const session = this.sessions[sessionId]
            const oldArchived = session?.archived

            // Auto-unpin on archive: if archiving a pinned session and setting is enabled
            const settingsStore = useSettingsStore()
            const pinned = session ? session.pinned : knownPinned
            const shouldUnpin = archived && pinned && settingsStore.isAutoUnpinOnArchive
            const oldPinned = session?.pinned

            if (session) {
                session.archived = archived
                if (shouldUnpin) {
                    session.pinned = null
                }
            }

            // Note: archived sessions are intentionally KEPT in the MRU stack so
            // the Ctrl+` switcher can still jump back to a session you just
            // archived (the switcher's getter filters by isMruEligible, which
            // allows archived; the post-archive auto-nav fallback excludes them).

            // Build the PATCH payload
            const patchData = { archived }
            if (shouldUnpin) {
                patchData.pinned = null
            }

            try {
                const requestStartedAt = performance.now()
                const response = await apiFetch(
                    `/api/projects/${projectId}/sessions/${sessionId}/`,
                    {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(patchData)
                    }
                )

                if (!response.ok) {
                    const data = await response.json()
                    throw remoteUiError(data, data.error || i18n.global.t('session.data.errors.updateSession'))
                }

                const updatedSession = await response.json()
                this.updateSessionFromServer({ id: sessionId, ...updatedSession }, { requestStartedAt })

            } catch (error) {
                // Rollback on error
                if (session) {
                    if (oldArchived !== undefined) {
                        session.archived = oldArchived
                    }
                    if (shouldUnpin && oldPinned !== undefined) {
                        session.pinned = oldPinned
                    }
                }
                throw error
            }
        },

        /**
         * Apply a bulk-archive broadcast from the backend. Local-only:
         * marks sessions as archived in the store. Does NOT call the backend
         * (the backend already archived them). Does NOT touch pinned sessions
         * (the backend filtered them out). Archived sessions stay in the MRU
         * stack so the Ctrl+` switcher can still reach them.
         */
        applyBulkArchiveFromBroadcast(sessionIds) {
            for (const sid of sessionIds) {
                const session = this.sessions[sid]
                if (session) {
                    session.archived = true
                }
            }
        },

        /**
         * Call the bulk-archive endpoint.
         *
         * @param {Object} params
         * @param {string} params.olderThan    - ISO timestamp threshold.
         * @param {Object} params.scope        - { type: 'project'|'workspace'|'all', id: string|null }.
         * @param {string} [params.titleQuery] - If non-empty, restrict to sessions whose title (or id)
         *                                       subsequence-matches the query — same semantics as the
         *                                       sidebar filter.
         * @param {boolean} [params.includeArchivedProjects] - For workspace/all scopes, include
         *                                       sessions belonging to archived projects. Ignored
         *                                       server-side for scope='project'.
         * @param {boolean} [params.dryRun]    - If true, returns only the count.
         * @param {AbortSignal} [params.signal] - Abort signal for cancellable dry-runs.
         * @returns {Promise<{count: number, has_archived_in_scope: boolean}>}
         */
        async bulkArchiveSessions({
            olderThan,
            scope,
            titleQuery = '',
            includeArchivedProjects = false,
            dryRun = false,
            signal = null,
        }) {
            const body = {
                older_than: olderThan,
                scope: scope.type,
                dry_run: dryRun,
            }
            if (scope.type === 'project') body.project_id = scope.id
            if (scope.type === 'workspace') body.workspace_id = scope.id
            if (titleQuery) body.title_query = titleQuery
            if (includeArchivedProjects) body.include_archived_projects = true

            const res = await apiFetch('/api/sessions/bulk-archive/', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(body),
                signal,
            })
            if (!res.ok) {
                const err = await res.json().catch(() => ({}))
                throw remoteUiError(err, err.error || `HTTP ${res.status}`)
            }
            return res.json()
        },

        /**
         * Set the pin mode of a session.
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         * @param {('project'|'workspace'|'all'|null)} mode - Pin mode, or null to unpin
         * @throws {Error} If the update fails
         */
        async setSessionPinMode(projectId, sessionId, mode) {
            // Optimistic update
            const session = this.sessions[sessionId]
            const oldPinned = session?.pinned

            if (session) {
                session.pinned = mode
            }

            try {
                const requestStartedAt = performance.now()
                const response = await apiFetch(
                    `/api/projects/${projectId}/sessions/${sessionId}/`,
                    {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ pinned: mode })
                    }
                )

                if (!response.ok) {
                    const data = await response.json()
                    throw remoteUiError(data, data.error || i18n.global.t('session.data.errors.updateSession'))
                }

                const updatedSession = await response.json()
                this.updateSessionFromServer({ id: sessionId, ...updatedSession }, { requestStartedAt })

            } catch (error) {
                // Rollback on error
                if (session && oldPinned !== undefined) {
                    session.pinned = oldPinned
                }
                throw error
            }
        },

        /**
         * Detach a session from its parent in the sidebar tree, or reattach it.
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         * @param {boolean} value - True to detach, false to reattach
         * @returns {Promise<Object>} The confirmed session row
         * @throws {Error} If the update fails
         */
        setSessionTreeDetached(projectId, sessionId, value) {
            return this._patchSessionPlacement(projectId, sessionId, { tree_detached: value })
        },

        /**
         * Set or clear a manual sidebar parent.
         * @param {string} projectId - The source project ID
         * @param {string} sessionId - The source session ID
         * @param {string|null} parentId - The target session ID, or null to restore default placement
         * @returns {Promise<Object>} The confirmed session row
         * @throws {Error} If the update fails
         */
        setSessionSidebarParent(projectId, sessionId, parentId) {
            return this._patchSessionPlacement(projectId, sessionId, { sidebar_parent_id: parentId })
        },

        /** Apply a placement change after the server confirms it. */
        async _patchSessionPlacement(projectId, sessionId, patch) {
            const requestStartedAt = performance.now()
            let response, row
            try {
                response = await apiFetch(
                    `/api/projects/${projectId}/sessions/${sessionId}/`,
                    {
                        method: 'PATCH',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify(patch),
                    }
                )
                row = await response.json()
            } catch {
                throw localUiError('session.data.errors.updateSession')
            }
            if (!response.ok) {
                const error = remoteUiError(row)
                throw error.uiMessage ? error : localUiError('session.data.errors.updateSession')
            }
            if (this.sessions[sessionId]) {
                this.updateSessionFromServer(row, { requestStartedAt })
            }
            return row
        },

        /**
         * Set whether a session sends a notification when the agent finishes work.
         * @param {string} projectId - The project ID
         * @param {string} sessionId - The session ID
         * @param {boolean} value - Whether to mute the notification
         * @throws {Error} If the update fails
         */
        async setSessionMuteOnUserTurn(projectId, sessionId, value) {
            return applySessionMuteOnUserTurn(this.sessions, apiFetch, projectId, sessionId, value,
                (row, at) => this.updateSessionFromServer(row, { requestStartedAt: at }))
        },

        // Draft messages actions

        /**
         * Get or create a debounced save function for a session.
         * @param {string} sessionId
         * @returns {Function} Debounced save function
         * @private
         */
        _getDebouncedSave(sessionId) {
            if (!debouncedSaves.has(sessionId)) {
                debouncedSaves.set(sessionId, debounce(() => {
                    this.persistComposerDraft(sessionId).catch(err =>
                        console.warn('Failed to save draft message to IndexedDB:', err)
                    )
                }, 500))
            }
            return debouncedSaves.get(sessionId)
        },

        /**
         * Set the draft message for a session.
         * Called by MessageInput on each keystroke.
         * If message is empty, clears the draft entirely.
         * @param {string} sessionId
         * @param {string} message
         */
        setDraftMessage(sessionId, message) {
            this.localState.draftMessageEdits[sessionId] = true
            if (!message) {
                // Message is empty - clear the draft
                if (this.localState.draftMessages[sessionId]) {
                    this.clearDraftMessage(sessionId)
                }
                return
            }

            // Message has content - save it
            this.localState.draftMessages[sessionId] = { message }

            // Persist to IndexedDB with debounce
            const debouncedSave = this._getDebouncedSave(sessionId)
            debouncedSave({ message })
        },

        /**
         * Append text to a session's draft on behalf of a programmatic flow
         * (Peer delivery): existing draft + blank line + text, or just the
         * text. Also bumps the session's append signal so an already-mounted
         * composer re-reads the draft — its own draft watcher deliberately
         * ignores non-empty textareas, so a plain draft update would stay
         * invisible there (and be lost on the next keystroke).
         * @param {string} sessionId
         * @param {string} text
         */
        async appendDraftMessage(sessionId, text) {
            const existing = this.getDraftMessage(sessionId)?.message?.trim() || ''
            this.setDraftMessage(sessionId, existing ? `${existing}\n\n${text}` : text)
            const signals = this.localState.draftAppendSignals
            signals[sessionId] = (signals[sessionId] || 0) + 1
            // Flush instead of waiting out the 500 ms debounce: the caller
            // navigates right after, and an embedding host may turn that
            // navigation into a page unload that would drop the pending
            // write. Best effort — the store copy is what the composer
            // shows and sends either way.
            const debouncedSave = debouncedSaves.get(sessionId)
            if (debouncedSave) {
                debouncedSave.cancel()
                debouncedSaves.delete(sessionId)
            }
            await this.persistComposerDraft(sessionId).catch(err =>
                console.warn('Failed to flush draft message to IndexedDB:', err)
            )
        },

        /**
         * Set the draft title for a session (draft sessions only).
         * Called by SessionRenameDialog when title is modified before first message.
         * Updates the draft session in IndexedDB with the new title.
         * @param {string} sessionId
         * @param {string} title
         */
        setDraftTitle(sessionId, title) {
            const session = this.sessions[sessionId]
            if (!session?.draft && !isLaunchedEphemeral(session)) return

            // Mirror the title in-memory, then snapshot the whole draft (settings, hybrid, layout) so a
            // rename doesn't drop the other fields from the IndexedDB record. Fire and forget.
            session.title = title
            this._saveDraftToIndexedDB(sessionId)
        },

        /**
         * Clear the draft for a session.
         * Called after successful message send.
         * @param {string} sessionId
         */
        clearDraftMessage(sessionId) {
            this.localState.draftMessageEdits[sessionId] = true
            delete this.localState.draftMessages[sessionId]

            // Cancel any pending debounced save
            const debouncedSave = debouncedSaves.get(sessionId)
            if (debouncedSave) {
                debouncedSave.cancel()
                debouncedSaves.delete(sessionId)
            }

            // Delete from IndexedDB
            const cleared = this.localState.asyncQuestionDrafts[sessionId]
                ? this.persistComposerDraft(sessionId) : deleteDraftMessage(sessionId)
            cleared.catch(err =>
                console.warn('Failed to delete draft message from IndexedDB:', err)
            )
        },

        /**
         * Load all draft sessions from IndexedDB into the sessions store.
         * Called at app startup, BEFORE hydrateDraftMessages.
         * Recreates session objects with: id, project_id, title (or 'New session'),
         * mtime=now, last_line=0, draft=true, plus the persisted dockable ``layout``
         * (legacy drafts saved before layout persistence carry none → single pane).
         */
        async hydrateDraftSessions() {
            try {
                this.localState.ephemeralControls = await loadEphemeralControls()
                for (const [draftId, control] of Object.entries(this.localState.ephemeralControls)) {
                    // A persisted user discard repeats its explicit release
                    // (idempotent); automatic cleanups never release.
                    if (control.discard) await this.purgeEphemeralContent([draftId, control.canonicalId], { releaseAttachments: true })
                }
                const draftSessions = await getAllDraftSessions()
                const now = Date.now() / 1000
                const defaultProvider = useSettingsStore().defaultProvider
                for (const [sessionId, draft] of Object.entries(draftSessions)) {
                    const control = this.localState.ephemeralControls[draft.ephemeralDraftId || sessionId]
                    if (control?.discard) {
                        await this.purgeEphemeralContent([sessionId, draft.ephemeralDraftId, control.canonicalId], { releaseAttachments: true })
                        continue
                    }
                    const { projectId, title } = draft
                    // Stored provider wins; else the project's inherited default
                    // (legacy drafts saved without one), else global.
                    const provider = draft.provider
                        || resolveProjectDefaultProvider(projectId, this.projects)
                        || defaultProvider
                    // Restore the frozen agent-settings snapshot. Legacy drafts
                    // saved before option A carry none → resolve now (they were
                    // never launched, so freezing today's defaults is correct).
                    const settings = draft.selected_model !== undefined
                        ? this._pickAgentSettings(draft)
                        : this._resolveDraftAgentSettings(projectId, provider)
                    this.sessions[sessionId] = {
                        id: sessionId,
                        project_id: projectId,
                        provider,
                        title: title || null,  // null = user hasn't set a title yet
                        mtime: now,
                        last_line: 0,
                        ...ephemeralFields(draft),
                        // Gated by the server hybrid feature flag: a persisted
                        // hybrid draft hydrates as a normal (sendable) draft while
                        // hybrid mode is off, rather than a stuck hybrid one.
                        hybrid: !!draft.hybrid && useSettingsStore().isClaudeHybridEnabled,
                        // Restore the persisted dockable layout (frozen at creation, then kept in sync
                        // with the user's edits). Undefined for legacy drafts → ensureSessionLayout
                        // seeds an empty (single-pane) intention.
                        layout: draft.layout,
                        // A record written before the list holds one scalar.
                        peerMessageIds: restorePeerMessageIds(draft),
                        ...settings,
                    }
                    const restored = this.sessions[sessionId]
                    if (isLaunchedEphemeral(restored)) {
                        this.localState.ephemeralIds[sessionId] = true
                        if (restored.ephemeralDraftId) this.localState.draftAliases[restored.ephemeralDraftId] = sessionId
                        if (restored.ephemeralPrompt) {
                            const prompt = restored.ephemeralPrompt
                            this.setOptimisticMessage(sessionId, prompt.text)
                            this.localState.optimisticMessages[sessionId].timestamp = restored.ephemeralStartedAt
                            setParsedContent(this.localState.optimisticMessages[sessionId], getProviderHelpers(provider).buildEphemeralUserMessageContent(prompt.text, prompt.attachments, restored.ephemeralStartedAt))
                        }
                        this.recomputeVisualItems(sessionId)
                    }
                    // Re-arm the peer deliveries this draft received, so a
                    // reload between the delivery and the first send does not
                    // lose the links (see `setDraftPeerMessage`).
                    if (restored.peerMessageIds.length) {
                        this.localState.pendingPeerDeliveries[sessionId] = [...restored.peerMessageIds]
                    }
                }
            } catch (err) {
                console.warn('Failed to load draft sessions from IndexedDB:', err)
            }
        },

        // Draft session cleanup

        /**
         * Clean up orphan draft sessions from IndexedDB.
         * Reads all draft sessions from IndexedDB and checks against the backend API.
         * If a session exists on the backend, the draft entry is removed from IndexedDB
         * (and from the store if it still has draft: true).
         * Errors are silently ignored — the next cycle will retry.
         */
        async cleanupOrphanDraftSessions() {
            let draftSessions
            try {
                draftSessions = await getAllDraftSessions()
            } catch {
                return  // IndexedDB error, retry next cycle
            }

            const entries = Object.entries(draftSessions)
            if (entries.length === 0) return

            for (const [sessionId, data] of entries) {
                if (data?.ephemeral) continue
                const projectId = data?.projectId
                if (!projectId) {
                    // Corrupted entry — no project ID means we can't check the API, just remove it
                    deleteDraftSessionFromDb(sessionId).catch(() => {})
                    // Forget only (spec 2026-10-03 §6.1.4): the reaper drops the staged entries.
                    this.clearAttachmentsForSession(sessionId).catch(() => {})
                    this.forgetAttachments(sessionId).catch(() => {})
                    if (this.sessions[sessionId]?.draft) {
                        delete this.sessions[sessionId]
                    }
                    continue
                }
                try {
                    const response = await apiFetch(
                        `/api/projects/${projectId}/sessions/${sessionId}/`,
                        { method: 'HEAD' }
                    )
                    if (response.ok) {
                        // Session exists on backend — remove the orphan draft
                        deleteDraftSessionFromDb(sessionId).catch(() => {})
                        if (this.sessions[sessionId]?.draft) {
                            delete this.sessions[sessionId]
                        }
                    }
                    // 404 = genuine draft, keep it. Other errors = skip silently.
                } catch {
                    // Network error, skip this session
                }
            }
        },

        // Title suggestion actions

        /**
         * Handle title_suggested message from WebSocket.
         * Always stores sourcePrompt (for regeneration), and suggestion if available.
         *
         * ``titleProvider`` is the provider that produced the suggestion, null
         * on failure and for an OpenRouter title (no provider runs it); it differs
         * from ``requestedProvider`` when the backend fell back to the other
         * provider. ``titleModel`` is the model that produced it ('haiku',
         * 'luna' or 'openrouter'), null on failure; it differs from
         * ``requestedModel`` (the model asked for) on any fallback, OpenRouter to
         * an agent included. Both model fields are null when a backend does not
         * send them. ``error`` says why there is no suggestion: 'no_prompt'
         * (nothing to summarize — not a failure), 'no_provider_available' or
         * 'generation_failed'.
         * @param {Object} data - { sessionId, suggestion, sourcePrompt,
         *     requestedProvider, titleProvider, requestedModel, titleModel, error }
         */
        handleTitleSuggested(data) {
            const {
                sessionId, suggestion, sourcePrompt, requestedProvider, titleProvider, requestedModel, titleModel, error,
            } = data
            // Resolve the draft alias if the backend echoed the draft id back
            // (the ``suggest_title`` payload was sent under the draft id; for
            // providers that rebind to a canonical id, we want the response
            // to land on the canonical key so the SessionView watcher sees it).
            const sid = this.localState.draftAliases[sessionId] || sessionId
            // Always store the response so the frontend knows the request completed
            // (distinguishes "no response yet" from "response received with failure")
            this.localState.titleSuggestions[sid] = {
                suggestion: suggestion || null,
                sourcePrompt: sourcePrompt || null,
                requestedProvider: requestedProvider || null,
                titleProvider: titleProvider || null,
                requestedModel: requestedModel || null,
                titleModel: titleModel || null,
                error: remoteUiMessage(data, error || null),
            }
        },

        /**
         * Clear title suggestion for a session (after use).
         * @param {string} sessionId
         */
        clearTitleSuggestion(sessionId) {
            delete this.localState.titleSuggestions[sessionId]
        },

        /**
         * Register an ephemeral session as waiting on a local automatic title.
         * Consumed by the module-level watcher which reacts to the matching
         * ``titleSuggestions`` entry.
         * @param {string} sessionId
         * @param {string} projectId
         */
        registerPendingTitleAutoApply(sessionId, projectId) {
            this.localState.pendingTitleAutoApply[sessionId] = { projectId }
        },

        /**
         * Drop a pending auto-apply entry (after success or definitive failure).
         * @param {string} sessionId
         */
        clearPendingTitleAutoApply(sessionId) {
            delete this.localState.pendingTitleAutoApply[sessionId]
        },

        // =========================================================================
        // Attachment actions (for document upload)
        // =========================================================================

        /**
         * Add a file to a session's composer (spec 2026-10-03 §9.1): no type
         * or size check, no encoding. Persists a reference record (bucket =
         * this session id, next position), then uploads the file to its
         * staging entry. Its state lives in `attachmentRuntime`.
         *
         * @param {string} sessionId - The session ID
         * @param {File} file - The file to add
         * @returns {Promise<Object>} The attachment record
         */
        async addAttachment(sessionId, file, options = {}) {
            const composer = await composerAttachmentsFor(this)
            return composer.addAttachment(sessionId, file, options)
        },

        /**
         * Drop a session's composer attachment records locally (and the
         * legacy media rows with the same ids). Never cancels an upload nor
         * releases a staging entry (§6.1.4).
         * @param {string} sessionId
         * @param {{ids?: string[]}} [options] - only these records (the
         *   post-send clear: an attachment added after the send stays)
         */
        async forgetAttachments(sessionId, options) {
            if (options?.ids ? !options.ids.length : !this.localState.attachmentRecords[sessionId]) return
            // Once built, called synchronously: the records are gone before
            // this returns its promise.
            const composer = composerAttachmentsInstance || await composerAttachmentsFor(this)
            await composer.forgetAttachments(sessionId, options)
        },

        /**
         * Release explicit staging refs (user removals and discards only,
         * §6.1.4): cancel this tab's upload, drop the local records and legacy
         * rows, then release each entry on the server.
         * @param {Array<{bucket: string, id: string}>} refs
         */
        async releaseAttachments(refs) {
            if (!refs?.length) return
            // Once built, called synchronously: the local part (records
            // dropped, uploads cancelled) runs before this returns.
            const composer = composerAttachmentsInstance || await composerAttachmentsFor(this)
            await composer.releaseAttachments(refs)
        },

        /**
         * Release every attachment a composer shows (Remove all, composer
         * Reset / Clear): its legacy medias and its staged refs.
         * @param {string} sessionId
         */
        async releaseComposerAttachments(sessionId) {
            await this.clearAttachmentsForSession(sessionId)
            await this.releaseAttachments(toAttachmentRefs(this.getComposerAttachments(sessionId)))
        },

        /** Staged refs of the records a session owns itself (no alias view). */
        _ownAttachmentRefs(sessionId) {
            return toAttachmentRefs(Object.values(this.localState.attachmentRecords[sessionId] || {}))
        },

        /**
         * Every staged ref held for some ids (ephemeral Discard): their draft
         * records, in-flight and failed snapshots, then the stored ones. The
         * memory part is read synchronously, before the caller purges it.
         * @param {string[]} ids
         * @returns {Promise<Array<{bucket: string, id: string}>>}
         */
        _collectAttachmentRefs(ids) {
            return createAttachmentRefCollector({
                records: this.localState.attachmentRecords,
                inflightEntries: () => inflightSends.values(),
                failedEntries: () => Object.values(this.localState.failedSends).flatMap(byRequest => Object.values(byRequest)),
                storage: { getDraftAttachmentsBySession, getAllInflightSends },
            })(ids)
        },

        /**
         * Rehome a draft's unsent composer records onto its new id (binding,
         * ephemeral recovery) before the old draft is deleted: same id,
         * bucket, order, File, upload attempt and chip state.
         * @param {string} oldSessionId
         * @param {string} newSessionId
         * @returns {Promise<void>}
         */
        async rebindDraftAttachments(oldSessionId, newSessionId) {
            // Records added through the alias (`joinedFrom`) exist only once
            // the actions do. Once built, called synchronously: the in-memory
            // move happens before this returns its promise.
            if (!this.localState.attachmentRecords[oldSessionId] && !composerAttachmentsInstance) return
            const composer = composerAttachmentsInstance || await composerAttachmentsFor(this)
            try {
                await composer.rebindDraftAttachments(oldSessionId, newSessionId)
            } catch (err) {
                console.warn('Failed to rebind draft attachments:', err)
            }
        },

        /**
         * Edit of a failed send: put its staged refs back in the composer
         * (same id and bucket, appended), touched at once as draft refs.
         * @param {string} sessionId
         * @param {Array<Object>} attachments - snapshot metadata
         * @returns {Promise<Object[]>} the restored records
         */
        async restoreDraftAttachmentRefs(sessionId, attachments) {
            if (!attachments?.length) return []
            const composer = await composerAttachmentsFor(this)
            return composer.restoreDraftAttachmentRefs(sessionId, attachments)
        },

        /**
         * Chip Retry of a failed attachment whose `File` is in memory.
         * @param {string} attachmentId
         * @returns {Promise<boolean>} false when Retry is not possible
         */
        async retryAttachment(attachmentId) {
            const composer = await composerAttachmentsFor(this)
            return composer.retryAttachment(attachmentId)
        },

        /**
         * Ask the server the state of every composer attachment this tab is
         * not uploading itself (hydrate and WebSocket reconnect, §9.2).
         * @param {{hydrate?: boolean}} [options]
         */
        async reconcileAttachmentStatuses(options) {
            if (!Object.keys(this.localState.attachmentRecords).length) return
            const composer = await composerAttachmentsFor(this)
            await composer.reconcileAttachmentStatuses(options)
        },

        /**
         * Heartbeat of the staging entries (§6.1.4), at hydrate and every 2 h:
         * the refs of draft records (`holder: draft`) and, in a separate
         * request, the refs of in-flight and failed send snapshots
         * (`holder: snapshot`). Independent of the orphan cleanups.
         */
        async touchHeldAttachments() {
            const snapshots = [
                ...inflightSends.values(),
                ...Object.values(this.localState.failedSends).flatMap(byRequest => Object.values(byRequest)),
            ]
            const snapshotRefs = uniqueRefs(snapshots.flatMap(snapshotAttachmentRefs))
            if (!Object.keys(this.localState.attachmentRecords).length && !snapshotRefs.length) return
            const composer = await composerAttachmentsFor(this)
            await composer.touchHeldAttachments({ snapshotRefs })
        },

        /**
         * The in-memory `File` of a composer attachment added in this page
         * session (local previews), or null.
         * @param {string} attachmentId
         * @returns {File|null}
         */
        getAttachmentFile(attachmentId) {
            return composerAttachmentsInstance?.getFile(attachmentId) ?? null
        },

        /**
         * The local preview object URL of a composer attachment (an image or
         * text `File` added in this page session), or null.
         * @param {string} attachmentId
         * @returns {string|null}
         */
        getAttachmentPreviewUrl(attachmentId) {
            return composerAttachmentsInstance?.getPreviewUrl(attachmentId) ?? null
        },

        /**
         * Migrate a session's legacy medias to staged composer records
         * (spec 2026-10-03 §9.6): same id, `bucket = sessionId`, uploaded
         * unless the server already holds the entry; each legacy row is
         * deleted once its entry is ready, and kept after a failure (the next
         * start retries). A media leaves the legacy chips when its record
         * appears, and comes back if the records cannot be stored. Once the
         * actions are built, the records are claimed synchronously.
         * @param {string} sessionId
         * @param {Object[]} medias - legacy `draftMedias` rows
         * @param {string[]} mediaIds - the draft's media order
         * @returns {Promise<void>}
         */
        async _migrateLegacyMedias(sessionId, medias, mediaIds) {
            if (!medias?.length) return
            const composer = composerAttachmentsInstance || await composerAttachmentsFor(this)
            const legacyChips = this.localState.attachments
            await composer.migrateLegacy(sessionId, medias, mediaIds, {
                undecodable: ids => addLegacyFailures(this.localState.legacyFailedIds, sessionId, ids),
                claim: media => {
                    const map = legacyChips[sessionId]
                    if (!map?.has(media.id)) return false
                    map.delete(media.id)
                    if (!map.size) delete legacyChips[sessionId]
                    return true
                },
                unclaim: media => {
                    if (!legacyChips[sessionId]) legacyChips[sessionId] = new Map()
                    legacyChips[sessionId].set(media.id, media)
                },
            })
        },

        /**
         * Edit of a legacy failed send (§9.5): its medias come back as legacy
         * rows of the composer's session (kept until migrated, so a failure
         * or a reload loses nothing), then the migration turns them into
         * staged records appended after the composer's attachments.
         * @param {string} sessionId
         * @param {Object[]} medias - the snapshot's original draft-format medias
         * @returns {Promise<void>}
         */
        async restoreLegacyDraftMedias(sessionId, medias) {
            if (!medias?.length) return
            const rows = medias.map(media => ({ ...media, sessionId }))
            await this.restoreDraftAttachments(sessionId, rows)
            try {
                await this._migrateLegacyMedias(sessionId, rows, rows.map(media => media.id))
            } catch (err) {
                // The rows stay legacy chips (removable); the next start migrates them.
                console.warn('Legacy draft media migration failed:', err)
            }
        },

        /**
         * Delete the legacy `draftMedias` row with this id, and drop it from
         * its draft's `mediaIds` (§9.6): a removed attachment never comes back
         * through the migration.
         * @param {string} mediaId
         */
        async _deleteLegacyMediaRow(mediaId) {
            const media = await getDraftMedia(mediaId)
            if (!media) return
            await deleteDraftMedia(mediaId)
            this.localState.attachments[media.sessionId]?.delete(mediaId)
            const draft = await getDraftMessage(media.sessionId)
            if (draft?.mediaIds?.includes(mediaId)) {
                draft.mediaIds = draft.mediaIds.filter(id => id !== mediaId)
                await saveDraftMessage(media.sessionId, draft)
            }
        },

        /**
         * Remove an attachment from a session.
         * @param {string} sessionId - The session ID
         * @param {string} mediaId - The media ID to remove
         */
        async removeAttachment(sessionId, mediaId) {
            // Remove from IndexedDB
            await deleteDraftMedia(mediaId)

            // Remove from in-memory state
            this.localState.attachments[sessionId]?.delete(mediaId)
            clearLegacyFailure(this.localState.legacyFailedIds, mediaId)

            // Question sends share the atomic composer queue; preserve concurrent typing.
            if (this.localState.asyncQuestionDrafts[sessionId]) {
                const current = this.localState.draftMessages[sessionId]
                if (current?.mediaIds) current.mediaIds = current.mediaIds.filter(id => id !== mediaId)
                await this.persistComposerDraft(sessionId)
                return
            }
            // Update draft message to remove media ID
            const draft = await getDraftMessage(sessionId)
            if (draft?.mediaIds) {
                draft.mediaIds = draft.mediaIds.filter(id => id !== mediaId)
                await saveDraftMessage(sessionId, draft)
            }
        },

        /**
         * Load attachments for a session from IndexedDB.
         * Called when entering a session to restore persisted attachments.
         * @param {string} sessionId - The session ID
         */
        async loadAttachmentsForSession(sessionId) {
            try {
                const medias = await getDraftMediasBySession(sessionId)
                if (medias.length > 0) {
                    this.localState.attachments[sessionId] = new Map(
                        medias.map(m => [m.id, m])
                    )
                }
            } catch (err) {
                console.warn('Failed to load attachments from IndexedDB:', err)
            }
        },

        /**
         * Clear all attachments for a session.
         * Called after successful message send.
         * @param {string} sessionId - The session ID
         */
        async clearAttachmentsForSession(sessionId) {
            // Remove from IndexedDB
            await deleteAllDraftMediasForSession(sessionId)

            // Clear in-memory state
            delete this.localState.attachments[sessionId]
            delete this.localState.legacyFailedIds[sessionId]
        },

        /**
         * Get attachments in Claude SDK format (images and documents separated).
         * @param {string} sessionId - The session ID
         * @returns {{ images: Object[], documents: Object[] }} SDK-formatted blocks
         */
        getAttachmentsForSdk(sessionId) {
            const map = this.localState.attachments[sessionId]
            if (!map || map.size === 0) {
                return { images: [], documents: [] }
            }
            return mediasToSdkFormat(Array.from(map.values()))
        },

        /**
         * Load all draft attachments from IndexedDB into local state.
         * Called at app startup.
         */
        async hydrateAttachments() {
            let allMedias = []
            try {
                allMedias = await getAllDraftMedias()
            } catch (err) {
                console.warn('Failed to load attachments from IndexedDB:', err)
            }
            let records = []
            try {
                records = await getAllDraftAttachments()
            } catch (err) {
                console.warn('Failed to load attachment records from IndexedDB:', err)
            }
            // Legacy medias (spec 2026-10-03 §9.6): a row a composer record
            // already holds (an earlier migration) is not a legacy chip.
            const { bySession, visible } = groupLegacyMedias(allMedias, new Set(records.map(record => record.id)))
            for (const media of visible) {
                if (!this.localState.attachments[media.sessionId]) {
                    this.localState.attachments[media.sessionId] = new Map()
                }
                this.localState.attachments[media.sessionId].set(media.id, media)
            }
            if (records.length || bySession.size) {
                try {
                    let drafts = {}
                    if (bySession.size) {
                        drafts = await getAllDraftMessages().catch(err => {
                            console.warn('Failed to load draft media order:', err)
                            return {}
                        })
                    }
                    const composer = await composerAttachmentsFor(this)
                    composer.hydrate(records)
                    // Not awaited: neither the migration nor the status
                    // request may delay the app mount. The migrations start
                    // first, so the hydrate status request skips their
                    // records. The first heartbeat runs once the snapshots
                    // are hydrated too (main.js).
                    for (const [sessionId, medias] of bySession) {
                        this._migrateLegacyMedias(sessionId, medias, drafts[sessionId]?.mediaIds || [])
                            .catch(err => console.warn('Legacy draft media migration failed:', err))
                    }
                    composer.reconcileAttachmentStatuses({ hydrate: true })
                } catch (err) {
                    console.warn('Failed to hydrate composer attachments:', err)
                }
            }
            // Not awaited: the existence checks must not delay the app mount.
            this._dropOrphanAttachments()
        },

        /**
         * Drop the hydrated attachments of sessions that no longer exist
         * (medias leaked by a discarded draft). Hydration runs before any real
         * session is loaded, so only the hydrated draft sessions are known
         * locally: the other ids (real sessions with a composer draft) are asked
         * to the backend, and only a 404 drops the medias. Any other answer or a
         * network error keeps them. Hidden sessions answer 404 as well, so a
         * hidden session's composer attachments are dropped too.
         */
        async _dropOrphanAttachments() {
            const sessionIds = new Set([
                ...Object.keys(this.localState.attachments),
                ...Object.keys(this.localState.attachmentRecords),
            ])
            const candidates = [...sessionIds].filter(id => !this.sessions[id])
            for (const sessionId of candidates) {
                try {
                    const response = await apiFetch(`/api/sessions/${sessionId}/`, { method: 'HEAD' })
                    if (response.status === 404) {
                        // Forget only (§6.1.4): the server reaper drops the staging entries.
                        await this.clearAttachmentsForSession(sessionId)
                        await this.forgetAttachments(sessionId)
                    }
                } catch {
                    // Network error: keep the medias, the next startup retries.
                }
            }
        },
    }
})

/**
 * Start the eager trackers the data store owns. Call once at app init, like
 * `initSettings`: an options store has no setup hook, and a lazy getter would
 * lose the history it did not see.
 *
 * - The tree root windows (`utils/treeRootWindows.js`): the order key of the
 *   tree roots among active entries, shared by every sidebar list and the rail.
 */
export function initDataStore() {
    const store = useDataStore()
    getTreeRootWindows(store)
    watch(i18n.global.locale, () => {
        store.refreshLocalizedSyntheticContent()
        store.recomputeAllVisualItems()
    })
}

// Pinia HMR support: hot-replace actions/getters without full page reload.
// We wrap acceptHMRUpdate with state save/restore because Pinia's patchObject
// loses dynamic keys: it skips keys present in the old state but absent from
// the fresh state() initializer (e.g. projects: {} starts empty, so all
// runtime-added project IDs are dropped during the merge).
if (import.meta.hot) {
    // The composer attachment actions of this module instance stop listening
    // to the uploads store; the new module builds its own on first use.
    import.meta.hot.dispose(() => {
        composerAttachmentsInstance?.dispose()
    })

    // Create the HMR handler once at module eval time (standard Pinia pattern).
    // We wrap it to save/restore state around the call because Pinia's patchObject
    // loses dynamic keys (it skips old keys absent from the fresh state() initializer).
    const piniaHmrHandler = acceptHMRUpdate(useDataStore, import.meta.hot)

    import.meta.hot.accept((newModule) => {
        const pinia = import.meta.hot.data?.pinia || useDataStore._pinia
        if (!pinia) return
        const store = pinia._s.get('data')
        if (!store) return

        // Save current state values (raw references, no cloning needed)
        const savedState = {}
        for (const key of Object.keys(store.$state)) {
            savedState[key] = toRaw(store.$state[key])
        }

        // Apply Pinia's HMR update (updates actions/getters but loses dynamic state keys)
        piniaHmrHandler(newModule)

        // Restore state values that were lost by patchObject
        store.$patch((state) => {
            for (const [key, value] of Object.entries(savedState)) {
                state[key] = value
            }
        })
    })
}
