<script setup>
import { remoteUiMessage } from '../../../../i18n/remoteMessages.js'
import { resolveUiMessage } from '../../../../i18n/uiMessages.js'
import { computed, reactive, ref, inject, provide, watch, watchEffect, nextTick, onMounted } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useCodeCommentsStore } from '../../../../stores/codeComments'
import CodeCommentsIndicator from '../../../ui/CodeCommentsIndicator.vue'
import { useDataStore } from '../../../../stores/data'
import { useDetailsClosing } from '../../../../composables/useDetailsClosing'
import { useSettingsStore } from '../../../../stores/settings'
import { apiFetch } from '../../../../utils/api'
import { PROCESS_STATE, PROCESS_STATE_COLORS } from '../../../../constants'
import { stopSubagent } from '../../../../composables/useWebSocket'
import { genericCardPredicate, useToolResultFetch } from '../../../../composables/useToolResultFetch'
import { getSessionCutoffMs } from '../../../../utils/sessions'
import { runKey } from '../../../../utils/agentLinkIndex'
import {
    controlCardAgentName,
    needsMoreRows,
    ownRunOpen,
    pendingCall,
    spawnAwaitingRun,
    spawnPending,
    treeRootId,
} from '../../../../utils/agentCardState'
import { formatToolNameForHeader } from '../../../../utils/toolNames'
import { getParsedContent, hasContent } from '../../../../utils/parsedContent'
import { getToolHelpers, getProviderHelpers } from '../../../../providers'
import { fileRootsFromStore } from '../../../../utils/projectRoots'
import { sessionRouteLocation } from '../../../../utils/sessionRoute'
import JsonHumanView from '../../../json/JsonHumanView.vue'
import MarkdownContent from '../../../ui/MarkdownContent.vue'
import AppTooltip from '../../../ui/AppTooltip.vue'
import ProcessDuration from '../../../ui/ProcessDuration.vue'

const route = useRoute()
const router = useRouter()
const dataStore = useDataStore()
const settingsStore = useSettingsStore()
const codeCommentsStore = useCodeCommentsStore()

// Resolve tool helpers from the session's provider. Resolved via a computed so
// it stays correct if the session reference changes (rare, but keeps reactivity).
const toolHelpers = computed(() => {
    const session = dataStore.getSession(props.sessionId)
    return getToolHelpers(session?.provider)
})
// Provider-level helpers — used for capabilities that are decided per
// provider rather than per tool (e.g. ``canStopSubagent``).
const providerHelpers = computed(() => {
    const session = dataStore.getSession(props.sessionId)
    return getProviderHelpers(session?.provider)
})

// Cross-tab file reveal (provided by SessionView)
const viewFileInFilesTab = inject('viewFileInFilesTab', null)

// Share bundle supplies this to open subagents in an in-page overlay instead of
// routing. Default null → SPA keeps its router.push behaviour (navigateToSubagent).
const openSubagent = inject('openSubagent', null)

// Share bundle supplies this to fetch tool results through the public token path
// instead of the auth-protected SPA API (a viewer holds no session). Default null
// → SPA keeps its apiFetch behaviour. Returns the ``{ results }`` payload.
const fetchToolResult = inject('fetchToolResult', null)
// Share bundle supplies the shared session's id: the tree root of every card
// there, used for the root cutoff before any link or run state says so. Null
// in the SPA, where the card's own root is the tree root.
const sharedSessionId = inject('sharedSessionId', null)
// Share-only seam: the Edit/Write tool_result line is DEBUG_ONLY and filtered out
// of the share's /items endpoint, so the full-file diff pulls it ceiling-exempt.
const fetchBackendPatchItems = inject('fetchBackendPatchItems', null)

const props = defineProps({
    name: {
        type: String,
        required: true
    },
    input: {
        type: Object,
        default: () => ({})
    },
    toolId: {
        type: String,
        required: true
    },
    projectId: {
        type: String,
        required: true
    },
    sessionId: {
        type: String,
        required: true
    },
    parentSessionId: {
        type: String,
        default: null
    },
    lineNum: {
        type: Number,
        required: true
    },
    timestamp: {
        type: String,
        default: null
    },
    // Provider-specific extras forwarded to helper hooks that opt into a
    // third argument (e.g. ``getExpectedResultCount``). Codex sets
    // ``{ wrapperType }`` so the helper can branch on the JSONL wrapper
    // shape without re-parsing the raw line. Other providers leave it null.
    extra: {
        type: Object,
        default: null
    }
})

const rootSessionId = computed(() => props.parentSessionId || props.sessionId)

// Line number of the Agent/Task tool_use in the parent session (for subagent comment indicators)
const parentToolUseLineNum = computed(() => {
    if (!props.parentSessionId) return null
    return dataStore.getRootAgentToolUseLineNum(props.parentSessionId, props.sessionId)
})

// Provide tool context for code comments in child editors (ToolDiffViewer).
// sessionId is always the root/main session so that "Add all" works session-wide.
// subagentSessionId tracks the subagent's own ID for scoped indicators.
provide('codeCommentToolContext', reactive({
    toolUseId: computed(() => props.toolId),
    sessionId: rootSessionId,
    subagentSessionId: computed(() => props.parentSessionId ? props.sessionId : ''),
    projectId: computed(() => props.projectId),
    lineNum: computed(() => props.lineNum),
    subagentToolLineNum: parentToolUseLineNum,
}))

// Template refs
const toolUseDetailsRef = ref(null)
const resultDetailsRef = ref(null)

// Lazy rendering: content is only mounted when wa-details is open.
// Initialized from the store to restore state across virtual scroller mount/unmount cycles.
const isOpen = ref(dataStore.isDetailOpen(props.sessionId, props.toolId))

// Track whether the current open transition should skip animation.
// When true, animation duration is set to 0ms via :style binding so wa-details
// opens instantly without a visible transition. Used for:
// - Restoration from virtual scroller (isOpen already true from store)
// - Auto-open of live Edit/Write diffs (shouldAutoOpen fires)
const instantOpen = ref(isOpen.value)

// Track open state for the nested result details (same declarative approach)
const isResultOpen = ref(
    isOpen.value && dataStore.isDetailOpen(props.sessionId, `result:${props.toolId}`)
)

// Keeps the body rendered while the card folds (utils/detailsMotion.js).
const { isClosing, markClosing, clearClosing } = useDetailsClosing()

onMounted(() => {
    // After first render, restore normal animation duration for future open/close
    if (instantOpen.value) {
        nextTick(() => { instantOpen.value = false })
    }
})

