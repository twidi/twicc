<script setup>
import { remoteUiMessage } from '../../../../i18n/remoteMessages.js'
import { resolveUiMessage } from '../../../../i18n/uiMessages.js'
import { withBrowserTime } from '../../../../i18n/browserTime.js'
import { computed, onBeforeUnmount, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDataStore } from '../../../../stores/data'
import { getProviderLabel, getToolHelpers } from '../../../../providers'
import ProcessIndicator from '../../../ui/ProcessIndicator.vue'
import AgentStatusLine from './AgentStatusLine.vue'
import { settleTools } from '../../../../utils/toolStatusDelay'

// A tool joins the status line only after running this long, so quick tools never flash a verb
// over "thinking". Tune here.
const TOOL_STATUS_DELAY_MS = 500

const props = defineProps({
    label: { type: String, default: null },
    labelUiMessage: { type: Object, default: null },
    processState: { type: String, default: 'assistant_turn' },
    // Show the running tools of the session's process (Claude). Without it, the line never names a tool.
    liveTools: { type: Boolean, default: false },
    sessionId: { type: String, default: null },
})

const dataStore = useDataStore()
const { t, locale } = useI18n({ useScope: 'global' })

// The running tools, read from the store's copy for this line (getWorkingTools), not through
// the working row: a process_tools message (several per second while the agent works) then
// re-renders this line only, with no visual-item rebuild. The copy stays frozen while the
// session's list is deferred, as the row did (stores/data.js syncWorkingTools).
const NO_TOOLS = Object.freeze([])
const workingTools = computed(() => (props.liveTools && props.sessionId ? dataStore.getWorkingTools(props.sessionId) : null))
const tools = computed(() => workingTools.value?.tools || NO_TOOLS)
const lastStartedToolId = computed(() => workingTools.value?.lastStartedToolId || null)
// Whether the card of the last started tool shows in the chat. The store answers for the
// state of its last rebuild (new items, mode, groups, detail toggles each rebuild).
const lastToolVisible = computed(() => (props.sessionId
    ? dataStore.isWorkingToolVisible(props.sessionId, lastStartedToolId.value) : true))

// Tools old enough to show (see TOOL_STATUS_DELAY_MS). A timer re-runs the filter when the youngest
// hidden tool comes of age — without it a long tool would only show on the next event.
const firstSeen = new Map()
const settledTools = shallowRef([])
let settleTimer = null
function updateSettledTools() {
    clearTimeout(settleTimer)
    const settled = settleTools(tools.value, firstSeen, Date.now(), TOOL_STATUS_DELAY_MS)
    settledTools.value = settled.tools
    if (settled.nextCheckInMs !== null) settleTimer = setTimeout(updateSettledTools, settled.nextCheckInMs)
}
watch(tools, updateSettledTools, { immediate: true })
onBeforeUnmount(() => clearTimeout(settleTimer))

const sessionBaseDir = computed(() => {
    if (!props.sessionId) return null
    const session = dataStore.getSession(props.sessionId)
    return session?.git_directory || session?.cwd || null
})

const providerLabel = computed(() => {
    if (!props.sessionId) return getProviderLabel(null)
    const session = dataStore.getSession(props.sessionId)
    return getProviderLabel(session?.provider)
})

// Pending requests (tool approval / AskUserQuestion / hybrid terminal) keep the
// backend in ASSISTANT_TURN, so without this the placeholder would keep claiming
// the agent is "thinking" while it is in fact blocked waiting for the user. Read
// straight from the store: this component stays mounted for the whole turn, and
// setProcessState reassigns processStates[sessionId] when a request appears or
// clears, so the computed re-evaluates on its own (no visual-item recompute).
const pendingRequests = computed(() =>
    props.sessionId ? dataStore.getPendingRequests(props.sessionId) : [])

const isAwaiting = computed(() => pendingRequests.value.length > 0)

// Message shown while waiting, keyed off the first request (the bottom pending
// panel surfaces pendingRequests[0] too). Unknown / mixed types fall back to the
// generic phrasing.
const PENDING_MESSAGE_KEYS = {
    tool_approval: 'session.working.waitingApproval',
    ask_user_question: 'session.working.waitingAnswer',
    hybrid_terminal: 'session.working.waitingTerminal',
}
const pendingPhrase = computed(() => {
    if (!isAwaiting.value) return null
    const key = PENDING_MESSAGE_KEYS[pendingRequests.value[0]?.request_type] || 'session.working.waitingInput'
    return t(key, { provider: providerLabel.value })
})

