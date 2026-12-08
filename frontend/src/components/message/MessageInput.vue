<script setup>
import { useI18n } from 'vue-i18n'
import { getComposerPlaceholder } from '../../i18n/composerPlaceholder.js'
// MessageInput.vue - Text input + send/apply controls for a session.
// Per-session agent settings (model, effort, …) live in the
// ``useSessionAgentSettings`` composable; the trigger summary and the
// popover that exposes them are rendered by AgentSettingsSummary /
// AgentSettingsPopover. This component owns the textarea, attachments,
// pickers, and the send pipeline.
import { ref, computed, watch, nextTick, useId, toRef, onMounted, onBeforeUnmount } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { useResizeObserver } from '@vueuse/core'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { getProviderHelpers, getProviderLabel } from '../../providers'
import { sendWsMessage, notifyUserDraftUpdated } from '../../composables/useWebSocket'
import { useSessionAgentSettings } from '../../composables/useSessionAgentSettings'
import { useAttachFile } from '../../composables/useAttachFile'
import { ensureProjectTrust } from '../../composables/useTrustGate'
import { useFooterBlockMotion } from '../../composables/useFooterMotion.js'
import { resolveProjectTrust } from '../../utils/trust'
import { isProjectlessSession } from '../../utils/projectless.js'
import { vPopoverFocusFix } from '../../directives/vPopoverFocusFix'
import {
    attachmentBadge,
    attachmentChipItem,
    composerAttachmentsReady,
    composerStripItems,
    legacyMediaIdOfStripItem,
    sendComposerMessage,
    setAttachmentPayloadFields,
    snapshotAttachments,
} from '../../utils/composerAttachments'
import { toast } from '../../composables/useToast'
import { createSelectionCommentSendController } from '../../utils/selectionCommentSend.js'
import { useCodeCommentsStore, formatAllComments } from '../../stores/codeComments'
import { getParsedContent } from '../../utils/parsedContent'
import { generateUUID } from '../../utils/crypto'
import AttachmentStrip from '../media/AttachmentStrip.vue'
import AppTooltip from '../ui/AppTooltip.vue'
import FilePickerPopup from '../files/FilePickerPopup.vue'
import CommandPickerPopup from './CommandPickerPopup.vue'
import MessageHistoryPickerPopup from './MessageHistoryPickerPopup.vue'
import MessageSnippetsBar from './MessageSnippetsBar.vue'
import MessageSnippetsDialog from './MessageSnippetsDialog.vue'
import AgentSettingsSummary from './AgentSettingsSummary.vue'
import AgentSettingsPopover from './AgentSettingsPopover.vue'
import CollapsedBar from './CollapsedBar.vue'
import HybridModeExplainer from './HybridModeExplainer.vue'
import AsyncQuestions from './AsyncQuestions.vue'
import { ASYNC_QUESTION_RECOVERY_NOTICE_KEY, ASYNC_QUESTION_RECOVERY_NOTICE, classifyAsyncQuestionSend, prepareAsyncQuestionSend } from '../../utils/asyncQuestions.js'
import { useMessageSnippetsStore } from '../../stores/messageSnippets'
import { useWorkspacesStore } from '../../stores/workspaces'
import { mapGroupedEntries } from '../../utils/snippetGroups'
import { getUnavailablePlaceholders, resolveSnippetText } from '../../utils/snippetPlaceholders'
import { padInsertion } from '../../utils/sessionLink.js'
import { SHORTCUT, commandActivationShortcutId, isGoPendingChord } from '../../utils/shortcutRegistry.js'
import { isShortcutEnabled } from '../../utils/shortcutGate.js'

const { t, locale } = useI18n()

const props = defineProps({
    sessionId: {
        type: String,
        required: true
    },
    projectId: {
        type: String,
        required: true
    },
    // When true, the composer shares the footer with a pending request: it stays
    // fully usable for *preparing* a message but sending is blocked — the Send /
    // Apply-settings button is hidden (replaced by a "Sending paused" indicator)
    // and the keyboard send shortcut is disabled. It also defaults to its collapsed
    // bar when the request appears (independently re-expandable). The composer's
    // collapse state stays fully its own otherwise.
    sendingLocked: {
        type: Boolean,
        default: false
    },
    sendingLockedReason: {
        type: String,
        default: ''
    },
    sendingLockedPresentation: {
        type: String,
        default: 'paused',
        validator: value => ['paused', 'disabled'].includes(value)
    },
    // Blocking requests own the footer fields. Keep optional choices in the store.
    hideAsyncQuestions: { type: Boolean, default: false },
    // When true, another panel (a pending request, the hybrid terminal block
    // and/or the goal bar) is rendered above the composer in the footer —
    // regardless of that panel's own expanded/collapsed state. Drives the top
    // separator hairline so the composer always reads as distinct from whatever
    // sits above it. A superset of ``sendingLocked`` (which only tracks the
    // pending request).
    hasPanelAbove: {
        type: Boolean,
        default: false
    },
    // Hybrid sessions only: the embedded terminal is closed AND needs the user
    // directly (a prompt only the CLI can show, or a blocked composer). Tints
    // the hybrid icon so the warning callout above the composer has an obvious
    // target. The callout itself carries the reason; the icon opens the terminal.
    terminalAttention: {
        type: Boolean,
        default: false
    },
    // Hybrid sessions only: whether the embedded terminal block is currently
    // visible (open, or its warning callout). When it is NOT, and the composer
    // is collapsed, the hybrid icon is reproduced on the collapsed bar so the
    // terminal stays one click away.
    terminalVisible: {
        type: Boolean,
        default: false
    },
    // Focus the textarea once when it shows a draft. The home composer module
    // turns it off: the home page opens without taking the keyboard.
    autofocus: {
        type: Boolean,
        default: true
    },
    // The composer can collapse to a one-line bar (see "Collapse-to-a-single-line"
    // below). False where there is no conversation to free room for (the home
    // composer module): no collapse button, no collapse request.
    collapsible: {
        type: Boolean,
        default: true
    },
    // Cancel on a draft deletes it and emits `cancelled`, without leaving the
    // page (the home composer module). Default: back to the project or the
    // "All projects" page.
    stayOnCancel: {
        type: Boolean,
        default: false
    },
    // Offer "Keep as draft" on a draft: emits `keep-draft`, the parent puts the
    // draft aside (the home composer module).
    keepDraftAction: {
        type: Boolean,
        default: false
    }
})

const router = useRouter()
const route = useRoute()
const store = useDataStore()
const { attachFile } = useAttachFile()
const settingsStore = useSettingsStore()
const codeCommentsStore = useCodeCommentsStore()

const settings = useSessionAgentSettings(toRef(props, 'sessionId'))
const {
    selectedModel,
    selectedPermissionMode,
    selectedEffort,
    selectedThinking,
    selectedClaudeInChrome,
    selectedFastMode,
    selectedContextMax,
    activeModel,
    activePermissionMode,
    activeEffort,
    activeThinking,
    activeClaudeInChrome,
    activeFastMode,
    activeContextMax,
    isStarting,
    processState,
    isContextMaxForced,
    hasDropdownsChanged,
    hasSettingsChanged,
} = settings

// Detect "All Projects" mode from route name
const isAllProjectsMode = computed(() => route.name?.startsWith('projects-'))

// `expand` fires when the user expands the composer, so the parent can reduce the
// pending request (at most one of the two footer panels is expanded at a time).
// `sent` fires after a message (not a settings-only update) left; `cancelled`
// after Cancel deleted the draft with `stayOnCancel`.
const emit = defineEmits(['needs-title', 'request-expand', 'request-collapse', 'open-terminal', 'sent', 'cancelled', 'keep-draft'])

// Get session data to check if it's a draft
const session = computed(() => store.getSession(props.sessionId))
const isDraft = computed(() => session.value?.draft === true)
// A virtual draft (the home composer's empty slot, see store.createDraftSession)
// is not a draft for the user yet: nothing to cancel nor to keep.
const isVirtualDraft = computed(() => isDraft.value && session.value?.virtual === true)
// A projectless session runs in its own folder, with its folder trust.
const isProjectless = computed(() => isProjectlessSession(session.value))
// A projectless draft that joins an existing folder ("Implement in a new session" of
// a Codex plan) cannot be ephemeral: the server refuses it. A new projectless draft can.
const joinsFolder = computed(() => isProjectless.value && !!session.value?.projectless_folder)
// A projectless draft has no files yet (its folder is created at the first
// send): no @ button, no @ trigger, no @ hint in the placeholder.
const filePathsAvailable = computed(() => !(isProjectless.value && isDraft.value && !session.value?.projectless_folder))
const providerLabel = computed(() => getProviderLabel(session.value?.provider))

// Width the settings chip's summary may take: the slot's width (all the room
// the actions row leaves, whatever the chip shows) less the chip's own padding
// and border. The summary drops items whole to fit in it, so the chip always has
// the width of what it shows.
const settingsSlotRef = ref(null)
const settingsSummaryWidth = ref(null)
function measureSettingsSlot() {
    const slot = settingsSlotRef.value
    const button = slot?.querySelector('.settings-button')
    if (!button) return
    const base = button.shadowRoot?.querySelector('[part~="base"]')
    if (!base) {
        // First render: the button has not rendered its shadow tree yet.
        customElements.whenDefined('wa-button').then(() => button.updateComplete).then(() => {
            if (button.shadowRoot?.querySelector('[part~="base"]')) measureSettingsSlot()
        })
        return
    }
    const style = getComputedStyle(base)
    const chrome = ['paddingLeft', 'paddingRight', 'borderLeftWidth', 'borderRightWidth']
        .reduce((sum, prop) => sum + (parseFloat(style[prop]) || 0), 0)
    settingsSummaryWidth.value = Math.max(0, slot.getBoundingClientRect().width - chrome)
}
useResizeObserver(settingsSlotRef, measureSettingsSlot)
const asyncQuestionSnapshot = computed(() => session.value?.provider === 'codex'
    && session.value?.type !== 'subagent' && !session.value?.parent_session_id && !isDraft.value
    ? store.getAsyncQuestionSnapshot(props.sessionId) : null)
const asyncQuestionDraft = computed(() => store.getAsyncQuestionDraft(props.sessionId))
const asyncQuestionWidgetEnabled = computed(() => asyncQuestionSnapshot.value
    && asyncQuestionSnapshot.value.widget_enabled !== false)
const readyAsyncQuestionBatches = computed(() => asyncQuestionWidgetEnabled.value
    ? asyncQuestionSnapshot.value.batches.filter(batch => batch.status === 'ready') : [])
const readyAsyncQuestionCount = computed(() => readyAsyncQuestionBatches.value
    .reduce((count, batch) => count + batch.questions.length, 0))
const asyncQuestionAnswers = computed(() => readyAsyncQuestionBatches.value
    .filter(batch => !store.getPendingAsyncQuestionIds(props.sessionId).includes(batch.item_id)).flatMap(batch =>
    batch.questions.flatMap(question => {
        const answer = asyncQuestionDraft.value?.choices?.[batch.item_id]?.[question.index]
        return answer ? [{ ...answer, item_id: batch.item_id, index: question.index }] : []
    })))
const asyncQuestionNotice = computed(() => {
    const notice = store.localState.asyncQuestionNotices[props.sessionId]
    return notice === ASYNC_QUESTION_RECOVERY_NOTICE_KEY || notice === ASYNC_QUESTION_RECOVERY_NOTICE
        ? t(ASYNC_QUESTION_RECOVERY_NOTICE_KEY)
        : notice
})

async function dismissAsyncQuestion(itemId) {
    try {
        await store.dismissAsyncQuestion(props.projectId, props.sessionId, itemId)
    } catch {
        toast.error(t('composer.errors.dismissQuestions'))
    }
}

function onAsyncQuestionKeydown(event) {
    if (!(event.metaKey || event.ctrlKey) || event.key !== 'Enter') return
    if (!isShortcutEnabled(SHORTCUT.SEND)) return
    if (!event.composedPath().some(element => ['WA-TEXTAREA', 'WA-INPUT'].includes(element.tagName))) return
    event.preventDefault()
    event.stopPropagation()
    handleSend()
}

const ephemeralDialogRef = ref(null)
const ephemeralConfirmRef = ref(null)
const ephemeralDontShowAgain = ref(false)
const ephemeralButtonId = useId()
// A projectless run works in a new folder that TwiCC deletes when the run ends.
const ephemeralTooltip = computed(() => {
    if (isProjectless.value) return session.value?.ephemeral ? t('composer.ephemeral.projectlessEnabledTooltip') : t('composer.ephemeral.projectlessStartTooltip')
    return session.value?.ephemeral ? t('composer.ephemeral.enabledTooltip') : t('composer.ephemeral.startTooltip')
})

function toggleEphemeral() {
    if (session.value?.ephemeral || settingsStore.isEphemeralExplainerSeen) {
        store.setDraftEphemeral(props.sessionId, !session.value?.ephemeral)
    } else {
        ephemeralDontShowAgain.value = false
        ephemeralDialogRef.value.open = true
    }
}

function confirmEphemeral() {
    if (ephemeralDontShowAgain.value) settingsStore.setEphemeralExplainerSeen(true)
    store.setDraftEphemeral(props.sessionId, true)
    ephemeralDialogRef.value.open = false
}

// ── Hybrid CLI mode toggle ──────────────────────────────────────────────────
// Claude Code only, never for hidden/orchestrated sessions or subagents.
//
// Three lifecycle states the button distinguishes (see the decision tree in the
// hybrid design doc):
//   - committed  (real session, ``session.hybrid`` true)  → green, locked-in
//   - pending    (draft choice OR a staged switch on an SDK session) → orange,
//                 still reversible; applied/committed on the next Send/Apply
//   - off        (neutral)
// Switching an existing SDK session is a STARTUP-type change: the dialog only
// *stages* it locally; ``set_session_hybrid`` is fired on the next Send/Apply
// (handleSend), exactly like the staged agent settings. Re-clicking a staged
// (not-yet-committed) toggle un-stages it silently.
const isHybridAvailable = computed(() =>
    settingsStore.isClaudeHybridEnabled
    && session.value?.provider === 'claude_code'
    && !session.value?.hidden
    && !session.value?.parent_session_id
)
const isHybrid = computed(() => session.value?.hybrid === true)
const isHybridCommitted = computed(() => !isDraft.value && isHybrid.value)
// Staged is meaningless once committed (a committed session is never stagable),
// so hide any leftover local flag behind the committed state.
const isHybridStaged = computed(() => !isHybridCommitted.value && store.isHybridStaged(props.sessionId))
// Orange "pending" state: a draft chose hybrid (applied when sent), or an SDK
// session has a staged switch (applied on the next Send/Apply).
const hybridPending = computed(() => (isDraft.value && isHybrid.value) || isHybridStaged.value)

const hybridTooltipLabel = computed(() => {
    if (isHybridCommitted.value) return t('composer.hybrid.permanentTooltip')
    if (isDraft.value && isHybrid.value) return t('composer.hybrid.draftTooltip')
    if (isHybridStaged.value) return t('composer.hybrid.stagedTooltip')
    return t('composer.hybrid.enableTooltip')
})