// Tool result fetch pipeline (design §8.3): single flight, a 3 s ticker that
// runs exactly while the card wants a fetch, stale kills, Entry / Leave on the
// result being visible in an active session. The getters below read computeds
// declared further down: nothing evaluates them before `startResultFetch()`,
// the last statement of this setup.
const {
    resultState,
    resultData,
    resultError,
    showsPending,
    refreshNote,
    start: startResultFetch,
} = useToolResultFetch({
    fetchRows: async (signal) => {
        if (fetchToolResult) {
            // Share bundle: the token path takes no abort signal; a dropped
            // request's late settle is ignored by the pipeline.
            return (await fetchToolResult(props.lineNum, props.toolId, props.parentSessionId)).results
        }
        // Build URL (handles subagent case via parentSessionId)
        const baseUrl = props.parentSessionId
            ? `/api/projects/${props.projectId}/sessions/${props.parentSessionId}/subagent/${props.sessionId}`
            : `/api/projects/${props.projectId}/sessions/${props.sessionId}`
        const url = `${baseUrl}/items/${props.lineNum}/tool-results/${props.toolId}/`
        const response = await apiFetch(url, { signal })
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`)
        }
        return (await response.json()).results
    },
    // The Result section (or the inline result) is visible — also false when
    // `showResultDetails` hides the section.
    open: () => isOpen.value && showResultDetails.value && (rendersResultInline.value || isResultOpen.value),
    active: () => sessionActive.value,
    count: () => toolState.value?.resultCount ?? 0,
    displayCount: () => requiredDisplayCount.value,
    // Agent card or not, decided at each evaluation: a card can turn into a
    // control card while it polls (see `resultFetchPredicate`).
    predicate: p => resultFetchPredicate(p),
    transcriptFrozen: () => transcriptFrozen.value,
    connectionEpoch: () => dataStore.connectionEpoch,
})

/**
 * Handler for when the result details section is opened.
 * The fetch pipeline's Entry fetches as needed.
 */
function onResultOpen() {
    isResultOpen.value = true
    dataStore.setDetailOpen(props.sessionId, `result:${props.toolId}`, true)
}

/**
 * Handler for when the result details section is closed.
 * The fetch pipeline's Leave stops its ticker and aborts its request.
 */
function onResultClose() {
    isResultOpen.value = false
    dataStore.setDetailOpen(props.sessionId, `result:${props.toolId}`, false)
}

/**
 * Handler for when the parent tool use details is closed.
 * Closes the result section with it (the pipeline runs Leave).
 */
function onToolUseClose() {
    markClosing()
    isOpen.value = false
    dataStore.setDetailOpen(props.sessionId, props.toolId, false)
    dataStore.setDetailOpen(props.sessionId, `result:${props.toolId}`, false)
}

/**
 * Handler for when the parent tool use details is opened.
 * The pipeline's Entry fetches when the result is visible (the "Result"
 * disclosure is open, or the tool renders its result inline).
 */
function onToolUseOpen() {
    clearClosing()
    isOpen.value = true
    dataStore.setDetailOpen(props.sessionId, props.toolId, true)
    // Reopened during the fold: the Result is still open on screen, so is the store.
    if (isResultOpen.value) dataStore.setDetailOpen(props.sessionId, `result:${props.toolId}`, true)
}

/**
 * Handler for when the parent tool use details has finished folding.
 * The nested Result folds with the card (not on its own), then is reset closed.
 */
function onToolUseAfterHide() {
    clearClosing()
    if (!isOpen.value) isResultOpen.value = false
}

// KeepAlive active state (provided by SessionView)
const sessionActive = inject('sessionActive', ref(true))

// Frozen-transcript flag (provided by the read-only share viewer for snapshots /
// closed shares): nothing can be running there, so the running spinners and the
// result polling short-circuit off. The SPA never provides it.
const transcriptFrozen = inject('transcriptFrozen', ref(false))

// Request scroll-to-bottom from SessionItemsList (for auto-open expansion)
const requestScrollToBottomIfNeeded = inject('requestScrollToBottomIfNeeded', null)

// Computed for display: single result or array of multiple.
// While we haven't reached the helper's ``requiredDisplayCount`` yet,
// we pretend there's no result so the UI keeps showing the
// "Result not yet available …" message + polling spinner — matching
// the empty-result state. Beyond the threshold, behaviour is the
// pre-existing one: single → object, multiple → array.
const displayResult = computed(() => {
    if (!resultData.value || resultData.value.length === 0) return null
    if (resultData.value.length < requiredDisplayCount.value) return null
    // Providers may opt into a custom pick/transform when several
    // ToolResultLink rows back the same call but only one carries the
    // user-facing payload (Codex MCP tools, for example, push aside the
    // ``function_call_output`` and surface the richer
    // canonical ``McpToolCall`` item instead). ``undefined`` means
    // "default behaviour" — single row collapses to the row itself,
    // multiple rows stay as an array.
    // ``input`` rides along for helpers whose pick depends on what the
    // call asked for (Codex's code-mode ``exec`` resolving its nested
    // MCP call from the script source).
    const transformed = toolHelpers.value?.transformDisplayResult(
        props.name, resultData.value, { ...helperOptions.value, input: props.input },
    )
    if (transformed !== undefined) return transformed
    if (resultData.value.length === 1) return resultData.value[0]
    return resultData.value
})

// --- Tool input JHV overrides ---
// Force specific valueType for certain tool input keys (prevents markdown auto-detection).
const inputOverrides = computed(() => toolHelpers.value?.getInputOverrides(props.name, props.input) ?? {})

// --- Tool result JHV overrides ---
// Force specific valueType for certain tool result keys (prevents markdown auto-detection).
const resultOverrides = computed(() => toolHelpers.value?.getResultOverrides(props.name) ?? {})

// Make file_path relative to session's working directory when possible
const sessionBaseDir = computed(() => {
    const session = dataStore.getSession(props.sessionId)
    return session?.git_directory || session?.cwd || null
})

const summary = computed(() => {
    const helpers = toolHelpers.value
    if (!helpers) return { displayName: null, inline: null }
    return helpers.computeToolSummary(props.name, props.input, sessionBaseDir.value)
})

// Bundle handed to helper hooks (``getHeaderLabel``,
// ``getSummaryRendering``, ``getExpectedResultCount``) on top of the
// raw ``extra`` prop the parent supplied. Exposes pre-bound lookup
// functions that hit the dataStore's existing indexes so helpers can
// resolve a tool_use's matching tool_result rows in O(k) instead of
// scanning the session linearly. The shell stays provider-agnostic
// — it just hands over the lookups, and individual helpers decide
// which ones they need (Codex iterates ``toolState.toolResultLineNums``
// to find the ``event_msg.*_end`` row by ``call_id``).
const helperOptions = computed(() => {
    // Surface the spawned subagent's nickname (joined into the
    // AgentLink payload at the API / WS boundary, see ``setAgentLink``
    // in ``stores/data.js``) so per-provider helpers can label the
    // tool card without separately hydrating the subagent Session row.
    // Reactive: when the ack arrives and ``setAgentLink`` runs, this
    // ref re-emits and any helper using ``agentSlug`` (e.g. Codex's
    // ``getSummaryRendering`` for ``spawn_agent`` showing ``(Bohr)``
    // next to the header) re-renders automatically.
    //
    // ``resultsArray`` exposes the already-fetched tool_result payload
    // list (one entry per ``ToolResultLink``, in tool_result_line_num
    // ASC order, with the wrapper unwrapped by ``get_tool_results``).
    // Helpers that need to walk the chain (aggregators, end-event
    // resolvers) read this directly instead of walking the session
    // items store — which only carries the visible window of items
    // and yields placeholders for chunks outside it.
    // By agent id: a control card has no link of its own (its call is not
    // the spawn), and a spawn card's link is the same entry.
    const agentLinkInfo = agentId.value ? dataStore.getAgentLinkInfo(agentId.value) : null
    return {
        ...(props.extra || {}),
        toolId: props.toolId,
        sessionId: props.sessionId,
        toolState: dataStore.getToolState(props.sessionId, props.toolId),
        // Live process state (reactive) so liveness-aware helpers can stop
        // a spinner once the session is idle — e.g. Codex's exec chain,
        // orphaned by a soft interrupt, has no closing chunk to flip
        // ``extra.is_terminated`` (see ``CodexToolHelpers.isToolRunning``).
        processState: dataStore.getProcessState(props.sessionId)?.state ?? null,
        // Background shells the agent still runs, whatever its state — a
        // Codex process left running past its turn keeps its card spinning
        // until its own end event lands (see ``CodexToolHelpers.isToolRunning``).
        backgroundShells: dataStore.getProcessState(props.sessionId)?.background_work_in_progress?.shells ?? 0,
        // The link's own slug is resolved when the link is *created*, so it
        // is null whenever the subagent's transcript had not been parsed yet
        // — systematically on Codex multi-agent v2, where the parent
        // announces the spawn (`SubAgentActivity`) ~100 ms before the
        // subagent's file exists. The subagent's session row carries the
        // same nickname and reaches the store through its own
        // `session_updated`, so fall back to it; a reload re-resolves the
        // link's copy anyway (`fetchSubagentsState`).
        agentSlug: agentLinkInfo?.slug || (agentLinkInfo?.agentId
            ? dataStore.getSession(agentLinkInfo.agentId)?.slug || null
            : null),
        getSessionItem: (lineNum) => dataStore.getSessionItem(props.sessionId, lineNum),
        getToolState: (toolUseId) => dataStore.getToolState(props.sessionId, toolUseId),
        resultsArray: resultData.value,
        // The control call's interaction (control cards only: a spawn card
        // is not a control card), for the helpers' agent labels and counts.
        agentInteraction: isControlCard.value ? agentInteraction.value : null,
    }
})

// Aggregated payload for chained-result tools (Codex's exec_command
// family, Claude Code's Monitor). Computed lazily — the helper
// short-circuits to ``null`` for every other tool, so the cost is paid
// only when the tool opted in via :meth:`shouldAggregateExecOutput`.
// Recomputes whenever ``resultData`` changes (new chunks arrive through
// the fetch / poll loop, which propagate via ``helperOptions``), driving
// the progressive rendering downstream.
const aggregatedExecOutput = computed(() => {
    const helpers = toolHelpers.value
    if (!helpers?.shouldAggregateExecOutput?.(props.name)) return null
    return helpers.getAggregatedExecOutput?.(props.name, props.toolId, helperOptions.value) ?? null
})

// Static per-name header label override (e.g. "TodoWrite" → "Todo").
// Dynamic overrides driven by the tool's input (Task subagent_type, Skill name)
// continue to flow through summary.displayName.
const headerLabel = computed(() => toolHelpers.value?.getHeaderLabel(props.name, props.input, helperOptions.value) ?? null)

// Whether the error text should render as Markdown vs plain text.
const errorAsMarkdown = computed(() => !!toolHelpers.value?.errorIsMarkdown(props.name))

// Convenience refs so the template stays readable without value-piercing.
const displayName = computed(() => summary.value.displayName)

// Per-tool summary description rendering, resolved via the helper.
// Returns { component, props } or null. The shell renders it via
// <component :is> after the em-dash separator.
const summaryRendering = computed(() => {
    const helpers = toolHelpers.value
    if (!helpers) return null
    return helpers.getSummaryRendering(props.name, props.input, sessionBaseDir.value, helperOptions.value)
})

// First modified line number from the backend patch (for "View in Files tab" navigation)
const firstModifiedLine = computed(() => {
    if (!fileChangeBackendPatch.value?.length) return null
    return fileChangeBackendPatch.value[0].newStart
})

// View-in-Files target: ``{ filePath, lineHint }`` or ``null``. The helper
// owns the per-tool wiring (which input key carries the file path, whether to
// scroll to the first modified line vs. an offset, etc.) so the shell stays
// neutral about input field names.
const openInFilesTarget = computed(() => {
    const helpers = toolHelpers.value
    if (!helpers) return null
    return helpers.getOpenInFilesTarget(props.name, props.input, {
        firstModifiedLine: firstModifiedLine.value,
    })
})

// "View in Files tab" button: visible when the target file falls within a
// valid root. Uses the main session's roots (parent for subagents, self for
// regular sessions) to match what the Files tab can display.
const viewInFilesButtonId = computed(() => `view-in-files-${props.toolId}`)
const canViewInFilesTab = computed(() => {
    if (!viewFileInFilesTab) return false
    const target = openInFilesTarget.value
    if (!target) return false
    // Use the main session (parent for subagents, self for regular sessions)
    const mainSessionId = props.parentSessionId || props.sessionId
    const mainSession = dataStore.getSession(mainSessionId)
    // Artifacts dir is outside the project roots — it opens in the Artifacts tab.
    if (mainSession?.artifacts_dir && target.filePath.startsWith(mainSession.artifacts_dir + '/')) {
        return true
    }
    const project = dataStore.getProject(mainSession?.project_id || props.projectId)
    const roots = fileRootsFromStore(project, mainSession, dataStore)
    return roots.some(root => target.filePath.startsWith(root.path + '/'))
})

function openInFilesTab() {
    const target = openInFilesTarget.value
    if (!target) return
    viewFileInFilesTab(target.filePath, { lineNum: target.lineHint })
}

// Input object for the JsonHumanView fallback. The helper decides whether
// any field should be hidden (e.g. Claude Code drops ``description`` since
// it's already rendered in the summary header).
const displayInput = computed(() => {
    const helpers = toolHelpers.value
    if (!helpers) return null
    return helpers.getDisplayInputObject(props.name, props.input)
})

const inputRendering = computed(() => {
    const helpers = toolHelpers.value
    if (!helpers) return null
    return helpers.getInputRendering(props.name, props.input, {
        // Provider-specific extras (e.g. Claude Code's ``twiccTasksData``
        // for ``TaskList``) are spread first so the well-known keys below
        // always win on collision.
        ...(props.extra || {}),
        isSubagent: !!props.parentSessionId,
        backendPatch: fileChangeBackendPatch.value,
        backendPatchLoading: fileChangeBackendPatchLoading.value,
        originalFile: fileChangeOriginalFile.value,
        // Plumbed through so per-provider input renderers can locate
        // the matching tool_result rows in the store on their own
        // (e.g. Codex's ``apply_patch`` reading ``FileChange``).
        sessionId: props.sessionId,
        toolId: props.toolId,
    })
})

const resultRendering = computed(() => {
    const helpers = toolHelpers.value
    if (!helpers || !displayResult.value) return null
    return helpers.getResultRendering(props.name, displayResult.value, props.input, {
        isSubagent: !!props.parentSessionId,
        // Chained-result tools read this instead of the raw
        // ``displayResult`` row; null for everyone else.
        aggregatedExecOutput: aggregatedExecOutput.value,
        // Raw ToolResultLink payload list, for helpers that branch on
        // whether a specific row shape has arrived (e.g. Codex's
        // code-mode ``exec`` checking for a rebound ``*_end`` event).
        resultsArray: resultData.value,
    })
})

// --- Tool running state (unified for all tracked tools) ---

const isTask = computed(() => !!toolHelpers.value?.isAgentTool(props.name))
const toolState = computed(() => dataStore.getToolState(props.sessionId, props.toolId))

// Tool error: non-null error string means the tool_result reported an error
const toolErrorText = computed(() => {
    let extra = toolState.value?.extra
    if (typeof extra === 'string') {
        try { extra = JSON.parse(extra) } catch { extra = null }
    }
    return resolveUiMessage(remoteUiMessage(extra, toolState.value?.error || null, 'error_ui_message'))
})
const isToolError = computed(() => !!toolErrorText.value)

// Whether to still show the Result details when there's an error
// (Bash errors only show "Exit code N" so the full output is useful; Unknown errors need details too)
const showResultDetailsOnError = computed(() => {
    if (!isToolError.value) return false
    return !!toolHelpers.value?.showsResultOnError(props.name) || toolState.value?.error === 'Unknown error'
})

// Whether this tool's result renders inline (in the card body, in place
// of the "Result" disclosure) rather than behind a collapsible section.
// Drives both the template branch and the auto-fetch on card open.
const rendersResultInline = computed(() => (
    !!toolHelpers.value?.rendersResultInline(props.name, props.input)
))

// Central guard for Result details visibility
const showResultDetails = computed(() => {
    const helpers = toolHelpers.value
    // Resultless tools (``getExpectedResultCount`` returns 0) have no
    // matched output anywhere — opening the section would only trigger
    // an HTTP fetch that returns 404. Hide the section entirely.
    if (helpers?.getExpectedResultCount(props.name, props.input, helperOptions.value) === 0) {
        return false
    }
    // Tools that explicitly suppress the Result section (e.g. Claude Code's
    // TaskCreate / TaskUpdate / TaskGet: the tool_result body adds nothing
    // the input + summary haven't already shown).
    if (helpers?.hidesResult(props.name)) {
        return false
    }
    // A specialized input renderer (Edit/Write/TodoWrite) typically owns the
    // success-case UI on its own — the Result section stays hidden. Tools
    // that opt in via showsResultOnUnknownError still surface it for the
    // special "Unknown error" text (Edit/Write); TodoWrite does not.
    if (inputRendering.value) {
        if (toolState.value?.error === 'Unknown error') {
            return !!helpers?.showsResultOnUnknownError(props.name)
        }
        return false
    }
    if (isToolError.value) return showResultDetailsOnError.value
    return true
})

// --- Auto-open Edit/Write details for live diffs when setting is enabled ---
// Only auto-opens diffs that arrived via WebSocket (live), not historical diffs
// loaded from the API when opening/scrolling a session. The live flag is tracked
// per item line_num in the store (liveItems), set when session_items_added arrives.
const isLive = computed(() => dataStore.isItemLive(props.sessionId, props.lineNum))

const shouldAutoOpen = computed(() => {
    if (!settingsStore.showDiffs) return false
    if (isToolError.value) return false
    if (!isLive.value) return false
    return !!toolHelpers.value?.shouldAutoOpenLive(props.name, props.input)
})

// Guard: auto-open at most once per component instance
let hasAutoOpened = false

// immediate: true ensures auto-open fires on fresh mount (e.g., after virtual
// scroller recycles components when returning to a KeepAlive-cached session).
watch(shouldAutoOpen, (val) => {
    if (val && !hasAutoOpened && !isOpen.value) {
        hasAutoOpened = true
        // Request scroll-to-bottom BEFORE expanding so the anchor sentinel is
        // in view; native scroll anchoring then keeps the viewport at the
        // bottom as the item height grows during the auto-open expansion.
        requestScrollToBottomIfNeeded?.()
        isOpen.value = true
        // Always skip animation for auto-open (whether during setup or after mount).
        // The user should see the diff appear instantly, not animate open.
        instantOpen.value = true
        dataStore.setDetailOpen(props.sessionId, props.toolId, true)
        // Restore normal animation duration after the instant open has been rendered
        nextTick(() => { instantOpen.value = false })
    }
}, { immediate: true })

// Auto-close: if the diff was auto-opened and the tool result comes back with
// an error, close it — the diff will be stale since Claude will retry shortly.
watch(isToolError, (errored) => {
    if (errored && hasAutoOpened && isOpen.value) {
        // Same tick as the flag: the diff stays rendered during the fold.
        markClosing()
        isOpen.value = false
        dataStore.setDetailOpen(props.sessionId, props.toolId, false)
    }
})

// Diff stats for Edit/Write tools (parsed from the extra JSON field)
const fileChangeStats = computed(() => {
    const helpers = toolHelpers.value
    if (!helpers) return null
    return helpers.computeFileChangeStats(
        props.name,
        props.input,
        toolState.value,
        !!props.parentSessionId,
    )
})

// --- Edit/Write tools: fetch structuredPatch + originalFile from the tool_result item ---
// When fileChangeStats is available, we know the backend has computed hunk data.
// We fetch the actual tool_result item to get the real structuredPatch with file line numbers
// and the originalFile content for full-file diff rendering.
const fileChangeBackendPatch = ref(null)
const fileChangeOriginalFile = ref(null)
const fileChangeBackendPatchLoading = ref(false)

watchEffect(async () => {
    // Subagent path: helpers don't fetch backend patch (rendering uses input directly).
    if (props.parentSessionId) return

    const helpers = toolHelpers.value
    if (!helpers || !helpers.needsBackendPatchFetch(props.name) || !fileChangeStats.value) {
        fileChangeBackendPatch.value = null
        fileChangeOriginalFile.value = null
        return
    }
    // Pick the latest tool_result line for the backend-patch fetch
    // (preserves the previous ``Max(tool_result_line_num)``
    // aggregation semantic now that the API surfaces the full list
    // ordered ASC). Claude Code's Edit / Write only emit a single
    // result, so first == last in practice; other providers don't
    // reach this path (``needsBackendPatchFetch`` is false).
    const resultLineNums = toolState.value?.toolResultLineNums
    const lineNum = resultLineNums?.length ? resultLineNums[resultLineNums.length - 1] : null
    if (!lineNum) return
    if (fileChangeBackendPatch.value?._lineNum === lineNum) return

    function applyExtracted(parsed) {
        const data = helpers.extractBackendPatchData(parsed)
        if (!data) return
        if (data.patch) {
            fileChangeBackendPatch.value = Object.freeze(
                Object.assign([...data.patch], { _lineNum: lineNum })
            )
        }
        if (typeof data.originalFile === 'string') {
            fileChangeOriginalFile.value = data.originalFile
        }
    }

    const item = dataStore.getSessionItem(props.sessionId, lineNum)
    if (item && hasContent(item)) {
        applyExtracted(getParsedContent(item))
        return
    }
    // Share: the result line is ceiling-filtered out of /items, so fetch it by tool
    // id via the ceiling-exempt seam and seed the store — then extract as usual.
    if (fetchBackendPatchItems) {
        fileChangeBackendPatchLoading.value = true
        try {
            const rows = await fetchBackendPatchItems(props.toolId)
            if (rows?.length) {
                dataStore.addSessionItems(props.sessionId, rows)
                const fetched = dataStore.getSessionItem(props.sessionId, lineNum)
                if (fetched && hasContent(fetched)) applyExtracted(getParsedContent(fetched))
            }
        } finally {
            fileChangeBackendPatchLoading.value = false
        }
        return
    }
    fileChangeBackendPatchLoading.value = true
    try {
        await dataStore.loadSessionItemsRanges(
            props.projectId, props.sessionId, [lineNum], props.parentSessionId
        )
        const fetched = dataStore.getSessionItem(props.sessionId, lineNum)
        if (fetched && hasContent(fetched)) {
            applyExtracted(getParsedContent(fetched))
        }
    } finally {
        fileChangeBackendPatchLoading.value = false
    }
})

// Whether this tool_use predates the session's last start/stop cycle
// (session was restarted or stopped since — this tool can't be running)
const isStaleToolUse = computed(() => {
    if (!props.timestamp) return false
    const cutoff = getSessionCutoffMs(dataStore.sessions[props.sessionId])
    return cutoff > 0 && new Date(props.timestamp).getTime() < cutoff
})

// Unix timestamp (seconds) for ProcessDuration — from the JSONL item timestamp
const toolStartedAt = computed(() => {
    if (!props.timestamp) return null
    return new Date(props.timestamp).getTime() / 1000
})

// --- Tool running spinner (for all tools except Agent/Task which have their own UI) ---

// Number of result rows the helper says are needed before the Result
// section can render meaningful content. Drives both the polling
// loop and the "Result not yet available" placeholder. Default 1
// (= render whatever arrives first); Codex's ``apply_patch`` raises
// it to 2 so the rich canonical ``FileChange`` item is always part of
// what's displayed (see helper docs).
const requiredDisplayCount = computed(() => (
    toolHelpers.value?.getRequiredResultCountForDisplay(props.name, props.input, helperOptions.value) ?? 1
))

const toolSpinnerId = computed(() => `tool-spinner-${props.toolId}`)

// --- Agent card state (design §8.3) ---
// An agent card is a spawn card (`isTask`) or a control card: a call that
// targets an agent (Claude `SendMessage` / `TaskStop` / `TaskOutput`, Codex
// `followup_task` / `send_message` / `interrupt_agent`), known once its
// interaction reaches the store (or the share shim). Until then, a control
// call is a generic card. The pure rules live in `utils/agentCardState.js`.

// Spawn cards: the agent link, from the store cache (populated by
// `fetchSubagentsState` on session load and by the WS `agent_link_created`
// handler — no polling needed).
const agentLink = computed(() => dataStore.getAgentLink(props.sessionId, props.toolId))
// Control cards: the interaction this call records on its agent.
const agentInteraction = computed(() => dataStore.getAgentInteraction(props.sessionId, props.toolId))
const isAgentCard = computed(() => isTask.value || !!agentInteraction.value)
const isControlCard = computed(() => !isTask.value && !!agentInteraction.value)
// The spawned agent, else the agent the control call targets.
const agentId = computed(() => agentLink.value?.agentId ?? agentInteraction.value?.agentId)
// The backend's run state of that agent (`running`, `runStartedAt`,
// `runBackground`, `rootSessionId`, `runs`), or null.
const agentRunState = computed(() => (agentId.value ? dataStore.getAgentRunState(agentId.value) : null))

// Cutoff of the tree root. Never the card's own `rootSessionId` in the share
// viewer: in its drawer, that is the agent itself (cutoff 0).
const treeCutoffMs = computed(() => getSessionCutoffMs(dataStore.getSession(treeRootId({
    runStateRoot: agentRunState.value?.rootSessionId,
    linkRoot: dataStore.getAgentLinkInfo(props.sessionId)?.rootSessionId,
    cardRootId: rootSessionId.value,
    sharedSessionId,
}))))

const resultCount = computed(() => toolState.value?.resultCount ?? 0)
// The provider helper's own running check (count / content based).
const helperToolRunning = computed(() => (
    !!toolHelpers.value?.isToolRunning(props.name, props.input, helperOptions.value)
))
// Rows the card fetches before it stops polling (not the display count).
const expectedResultCount = computed(() => (
    toolHelpers.value?.getExpectedResultCount(props.name, props.input, helperOptions.value) ?? 1
))

// The card's own run (a spawn, or a run-opening interaction) is still open.
// Its root is the run state's, which is also `treeCutoffMs`'s first choice.
const isOwnRunOpen = computed(() => ownRunOpen({
    runState: agentRunState.value,
    ownerSessionId: props.sessionId,
    toolUseId: props.toolId,
    isRunCall: isTask.value || !!agentInteraction.value?.opensRun,
    cutoffMs: treeCutoffMs.value,
    runStatesAvailable: dataStore.runStatesAvailable,
    transcriptFrozen: transcriptFrozen.value,
}))

// The call has no result yet and can still get one (with the owner gate
// when a subagent made it).
const isCallPending = computed(() => pendingCall({
    count: resultCount.value,
    callError: toolState.value?.error,
    transcriptFrozen: transcriptFrozen.value,
    callAt: props.timestamp,
    treeCutoffMs: treeCutoffMs.value,
    ownerIsSubagent: !!props.parentSessionId,
    runStatesAvailable: dataStore.runStatesAvailable,
    ownerRunState: props.parentSessionId ? dataStore.getAgentRunState(props.sessionId) : null,
    ownerRunning: !!props.parentSessionId && dataStore.isAgentRunning(props.sessionId),
}))

// An acknowledged spawn whose run has not reached the run state yet.
const isSpawnAwaitingRun = computed(() => spawnAwaitingRun({
    isTask: isTask.value,
    count: resultCount.value,
    hasOwnRunEntry: !!agentRunState.value?.runs?.[runKey(props.sessionId, props.toolId)],
    callError: toolState.value?.error,
    runStatesAvailable: dataStore.runStatesAvailable,
    transcriptFrozen: transcriptFrozen.value,
    callAt: props.timestamp,
    treeCutoffMs: treeCutoffMs.value,
    helperRunning: helperToolRunning.value,
}))

// The result fetch pipeline's polling predicate. Read at each evaluation, so
// a card that becomes a control card while it polls switches predicate.
const resultFetchPredicate = p => (isAgentCard.value
    ? needsMoreRows({
        ...p,
        ownRunOpen: isOwnRunOpen.value,
        expectedCount: expectedResultCount.value,
        pendingCall: isCallPending.value,
        spawnAwaitingRun: isSpawnAwaitingRun.value,
    })
    : genericCardPredicate({
        ...p,
        isToolRunning: isToolRunning.value,
        displayCount: requiredDisplayCount.value,
        isStaleToolUse: isStaleToolUse.value,
    }))

// Generic tool spinner. A spawn card has its own widget; a control card spins
// only while its call is pending, with the same term as its Result section.
const isToolRunning = computed(() => {
    if (transcriptFrozen.value) return false
    if (isTask.value) return false
    if (agentInteraction.value) return resultCount.value === 0 && isCallPending.value
    if (isStaleToolUse.value) return false
    // Defer to the provider-level helper so a tool whose finished-ness
    // is signalled by content (e.g. Codex's ``exec_command`` chain
    // reading ``toolState.extra.is_terminated``) overrides the default
    // count-based check without touching this shell.
    return helperToolRunning.value
})

// The agent runs now (the backend's run state, cut by its root's cutoff),
// for spawn and control cards alike.
const isAgentRunning = computed(() => (
    !transcriptFrozen.value && !!agentId.value && dataStore.isAgentRunning(agentId.value)
))

// The pre-link "agent starting" spinner of a spawn card. Stops when the
// spawn failed (`toolState.error`, or the helper no longer running — e.g. a
// rejected Codex `spawn_agent` ack), when it predates the tree root's
// cutoff, and, with no result yet, when its call can no longer resolve.
const isAgentSpawnPending = computed(() => spawnPending({
    isTask: isTask.value,
    agentId: agentId.value,
    transcriptFrozen: transcriptFrozen.value,
    callAt: props.timestamp,
    treeCutoffMs: treeCutoffMs.value,
    helperRunning: helperToolRunning.value,
    count: resultCount.value,
    pendingCall: isCallPending.value,
    callError: toolState.value?.error,
}))

// Unix seconds (for ProcessDuration) of the agent's current run start.
const agentRunStartedAt = computed(() => {
    const startedMs = Date.parse(agentRunState.value?.runStartedAt ?? '')
    return Number.isNaN(startedMs) ? null : startedMs / 1000
})

// Stop button: providers whose backend ``stop_subagent`` hook isn't wired
// (Codex today) opt out (default in BaseToolHelpers is true). Never in the
// share viewer, whose bundle always injects `fetchToolResult` and aliases
// `stopSubagent` to a no-op.
const canStopAgent = computed(() => !fetchToolResult && !!providerHelpers.value?.canStopSubagent())
const showStopAgent = computed(() => (
    isAgentRunning.value && !!agentRunState.value?.runBackground && canStopAgent.value
))

// A control card's header summary: its agent's name (null on other cards,
// which keep `summaryRendering`).
const controlAgentName = computed(() => (
    isControlCard.value ? controlCardAgentName(agentId.value, dataStore) : null
))
// --- End of agent card state ---

const agentCommentsCount = computed(() => {
    if (!agentId.value) return 0
    return codeCommentsStore.getCommentsBySession(props.projectId, props.parentSessionId || props.sessionId)
        .filter(c => c.subagentSessionId === agentId.value).length
})

// Unique ID for the View Agent button (for tooltip targeting)
const viewAgentButtonId = computed(() => `view-agent-${props.toolId}`)

// Code comments indicator for file-change tools
const isEditOrWrite = computed(() => !!toolHelpers.value?.isFileChangeTool(props.name))
const toolCommentsCount = computed(() => {
    if (!isEditOrWrite.value) return 0
    if (!toolHelpers.value?.getFilePath(props.name, props.input)) return 0
    return codeCommentsStore.getCommentsBySession(props.projectId, rootSessionId.value)
        .filter(c => c.source === 'tool' && c.sourceRef === props.toolId).length
})

// Track when a stop-agent request has been sent
const stoppingAgent = ref(false)

// Reset stoppingAgent when the agent stops running
watch(isAgentRunning, (running) => {
    if (!running) {
        stoppingAgent.value = false
    }
})

/**
 * Navigate to the subagent tab.
 */
function navigateToSubagent() {
    if (!agentId.value) return
    if (openSubagent) { openSubagent(agentId.value); return }
    // Preserve the current frame (prefix mode + current project + workspace) and
    // only open the subagent suffix. Carrying the workspace explicitly keeps it
    // even when viewing a cross-filter session whose project is outside it.
    router.push(sessionRouteLocation(
        { id: rootSessionId.value, project_id: props.projectId },
        route,
        { subagentId: agentId.value },
    ))
}

// --- Workflow link (the in-chat "View Workflow" button) ---
// run_id for this Workflow tool_use, reactive from the store cache (populated
// by fetchWorkflowLinks on load + the workflow_link_created WS event).
const isWorkflow = computed(() => props.name === 'Workflow')
const workflowRunId = computed(() => dataStore.getWorkflowLink(props.sessionId, props.toolId))
const viewWorkflowButtonId = computed(() => `view-workflow-${props.toolId}`)

// Whether the summary's right block renders a wa-button: the three branches of the
// template that render one (View Agent + Stop agent, View Workflow, View in Files), with
// their exact v-if conditions. It sets `.item-details--summary-button` on the card, which
// the header rules of SessionItem.vue key on (a class: a :has() test on the card would make
// every DOM mutation of the page restyle every shadow part).
const hasSummaryButton = computed(() =>
    (isAgentCard.value && !isAgentSpawnPending.value && !!agentId.value)
    || (isWorkflow.value && !props.parentSessionId && !!workflowRunId.value)
    || !!canViewInFilesTab.value)

/** Open the Workflows tab focused on this run. */
function navigateToWorkflow() {
    if (!workflowRunId.value) return
    // Same session, Workflows tab focused on this run: reuse the frame logic
    // (prefix mode + current project + workspace) and switch to the workflows tab.
    const location = sessionRouteLocation({ id: props.sessionId, project_id: props.projectId }, route)
    location.name = `${location.name}-workflows`
    location.params.runId = workflowRunId.value
    router.push(location)
}

/**
 * Stop the running agent via the SDK.
 */
function handleStopAgent() {
    if (agentId.value && isAgentRunning.value && !stoppingAgent.value) {
        stoppingAgent.value = true
        stopSubagent(rootSessionId.value, agentId.value)
    }
}

// Create the result fetch pipeline's watchers last: its getters read
// computeds declared throughout this setup.
startResultFetch()

</script>

<template>
    <wa-details ref="toolUseDetailsRef" :open="isOpen" :style="instantOpen ? { '--show-duration': '0ms', '--hide-duration': '0ms' } : null" class="item-details tool-use" :class="{ 'item-details--summary-button': hasSummaryButton }" icon-placement="start" @wa-show.self="onToolUseOpen" @wa-hide.self="onToolUseClose" @wa-after-hide.self="onToolUseAfterHide">
        <div slot="summary" class="items-details-summary">
            <div class="items-details-summary-left">
                <strong v-if="isTask && displayName" class="items-details-summary-name">{{ displayName.name }}<span v-if="displayName.namespace" class="items-details-summary-quiet"> ({{ displayName.namespace }})</span></strong>
                <strong v-else class="items-details-summary-name">{{ formatToolNameForHeader(name, headerLabel) }}</strong>
                <!-- Control card: its agent's name replaces the provider summary. -->
                <template v-if="controlAgentName">
                    <span class="items-details-summary-separator"> — </span>
                    <span class="items-details-summary-description">{{ controlAgentName }}</span>
                </template>
                <template v-else-if="summaryRendering">
                    <span class="items-details-summary-separator"> — </span>
                    <component :is="summaryRendering.component" v-bind="summaryRendering.props" />
                    <CodeCommentsIndicator :count="toolCommentsCount" :show-tooltip="false" class="tool-comments-indicator" />
                </template>
            </div>
            <div class="items-details-summary-right">
                <!-- Agent widget on every agent card: spawn cards and control
                     cards (a call targeting an agent), at every depth -->
                <template v-if="isAgentCard">
                    <!-- Spawn card, agent not yet started: spinner. Hidden when
                         the spawn itself failed (toolState.error), was
                         otherwise flagged terminated by the backend, or can no
                         longer start — see isAgentSpawnPending. -->
                    <wa-spinner v-if="isAgentSpawnPending" class="agent-starting-spinner"></wa-spinner>
                    <!-- Agent started: View Agent button (with animated robot
                         if still running). Skipped when the spawn ack failed
                         and no AgentLink was ever created — the error
                         callout below already tells the user what happened,
                         and a View Agent click would just be a no-op. -->
                    <template v-else-if="agentId">
                        <AppTooltip deferred v-if="isAgentRunning && agentRunStartedAt" :for="viewAgentButtonId">
                            <i18n-t keypath="session.tools.agentRunningFor" scope="global"><template #duration><ProcessDuration :state-changed-at="agentRunStartedAt" /></template></i18n-t>
                        </AppTooltip>
                        <wa-button
                            :id="viewAgentButtonId"
                            size="small"
                            variant="brand"
                            appearance="outlined"
                            @click.stop="navigateToSubagent"
                        >
                            <wa-icon v-if="isAgentRunning" slot="start" name="robot" class="robot-working" :style="{ color: PROCESS_STATE_COLORS[PROCESS_STATE.ASSISTANT_TURN] }"></wa-icon>
                            {{ $t('session.tools.viewAgent') }}
                            <CodeCommentsIndicator slot="end" :count="agentCommentsCount" :show-tooltip="false" class="agent-comments-indicator" />
                        </wa-button>
                        <wa-button
                            v-if="showStopAgent"
                            :id="`stop-agent-${props.toolId}`"
                            size="small"
                            variant="danger"
                            appearance="outlined"
                            class="stop-agent-button"
                            :loading="stoppingAgent"
                            :disabled="stoppingAgent"
                            @click.stop="handleStopAgent"
                        >
                            <wa-icon name="ban" :label="$t('session.process.stopAgent')"></wa-icon>
                        </wa-button>
                        <AppTooltip deferred v-if="showStopAgent" :for="`stop-agent-${props.toolId}`">{{ $t('session.process.stopAgentTooltip') }}</AppTooltip>
                    </template>
                </template>
                <!-- View Workflow indicator for the Workflow tool_use (regular sessions only) -->
                <template v-if="isWorkflow && !parentSessionId && workflowRunId">
                    <wa-button
                        :id="viewWorkflowButtonId"
                        size="small"
                        variant="brand"
                        appearance="outlined"
                        @click.stop="navigateToWorkflow"
                    >
                        <wa-icon slot="start" name="sitemap"></wa-icon>
                        {{ $t('session.tools.viewWorkflow') }}
                    </wa-button>
                    <AppTooltip deferred :for="viewWorkflowButtonId">{{ $t('session.tools.openWorkflow') }}</AppTooltip>
                </template>
                <!-- Tool running spinner (Bash, WebFetch, MCP, etc.) -->
                <template v-if="isToolRunning">
                    <AppTooltip deferred v-if="toolStartedAt" :for="toolSpinnerId">
                        <i18n-t keypath="session.tools.runningFor" scope="global"><template #duration><ProcessDuration :state-changed-at="toolStartedAt" /></template></i18n-t>
                    </AppTooltip>
                    <wa-spinner :id="toolSpinnerId" class="tool-running-spinner"></wa-spinner>
                </template>
                <!-- File change stats (Edit / Write) -->
                <span v-if="fileChangeStats" class="file-change-stats">
                    <span class="diff-added">+{{ fileChangeStats.lines_added }}</span>
                    <span v-if="fileChangeStats.lines_removed != null" class="diff-removed">-{{ fileChangeStats.lines_removed }}</span>
                </span>
                <!-- Tool error indicator -->
                <wa-icon v-if="isToolError" name="xmark" class="tool-error-icon"></wa-icon>
                <!-- View in Files tab button (Read / Write / Edit) — last in the row -->
                <template v-if="canViewInFilesTab">
                    <wa-button
                        :id="viewInFilesButtonId"
                        size="small"
                        variant="neutral"
                        appearance="outlined"
                        class="view-in-files-button"
                        @click.stop="openInFilesTab"
                    >
                        <wa-icon name="folder-open"></wa-icon>
                    </wa-button>
                    <AppTooltip deferred :for="viewInFilesButtonId">{{ $t('session.tools.viewInFiles') }}</AppTooltip>
                </template>
            </div>
        </div>
        <template v-if="isOpen || isClosing()">
            <component
                v-if="inputRendering"
                :is="inputRendering.component"
                v-bind="inputRendering.props"
            />
            <div v-else-if="displayInput" class="tool-input">
                <JsonHumanView :value="displayInput" :overrides="inputOverrides" />
            </div>
            <div v-else class="tool-no-input">
                {{ $t('session.tools.noInput') }}
            </div>
            <!-- Tool error message (shown directly, replaces the Result details unless Bash/Unknown) -->
            <wa-callout v-if="isToolError" variant="danger" class="tool-error-message">
                <wa-icon slot="icon" name="circle-exclamation"></wa-icon>
                <MarkdownContent v-if="errorAsMarkdown" :source="toolErrorText" :show-toolbar="false" />
                <template v-else>{{ toolErrorText }}</template>
            </wa-callout>
            <template v-if="showResultDetails">
                <!-- Inline-result tools (e.g. view_image): the result IS the
                     body — render it directly in place of the "Result"
                     disclosure, fetched as soon as the card opened. -->
                <div v-if="rendersResultInline" class="tool-result-inline">
                    <div v-if="resultState === 'loading'" class="tool-result-loading">
                        <wa-spinner></wa-spinner>
                        <span>{{ $t('session.tools.resultLoading') }}</span>
                    </div>
                    <div v-else-if="resultState === 'error'" class="tool-result-error">
                        {{ $t('session.tools.resultError', { error: resultError }) }}
                    </div>
                    <div v-else-if="resultState === 'loaded' && !displayResult && showsPending" class="tool-result-polling">
                        <wa-spinner></wa-spinner>
                        <span>{{ $t('session.tools.resultPending') }}</span>
                    </div>
                    <div v-else-if="resultState === 'loaded' && !displayResult" class="tool-result-empty">
                        {{ $t('session.tools.noResult') }}
                    </div>
                    <div v-else-if="resultState === 'loaded' && displayResult" class="tool-result-data">
                        <component
                            v-if="resultRendering"
                            :is="resultRendering.component"
                            v-bind="resultRendering.props"
                        />
                        <JsonHumanView
                            v-else
                            :value="displayResult"
                            :overrides="resultOverrides"
                        />
                    </div>
                    <div v-if="refreshNote" class="tool-result-refresh-note">{{ $t('session.tools.refreshError', { error: resultError }) }}</div>
                </div>
                <wa-details v-else ref="resultDetailsRef" :open="isResultOpen" :style="instantOpen ? { '--show-duration': '0ms', '--hide-duration': '0ms' } : null" class="tool-result" @wa-show="onResultOpen" @wa-hide="onResultClose">
                    <span slot="summary">{{ $t('session.tools.resultLabel') }}</span>
                    <div class="tool-result-content">
                        <div v-if="resultState === 'loading'" class="tool-result-loading">
                            <wa-spinner></wa-spinner>
                            <span>{{ $t('session.tools.resultLoading') }}</span>
                        </div>
                        <div v-else-if="resultState === 'error'" class="tool-result-error">
                            {{ $t('session.tools.resultError', { error: resultError }) }}
                        </div>
                        <div v-else-if="resultState === 'loaded' && !displayResult && showsPending" class="tool-result-polling">
                            <wa-spinner></wa-spinner>
                            <span>{{ $t('session.tools.resultPending') }}</span>
                        </div>
                        <div v-else-if="resultState === 'loaded' && !displayResult" class="tool-result-empty">
                            {{ $t('session.tools.noResult') }}
                        </div>
                        <div v-else-if="resultState === 'loaded' && displayResult" class="tool-result-data">
                            <div v-if="resultRendering" :class="{ 'tool-result-dedicated': !resultRendering.uncapped }">
                                <component
                                    :is="resultRendering.component"
                                    v-bind="resultRendering.props"
                                />
                            </div>
                            <JsonHumanView
                                v-else
                                :value="displayResult"
                                :overrides="resultOverrides"
                            />
                        </div>
                        <div v-if="refreshNote" class="tool-result-refresh-note">{{ $t('session.tools.refreshError', { error: resultError }) }}</div>
                    </div>
                </wa-details>
            </template>
        </template>
    </wa-details>
</template>

<style scoped>
wa-details::part(content) {
    padding-top: 0;
}

wa-details.item-details {
    .items-details-summary {
        .agent-starting-spinner, .tool-running-spinner {
            font-size: 1.2em;
        }
        .agent-starting-spinner {
            --indicator-color: var(--wa-color-warning-60);
        }
        .agent-comments-indicator, .tool-comments-indicator {
            font-size: var(--wa-font-size-xs);
        }
    }

    .tool-error-icon {
        color: var(--wa-color-danger-50);
        font-size: 1.2em;
    }

    .file-change-stats {
        display: flex;
        gap: var(--wa-space-xs);
        font-family: var(--wa-font-mono);
        font-weight: bold;
        white-space: nowrap;

        .diff-added {
            color: var(--wa-color-success-50);
        }
        .diff-removed {
            color: var(--wa-color-danger-50);
        }
    }
}

/* Hide the "BASH" language label for tool inputs (used for bash tools, so it's always bash) */
.tool-input > .jhv-node :deep(pre.shiki[data-language="bash"]) {
    padding-top: 16px;
}
.tool-input > .jhv-node :deep(pre.shiki[data-language="bash"]::before) {
    display: none;
}

.tool-input {
    /* Side spacing: the open details' (moved from its content part, motion.css). */
    padding: 0 var(--spacing, 0);
    overflow-x: auto;
}

.tool-no-input {
    color: var(--wa-color-text-quiet);
    font-style: italic;
    padding: var(--wa-space-xs) var(--spacing, 0);
}

.tool-result {
    margin-top: calc(var(--card-spacing, var(--wa-space-l)) / 2);
}

/* Inline-result body (in place of the "Result" disclosure) — same top
 * gap as the collapsible so the card spacing stays consistent. */
.tool-result-inline {
    margin-top: calc(var(--card-spacing, var(--wa-space-l)) / 2);
}

/* No bottom padding of its own: the details' content part already ends with the card spacing
   (16px), the same as the sides, so a result card has equal margins left, right and below. */
.tool-result-content {
    padding: var(--wa-space-xs) 0 0;
}

/* The Result's scroller is two levels below its details, so the side spacing (moved out of
   the details' content part by motion.css) goes down to it, and to the Result's other lines. */
.tool-result-content > :not(.tool-result-data),
.tool-result-content > .tool-result-data > * {
    padding-inline: var(--spacing);
}

.tool-result-loading,
.tool-result-polling {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    color: var(--wa-color-text-quiet);
}

.tool-error-message {
    margin-top: var(--wa-space-xs);
}

.tool-result-error {
    color: var(--wa-color-danger-60);
}

.tool-result-refresh-note {
    margin-top: var(--wa-space-xs);
    color: var(--wa-color-danger-60);
    font-size: var(--wa-font-size-s);
}

.tool-result-empty {
    color: var(--wa-color-text-quiet);
    font-style: italic;
}

.tool-result-data {
    overflow-x: auto;
}

/* The markdown raw / copy toolbar belongs to messages, Thinking and Reasoning (placed
   outside their block by SessionItem.vue). Nothing in a tool card gets it — the JSON view
   of the input or result, a dedicated result, the error callout: the code blocks keep
   their own wrap / copy buttons. Hidden here rather than per component, because
   JsonHumanView keeps it elsewhere (permission prompts, workflows, orchestration). */
.tool-use :deep(.markdown-toolbar) {
    display: none;
}

/* A dedicated result (Read, Bash, WebFetch…) gets the same cap as the generic JSON view's
   text and markdown blocks (SessionItem.vue) and the diffs: a long output scrolls inside
   instead of unrolling thousands of pixels into the transcript. */
.tool-result-dedicated {
    max-height: 20rem;
    overflow: auto;
    /* Isolates the (possibly huge) content's layout and paint from the card's height
       animation (wa-details motion, utils/detailsMotion.js). */
    contain: content;
}

.read-result-header {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    margin-bottom: var(--wa-space-xs);
}
</style>

<style>
/* Common summary classes — non-scoped so per-tool summary mini-components
 * (under items/claude_code/summary/) can use them by name without scoped CSS
 * isolation. SessionItem.vue (parent) already declares
 * `.items-details-summary-separator` and base `.items-details-summary-description`
 * styles globally; we keep the shell-specific `word-wrap: break-word` override
 * here so the description still wraps the way it did before this refactor. */

.items-details-summary-description {
    /* Less aggressive than SessionItem.vue's `overflow-wrap: anywhere` —
     * preserves pre-refactor wrapping behaviour for tool descriptions. */
    word-wrap: break-word;

    &.no-wrap {
        white-space: nowrap;
    }

    /* Single-line ellipsis truncation (opt-in via DescriptionSummary's
     * ``truncate`` prop — Codex's Exec summary uses it). The
     * ``min-width: 0`` lets the span shrink below its intrinsic
     * ``max-content`` inside the inline-flex parent. */
    &.truncate-summary {
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
        min-width: 0;
    }
}

/* When the summary uses an icon wrapper, the wrapper itself must be
 * shrinkable too so its inner truncate-summary span has a width to
 * work against. */
.items-details-summary-file.truncate-summary-wrapper {
    min-width: 0;
    max-width: 100%;
    overflow: hidden;
}

.items-details-summary-quiet {
    color: var(--wa-color-text-quiet);
}

.items-details-summary-file {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
}

.items-details-summary-file-icon {
    vertical-align: text-bottom;
    flex-shrink: 0;
}
</style>