const plainPhrase = computed(() => {
    // A pending request wins over everything else: the agent is blocked on the
    // user, not thinking or running a tool.
    if (pendingPhrase.value) return pendingPhrase.value
    if (props.label === 'starting') return t('session.working.starting', { provider: providerLabel.value })
    if (props.label) {
        const message = remoteUiMessage({ ui_message: props.labelUiMessage }, props.label)
        const label = resolveUiMessage(withBrowserTime(message, locale.value))
        if (message?.key === 'backend.codex.retryAfterRequestLimit') return label
        return t('session.working.providerLabel', { provider: providerLabel.value, label })
    }
    if (settledTools.value.length === 0) return t('session.working.thinking', { provider: providerLabel.value })
    return null
})

const phraseGroups = computed(() => {
    if (plainPhrase.value !== null) return null
    if (!props.sessionId) return []
    const session = dataStore.getSession(props.sessionId)
    const helpers = getToolHelpers(session?.provider)
    return buildPhraseGroups(settledTools.value, sessionBaseDir.value, lastStartedToolId.value, lastToolVisible.value, helpers)
})

// Intl.ListFormat supplies the locale's separators without splitting the sentence into English fragments.
const activityParts = computed(() => {
    const groups = phraseGroups.value || []
    return new Intl.ListFormat(locale.value, { style: 'long', type: 'conjunction' })
        .formatToParts(groups.map((_, index) => String(index)))
        .map(part => part.type === 'element' ? { group: groups[Number(part.value)] } : { literal: part.value })
})

function buildPhraseGroups(tools, baseDir, lastStartedToolId, lastToolVisible, toolHelpers) {
    // Group tools by verb, preserving first-occurrence order from the current frame.
    const map = new Map()
    if (!toolHelpers) return []
    for (const t of tools) {
        const verb = toolHelpers.getVerb(t.name, t.input)
        if (!verb) continue
        const { inline } = toolHelpers.computeToolSummary(t.name, t.input, baseDir)
        if (!map.has(verb)) map.set(verb, [])
        map.get(verb).push(inline)
    }

    // Skip parens when there's a single active tool AND it's the most recently
    // started one — its tool card sits right above, so the parenthesised target
    // would be redundant. Otherwise (multiple tools, or a single survivor that
    // isn't the latest), parens disambiguate which tool we're talking about.
    // Exception 1: while the latest tool is still streaming its input, no real
    // tool card exists yet, so we always show the summary to give the user
    // visible feedback as the input fills in.
    // Exception 2: in display modes where the tool card is hidden by default
    // (collapsed group in simplified, hidden block in conversation), keep the
    // summary so the user still has context on what's running.
    const latest = tools.length === 1 ? tools[0] : null
    const isLoneLatest = latest && latest.id === lastStartedToolId && !latest.streaming
    const showSummaries = !isLoneLatest || !lastToolVisible

    return Array.from(map, ([verb, summaries]) => {
        if (!showSummaries) return { verb, targets: null }
        const filtered = summaries.filter(s => s != null)
        return { verb, targets: filtered.length > 0 ? filtered : null }
    })
}
</script>

<template>
    <AgentStatusLine class="working-assistant-message">
        <wa-icon
            v-if="isAwaiting"
            name="hand"
            class="working-assistant-message__awaiting"
        ></wa-icon>
        <ProcessIndicator v-else :state="processState" size="small" :animate-states="['starting', 'assistant_turn']" />
        <span v-if="plainPhrase !== null" class="working-assistant-message__phrase">{{ plainPhrase }}<span class="working-assistant-message__dots" aria-hidden="true"><i></i><i></i><i></i></span></span>
        <span v-else class="working-assistant-message__phrase">
            <i18n-t keypath="session.working.activities" scope="global">
                <template #provider>{{ providerLabel }}</template>
                <template #activities>
                    <template v-for="(part, index) in activityParts" :key="index">
                        <template v-if="part.group">
                            <strong v-if="phraseGroups.length > 1">{{ part.group.verb }}</strong>
                            <template v-else>{{ part.group.verb }}</template>
                            <template v-if="part.group.targets"> (<template v-for="(target, targetIndex) in part.group.targets" :key="`${index}-${targetIndex}`"><template v-if="targetIndex > 0">, </template><code>{{ target }}</code></template>)</template>
                        </template>
                        <template v-else>{{ part.literal }}</template>
                    </template>
                </template>
            </i18n-t><span class="working-assistant-message__dots" aria-hidden="true"><i></i><i></i><i></i></span>
        </span>
    </AgentStatusLine>