// ── Hybrid dialog (single dialog, three variants) ───────────────────────────
// Variants: 'draft-enable' | 'sdk-explainer' | 'sdk-confirm'. The explanation
// lives in a <details>, always present; only the intro text, its open state and
// the switch differ between variants. (A committed session no longer opens a
// dialog — the icon opens the embedded terminal instead.)
const hybridDialogRef = ref(null)
const hybridConfirmBtnRef = ref(null)
const hybridDialogVariant = ref(null)
// "Don't show this again" defaults OFF (opt-in): the explainer keeps showing
// until the user actively asks to silence it.
const hybridDontShowAgain = ref(false)
// Forced-choice guard: switch variants must not be dismissable by Esc / the X /
// the backdrop, so we never persist the "seen" flag without a real button press.
// wa-hide can't tell Esc from a programmatic close, so we gate on this flag.
const hybridDialogAllowClose = ref(false)

const hybridDialogHasSwitch = computed(() =>
    hybridDialogVariant.value === 'draft-enable' || hybridDialogVariant.value === 'sdk-explainer'
)
const hybridDialogDetailsOpen = computed(() => hybridDialogHasSwitch.value)
const hybridDialogForcedChoice = computed(() => hybridDialogHasSwitch.value)
const hybridDialogTitle = computed(() => {
    if (hybridDialogVariant.value === 'draft-enable') return t('composer.hybrid.startTitle')
    return t('composer.hybrid.switchTitle')
})
const hybridDialogIntro = computed(() => {
    switch (hybridDialogVariant.value) {
        case 'draft-enable':
            // Draft = reversible until sent, so no "cannot be undone" now — only
            // a heads-up that the choice locks in once the session starts.
            return t('composer.hybrid.startIntro')
        default: // sdk-explainer / sdk-confirm
            return t('composer.hybrid.switchIntro')
    }
})
// A draft "starts" hybrid; an existing SDK session "switches" — match the title.
const hybridConfirmLabel = computed(() =>
    hybridDialogVariant.value === 'draft-enable' ? t('composer.hybrid.startAction') : t('composer.hybrid.switchAction')
)

function openHybridDialog(variant) {
    hybridDialogVariant.value = variant
    hybridDontShowAgain.value = false
    hybridDialogAllowClose.value = false
    if (hybridDialogRef.value) hybridDialogRef.value.open = true
}

function handleHybridClick() {
    const seen = settingsStore.isClaudeHybridExplainerSeen
    if (isDraft.value) {
        if (isHybrid.value) {
            store.setDraftHybrid(props.sessionId, false)          // A.2 — toggle off
        } else if (seen) {
            store.setDraftHybrid(props.sessionId, true)           // A.1.b — enable directly
        } else {
            openHybridDialog('draft-enable')                       // A.1.a — explainer
        }
        return
    }
    if (isHybridCommitted.value) {
        emit('open-terminal')                                      // B.2 — open the CLI terminal
        return
    }
    if (isHybridStaged.value) {
        store.setStagedHybrid(props.sessionId, false)              // staged → un-stage
        return
    }
    openHybridDialog(seen ? 'sdk-confirm' : 'sdk-explainer')       // B.1.b / B.1.a
}

// Alt+Shift+H / the "Toggle Hybrid Mode" command: same as clicking the hybrid
// button, but only where hybrid is actually toggleable — Claude sessions that
// aren't committed-permanent. A committed session has nothing to toggle (the
// button there just opens the terminal, which Alt+Shift+T already covers), so
// the shortcut is a no-op on it. Enable/disable a draft, stage/un-stage an SDK
// session, or open the confirm dialog — exactly as handleHybridClick decides.
function hybridToggle() {
    if (!isHybridAvailable.value || isHybridCommitted.value) return
    handleHybridClick()
}

// Persist the synced "seen" flag only when the dialog actually carries the
// switch and the user left it on. Never on the info / short-confirm variants.
function persistExplainerSeenIfNeeded() {
    if (hybridDialogHasSwitch.value && hybridDontShowAgain.value) {
        settingsStore.setClaudeHybridExplainerSeen(true)
    }
}

function closeHybridDialog() {
    hybridDialogAllowClose.value = true
    if (hybridDialogRef.value) hybridDialogRef.value.open = false
}

// Footer "Switch to hybrid": stage the choice (draft flag or SDK staged switch);
// the actual commit happens on Send/Apply for SDK sessions.
function confirmHybridDialog() {
    persistExplainerSeenIfNeeded()
    if (hybridDialogVariant.value === 'draft-enable') {
        store.setDraftHybrid(props.sessionId, true)
    } else if (hybridDialogVariant.value === 'sdk-explainer' || hybridDialogVariant.value === 'sdk-confirm') {
        store.setStagedHybrid(props.sessionId, true)
    }
    closeHybridDialog()
}

function cancelHybridDialog() {
    persistExplainerSeenIfNeeded()
    closeHybridDialog()
}

// Block Esc / X / backdrop on switch variants (the wa-hide event bubbles from
// the nested wa-switch/wa-details too — scope to the dialog's own event).
function onHybridDialogHide(event) {
    if (event.target !== hybridDialogRef.value) return
    if (hybridDialogForcedChoice.value && !hybridDialogAllowClose.value) {
        event.preventDefault()
    }
}
function onHybridDialogAfterHide(event) {
    if (event.target !== hybridDialogRef.value) return
    hybridDialogVariant.value = null
    hybridDialogAllowClose.value = false
}
// Land the keyboard on the primary (brand) footer button — Start / Switch — once
// the dialog has fully shown. Guarded against the nested wa-details/wa-switch
// bubbling their own wa-after-show up to the dialog.
function onHybridDialogAfterShow(event) {
    if (event.target !== hybridDialogRef.value) return
    hybridConfirmBtnRef.value?.focus()
}

// Activation chars the current provider exposes for its command picker
// (e.g. ``['/']`` for Claude Code; ``['/', '$']`` for Codex when both
// land). Drives both the typed-trigger detection in ``onInput`` and the
// snippets-bar buttons. Falls back to ``[]`` when no provider is set yet.
const commandActivationChars = computed(() => {
    const helpers = getProviderHelpers(session.value?.provider)
    return helpers?.getCommandActivationChars() ?? []
})

// Local state for the textarea
const messageText = ref('')
const textareaRef = ref(null)
const fileInputRef = ref(null)
const attachButtonId = useId()
const settingsButtonId = useId()
const textareaAnchorId = useId()
const hybridButtonId = useId()
const hybridButtonCollapsedId = useId()

// ── Collapse-to-a-single-line ───────────────────────────────────────────────
// The composer can grow tall (textarea up to 40dvh + snippets/comments bars),
// hiding the conversation. When it exceeds a fraction of the viewport we offer a
// floating "minimize" button that collapses it to a one-line bar, freeing the
// space for the conversation — the same flex mechanism as the pending request
// minimize. State is ephemeral and per-session (reset on session change).
const rootRef = ref(null)
const collapsed = ref(false)
// True when the composer is tall enough that offering to collapse is useful.
// Driven by a ResizeObserver on the root; frozen while collapsed (the collapsed
// bar always exposes its own restore button, so the threshold is irrelevant then,
// and observing the collapsed height would just oscillate this flag).
const isTall = ref(false)
// Show the collapse affordance once the composer passes a quarter of the viewport.
const COLLAPSE_THRESHOLD_RATIO = 0.25
const collapseButtonId = useId()
const sendingLockedId = useId()
let collapseResizeObserver = null

// Message snippets dialog
const messageSnippetsDialogRef = ref(null)

// File picker popup state (@ mention)
const filePickerRef = ref(null)
const atCursorPosition = ref(null)  // cursor position right after the '@' character (typed-trigger mode)
const fileMirroredLength = ref(0)   // length of filter text mirrored into textarea after '@' (typed-trigger mode)
const atButtonMode = ref(false)     // true when opened via snippets bar button (no trigger char inserted)
const atInsertPosition = ref(null)  // cursor position where the file path will be inserted (button mode)
let atLastCloseTime = 0             // timestamp of last close (to prevent reopen on same click)

// Command picker popup state — opens when the user either types one of the
// provider's activation chars at position 0 or clicks the matching snippets-
// bar button. The active char is the prefix the picker fetches/inserts with.
const commandPickerRef = ref(null)
const commandCursorPosition = ref(null)  // cursor position right after the activation char (typed-trigger mode)
const commandMirroredLength = ref(0)     // length of filter text mirrored into textarea after the activation char (typed-trigger mode)
const commandButtonMode = ref(false)     // true when opened via snippets bar button (no trigger char inserted)
const activeCommandChar = ref(null)      // activation char the picker is currently opened with (e.g. '/')
let commandLastCloseTime = 0             // timestamp of last close (to prevent reopen on same click)

// Message history picker popup state (! at start, or PageUp on first line)
const historyPickerRef = ref(null)
const histCursorPosition = ref(null)   // cursor position right after the '!' character (bang mode only)
const histMirroredLength = ref(0)      // length of filter text mirrored into textarea after '!' (bang mode only)
const histTriggerMode = ref(null)      // 'bang' (! trigger) or 'pageup' (PageUp on first line)
const histInsertPosition = ref(null)   // cursor position for insertion (pageup mode only)
const histButtonMode = ref(false)     // true when opened via snippets bar button (no focus given back to the textarea on touch)
let histLastCloseTime = 0              // timestamp of last close (to prevent reopen on same click)

// Extract the text from the optimistic user message (if any) to pass to the history picker:
// the last mid-turn bubble (the latest send) when there is one, else the idle bubble.
const optimisticMessageText = computed(() => {
    const midTurn = store.localState.midTurnMessages?.[props.sessionId]
    const optimistic = midTurn?.length ? midTurn[midTurn.length - 1] : store.localState.optimisticMessages[props.sessionId]
    if (!optimistic) return null
    const helpers = getProviderHelpers(session.value?.provider)
    if (!helpers) return null
    const parsed = getParsedContent(optimistic)
    return helpers.extractUserMessageText(parsed)
})

// Attachments for this session (spec 2026-10-03 §9.3). Any file is accepted;
// each one is uploaded to the server staging store and shown as a tile of the
// editable attachment strip, in add order. Legacy medias (drafts saved before staged uploads) are shown
// first until their migration turns them into staged chips (§9.6); they are
// never sent as such.
const legacyAttachments = computed(() => store.getAttachments(props.sessionId))
const legacyAttachmentCount = computed(() => store.getAttachmentCount(props.sessionId))
const composerRecords = computed(() => store.getComposerAttachments(props.sessionId))
const attachmentCount = computed(() => legacyAttachmentCount.value + composerRecords.value.length)
const chipItems = computed(() => composerRecords.value.map(record => attachmentChipItem(
    record,
    store.getAttachmentRuntime(record.id),
    { previewUrl: store.getAttachmentPreviewUrl(record.id) },
)))
// Send waits for every upload (D6): never queued behind them. A legacy media
// waits for its migration (pending, or failed: Remove, or the next start):
// the composer only sends staged refs, never legacy images / documents.
const attachmentsReady = computed(() => composerAttachmentsReady(
    composerRecords.value, store.localState.attachmentRuntime, legacyAttachmentCount.value,
))
// A failed or missing chip, or a legacy media that cannot be decoded (only
// Remove clears it), needs the user: the badge turns danger and says why.
const attachmentBadgeState = computed(() => attachmentBadge({
    count: attachmentCount.value,
    chipStates: chipItems.value.map(item => item.state),
    legacyFailed: store.getLegacyFailedCount(props.sessionId),
    ready: attachmentsReady.value,
}))

// Temporary tooltip shown when new files are attached
const attachTooltipCount = ref(0)
const attachTooltipText = computed(() => t('composer.attachments.filesAttached', { count: attachTooltipCount.value }, attachTooltipCount.value))
const showAttachTooltip = ref(false)
let attachTooltipTimer = null

watch(attachmentCount, (newCount, oldCount) => {
    if (newCount > oldCount) {
        const added = newCount - oldCount
        clearTimeout(attachTooltipTimer)
        attachTooltipCount.value = added
        showAttachTooltip.value = true
        attachTooltipTimer = setTimeout(() => {
            showAttachTooltip.value = false
        }, 2000)
    }
})

// Tiles of the editable attachment strip: legacy medias first (§9.6), then
// one per staged attachment. Remove and Retry name the tile by its id.
const attachmentStripItems = computed(() => composerStripItems({
    legacyMedias: legacyAttachments.value,
    chips: chipItems.value,
    failedLegacyIds: store.localState.legacyFailedIds[props.sessionId],
}))

// Determine if input/button should be disabled
const isDisabled = computed(() => {
    if (!store.wsConnected) return true
    const providerHelpers = getProviderHelpers(session.value?.provider)
    if (providerHelpers && !providerHelpers.canSendMessage()) return true
    if (store.isInitialSyncInProgress) return true
    return isStarting.value
})

// Attachments alone are a valid message on an EXISTING session: both providers
// accept a user message made only of image/document blocks (verified against the
// Claude Code and Codex SDKs — creation, resume, live turn and mid-turn steer).
// Drafts are excluded on purpose: a brand new session must carry text, which is
// what the title (and its suggestion) is derived from.
const canSendAttachmentsOnly = computed(() => !isDraft.value && attachmentCount.value > 0)

// Button label based on process state and settings changes
// On drafts, the button is always "Send" since there's no process to apply settings to.
// Whether the (non-draft) session has unapplied changes that "Apply settings"
// would commit: a staged agent-settings change and/or a staged hybrid switch.
const hasUnappliedChanges = computed(() =>
    !isDraft.value && (hasSettingsChanged.value || isHybridStaged.value)
)
// Attachments count as a message, so they keep the button on "Send" even when
// settings are staged (the send applies them on the way, like a text message).
const isComposerCommand = computed(() => messageText.value.trim().startsWith('/')
    && (getProviderHelpers(session.value?.provider)?.getBuiltInCommands('/') || [])
        .some(command => command.name === messageText.value.trim().slice(1).trim().split(/\s+/u)[0]))
const asyncQuestionSendClassification = computed(() => classifyAsyncQuestionSend({
    text: messageText.value,
    answers: asyncQuestionAnswers.value,
    attachments: canSendAttachmentsOnly.value ? [...legacyAttachments.value, ...composerRecords.value] : [],
    settingsOnly: hasUnappliedChanges.value,
    command: isComposerCommand.value,
}))
const isSettingsOnlyButton = computed(() => asyncQuestionSendClassification.value.settingsOnly)
// A message that carries attachments waits until every chip is ready. A
// settings-only update carries none, so it is never blocked.
const attachmentsBlockSend = computed(() =>
    !isSettingsOnlyButton.value && attachmentCount.value > 0 && !attachmentsReady.value
)
const buttonLabel = computed(() => {
    const state = processState.value?.state
    if (state === 'starting') return t('session.process.starting')
    if (isSettingsOnlyButton.value) return t('composer.actions.applySettings')
    return t('composer.actions.send')
})

// Button icon changes based on mode
const buttonIcon = computed(() => {
    if (isSettingsOnlyButton.value) return 'arrows-rotate'
    return 'paper-plane'
})