</template>

<style scoped>
/* The working line (live states design, docs/plans/2026-09-30-live-states-design.md §5,
   simplified after the browser review: no pill, it sits on the session background): the
   phrase shimmers, three dots bounce. No text-content class on the root: the transcript's
   gap after a text block goes on the card instead (SessionItem.vue). The keyframes live in
   glow.css. */
.working-assistant-message {
    /* flex + fit-content, not inline-flex: no anonymous line box (and strut) around it. */
    display: flex;
    width: fit-content;
    align-items: center;
    max-width: 100%;
    gap: var(--wa-space-s);
    font-style: italic;
    font-size: var(--wa-font-size-m);
}

.working-assistant-message__phrase {
    /* Light mode: a fainter resting colour, so the sweep of the normal colour stands out. */
    --shimmer-base: color-mix(in oklab, var(--wa-color-text-quiet) 55%, transparent);
    --shimmer-peak: var(--wa-color-text-normal);
    background: linear-gradient(90deg, var(--shimmer-base) 0%, var(--shimmer-base) 38%,
        var(--shimmer-peak) 50%, var(--shimmer-base) 62%, var(--shimmer-base) 100%);
    background-size: 250% 100%;
    background-clip: text;
    color: transparent;
    /* The mock's sweep speed: 2.2s for 3.75 widths → 1.47s for 2.5 widths. */
    animation: glow-live-shimmer 1.47s linear infinite;
    /* A long unbreakable target (a URL in <code>) wraps inside the pill instead of
       spilling out: a flex item's min-width is its min-content width otherwise. */
    min-width: 0;
    overflow-wrap: anywhere;
}
:global(.wa-dark) .working-assistant-message__phrase {
    --shimmer-base: var(--wa-color-text-quiet);
}
/* <code> paints its own background over the clipped text: an explicit (static) colour. */
.working-assistant-message__phrase code {
    color: var(--wa-color-text-normal);
}
/* Inside the phrase (color: transparent): an explicit colour. A text-less inline-flex box
   takes its bottom edge as baseline: the dots sit on the last line's baseline.
   Smaller than the mock's (0.375rem dots, 0.25rem gap, accent) and in the phrase's quiet
   colour: they replace the "..." and sit like periods in the italic phrase. */
.working-assistant-message__dots {
    display: inline-flex;
    gap: 0.1875rem;
    /* About a space's width from the text. */
    margin-inline-start: 0.3em;
    color: var(--wa-color-text-quiet);
}
.working-assistant-message__dots i {
    display: block;
    width: 0.25rem;
    height: 0.25rem;
    border-radius: 50%;
    background: currentColor;
    /* 1.4s: the robot's hop cycle (robot-working.css), so both beat together. */
    animation: glow-live-dot 1.4s var(--motion-ease-out) infinite;
    /* The delayed dots show the first keyframe (0.35) during their delay, not 1. */
    animation-fill-mode: backwards;
}
.working-assistant-message__dots i:nth-child(2) { animation-delay: 0.15s; }
.working-assistant-message__dots i:nth-child(3) { animation-delay: 0.3s; }

/* Tool targets: the code font alone sets them apart (no background, border or padding, which
   the native code style would otherwise add on some of them). */
code {
    background: none;
    border: none;
    border-radius: 0;
    padding: 0;
    font-size: 0.95em;
}

/* Awaiting-user indicator: amber hand with the slow pending pulse (matches the
   session-list pending indicator and the orchestration awaiting state), set
   apart from the blue animated "thinking" robot. */
.working-assistant-message__awaiting {
    color: var(--wa-color-warning-60);
    font-size: var(--wa-font-size-s);
    animation: awaiting-pulse 1.5s ease-in-out infinite;
}

@keyframes awaiting-pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.3; }
}

/* Reduced motion: the shimmer stops. The dots keep fading (their movement is
   × --motion-amount). Last: same specificity as the base rule, later in the source. */
:root.reduce-motion .working-assistant-message__phrase {
    animation: none;
    background: none;
    color: var(--wa-color-text-quiet);
}
</style>