// Provider helpers select the complete working message and available commands.
const placeholderText = computed(() => {
    const helpers = getProviderHelpers(session.value?.provider)
    return getComposerPlaceholder(t, locale.value, {
        state: processState.value?.state,
        provider: providerLabel.value,
        workingMessageKey: helpers?.getPlaceholderAssistantTurnMessageKey(),
        commandChars: (helpers?.getCommandActivationChars() ?? [])
            .filter(c => isShortcutEnabled(commandActivationShortcutId(c))),
        sendEnabled: isShortcutEnabled(SHORTCUT.SEND),
        atEnabled: filePathsAvailable.value && isShortcutEnabled(SHORTCUT.INSERT_FILE),
        historyHintEnabled: isShortcutEnabled(SHORTCUT.HISTORY_START),
        isDraft: isDraft.value,
        isTouchDevice: settingsStore.isTouchDevice,
        isMac: settingsStore.isMac,
    })
})

// Restore draft message when session changes
watch(() => props.sessionId, async (newId) => {
    // Collapse state is owned by the footer accordion (SessionItemsList), which
    // resets it on session switch — nothing to do here.
    const draft = store.getDraftMessage(newId)
    messageText.value = draft?.message || ''
    // Adjust textarea height after the DOM updates with restored content
    await nextTick()
    if (textareaRef.value?.updateComplete) {
        await textareaRef.value.updateComplete
    }
    adjustTextareaHeight()
}, { immediate: true })

// Also restore draft when it arrives after hydration (initial page load)
// This handles the race condition where the component mounts before IndexedDB is loaded
watch(
    () => store.getDraftMessage(props.sessionId),
    async (draft) => {
        // Only restore if textarea is still empty (don't overwrite user typing)
        if (!messageText.value && draft?.message) {
            messageText.value = draft.message
            // Adjust textarea height after the DOM updates with restored content
            await nextTick()
            if (textareaRef.value?.updateComplete) {
                await textareaRef.value.updateComplete
            }
            adjustTextareaHeight()
        }
    }
)

// Programmatic appends (Peer delivery) land in the store draft while this
// composer may already be mounted with text — and the draft watcher above
// ignores non-empty textareas on purpose. The append signal is the explicit
// path around that guard: it only ever fires for a deliberate append, so an
// unconditional resync cannot clobber user typing with stale data.
watch(
    () => store.getDraftAppendSignal(props.sessionId),
    async () => {
        messageText.value = store.getDraftMessage(props.sessionId)?.message || ''
        // Adjust textarea height after the DOM updates with the new content
        await nextTick()
        if (textareaRef.value?.updateComplete) {
            await textareaRef.value.updateComplete
        }
        adjustTextareaHeight()
    }
)

// Save draft message on each keystroke (debounced in store)
watch(messageText, (newText) => {
    store.setDraftMessage(props.sessionId, newText)
})

// Autofocus textarea for draft sessions (only once)
const hasAutoFocused = ref(false)

// A draft sent from another composer (the home's) stays a draft until the
// backend confirms it, but it already has a process state (STARTING, set at
// send). It waits for no first message: on a touch device, focusing it would
// open the keyboard for nothing.
const isSentDraftOnTouch = () => settingsStore.isTouchDevice && !!store.processStates[props.sessionId]

// Watch both isDraft and textareaRef - focus when both are ready
watch([isDraft, textareaRef], async ([isDraftSession, textarea]) => {
    if (props.autofocus && isDraftSession && !hasAutoFocused.value && textarea && !isSentDraftOnTouch()) {
        hasAutoFocused.value = true
        // Wait for Vue's next tick
        await nextTick()
        // Wait for the Web Component to be fully rendered (Lit's updateComplete)
        if (textarea.updateComplete) {
            await textarea.updateComplete
        }
        // Wait until the textarea is visible (offsetParent !== null).
        // When creating a new session from an empty state (no session was selected),
        // the parent components (SessionView, SessionItemsList) are mounted for the first time,
        // and the textarea may not be visible yet. An element with offsetParent === null
        // cannot receive focus.
        const maxAttempts = 20
        for (let i = 0; i < maxAttempts; i++) {
            if (textarea.offsetParent !== null) {
                break
            }
            await new Promise(resolve => requestAnimationFrame(resolve))
        }
        adjustTextareaHeight()
        textarea.focus()
    }
}, { immediate: true })

/**
 * Adjust the textarea height to fit its content.
 * Accesses the internal <textarea> inside the wa-textarea shadow DOM
 * to perform a single synchronous height reset + scrollHeight read.
 * Unlike wa-textarea's built-in resize="auto", this avoids the
 * ResizeObserver feedback loop that causes 1px jitter.
 *
 * IMPORTANT: The "height = auto" reset temporarily collapses the textarea,
 * which causes the parent flex layout to reflow. During that reflow, the
 * browser synchronously clamps the VirtualScroller's scrollTop (because the
 * scroller grows when the textarea shrinks). When the textarea is restored
 * to its previous height, the clamped scrollTop is now wrong — the scroller
 * appears to jump up. To avoid this layout thrash, we skip remeasurement
 * when content and width haven't changed since the last call.
 */
let _lastMeasuredContent = null
let _lastMeasuredWidth = null

function adjustTextareaHeight() {
    // While collapsed the textarea is display:none — measuring it reads zeroes
    // and pollutes the cache. The `collapsed` watcher / expand() re-measure once
    // it is visible again.
    if (collapsed.value) return
    const textarea = textareaRef.value?.shadowRoot?.querySelector('textarea')
    if (!textarea) return

    const currentContent = textarea.value
    const currentWidth = textarea.clientWidth

    // Skip remeasurement if content and width haven't changed and height
    // is already explicitly set. This avoids the costly height='auto' reset
    // that causes layout thrash and scroll position loss on focus events.
    if (currentContent === _lastMeasuredContent
        && currentWidth === _lastMeasuredWidth
        && textarea.style.height
        && textarea.style.height !== 'auto') {
        return
    }
    const previousContent = _lastMeasuredContent
    _lastMeasuredContent = currentContent
    _lastMeasuredWidth = currentWidth

    // Fast path for growth: if scrollHeight already exceeds clientHeight
    // (with the current explicit height still set), content has grown beyond
    // the current height. Set the new height directly — no need to reset to
    // 'auto', which would temporarily collapse the textarea and cause the
    // browser to clamp the VirtualScroller's scrollTop during the forced reflow.
    if (textarea.scrollHeight > textarea.clientHeight) {
        textarea.style.height = `${textarea.scrollHeight}px`
        return
    }

    // If content didn't shrink (same length or longer), the height can only
    // stay the same or grow — and growth was already handled by the fast path
    // above. Skip the slow path to avoid layout thrash: the height='auto' reset
    // temporarily collapses the textarea, causing the browser to clamp the
    // VirtualScroller's scrollTop during the forced reflow.
    if (previousContent !== null && currentContent.length >= previousContent.length) {
        return
    }

    // Slow path for potential shrinkage (content deleted): reset to 'auto' to
    // measure the natural scrollHeight. The reset temporarily collapses the
    // textarea, causing the VirtualScroller to grow and the browser to clamp
    // its scrollTop. Save/restore scrollTop around the measurement to prevent
    // visible scroll jumps.
    const scrollerEl = textareaRef.value?.closest('.session-items-list')?.querySelector('.virtual-scroller')
    const savedScrollTop = scrollerEl?.scrollTop

    textarea.style.height = 'auto'
    if (textarea.scrollHeight > textarea.clientHeight) {
        textarea.style.height = `${textarea.scrollHeight}px`
    }

    // Restore scrollTop — the browser will clamp it to the new valid range,
    // which is correct: if the textarea shrunk, the scroller grew, so there's
    // more content visible at the bottom and less room to scroll.
    if (scrollerEl != null && savedScrollTop != null) {
        scrollerEl.scrollTop = savedScrollTop
    }
}

// ── Collapse / restore ──────────────────────────────────────────────────────

// Friendly, state-aware label for the collapsed bar so the user knows what the
// single line is — and whether anything is waiting in it. We deliberately do NOT
// preview the text; we only signal that a message has been started.
const collapsedLabel = computed(() => readyAsyncQuestionCount.value > 0
    ? t('composer.status.questionsReadyWithMessage', { count: readyAsyncQuestionCount.value, message: collapsedMessageLabel.value }, readyAsyncQuestionCount.value)
    : collapsedMessageLabel.value)
const collapsedMessageLabel = computed(() => {
    const hasText = messageText.value.trim().length > 0
    const count = attachmentCount.value
    if (hasText && count > 0) return t('composer.status.messageWaitingWithFiles', { count }, count)
    if (hasText) return t('composer.status.messageWaiting')
    if (count > 0) return t('composer.attachments.filesAttached', { count }, count)
    if (props.sendingLocked) return t('composer.input.prepareLabel')
    return t('composer.input.label')
})

// Leading icon mirrors the label state.
const collapsedIcon = computed(() => {
    if (messageText.value.trim()) return 'pen'
    if (attachmentCount.value > 0) return 'paperclip'
    return 'keyboard'
})

// Imperative show/hide, driven by the footer accordion (SessionItemsList). No
// emit, so the accordion's sync never loops back into a request.
function collapse() {
    collapsed.value = true
}
function expand() {
    if (!collapsed.value) return
    collapsed.value = false
    // The textarea was display:none while collapsed, so its measured height is
    // stale; re-measure once it is visible again.
    nextTick(adjustTextareaHeight)
}

// Put the caret at the end and focus the textarea. Retries because the caller
// may invoke this right after a cross-tab navigation (Alt+Shift+PageDown from
// another session tab): the chat panel can still be display:none on the first
// try, where focus() is a no-op — keep trying until it sticks (~0.5s budget).
function focusTextarea(retries = 12) {
    const textarea = textareaRef.value
    if (textarea) {
        textarea.focus()
        const inner = textarea.shadowRoot?.querySelector('textarea')
        if (inner) {
            const end = inner.value.length
            inner.setSelectionRange(end, end)
        }
    }
    if (document.activeElement !== textarea && retries > 0) {
        setTimeout(() => focusTextarea(retries - 1), 40)
    }
}

// Focus the composer now if already shown, else as soon as the accordion
// expands it (honored by the ``collapsed`` watcher below). Robust to the order
// in which the open request and the accordion's apply land.
let wantsFocusOnExpand = false
function requestFocus() {
    if (collapsed.value) wantsFocusOnExpand = true
    else nextTick(focusTextarea)
}

// User-driven open of the composer (bar click, focus-the-composer shortcut):
// ask the accordion to open it, then focus once shown.
function requestExpandAndFocus() {
    emit('request-expand')
    requestFocus()
}
function onCollapseRequest() {
    if (!props.collapsible) return
    emit('request-collapse')
}

// Re-measure the textarea whenever it becomes visible again through a non-user
// path (the sendingLocked default above, or a session switch); user-driven
// expand() already re-measures in its own nextTick.
watch(collapsed, (nowCollapsed) => {
    if (nowCollapsed) return
    nextTick(adjustTextareaHeight)
    if (wantsFocusOnExpand) {
        wantsFocusOnExpand = false
        nextTick(focusTextarea)
    }
})

// Recompute whether the composer is tall enough to be worth collapsing.
// Only meaningful while expanded (see isTall comment): while collapsed the bar
// always exposes its restore button, and observing the collapsed height here
// would just oscillate the flag.
function recomputeIsTall() {
    if (!props.collapsible || collapsed.value || !rootRef.value) return
    const viewportHeight = window.visualViewport?.height ?? window.innerHeight
    isTall.value = rootRef.value.offsetHeight > viewportHeight * COLLAPSE_THRESHOLD_RATIO
}

// Footer motion (visual refresh step 7d): the root animates its height on collapse /
// expand. beforeMeasure gives the textarea its final height before the measure (else the
// animation ends short); `animating` is true while this root animates, and onSettled
// recomputes isTall once the motion has ended.
//
// Then it forces the `message-input` container query to re-evaluate: Firefox 156 keeps the
// answer computed in the collapsed state (padding 0), so the snippets bar's
// `(width < 40rem)` rule stayed stale and the expanded height measured 64px too tall.
// The controller calls it only while the root exists.
function beforeFooterMeasure() {
    adjustTextareaHeight()
    const root = rootRef.value
    root.style.containerType = 'normal'
    root.offsetWidth
    root.style.containerType = ''
}

const footerShape = computed(() => collapsed.value ? 'collapsed' : 'open')
const { animating } = useFooterBlockMotion({
    wrapperRef: rootRef,
    shape: footerShape,
    beforeMeasure: beforeFooterMeasure,
    onSettled: recomputeIsTall,
})

onMounted(() => {
    if (!rootRef.value) return
    if (props.collapsible) observeComposerHeight()
    // Any "focus the message input" action (Alt+Shift+M, command palette, tab
    // nav) routes through focusChat.js, which asks us to expand first when
    // collapsed — a hidden textarea can't take focus. expand() re-shows and
    // focuses it. The command palette also drives collapse/expand directly.
    rootRef.value.addEventListener('twicc:expand-composer', requestExpandAndFocus)
    rootRef.value.addEventListener('twicc:collapse-composer', onCollapseRequest)
})

// Whether the composer is tall enough to offer the collapse button: only for a
// collapsible composer.
function observeComposerHeight() {
    if (typeof ResizeObserver !== 'undefined') {
        // Skipped while the root's height animates: every frame would flip the floating
        // collapse button on and off.
        collapseResizeObserver = new ResizeObserver(() => {
            if (animating.value) return
            recomputeIsTall()
        })
        collapseResizeObserver.observe(rootRef.value)
    }
    // The threshold is viewport-relative, so a window/visual-viewport resize
    // (incl. the mobile keyboard) can flip it without any composer size change.
    window.addEventListener('resize', recomputeIsTall)
    window.visualViewport?.addEventListener('resize', recomputeIsTall)
}

onBeforeUnmount(() => {
    collapseResizeObserver?.disconnect()
    collapseResizeObserver = null
    window.removeEventListener('resize', recomputeIsTall)
    window.visualViewport?.removeEventListener('resize', recomputeIsTall)
    rootRef.value?.removeEventListener('twicc:expand-composer', requestExpandAndFocus)
    rootRef.value?.removeEventListener('twicc:collapse-composer', onCollapseRequest)
})

/**
 * Handle textarea input event.
 * Detects '@' insertion to trigger the file picker popup.
 * Detects a provider activation char at position 0 to trigger the command picker popup.
 * Also notifies the server that the user is actively drafting (debounced).
 */
function onInput(event) {
    const newText = event.target.value
    const oldText = messageText.value

    // Detect single character insertion
    if (newText.length === oldText.length + 1) {
        const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
        const cursorPos = inner?.selectionStart

        // Detect '@' to trigger file picker (only at start of text or after whitespace)
        if (!filePickerRef.value?.isOpen && cursorPos > 0 && newText[cursorPos - 1] === '@' && filePathsAvailable.value && isShortcutEnabled(SHORTCUT.INSERT_FILE)
            && (cursorPos === 1 || /\s/.test(newText[cursorPos - 2]))) {
            atCursorPosition.value = cursorPos  // right after the '@'
            fileMirroredLength.value = 0
            nextTick(() => filePickerRef.value?.open())
        }

        // Detect any of the provider's activation chars at position 0 (first
        // character of the message) to trigger the command picker. The first
        // matching char wins (providers list them in priority order).
        if (!commandPickerRef.value?.isOpen && cursorPos === 1) {
            const triggered = commandActivationChars.value.find(c => newText[0] === c && isShortcutEnabled(commandActivationShortcutId(c)))
            if (triggered) {
                activeCommandChar.value = triggered
                commandCursorPosition.value = cursorPos  // right after the activation char
                commandMirroredLength.value = 0
                nextTick(() => commandPickerRef.value?.open())
            }
        }

        // Detect '!' at position 0 (first character of the message) to trigger message history picker
        // Skip on draft sessions — no message history to show
        if (!isDraft.value && !historyPickerRef.value?.isOpen && cursorPos === 1 && newText[0] === '!'
            && isShortcutEnabled(SHORTCUT.HISTORY_START)) {
            histTriggerMode.value = 'bang'
            histCursorPosition.value = cursorPos  // right after the '!'
            histMirroredLength.value = 0
            histInsertPosition.value = null
            nextTick(() => historyPickerRef.value?.open())
        }
    }

    messageText.value = newText
    adjustTextareaHeight()
    // Notify server that user is actively preparing a message (debounced)
    // This prevents auto-stop of the process due to inactivity timeout
    notifyUserDraftUpdated(props.sessionId)
}

/**
 * Update textarea content programmatically (without triggering input events).
 * Sets the value on the Vue reactive ref, the wa-textarea web component,
 * and the inner shadow DOM textarea.
 */
function updateTextareaContent(newText) {
    messageText.value = newText
    if (textareaRef.value) {
        textareaRef.value.value = newText
        const inner = textareaRef.value.shadowRoot?.querySelector('textarea')
        if (inner) {
            inner.value = newText
        }
    }
    adjustTextareaHeight()
}

/**
 * Mirror popup filter text into the textarea at the given cursor position.
 * Replaces the previously mirrored text (tracked by mirroredLengthRef) with
 * the new filter text, keeping surrounding content intact.
 */
function mirrorFilterToTextarea(pos, mirroredLengthRef, filterText) {
    if (pos == null) return

    const currentText = messageText.value
    const before = currentText.slice(0, pos)
    const after = currentText.slice(pos + mirroredLengthRef.value)
    const newText = before + filterText + after

    mirroredLengthRef.value = filterText.length
    updateTextareaContent(newText)
}

/**
 * Handle filter text changes from the file picker popup.
 * Mirrors the typed filter text into the textarea right after the '@'.
 * In button mode, no mirroring — the filter stays inside the popup.
 */
function onFilePickerFilterChange(filterText) {
    if (atButtonMode.value) return
    mirrorFilterToTextarea(atCursorPosition.value, fileMirroredLength, filterText)
}

/**
 * Handle filter text changes from the command picker popup.
 * Mirrors the typed filter text into the textarea right after the activation char.
 * In button mode, no mirroring — the filter stays inside the popup.
 */
function onCommandPickerFilterChange(filterText) {
    if (commandButtonMode.value) return
    mirrorFilterToTextarea(commandCursorPosition.value, commandMirroredLength, filterText)
}

/**
 * Handle file selection from the file picker popup.
 * Typed-trigger mode: replaces '@' + mirrored filter with '@path '.
 * Button mode: inserts '[space?]@path ' at the memorized cursor position.
 */
async function onFilePickerSelect(relativePath) {
    const wasButtonMode = atButtonMode.value
    if (wasButtonMode) {
        const pos = atInsertPosition.value
        if (pos != null && pos <= messageText.value.length) {
            const before = messageText.value.slice(0, pos)
            const after = messageText.value.slice(pos)
            // Prepend a space if the preceding char is non-whitespace (so '@' parses correctly)
            const prevChar = pos > 0 ? messageText.value[pos - 1] : ''
            const needsLeadingSpace = pos > 0 && !/\s/.test(prevChar)
            const leading = needsLeadingSpace ? ' ' : ''
            const trailing = after.startsWith(' ') ? '' : ' '
            const insertion = leading + '@' + relativePath + trailing
            const newText = before + insertion + after
            messageText.value = newText

            if (textareaRef.value) {
                textareaRef.value.value = newText
                const inner = textareaRef.value.shadowRoot?.querySelector('textarea')
                if (inner) {
                    inner.value = newText
                    const newPos = pos + insertion.length
                    inner.setSelectionRange(newPos, newPos)
                }
            }
        }
    } else {
        const pos = atCursorPosition.value
        if (pos != null && pos <= messageText.value.length) {
            const before = messageText.value.slice(0, pos)
            // Skip the mirrored filter text that was transparently inserted
            const after = messageText.value.slice(pos + fileMirroredLength.value)
            // Add a trailing space unless the text after already starts with one
            const space = after.startsWith(' ') ? '' : ' '
            const newText = before + relativePath + space + after
            messageText.value = newText

            // Force update the web component and inner textarea
            if (textareaRef.value) {
                textareaRef.value.value = newText
                const inner = textareaRef.value.shadowRoot?.querySelector('textarea')
                if (inner) {
                    inner.value = newText
                    const newPos = pos + relativePath.length + space.length
                    inner.setSelectionRange(newPos, newPos)
                }
            }
        }
    }

    atCursorPosition.value = null
    fileMirroredLength.value = 0
    atInsertPosition.value = null
    // Button flag stays set: the popup emits 'close' right after 'select' and its handler resets it
    await nextTick()
    // Button mode on a touch device: never move the focus (it would open the on-screen keyboard)
    if (!(wasButtonMode && settingsStore.isTouchDevice)) textareaRef.value?.focus()
    adjustTextareaHeight()
}

/**
 * Handle file picker popup close (without selection).
 *
 * Returns focus to the textarea and positions the cursor after the
 * trigger character + any filter text that was mirrored.
 *
 * When the popup closes with ``payload.preserveText`` (Enter pressed in the
 * search input), the user's typed filter must end up in the textarea:
 * - char-trigger mode: the filter is already mirrored after ``@`` — nothing
 *   to insert, just restore the cursor after it.
 * - button mode: nothing was mirrored, so insert ``@<filterText>`` at the
 *   memorized cursor position (with a leading space when the previous
 *   character is non-whitespace, matching the select-flow behavior).
 */
function onFilePickerClose(payload) {
    atLastCloseTime = Date.now()
    const isButtonMode = atButtonMode.value
    const pos = atCursorPosition.value
    const mirrorLen = fileMirroredLength.value
    const buttonPos = atInsertPosition.value
    atCursorPosition.value = null
    fileMirroredLength.value = 0
    atButtonMode.value = false
    atInsertPosition.value = null

    // Button mode on a touch device: never move the focus (it would open the on-screen keyboard)
    if (!(isButtonMode && settingsStore.isTouchDevice)) textareaRef.value?.focus()
    const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
    if (!inner) return

    if (payload?.preserveText !== undefined && isButtonMode && buttonPos != null) {
        const filter = payload.preserveText
        const prevChar = buttonPos > 0 ? messageText.value[buttonPos - 1] : ''
        const needsLeadingSpace = buttonPos > 0 && !/\s/.test(prevChar)
        const leading = needsLeadingSpace ? ' ' : ''
        const insertion = leading + '@' + filter
        const before = messageText.value.slice(0, buttonPos)
        const after = messageText.value.slice(buttonPos)
        const newText = before + insertion + after
        messageText.value = newText
        if (textareaRef.value) textareaRef.value.value = newText
        inner.value = newText
        const newPos = buttonPos + insertion.length
        inner.setSelectionRange(newPos, newPos)
        adjustTextareaHeight()
        return
    }

    if (isButtonMode && buttonPos != null) {
        // Button mode: restore cursor to the memorized position, textarea untouched
        inner.setSelectionRange(buttonPos, buttonPos)
    } else if (pos != null) {
        const cursorTarget = pos + mirrorLen
        inner.setSelectionRange(cursorTarget, cursorTarget)
    }
}

/**
 * Handle command selection from the command picker popup.
 * Replaces the entire textarea content with the selected command text.
 * (The button is only enabled when textarea is empty, so typed-trigger and
 * button-mode behave identically here: the final textarea is just the command.)
 */
async function onCommandSelect(commandText) {
    const wasButtonMode = commandButtonMode.value
    commandCursorPosition.value = null
    commandMirroredLength.value = 0
    // Button flag stays set: the popup emits 'close' right after 'select' and its handler resets it
    activeCommandChar.value = null
    messageText.value = commandText

    // Force update the web component and inner textarea
    if (textareaRef.value) {
        textareaRef.value.value = commandText
        const inner = textareaRef.value.shadowRoot?.querySelector('textarea')
        if (inner) {
            inner.value = commandText
            const newPos = commandText.length
            inner.setSelectionRange(newPos, newPos)
        }
    }

    await nextTick()
    // Button mode on a touch device: never move the focus (it would open the on-screen keyboard)
    if (!(wasButtonMode && settingsStore.isTouchDevice)) textareaRef.value?.focus()
    adjustTextareaHeight()
}

/**
 * Handle command picker popup close (without selection).
 *
 * Returns focus to the textarea and positions the cursor after the
 * activation char + any filter text that was mirrored.
 *
 * When the popup closes with ``payload.preserveText`` (Enter pressed in the
 * search input with no command match), the user's typed filter must end up
 * in the textarea:
 * - char-trigger mode: ``<char><filter>`` is already mirrored — nothing to
 *   insert, just restore the cursor after it.
 * - button mode: insert ``<char><filterText>`` at position 0 (the button is
 *   only enabled when the textarea is empty, so position 0 is correct).
 */
function onCommandPickerClose(payload) {
    commandLastCloseTime = Date.now()
    const isButtonMode = commandButtonMode.value
    const pos = commandCursorPosition.value
    const mirrorLen = commandMirroredLength.value
    const activeChar = activeCommandChar.value
    commandCursorPosition.value = null
    commandMirroredLength.value = 0
    commandButtonMode.value = false
    activeCommandChar.value = null

    if (payload?.preserveText !== undefined && isButtonMode && activeChar) {
        const insertion = activeChar + payload.preserveText
        messageText.value = insertion
        if (textareaRef.value) {
            textareaRef.value.value = insertion
            const inner = textareaRef.value.shadowRoot?.querySelector('textarea')
            if (inner) {
                inner.value = insertion
                inner.setSelectionRange(insertion.length, insertion.length)
            }
            if (!settingsStore.isTouchDevice) textareaRef.value.focus()
        }
        adjustTextareaHeight()
        return
    }

    // Button mode: nothing to restore; on a touch device the focus stays untouched
    if (isButtonMode) {
        if (!settingsStore.isTouchDevice) textareaRef.value?.focus()
        return
    }

    textareaRef.value?.focus()
    if (pos != null) {
        const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
        if (inner) {
            const cursorTarget = pos + mirrorLen
            inner.setSelectionRange(cursorTarget, cursorTarget)
        }
    }
}

/**
 * Handle filter text changes from the message history picker popup.
 * In bang mode, mirrors the typed filter text into the textarea right after the '!'.
 * In pageup mode, no mirroring is needed.
 */
function onHistoryPickerFilterChange(filterText) {
    if (histTriggerMode.value === 'bang') {
        mirrorFilterToTextarea(histCursorPosition.value, histMirroredLength, filterText)
    }
}

/**
 * Handle message selection from the message history picker popup.
 *
 * Bang mode ('!'): Replaces the '!' trigger character and any mirrored filter
 * text with the selected message text. Preserves surrounding textarea content.
 *
 * PageUp mode: Inserts the selected message text at the cursor position
 * where PageUp was pressed. No trigger character to remove.
 */
async function onHistoryMessageSelect(selectedText) {
    const mode = histTriggerMode.value
    const triggerPos = histCursorPosition.value
    const mirrorLen = histMirroredLength.value
    const insertPos = histInsertPosition.value
    const isButtonMode = histButtonMode.value

    // Reset all state
    histTriggerMode.value = null
    histCursorPosition.value = null
    histMirroredLength.value = 0
    histInsertPosition.value = null
    // Button flag stays set: the popup emits 'close' right after 'select' and its handler resets it

    if (mode === 'bang' && triggerPos != null) {
        const currentContent = messageText.value
        // triggerPos is right after '!', so the '!' is at triggerPos-1
        const before = currentContent.slice(0, triggerPos - 1)
        const after = currentContent.slice(triggerPos + mirrorLen)
        const newText = before + selectedText + after
        const newCursorPos = before.length + selectedText.length

        updateTextareaContent(newText)
        await nextTick()

        const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
        if (inner) {
            inner.setSelectionRange(newCursorPos, newCursorPos)
        }
    } else if (mode === 'pageup' && insertPos != null) {
        const currentContent = messageText.value
        const before = currentContent.slice(0, insertPos)
        const after = currentContent.slice(insertPos)
        const newText = before + selectedText + after
        const newCursorPos = before.length + selectedText.length

        updateTextareaContent(newText)
        await nextTick()

        const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
        if (inner) {
            inner.setSelectionRange(newCursorPos, newCursorPos)
        }
    }

    await nextTick()
    // Button mode on a touch device: never move the focus (it would open the on-screen keyboard)
    if (!(isButtonMode && settingsStore.isTouchDevice)) textareaRef.value?.focus()
    adjustTextareaHeight()
}

/**
 * Handle message history picker popup close (without selection).
 *
 * Returns focus to the textarea and restores the cursor position.
 *
 * Bang mode: positions cursor after '!' + any mirrored filter text.
 * PageUp mode: restores cursor to original position.
 *
 * When the popup closes with ``payload.preserveText`` (Enter pressed in the
 * search input with no message match), the user's typed filter must end up
 * in the textarea:
 * - bang mode: ``!<filter>`` is already mirrored — nothing to insert.
 * - pageup mode: insert ``<filter>`` (no ``!``) at the memorized cursor
 *   position; the ``!`` is meaningless when the user opened the picker via
 *   PageUp or the snippets-bar button.
 */
function onHistoryPickerClose(payload) {
    histLastCloseTime = Date.now()
    const mode = histTriggerMode.value
    const pos = histCursorPosition.value
    const mirrorLen = histMirroredLength.value
    const insertPos = histInsertPosition.value
    const isButtonMode = histButtonMode.value

    // Reset all state
    histTriggerMode.value = null
    histCursorPosition.value = null
    histMirroredLength.value = 0
    histInsertPosition.value = null
    histButtonMode.value = false

    // Button mode on a touch device: never move the focus (it would open the on-screen keyboard)
    if (!(isButtonMode && settingsStore.isTouchDevice)) textareaRef.value?.focus()
    const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
    if (!inner) return

    if (payload?.preserveText !== undefined && mode === 'pageup' && insertPos != null) {
        const filter = payload.preserveText
        if (filter.length > 0) {
            const before = messageText.value.slice(0, insertPos)
            const after = messageText.value.slice(insertPos)
            const newText = before + filter + after
            messageText.value = newText
            if (textareaRef.value) textareaRef.value.value = newText
            inner.value = newText
            const newPos = insertPos + filter.length
            inner.setSelectionRange(newPos, newPos)
            adjustTextareaHeight()
        } else {
            inner.setSelectionRange(insertPos, insertPos)
        }
        return
    }

    if (mode === 'bang' && pos != null) {
        const cursorTarget = pos + mirrorLen
        inner.setSelectionRange(cursorTarget, cursorTarget)
    } else if (mode === 'pageup' && insertPos != null) {
        inner.setSelectionRange(insertPos, insertPos)
    }
}

/**
 * Handle keyboard shortcuts in textarea.
 * Cmd/Ctrl+Enter submits the message.
 * PageUp on first line opens message history picker.
 */
function onKeydown(event) {
    if ((event.metaKey || event.ctrlKey) && event.key === 'Enter' && isShortcutEnabled(SHORTCUT.SEND)) {
        event.preventDefault()
        handleSend()
        return
    }

    // PageUp on first line, or ArrowUp at position 0 → open message history picker
    // Skip on draft sessions — no message history to show
    const isHistoryKey = event.key === 'ArrowUp'
        || (event.key === 'PageUp' && !isGoPendingChord(event) && isShortcutEnabled(SHORTCUT.HISTORY_FIRST_LINE))
    if (!isDraft.value && isHistoryKey && !historyPickerRef.value?.isOpen) {
        const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
        if (inner) {
            const cursorPos = inner.selectionStart
            // ArrowUp requires cursor at the very start (position 0)
            // PageUp requires cursor on the first line (no newline before cursor)
            const shouldOpen = event.key === 'ArrowUp'
                ? cursorPos === 0
                : !inner.value.slice(0, cursorPos).includes('\n')
            if (shouldOpen) {
                event.preventDefault()
                histTriggerMode.value = 'pageup'
                histInsertPosition.value = cursorPos
                histCursorPosition.value = null
                histMirroredLength.value = 0
                nextTick(() => historyPickerRef.value?.open())
            }
        }
    }
}

/**
 * Open the message history picker from the snippets bar button.
 * Uses pageup mode with cursor at position 0 (insert at start of textarea).
 */
function openHistoryFromButton() {
    // If the picker just closed (via click-outside from this same click), skip reopening
    if (Date.now() - histLastCloseTime < 300) return
    if (historyPickerRef.value?.isOpen) return
    const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
    const cursorPos = inner ? inner.selectionStart : 0
    histTriggerMode.value = 'pageup'
    histButtonMode.value = true
    histInsertPosition.value = cursorPos
    histCursorPosition.value = null
    histMirroredLength.value = 0
    // Touch: do not focus the search input (it would open the on-screen keyboard)
    nextTick(() => historyPickerRef.value?.open({ focusSearch: !settingsStore.isTouchDevice }))
}

/**
 * Open the command picker from the snippets bar button.
 * Only available when the textarea is empty. Does NOT insert the activation
 * char in the textarea — the prefix is added only if the user actually selects
 * a command. If the popup is already open, clicking elsewhere closes it via
 * the popup's click-outside handler; the 300ms guard prevents reopening on
 * the same click.
 *
 * @param {string} char - Activation char the button was clicked for. The
 *   picker uses it as the backend ``activation_char`` query param and as the
 *   prefix it inserts with the selected command.
 */
async function openCommandFromButton(char) {
    // If the picker just closed (via click-outside from this same click), skip reopening
    if (Date.now() - commandLastCloseTime < 300) return
    if (commandPickerRef.value?.isOpen) return
    // Guard: button should already be disabled when not empty, but double-check
    if (messageText.value.length > 0) return

    activeCommandChar.value = char
    commandButtonMode.value = true
    commandCursorPosition.value = null
    commandMirroredLength.value = 0
    await nextTick()
    commandPickerRef.value?.open({ focusSearch: !settingsStore.isTouchDevice })
}

/**
 * Open the file picker from the snippets bar button.
 * Does NOT insert '@' in the textarea — the trigger character is added
 * only if the user actually selects a file path. The cursor position is
 * memorized so the selected path can be inserted at the right place.
 * If the popup is already open, clicking elsewhere closes it via the
 * popup's click-outside handler; the 300ms guard prevents reopening on
 * the same click.
 */
async function openAtFromButton() {
    // If the picker just closed (via click-outside from this same click), skip reopening
    if (Date.now() - atLastCloseTime < 300) return
    if (filePickerRef.value?.isOpen) return

    const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
    const cursorPos = inner ? inner.selectionStart : messageText.value.length

    atButtonMode.value = true
    atInsertPosition.value = cursorPos
    atCursorPosition.value = null
    fileMirroredLength.value = 0
    await nextTick()
    filePickerRef.value?.open({ focusSearch: !settingsStore.isTouchDevice })
}

/**
 * Handle paste event: attach every file of the clipboard, one after the
 * other, in clipboard order (spec 2026-10-03 §9.1). Any file is accepted.
 * A paste with no file is left to the textarea.
 */
async function onPaste(event) {
    const items = event.clipboardData?.items
    if (!items) return

    // Collect every file synchronously: the clipboard items are only readable
    // during the event dispatch, not after the first await.
    const files = []
    for (const item of items) {
        if (item.kind === 'file') {
            const file = item.getAsFile()
            if (file) files.push(file)
        }
    }
    if (files.length === 0) return

    event.preventDefault()
    for (const file of files) {
        await addFile(file)
    }
}

/**
 * Add a file as an attachment through the shared `attachFile` (the Android
 * share dialog uses the same function): no type nor size check, the chip
 * shows the upload, and a local failure shows a toast.
 */
async function addFile(file, sessionId = props.sessionId) {
    await attachFile(sessionId, file)
}

/**
 * Open the file picker dialog.
 */
function openFilePicker() {
    fileInputRef.value?.click()
}

/**
 * Handle file selection from the file picker.
 */
async function onFileSelected(event) {
    const files = [...(event.target.files || [])]
    // Reset input so the same file can be selected again
    event.target.value = ''
    const sessionId = props.sessionId

    for (const file of files) {
        await addFile(file, sessionId)
    }
}

/**
 * Remove one tile of the attachment strip (by its id): a legacy media is
 * deleted; a staged attachment is released (spec 2026-10-03 §6.1.4).
 */
function removeAttachment(itemId) {
    const legacyId = legacyMediaIdOfStripItem(itemId)
    if (legacyId) {
        store.removeAttachment(props.sessionId, legacyId)
        return
    }
    const record = composerRecords.value.find(candidate => candidate.id === itemId)
    if (record) {
        store.releaseAttachments([{ bucket: record.bucket, id: record.id }])
    }
}

/** Retry of a staged attachment (by attachment id). */
function retryAttachment(attachmentId) {
    store.retryAttachment(attachmentId).catch(error => {
        console.warn('Attachment retry failed', error)
    })
}

/**
 * Remove all attachments: legacy medias, and the composer's staged refs are
 * released (spec 2026-10-03 §6.1.4).
 */
function removeAllAttachments() {
    store.releaseComposerAttachments(props.sessionId)
}

// The composer owns the combined action, including after its floating form closes.
const selectionCommentSendPending = ref(false)
const selectionScreenshotId = ref(null)
const sendInProgress = ref(false)
const selectionCommentSendAvailable = computed(() => true)
const selectionCommentSendController = createSelectionCommentSendController({
    insert: text => insertTextAtCursor(text, { focus: false }),
    attemptSend: attemptSelectionCommentSend,
    onPendingChange: pending => { selectionCommentSendPending.value = pending },
    onScreenshotChange: id => { selectionScreenshotId.value = id },
    notifyUploadWait: () => toast.info(t('composer.attachments.screenshotWait')),
})
const selectionScreenshotState = computed(() => {
    const id = selectionScreenshotId.value
    if (!id) return null
    return {
        id,
        present: store.getComposerAttachments(props.sessionId).some(record => record.id === id),
        state: store.localState.attachmentRuntime[id]?.state,
    }
})
function observeSelectionScreenshot(state) {
    if (state) selectionCommentSendController.observeScreenshot(state)
}
watch(selectionScreenshotState, observeSelectionScreenshot, { flush: 'sync' })
watch(messageText, text => {
    if (!text.trim() && selectionCommentSendController.waiting) selectionCommentSendController.cancel()
}, { flush: 'sync' })
onBeforeUnmount(() => selectionCommentSendController.dispose())

function startSelectionCommentSend(text, options) {
    return selectionCommentSendController.start(text, options)
}

async function attemptSelectionCommentSend() {
    if (sendInProgress.value || props.sendingLocked || isDisabled.value || attachmentsBlockSend.value
        || !asyncQuestionSendClassification.value.canSend) {
        toast.warning(t('composer.errors.sendUnavailable'))
        return
    }
    await handleSend()
}

/**
 * Send the message via WebSocket.
 * Backend handles both new and existing sessions with the same message type.
 * For draft sessions with a custom title, include the title in the message.
 * For draft sessions without a title, send the message AND open the rename dialog.
 *
 * Also handles settings-only updates: when text is empty but model/permission
 * mode has changed on an active process, sends a payload with empty text so
 * the backend applies the settings via SDK methods without sending a query.
 *
 * On an existing session, attachments alone are a message: the payload then
 * carries empty text plus the attachment refs (see canSendAttachmentsOnly).
 */
async function handleSend() {
    // Cover trust resolution and question staging for every send entry point.
    if (sendInProgress.value) return
    sendInProgress.value = true
    try {
        // Sending is locked while a pending request shares the footer: the composer
        // is for *preparing* only. Guards both the click and the keyboard shortcut.
        if (props.sendingLocked) return
        const rawText = messageText.value
        const text = rawText.trim()
        const classification = asyncQuestionSendClassification.value
        if (classification.commandBlocked) {
            toast.warning(t('composer.errors.commandWithAnswers'))
            return
        }
        // Attachments alone make a real message, so they take precedence over the
        // settings-only interpretation of an empty composer.
        const attachmentsOnly = !text && canSendAttachmentsOnly.value
        // A staged hybrid switch is an unapplied change too — committed below.
        const hasStagedHybrid = isHybridStaged.value
        const isSettingsOnlyUpdate = classification.settingsOnly

        // Need text, attachments, a settings change, or a staged hybrid switch
        if (!classification.canSend || isDisabled.value) return
        // A message with attachments waits for every upload (D6): never queued.
        if (!isSettingsOnlyUpdate && !attachmentsReady.value) return

        // Trust gate for drafts whose project is still unresolved — e.g. a draft
        // hydrated from before the trust system existed, or one created while the
        // gate could not settle the state. Settle it before the first start so the
        // dialog shows when needed and the backend clamp sees a settled state.
        // When the gate settles on trusted and the draft still carries the
        // automatic untrusted permission seed, re-seed it to the now-resolved
        // default (an explicit identical user pick is indistinguishable — rare and
        // visible in the popover, so acceptable).
        // A projectless draft skips it: its trust is its folder's, or the global
        // initial decision for a new folder, both already settled locally.
        if (isDraft.value && props.projectId && !isProjectless.value
            && resolveProjectTrust(props.projectId, store.projects).state == null) {
            const gate = await ensureProjectTrust(props.projectId)
            if (!gate) return // user cancelled the trust dialog → don't send
            if (gate.state === true
                && selectedPermissionMode.value === settings.providerStore.value?.defaultUntrustedPermissionMode) {
                selectedPermissionMode.value = settings.resolvedDefaults.value.permission_mode
            }
        }

        // Staged attachments (spec 2026-10-03 §9.4): the frame carries their
        // ordered refs; the server plans and prepares each file. No client
        // resize. Read after the trust dialog, so a chip added meanwhile is
        // either sent ready or blocks the send (before any frame goes out).
        const records = isSettingsOnlyUpdate ? [] : [...composerRecords.value]
        const legacyCount = isSettingsOnlyUpdate ? 0 : legacyAttachmentCount.value
        if (!composerAttachmentsReady(records, store.localState.attachmentRuntime, legacyCount)) return

        // A message and its staged switch must share one move ticket and recovery snapshot.
        // Apply without a message still uses the standalone control.
        if (hasStagedHybrid && !text && !attachmentsOnly && !classification.hasAnswers) {
            if (sendWsMessage({ type: 'set_session_hybrid', session_id: props.sessionId })) {
                store.setStagedHybrid(props.sessionId, false)
            }
            return
        }

        const outgoing = prepareAsyncQuestionSend({
            snapshot: isSettingsOnlyUpdate || isComposerCommand.value
                ? null : asyncQuestionSnapshot.value,
            questionDraft: asyncQuestionDraft.value || {}, rawText,
            pendingQuestionIds: store.getPendingAsyncQuestionIds(props.sessionId),
        })
        const questionSend = !!outgoing.asyncQuestions
        const requestId = generateUUID()
        if (questionSend && !store.reserveAsyncQuestionSend(props.sessionId, requestId, outgoing)) return

        // Build the message payload
        // For context_max: when the auto-force-to-1M rule is active we send 1M
        // explicitly instead of the user's null/200K choice — the UI shows
        // "Forced to 1M" so it would be inconsistent to start the process at 200K.
        const payload = {
            type: 'send_message',
            session_id: props.sessionId,
            project_id: props.projectId,
            provider: session.value?.provider,
            text: questionSend ? rawText : text,
            // Settings: null = use global default, explicit value = forced for this session
            permission_mode: selectedPermissionMode.value,
            selected_model: selectedModel.value,
            effort: selectedEffort.value,
            thinking_enabled: selectedThinking.value,
            claude_in_chrome: selectedClaudeInChrome.value,
            fast_mode: selectedFastMode.value,
            context_max: isContextMaxForced.value
                ? store.getEffectiveContextMax(props.sessionId, selectedModel.value ?? settings.providerStore.value?.defaultModel)
                : selectedContextMax.value,
        }

        if (hasStagedHybrid) payload.switch_to_hybrid = true
        if (questionSend) payload.async_questions = outgoing.asyncQuestions

        // For draft sessions with a title, include it
        if (isDraft.value && session.value?.title) {
            payload.title = session.value.title
        }

        store.applyCreationSendMode(payload)

        // For draft sessions without a title, open the rename dialog (non-blocking)
        // The message is still sent, allowing the agent to start working
        if (isDraft.value && !session.value?.title) {
            emit('needs-title')
        }

        // Staged attachments ride as ordered refs, never as legacy images or
        // documents (mutually exclusive on the frame, spec §8). The refs are read
        // above, after the trust dialog.
        setAttachmentPayloadFields(payload, records)

        // Keep the reservation's identity through staging and dispatch.
        payload.request_id = requestId

        // Plain path: only after a successful dispatch. Question path: once the staging commits
        // (`onStaged`; a failed dispatch restores them). Snapshot the send (refs and metadata)
        // + optimistic bubble + optimistic starting state, THEN forget exactly the
        // sent records locally (the server owns their entries now; an attachment
        // added after this send stays). A failed dispatch keeps the draft: the
        // text, the answers and every attachment record. Legacy medias never reach
        // this point (attachmentsReady).
        const forgetSent = ids => store.forgetAttachments(props.sessionId, { ids }).catch(err =>
            console.warn('Failed to forget sent attachments:', err))
        const sentAttachments = snapshotAttachments(records).map(attachment => ({
            ...attachment,
            previewUrl: store.getAttachmentPreviewUrl(attachment.id) || null,
        }))
        let success
        if (questionSend) {
            try {
                success = await store.sendAsyncQuestionMessage(props.sessionId, props.projectId, requestId, payload, {
                    ...outgoing, ...(hasStagedHybrid ? { switchToHybrid: true } : {}), attachments: sentAttachments, medias: [],
                }, {
                    // Forgotten as soon as the staging commits (like the plain path's synchronous
                    // forget): a second Send or a reload in the dispatch window cannot re-send them.
                    // A staging failure never reaches this hook; a dispatch failure restores them.
                    onStaged: () => {
                        selectionCommentSendController.cancel()
                        if (records.length) forgetSent(records.map(record => record.id))
                    },
                })
            } catch (error) {
                console.warn('Failed to save the question send:', error?.name || 'Error')
                toast.error(t('composer.errors.saveQuestionSend'))
                return
            }
        } else {
            success = sendComposerMessage({
                payload,
                records,
                send: sendWsMessage,
                previewUrlFor: id => store.getAttachmentPreviewUrl(id),
                register: isSettingsOnlyUpdate ? null : attachments => {
                    store.registerOutgoingSend(props.sessionId, props.projectId, requestId, {
                        text, ...(hasStagedHybrid ? { switchToHybrid: true } : {}),
                        attachments,
                    })
                },
                forget: forgetSent,
            })
            // The frame did not leave (socket closed or failing): the text and the attachments are
            // still in the composer. The question path restores its own draft on a failed dispatch.
            if (!success) toast.error(t('composer.errors.connectionUnavailable'))
        }

        if (success) {
            if (hasStagedHybrid) store.setStagedHybrid(props.sessionId, false)
            selectionCommentSendController.cancel()
            // Sync active values to match what was just sent to the backend.
            // This makes the "Update..." button disappear immediately.
            activeModel.value = selectedModel.value
            activePermissionMode.value = selectedPermissionMode.value
            activeEffort.value = selectedEffort.value
            activeThinking.value = selectedThinking.value
            activeClaudeInChrome.value = selectedClaudeInChrome.value
            activeFastMode.value = selectedFastMode.value
            activeContextMax.value = selectedContextMax.value

            // For settings-only updates, nothing else to clean up
            if (isSettingsOnlyUpdate) return

            // Clear draft message from store (and IndexedDB)
            if (!questionSend) store.clearDraftMessage(props.sessionId)

            // Clear draft session from IndexedDB only (if this was a draft session)
            // Keep in store so session stays visible until backend confirms with session_updated
            if (isDraft.value) {
                store.deleteDraftSession(props.sessionId, { keepInStore: true })
            }
            emit('sent', { sessionId: props.sessionId, projectId: props.projectId })

            // Clear the textarea on successful send.
            // Force-clear the Web Component's value property directly: Vue may skip
            // re-pushing "" via :value.prop if it already pushed "" on a previous send
            // (Vue's template binding deduplicates identical prop values).
            messageText.value = questionSend ? (store.getDraftMessage(props.sessionId)?.message || '') : ''
            if (textareaRef.value) {
                // Force-clear both the Web Component property and its internal <textarea>.
                // Setting wa.value alone may be ignored by the Lit setter's dedup check
                // (if _value is already ""), and even when accepted, the Lit re-render
                // with live() can be skipped if Vue's binding already pushed the same value.
                // Directly clearing the inner textarea ensures the DOM is always updated.
                textareaRef.value.value = messageText.value
                const inner = textareaRef.value.shadowRoot?.querySelector('textarea')
                if (inner) inner.value = messageText.value
                await nextTick()
                adjustTextareaHeight()
            }
        }
    } finally {
        sendInProgress.value = false
    }
}

/**
 * Cancel the draft session and navigate back to project list.
 * Navigates to 'projects-all' if in All Projects mode, otherwise to 'project'.
 */
function handleCancel() {
    // Clear draft message from store and IndexedDB. The user abandons the
    // draft: its staged attachments are released.
    store.clearDraftMessage(props.sessionId)
    store.deleteDraftSession(props.sessionId, { releaseAttachments: true })

    if (props.stayOnCancel) {
        emit('cancelled')
        return
    }
    if (isAllProjectsMode.value) {
        router.push({ name: 'projects-all', query: route.query.workspace ? { workspace: route.query.workspace } : {} })
    } else {
        router.push({ name: 'project', params: { projectId: props.projectId } })
    }
}

/** Clear the textarea text and its stored draft message. */
async function clearText() {
    if (!messageText.value) return
    messageText.value = ''
    store.clearDraftMessage(props.sessionId)
    if (textareaRef.value) {
        textareaRef.value.value = ''
        const inner = textareaRef.value.shadowRoot?.querySelector('textarea')
        if (inner) inner.value = ''
        await nextTick()
        adjustTextareaHeight()
    }
}

/** Clear the attachments: the composer's staged refs are released. */
function clearAttachments() {
    if (attachmentCount.value > 0) {
        store.releaseComposerAttachments(props.sessionId)
    }
}

/** Restore dropdowns to their reference values (active process or DB, including null). */
function resetSettings() {
    if (hasDropdownsChanged.value) {
        settings.restoreSettings()
    }
}

/**
 * On a touch device the tap leaves focus on the button and the keyboard stays
 * closed, so the user has to tap the textarea again to keep writing. Put the
 * caret back in the emptied textarea. Callers use it only when text or
 * attachments were actually cleared: a settings-only reset must not pop the
 * keyboard. Pointer devices keep the current focus (the caret is one click away).
 */
function refocusAfterClear() {
    if (settingsStore.isTouchDevice) {
        requestFocus()
    }
}

/**
 * Reset the form to its initial state: clear textarea text and attachments,
 * and restore dropdowns to their active (server-side) values.
 */
async function handleReset() {
    const hadComposerContent = Boolean(messageText.value) || attachmentCount.value > 0
    await clearText()
    clearAttachments()
    resetSettings()
    if (hadComposerContent) refocusAfterClear()
}

// Entries of the clear menu (the arrow next to the Cancel/Clear/Reset button).
// Each entry exists only when it has an effect.
const canClearText = computed(() => Boolean(messageText.value))
const canClearAttachments = computed(() => attachmentCount.value > 0)
const canResetSettings = computed(() => hasDropdownsChanged.value)
const clearMenuEntryCount = computed(() =>
    Number(canClearText.value) + Number(canClearAttachments.value) + Number(canResetSettings.value)
)
// A draft's main button leaves the draft, so a single entry is already a
// different action. Otherwise one entry would duplicate the main button.
const showClearMenu = computed(() => clearMenuEntryCount.value >= (isDraft.value ? 1 : 2))
const showClearButtons = computed(() =>
    (isDraft.value && !isVirtualDraft.value) || Boolean(messageText.value.trim()) || attachmentCount.value > 0 || hasDropdownsChanged.value
)

async function handleClearTextFromMenu() {
    await clearText()
    refocusAfterClear()
}

function handleClearAttachmentsFromMenu() {
    clearAttachments()
    refocusAfterClear()
}

/**
 * Insert text at the current cursor position in the textarea.
 * If no cursor position is available, appends to the end.
 * Focuses the textarea and positions the cursor after the inserted text.
 * With `pad`, a space is added on each side where the text would touch other
 * text (session links dropped into the composer).
 */
function insertTextAtCursor(text, { focus = true, pad = false } = {}) {
    // Collapsed: the textarea is hidden, so there is no usable caret/focus and we
    // must NOT pop the composer open — the user may be reading the conversation
    // and adding comments. Append to the draft and stay collapsed; the text is
    // there (and the collapsed label reflects it) for when they expand.
    if (collapsed.value) {
        const draft = messageText.value
        updateTextareaContent(draft + (pad ? padInsertion(draft, text, '') : text))
        return
    }

    const inner = textareaRef.value?.shadowRoot?.querySelector('textarea')
    const current = messageText.value
    const pos = inner?.selectionStart ?? current.length

    const before = current.slice(0, pos)
    const after = current.slice(inner?.selectionEnd ?? pos)
    const inserted = pad ? padInsertion(before, text, after) : text
    const newText = before + inserted + after

    updateTextareaContent(newText)

    // Callers with their own text entry (the floating comment widget) pass
    // focus:false so "Add to message" doesn't grab focus and pop the mobile
    // keyboard — jarring in general, and outright broken when the composer sits
    // behind an overlay (a docked Browser pane). The text still lands in the
    // draft; only the caret move + focus are skipped. The widget re-enables focus
    // in the chat pane on pointer devices only (see its focusComposerOnAdd prop).
    if (!focus) return

    // Position cursor after the inserted text and focus
    const newPos = pos + inserted.length
    nextTick(() => {
        const innerEl = textareaRef.value?.shadowRoot?.querySelector('textarea')
        if (innerEl) {
            innerEl.setSelectionRange(newPos, newPos)
        }
        textareaRef.value?.focus()
    })
}

// ─── Code comments: "Add all comments to message" button ─────────────────────

const sessionCommentsWithContent = computed(() =>
    codeCommentsStore.getCommentsBySession(props.projectId, props.sessionId)
        .filter(c => c.content.trim())
)

const commentsWithContentCount = computed(() => sessionCommentsWithContent.value.length)

function clearAllSessionComments() {
    codeCommentsStore.removeAllSessionComments(props.projectId, props.sessionId)
}

function addAllCommentsToMessage() {
    const comments = sessionCommentsWithContent.value
    if (comments.length === 0) return
    insertTextAtCursor(formatAllComments(comments) + '\n')
    codeCommentsStore.removeAllSessionComments(props.projectId, props.sessionId)
}

// ── Message snippets ────────────────────────────────────────────────
const messageSnippetsStore = useMessageSnippetsStore()

const snippetGroupContext = computed(() => [
    props.sessionId, props.projectId, session.value?.provider, route.query.workspace, collapsed.value,
])

/** Placeholder resolution context (same shape as terminal uses). */
const placeholderContext = computed(() => {
    const s = session.value
    const pid = props.projectId
    const project = pid ? store.getProject(pid) : null
    const projectName = pid ? store.getProjectDisplayName(pid) : null
    return { session: s, project, projectName }
})

/**
 * Project id used to SELECT which snippet lists to show: in a worktree session
 * we borrow the main repository's workspaces and project-scoped snippets (a
 * worktree has none of its own). Placeholders are still resolved against the
 * real session project (see `placeholderContext`), not this one.
 */
const snippetListProjectId = computed(() => store.getMainRepoProjectId(props.projectId))

/** Workspace IDs for snippet display: active workspace, or all workspaces containing the (main repo) project. */
const snippetWorkspaceIds = computed(() => {
    const wsId = route.query.workspace
    if (wsId) return [wsId]
    if (!snippetListProjectId.value) return []
    const workspacesStore = useWorkspacesStore()
    return workspacesStore.getWorkspacesForProject(snippetListProjectId.value).map(ws => ws.id)
})

/** Snippets for this project, enriched with _disabled / _disabledReason for unresolvable placeholders. */
const snippetsForProject = computed(() => {
    const raw = snippetListProjectId.value ? messageSnippetsStore.getSnippetsForProject(snippetListProjectId.value, snippetWorkspaceIds.value) : []
    const ctx = placeholderContext.value

    return mapGroupedEntries(raw, snippet => {
        const placeholders = snippet.placeholders || []
        if (placeholders.length === 0) return snippet
        const unavailable = getUnavailablePlaceholders(placeholders, ctx)
        if (unavailable.length === 0) return snippet
        return {
            ...snippet,
            _disabled: true,
            _disabledReason: t('composer.snippets.unavailablePlaceholders', { placeholders: new Intl.ListFormat(locale.value, { style: 'long', type: 'conjunction' }).format(unavailable.map(p => t(p.labelKey))) }),
        }
    })
})

function handleSnippetPress(snippet) {
    const placeholders = snippet.placeholders || []
    const resolved = resolveSnippetText(snippet.text, placeholders, placeholderContext.value)
    insertTextAtCursor(resolved)
}

/**
 * Touch long-press on a snippet: insert and send in one gesture, without ever
 * focusing the textarea (no on-screen keyboard, no layout resize). When the
 * send is not available the gesture degrades to a plain press, so the text
 * still lands in the composer and the user sees why nothing was sent.
 */
function handleSnippetLongPress(snippet) {
    const placeholders = snippet.placeholders || []
    const resolved = resolveSnippetText(snippet.text, placeholders, placeholderContext.value)
    // Mirrors the Send button's own disabled condition; the empty-text part of
    // it is satisfied by the insertion below, hence the `resolved` check here.
    if (props.sendingLocked || isDisabled.value || !attachmentsReady.value || !resolved.trim()) {
        insertTextAtCursor(resolved)
        return
    }
    // `updateTextareaContent` writes `messageText` synchronously, so `handleSend`
    // already sees the inserted text.
    insertTextAtCursor(resolved, { focus: false })
    handleSend()
}

function handleSnippetDisabledPress(snippet) {
    toast(snippet._disabledReason || t('composer.snippets.placeholdersUnavailable'), { variant: 'warning' })
}

function openMessageSnippetsDialog() {
    messageSnippetsDialogRef.value?.open()
}

function getSessionSetting(key) {
    const ref_ = settings.SELECTED_REFS[key]
    return ref_ ? ref_.value : null
}

function setSessionSetting(key, value) {
    const ref_ = settings.SELECTED_REFS[key]
    if (ref_) ref_.value = value
}

function getSessionGateState() {
    const helpers = settings.providerHelpers.value
    const model = settings.effectiveModel.value
    return {
        isStarting: settings.isStarting.value,
        isContextMaxForced: settings.isContextMaxForced.value,
        isContextMaxForcedByModel: !helpers?.modelSupports1m?.(model),
        effectiveModel: model,
    }
}

defineExpose({ startSelectionCommentSend, selectionCommentSendPending, selectionCommentSendAvailable, insertTextAtCursor, getSessionSetting, setSessionSetting, getSessionGateState, collapse, expand, requestFocus, hybridToggle })
</script>

<template>
    <div class="message-input" ref="rootRef" :class="{ collapsed, 'message-input--has-panel-above': hasPanelAbove,
        'message-input--has-questions': readyAsyncQuestionCount > 0 && !hideAsyncQuestions,
        'message-input--has-question-block': readyAsyncQuestionCount > 0 && !hideAsyncQuestions }">
        <!-- Collapsed bar: single line shown in place of the whole composer.
             Clickable anywhere to restore; the explicit button is the visual cue.
             Keeps the .message-input-collapsed-bar class so the collapsed-state
             "hide every other child" rule still excludes it. -->
        <CollapsedBar
            v-if="collapsed"
            class="message-input-collapsed-bar"
            :icon="collapsedIcon"
            :label="collapsedLabel"
            :expand-tooltip="$t('composer.input.expandTooltip')"
            :sidebar-toggle-clearance="true"
            @expand="requestExpandAndFocus"
        >
            <!-- Hybrid icon kept reachable while the composer is collapsed —
                 only when the embedded terminal block isn't already visible
                 above (open or its callout). Mirrors the expanded toolbar icon. -->
            <template v-if="isHybridAvailable && !terminalVisible" #trailing>
                <wa-button
                    :id="hybridButtonCollapsedId"
                    appearance="plain"
                    variant="neutral"
                    size="small"
                    class="hybrid-toggle-button"
                    :class="{ 'is-committed': isHybridCommitted, 'is-pending': hybridPending, 'needs-attention': isHybridCommitted && terminalAttention }"
                    @click.stop="handleHybridClick"
                >
                    <wa-icon name="terminal" variant="classic"></wa-icon>
                </wa-button>
                <AppTooltip :for="hybridButtonCollapsedId">{{ hybridTooltipLabel }}</AppTooltip>
            </template>
        </CollapsedBar>

        <!-- Floating "collapse" button: only when the composer is tall enough to
             be worth collapsing, and not already collapsed. Absolutely positioned
             so it never reflows the toolbar. Framed and brand-tinted so it
             reads unambiguously as a button over the textarea. -->
        <wa-button
            v-if="isTall && !collapsed"
            variant="brand"
            appearance="outlined"
            size="small"
            class="collapse-toggle-btn floating-over-text"
            :id="collapseButtonId"
            @click="onCollapseRequest"
        >
            <wa-icon name="chevron-down" variant="classic"></wa-icon>
        </wa-button>
        <AppTooltip v-if="isTall && !collapsed" :for="collapseButtonId">{{ $t('composer.actions.collapse') }}</AppTooltip>

        <div v-if="commentsWithContentCount > 0" class="code-comments-bar">
            <wa-button
                variant="brand"
                appearance="filled-outlined"
                size="small"
                @click="addAllCommentsToMessage"
            >
                {{ $t('composer.comments.addToMessage', { count: commentsWithContentCount }, commentsWithContentCount) }}
            </wa-button>
            <wa-button
                variant="neutral"
                appearance="outlined"
                size="small"
                @click="clearAllSessionComments"
            >
                {{ commentsWithContentCount === 1 ? $t('composer.comments.clearOne') : $t('composer.comments.clearAll') }}
            </wa-button>
        </div>
        <div
            v-if="readyAsyncQuestionCount > 0 && !hideAsyncQuestions"
            class="async-question-header"
        >
            <wa-icon name="circle-question" class="async-question-header-icon"></wa-icon>
            <span v-if="readyAsyncQuestionCount > 0" class="async-question-header-description">
                {{ readyAsyncQuestionCount === 1
                    ? $t('composer.questions.nextMessageOne')
                    : $t('composer.questions.nextMessageMany') }}
            </span>
        </div>
        <div v-if="asyncQuestionNotice" class="async-question-notice" role="status">{{ asyncQuestionNotice }}</div>
        <AsyncQuestions
            v-if="readyAsyncQuestionCount > 0 && !hideAsyncQuestions"
            :session-id="sessionId"
            :snapshot="asyncQuestionSnapshot"
            @dismiss="dismissAsyncQuestion"
            @keydown="onAsyncQuestionKeydown"
        />
        <wa-textarea
            ref="textareaRef"
            :id="textareaAnchorId"
            :value.prop="messageText"
            :placeholder="placeholderText"
            rows="3"
            resize="none"
            @input="onInput"
            @keydown="onKeydown"
            @paste="onPaste"
            @focus="adjustTextareaHeight"
        ></wa-textarea>

        <div v-if="asyncQuestionSendClassification.commandBlocked" class="async-question-notice" role="status">
            {{ $t('composer.errors.commandWithAnswers') }}
        </div>

        <!-- Popups teleported out of the flex container -->
        <Teleport to="body">
            <!-- File picker popup triggered by @ -->
            <FilePickerPopup
                ref="filePickerRef"
                :session-id="sessionId"
                :project-id="projectId"
                :anchor-id="textareaAnchorId"
                @select="onFilePickerSelect"
                @close="onFilePickerClose"
                @filter-change="onFilePickerFilterChange"
            />

            <!-- Command picker popup, opened on a provider activation char (e.g. '/') -->
            <CommandPickerPopup
                ref="commandPickerRef"
                :project-id="projectId"
                :provider="session?.provider"
                :activation-char="activeCommandChar"
                :anchor-id="textareaAnchorId"
                @select="onCommandSelect"
                @close="onCommandPickerClose"
                @filter-change="onCommandPickerFilterChange"
            />

            <!-- Message history picker popup triggered by ! at start -->
            <MessageHistoryPickerPopup
                ref="historyPickerRef"
                :project-id="projectId"
                :session-id="sessionId"
                :anchor-id="textareaAnchorId"
                :synthetic-message-text="optimisticMessageText"
                @select="onHistoryMessageSelect"
                @close="onHistoryPickerClose"
                @filter-change="onHistoryPickerFilterChange"
            />
        </Teleport>

        <!-- Message snippets bar -->
        <MessageSnippetsBar
            :snippets="snippetsForProject"
            :context="snippetGroupContext"
            :show-history-button="!isDraft"
            :activation-chars="commandActivationChars"
            :can-open-command="messageText.length === 0"
            :show-at-button="filePathsAvailable"
            @snippet-press="handleSnippetPress"
            @snippet-long-press="handleSnippetLongPress"
            @snippet-disabled-press="handleSnippetDisabledPress"
            @manage-snippets="openMessageSnippetsDialog"
            @open-history="openHistoryFromButton"
            @open-command="openCommandFromButton"
            @open-at="openAtFromButton"
        />

        <!-- Message snippets dialog (teleported out of the flex container) -->
        <Teleport to="body">
            <MessageSnippetsDialog
                ref="messageSnippetsDialogRef"
                :current-project-id="snippetListProjectId"
            />
        </Teleport>

        <div class="message-input-toolbar">
            <!-- Attachments row: button on left, thumbnails on right -->
            <div class="message-input-attachments">
                <!-- Hidden file input: any file, any size (no type filter) -->
                <input
                    ref="fileInputRef"
                    type="file"
                    multiple
                    style="display: none;"
                    @change="onFileSelected"
                />

                <!-- Attach button: always shown -->
                <wa-button
                    variant="neutral"
                    appearance="plain"
                    size="small"
                    @click="openFilePicker"
                    :id="attachButtonId"
                >
                    <wa-icon name="paperclip"></wa-icon>
                </wa-button>
                <AppTooltip :for="attachButtonId">{{ $t('composer.attachments.add') }}</AppTooltip>

                <!-- Attachment badge + popover -->
                <template v-if="attachmentCount > 0">
                    <button
                        :id="`attachments-popover-trigger-${sessionId}`"
                        class="attachments-badge-trigger"
                    >
                        <wa-badge :variant="attachmentBadgeState.variant" pill>{{ attachmentCount }}</wa-badge>
                    </button>
                    <AppTooltip :for="`attachments-popover-trigger-${sessionId}`">{{ attachmentBadgeState.label }}</AppTooltip>
                    <!-- Temporary tooltip shown when new files are attached -->
                    <!-- `force`: driven manually after an attachment, so it must
                         also show on touch devices, where AppTooltip otherwise
                         renders nothing. -->
                    <AppTooltip
                        force
                        :for="`attachments-popover-trigger-${sessionId}`"
                        trigger="manual"
                        placement="top"
                        :open="showAttachTooltip || undefined"
                    >{{ attachTooltipText }}</AppTooltip>
                    <wa-popover
                        v-popover-focus-fix
                        :for="`attachments-popover-trigger-${sessionId}`"
                        placement="top"
                        class="attachments-popover"
                    >
                        <div
                            class="attachments-popover-strip"
                            :style="{ '--strip-count': attachmentStripItems.length }"
                        >
                            <AttachmentStrip
                                :items="attachmentStripItems"
                                editable
                                @remove="removeAttachment"
                                @retry="retryAttachment"
                            />
                        </div>
                        <div class="popover-actions">
                            <wa-button
                                variant="danger"
                                appearance="outlined"
                                size="small"
                                @click="removeAllAttachments"
                            >
                                <wa-icon name="trash" slot="start"></wa-icon>
                                {{ $t('composer.attachments.removeAll') }}
                            </wa-button>
                        </div>
                    </wa-popover>
                </template>
            </div>

            <div class="message-input-actions">
                <!-- Settings trigger: a chip (with the summary) + popover -->
                <div ref="settingsSlotRef" class="settings-button-slot">
                    <wa-button
                        :id="settingsButtonId"
                        appearance="outlined"
                        variant="neutral"
                        size="small"
                        class="settings-button"
                    >
                        <!-- The summary also holds the chevron, so it leaves in
                             its turn when space runs out. -->
                        <AgentSettingsSummary :session="session" :settings="settings" :available-width="settingsSummaryWidth" :mark-pending="!isDraft" />
                    </wa-button>
                </div>
                <AgentSettingsPopover
                    :for="settingsButtonId"
                    :session="session"
                    :settings="settings"
                    :is-draft="isDraft"
                    :message-text="messageText"
                    :button-label="buttonLabel"
                    :sending-locked="sendingLocked"
                />

                <wa-button
                    v-if="isDraft && !joinsFolder"
                    :id="ephemeralButtonId"
                    appearance="plain"
                    size="small"
                    :variant="session?.ephemeral ? 'success' : 'neutral'"
                    :aria-pressed="session?.ephemeral === true"
                    @click="toggleEphemeral"
                >
                    <wa-icon name="ghost" :label="$t('session.status.ephemeral')" class="ephemeral-icon" :class="{ 'session-state-icon--ephemeral': session?.ephemeral }"></wa-icon>
                </wa-button>
                <AppTooltip v-if="isDraft && !joinsFolder" :for="ephemeralButtonId">
                    {{ ephemeralTooltip }}
                </AppTooltip>

                <!-- Hybrid CLI mode toggle (Claude Code, visible sessions only).
                     Always clickable: committed sessions open the info dialog so a
                     click is never a no-op the user reads as a bug. Green =
                     committed, orange = pending (draft choice or staged switch). -->
                <wa-button
                    v-if="isHybridAvailable"
                    :id="hybridButtonId"
                    appearance="plain"
                    variant="neutral"
                    size="small"
                    class="hybrid-toggle-button"
                    :class="{ 'is-committed': isHybridCommitted, 'is-pending': hybridPending, 'needs-attention': isHybridCommitted && terminalAttention }"
                    @click="handleHybridClick"
                >
                    <wa-icon name="terminal" variant="classic"></wa-icon>
                </wa-button>
                <AppTooltip v-if="isHybridAvailable" :for="hybridButtonId">{{ hybridTooltipLabel }}</AppTooltip>

                <!-- Cancel (draft) / Reset / Clear button, with an arrow menu to clear
                     only the text, only the attachments or only the settings. The main
                     button keeps its action: Cancel leaves the draft; "Reset" (settings
                     changed) or "Clear" (only text/attachments) clears everything. -->
                <wa-button
                    v-if="keepDraftAction && isDraft && !isVirtualDraft"
                    variant="neutral"
                    appearance="outlined"
                    size="small"
                    class="keep-draft-button"
                    @click="emit('keep-draft')"
                >
                    <wa-icon name="floppy-disk" variant="regular"></wa-icon>
                    <span>{{ $t('composer.actions.keepDraft') }}</span>
                </wa-button>
                <wa-button-group v-if="showClearButtons" :label="$t('composer.actions.clear')" class="clear-group">
                    <wa-button
                        v-if="isDraft && !isVirtualDraft"
                        variant="neutral"
                        appearance="outlined"
                        @click="handleCancel"
                        size="small"
                        class="cancel-button"
                    >
                        <wa-icon name="xmark" variant="classic"></wa-icon>
                        <span>{{ $t('common.actions.cancel') }}</span>
                    </wa-button>
                    <wa-button
                        v-else
                        variant="neutral"
                        appearance="outlined"
                        @click="handleReset"
                        size="small"
                        class="reset-button"
                    >
                        <wa-icon name="xmark" variant="classic"></wa-icon>
                        <span>{{ hasDropdownsChanged ? $t('composer.actions.reset') : $t('composer.actions.clear') }}</span>
                    </wa-button>
                    <wa-dropdown v-if="showClearMenu" placement="top-end">
                        <wa-button
                            slot="trigger"
                            variant="neutral"
                            appearance="outlined"
                            size="small"
                            class="clear-menu-button"
                        >
                            <wa-icon name="chevron-up" :label="$t('composer.actions.clearMenu')" variant="classic"></wa-icon>
                        </wa-button>
                        <wa-dropdown-item v-if="canClearText" @click="handleClearTextFromMenu">
                            <wa-icon slot="icon" name="xmark" variant="classic"></wa-icon>
                            {{ $t('composer.actions.clearText') }}
                        </wa-dropdown-item>
                        <wa-dropdown-item v-if="canClearAttachments" @click="handleClearAttachmentsFromMenu">
                            <wa-icon slot="icon" name="xmark" variant="classic"></wa-icon>
                            {{ $t('composer.actions.clearAttachments') }}
                        </wa-dropdown-item>
                        <wa-dropdown-item v-if="canResetSettings" @click="resetSettings">
                            <wa-icon slot="icon" name="arrow-rotate-left" variant="classic"></wa-icon>
                            {{ $t('composer.actions.resetSettings') }}
                        </wa-dropdown-item>
                    </wa-dropdown>
                </wa-button-group>
                <!-- Send / Update button: dynamically labeled based on state.
                     A pending request replaces it with the paused indicator. Session
                     preparation keeps it visible but disabled. -->
                <wa-button
                    v-if="!sendingLocked || sendingLockedPresentation === 'disabled'"
                    :id="sendingLocked ? sendingLockedId : undefined"
                    variant="brand"
                    :disabled="sendInProgress || sendingLocked || isDisabled || attachmentsBlockSend || !asyncQuestionSendClassification.canSend"
                    @click="handleSend"
                    size="small"
                    class="send-button"
                >
                    <wa-icon :name="buttonIcon" variant="classic"></wa-icon>
                    <span>{{ buttonLabel }}</span>
                </wa-button>
                <!-- Sending paused: shown in place of Send while a pending request
                     occupies the footer. The composer stays fully usable for
                     preparing the next message; it sends once the request is answered. -->
                <div v-else class="sending-locked-indicator" :id="sendingLockedId">
                    <wa-icon name="lock" variant="classic"></wa-icon>
                    <span>{{ $t('composer.status.sendingPaused') }}</span>
                </div>
                <AppTooltip v-if="sendingLocked" :for="sendingLockedId">{{ sendingLockedReason || $t('composer.status.answerToSend') }}</AppTooltip>
            </div>
        </div>

        <wa-dialog
            ref="ephemeralDialogRef"
            :label="$t('composer.ephemeral.confirmTitle')"
            style="--width: min(35rem, calc(100vw - 2rem))"
            @wa-after-show.self="ephemeralConfirmRef?.focus()"
        >
            <p>{{ $t('composer.ephemeral.transcriptHint') }}</p>
            <p>{{ $t('composer.ephemeral.localStorageHint') }}</p>
            <p>{{ $t('composer.ephemeral.integrationsHint') }}</p>
            <p v-if="isProjectless">{{ $t('composer.ephemeral.projectlessFolderHint') }}</p>
            <wa-switch :checked="ephemeralDontShowAgain" @change="ephemeralDontShowAgain = $event.target.checked">{{ $t('composer.ephemeral.dontShowAgain') }}</wa-switch>
            <wa-button slot="footer" @click="ephemeralDialogRef.open = false">{{ $t('common.actions.cancel') }}</wa-button>
            <wa-button ref="ephemeralConfirmRef" slot="footer" variant="brand" @click="confirmEphemeral">{{ $t('composer.ephemeral.confirm') }}</wa-button>
        </wa-dialog>

        <!-- Hybrid CLI mode dialog — one dialog, four variants (see script).
             The explanation lives in a <wa-details>, always present; only the
             intro, the details' open state, the "don't show again" switch and the
             footer buttons vary. Switch variants are forced-choice (no Esc / X /
             backdrop) so the synced "seen" flag is only written on a real press. -->
        <wa-dialog
            ref="hybridDialogRef"
            class="hybrid-dialog"
            :class="{ 'forced-choice': hybridDialogForcedChoice }"
            :label="hybridDialogTitle"
            style="--width: min(40rem, calc(100vw - 2rem))"
            @wa-hide="onHybridDialogHide"
            @wa-after-hide="onHybridDialogAfterHide"
            @wa-after-show="onHybridDialogAfterShow"
        >
            <p class="hybrid-dialog-intro">{{ hybridDialogIntro }}</p>
            <HybridModeExplainer :open="hybridDialogDetailsOpen" />

            <wa-switch
                v-if="hybridDialogHasSwitch"
                slot="footer"
                class="hybrid-dialog-switch"
                :checked="hybridDontShowAgain"
                @change="hybridDontShowAgain = $event.target.checked"
            >{{ $t('composer.sendConfirmation.dontShowAgain') }}</wa-switch>
            <wa-button
                slot="footer"
                variant="neutral"
                appearance="outlined"
                @click="cancelHybridDialog"
            >{{ $t('common.actions.cancel') }}</wa-button>
            <wa-button
                ref="hybridConfirmBtnRef"
                slot="footer"
                variant="brand"
                class="hybrid-dialog-confirm"
                @click="confirmHybridDialog"
            >{{ hybridConfirmLabel }}</wa-button>
        </wa-dialog>
    </div>
</template>

<style scoped>
.ephemeral-icon:not(.session-state-icon--ephemeral) { color: var(--wa-color-neutral-60); }
/* On: the shared ephemeral colour (styles/session-state-icons.css). */

.message-input {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
    padding: var(--wa-space-s);
    padding-top: calc(var(--wa-focus-ring-width) + var(--wa-focus-ring-offset));
    background: var(--main-header-footer-bg-color);
    container: message-input / inline-size;
    /* Anchor for the floating collapse button. */
    position: relative;
}

/* Collapsed: hide everything except the single-line bar. Children are kept in
   the DOM (display:none, not v-if) so the draft text, attachments and changed
   settings all survive a collapse/restore round-trip. */
.message-input.collapsed {
    /* The collapsed bar owns all the padding; the container adds none — except a
       bottom inset matching the bar's relative `top` shift, so the shifted bar
       never overflows below the footer background. */
    padding: 0;
    /* Hairline to read as footer chrome, distinct from the conversation above. */
    border-top: var(--divider-size) solid var(--wa-color-surface-border);
}
.message-input.collapsed > :not(.message-input-collapsed-bar) {
    display: none;
}

/* When another panel sits above the composer in the footer — a pending request,
   the hybrid terminal block and/or the goal bar — a hairline separates the composer from it
   (each of those panels itself sits under its own wa-divider). Mirrors the
   collapsed-state border so the separator is present whether the composer is a
   bar or expanded. Questions inside the composer use the same top border. */
.message-input.message-input--has-panel-above,
.message-input.message-input--has-question-block {
    border-top: var(--divider-size) solid var(--wa-color-surface-border);
}
/* Breathing room below the separator when the composer is expanded under the
   panel or showing questions. (Collapsed, the bar owns its own padding.) */
.message-input.message-input--has-panel-above:not(.collapsed),
.message-input.message-input--has-question-block:not(.collapsed) {
    padding-top: var(--wa-space-s);
}

/* 6px from the textarea's top and right edges: the composer's padding (4px
   above, 12px on the right) plus 6px. */
.collapse-toggle-btn {
    position: absolute;
    top: 10px;
    right: 18px;
    z-index: 1;
    /* The size of the chat's navigation toggle (ChatNavToolbar's .nav-toggle): a
       small button scaled down, from its anchored corner. */
    transform: scale(var(--chat-nav-scale, 0.8));
    transform-origin: top right;
}
/* The translucent tint that keeps the textarea's first line readable under the
   button comes from the shared .floating-over-text class
   (styles/transcript-tokens.css). */

.code-comments-bar {
    display: flex;
    flex-wrap: wrap;
    gap: var(--wa-space-xs);
    align-items: center;
}

.message-input wa-textarea::part(textarea) {
    /* Limit height to 40% of visual viewport (accounts for mobile keyboard) */
    max-height: 40dvh;
    /* Allow scrolling when content exceeds max-height */
    overflow-y: auto;
}

.message-input--has-questions > wa-textarea::part(textarea) {
    max-height: 20dvh;
}
.async-question-header {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--wa-space-xs);
    font-size: var(--wa-font-size-s);
    font-weight: 600;
    color: var(--wa-color-brand-60);
}
.async-question-header-icon {
    flex-shrink: 0;
}
.async-question-header-description {
    flex: 1;
    min-width: 0;
    font-weight: var(--wa-font-weight-normal);
    color: var(--wa-color-text-quiet);
}
.async-question-notice {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

/* The composer stands out (level 2) instead of the recessed look of other fields. The
   footer (.session-footer, a scroll container) cuts the faint tail of this shadow 4px
   above and at the side padding. */
.message-input wa-textarea::part(base) {
    box-shadow: var(--depth-2);
}
/* Focused: the accent glow of fields (glow.css), small enough for the 4px the footer
   leaves above the box. */
.message-input wa-textarea:focus-within::part(base) {
    box-shadow: var(--depth-2), 0 0 0.5rem -0.25rem color-mix(in oklab, var(--glow-accent) 45%, transparent);
}

.message-input-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: var(--wa-space-s);
}

/* Clear the toolbar's bottom-left only while the floating reopen button is visible. The
   amount is --sidebar-toggle-clearance-x, defined on body.sidebar-toggle-floating (App.vue) and refined per
   dock context on .session-layout — so it's always set whenever this rule applies. */
body.sidebar-toggle-floating .message-input-toolbar {
    @media (width < 640px) {
        padding-left: 2.75rem;
    }
    @media (width >= 640px) {
        padding-left: var(--sidebar-toggle-clearance-x);
    }
}

.message-input-attachments {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    min-width: 0;
    flex-shrink: 0;
    /* React to the composer's own width, not the viewport. */
    @container message-input (width < 40rem) {
        gap: var(--wa-space-xs);
    }
}

/* Holds all the room the actions row leaves, whatever the chip shows: its
   width is what the chip may take (measured in the script). The chip sits at
   its end, next to the other actions. */
.settings-button-slot {
    flex: 1 1 0;
    min-width: 0;
    display: flex;
    justify-content: flex-end;
    align-items: center;
}

/* The two stops of the settings chip's gradient, registered so that they
   interpolate: the hover animates them. Inherited, so the chip's base part
   (in the button's shadow tree) reads the animated values. */
@property --settings-chip-fill-start {
    syntax: '<percentage>';
    inherits: true;
    initial-value: 70%;
}
@property --settings-chip-fill-end {
    syntax: '<percentage>';
    inherits: true;
    initial-value: 20%;
}

/* Settings chip: a neutral pill, the raised surface strong behind the model and
   fading towards the settings icons, the same in light and dark. On hover, the
   whole gradient fills up to the opaque raised surface. The transition is on
   the host, not on the base part: the part keeps the press transitions of
   every button (motion.css). */
.settings-button {
    --settings-chip-fill-start: 70%;
    --settings-chip-fill-end: 20%;
    transition:
        --settings-chip-fill-start var(--wa-transition-normal) var(--wa-transition-easing),
        --settings-chip-fill-end var(--wa-transition-normal) var(--wa-transition-easing);
    min-width: 0;
    max-width: 100%;
    flex-shrink: 1;
    &::part(base) {
        height: auto;
        min-height: 0;
        padding-block: var(--wa-space-3xs);
        padding-inline: var(--wa-space-s) var(--wa-space-xs);
        border-radius: var(--wa-border-radius-pill);
        /* A flat chip: none of the raised buttons' depth shadow and top light
           (depth.css). */
        box-shadow: none;
        border-color: var(--wa-color-neutral-border-quiet);
        background-color: transparent;
        background-image: linear-gradient(
            to right,
            color-mix(in oklab, var(--wa-color-surface-raised) var(--settings-chip-fill-start), transparent),
            color-mix(in oklab, var(--wa-color-surface-raised) var(--settings-chip-fill-end), transparent)
        );
        color: var(--wa-color-text-normal);
    }
    @media (hover: hover) {
        &:hover {
            --settings-chip-fill-start: 100%;
            --settings-chip-fill-end: 100%;
        }
    }
    /* Bound the summary to the chip's width, so the model name can shrink
       (the summary drops the other items itself, see AgentSettingsSummary).
       overflow:hidden clips the first letter alone below the smallest width;
       the block padding keeps the dashed "pending change" underline (2px under the
       text) out of that clip. */
    &::part(label) {
        min-width: 0;
        overflow: hidden;
        padding-block: 3px;
        font-weight: normal;
        font-size: var(--wa-font-size-s);
    }
    /* Narrow composer: tighter paddings (the summary gaps follow the width too). */
    @container message-input (width < 21.5rem) {
        &::part(base) {
            padding-inline: var(--wa-space-xs) var(--wa-space-2xs);
        }
    }
}

.hybrid-toggle-button {
    flex-shrink: 0;
    /* Green = committed hybrid session (locked in); orange = pending (a draft's
       choice, or a staged switch on an SDK session — still reversible until the
       next Send/Apply). The button is never disabled now, so no opacity fix. */
    &.is-committed::part(base) {
        color: var(--wa-color-success-fill-loud);
    }
    &.is-pending::part(base) {
        color: var(--wa-color-warning-fill-loud);
    }
    /* Committed + the embedded terminal needs the user (and is closed): tint
       warning to match the callout above the composer — overrides the committed
       green (declared after it so it wins at equal specificity). */
    &.needs-attention::part(base) {
        color: var(--wa-color-warning-fill-loud);
    }
}

/* Hybrid dialog footer: the "don't show again" switch sits left of the buttons;
   the close (X) is hidden on forced-choice variants so a footer button must be
   pressed (we never persist the "seen" flag on an Esc/backdrop dismissal). */
.hybrid-dialog-intro {
    margin-block-start: 0;
}
.hybrid-dialog-switch {
    margin-inline-end: auto;
    align-self: center;
}
.hybrid-dialog.forced-choice::part(close-button) {
    display: none;
}
/* Show the focus ring on the dialog's primary (Start / Switch) button even when
   focus arrived programmatically (@wa-after-show) — default :focus-visible skips
   non-keyboard focus, hiding the indicator. :focus-within (not :focus) because
   wa-button delegates focus into its shadow DOM; the host keeps :focus-within
   accurate via activeElement. Mirrors the pending-request primary-target rule. */
.hybrid-dialog-confirm:focus-within::part(base) {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}

.message-input-actions {
    display: flex;
    gap: var(--wa-space-s);
    flex-shrink: 1;
    flex-grow: 1;
    min-width: 0;
    align-items: center;
    justify-content: flex-end;

    .keep-draft-button, .cancel-button, .reset-button, .send-button {
        flex-shrink: 0;
        wa-icon {
            display: none;
        }
        & > span {
            display: inline-block;
        }
    }

    /* The group must not shrink below its content: wa-button-group wraps its
       buttons (flex-wrap) and would split the arrow from the main button. The
       arrow button always shows its icon (it has no label). */
    .clear-group {
        flex-shrink: 0;
    }
}

/* "Sending paused" indicator shown in place of the Send button while a pending
   request locks sending. Non-interactive; sized to sit comfortably in the
   actions row next to the (still-active) Reset button. */
.sending-locked-indicator {
    flex-shrink: 0;
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    padding-inline: var(--wa-space-xs);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-s);
    font-weight: 500;
    white-space: nowrap;

    wa-icon {
        font-size: var(--wa-font-size-s);
    }
}

/* On narrow widths, show only icons for action buttons */
@container message-input (width < 25rem) {
    .message-input-actions {
        gap: var(--wa-space-2xs);

        .keep-draft-button, .cancel-button, .reset-button, .send-button {
            &::part(base) {
                padding-inline: var(--wa-space-s);
            }

            wa-icon {
                display: inline-flex;
            }

            & > span {
                display: none;
            }
        }

        /* Here, not in the group above: nested there it would need a .send-button inside
           a .send-button. */
        .send-button > wa-icon {
            transition: translate var(--motion-dur-2) var(--motion-ease-spring);
        }
        @media (hover: hover) {
            .send-button:not([disabled]):hover > wa-icon {
                translate: 0 calc(-0.125rem * var(--motion-amount));
            }
        }
    }
}

.attachments-badge-trigger {
    background: none;
    border: none;
    padding: 0;
    cursor: pointer;
    display: flex;
    align-items: center;
    box-shadow: none;
    background: var(--wa-color-brand);
    height: 1.5rem;
    min-width: 1.5rem;
    margin-bottom: 0;
}

.attachments-popover {
    --max-width: min(400px, 90vw);
    --arrow-size: 16px;
}

/* The strip is one row that scrolls sideways: its box needs a definite width (an
   inline-size container does not size to its content). That width is the room the
   tiles need (count x tile size, gaps and the strip padding), capped at the room of
   the popover: a few tiles do not leave a wide empty popover. Its tiles shrink when
   the popover is narrow (mobile), through the `attachment-strip-host` container query
   of AttachmentStrip.vue. */
.attachments-popover-strip {
    container: attachment-strip-host / inline-size;
    width: min(
        24rem,
        calc(90vw - 2 * var(--wa-space-l)),
        calc(var(--strip-count, 1) * 96px + (var(--strip-count, 1) - 1) * var(--wa-space-s) + 8px)
    );
    max-width: 100%;
    margin-inline: auto;
}

/* Tiles that all fit sit in the middle of the strip; when they overflow, `safe` keeps
   the first one reachable and the row scrolls as usual. */
.attachments-popover-strip :deep(.attachment-strip) {
    justify-content: safe center;
}

.popover-actions {
    display: flex;
    justify-content: center;
    margin-top: var(--wa-space-l);
}

</style>
