<script setup>
import { computed, ref, provide, inject, unref, watch, onBeforeUnmount } from 'vue'
import { INLINE_ARTIFACT_CONTEXT } from '../../../inline-artifacts/context.js'
import { useMessageSummary, MESSAGE_SUMMARY_CONTEXT, MESSAGE_SUMMARY_VISIT } from '../../../composables/useMessageSummary.js'
import MessageSummaryView from './items/MessageSummaryView.vue'
import { STREAMING_BLOCK_CONTEXT } from '../../../composables/streamPublicationKeys.js'
import { useStreamingPublication } from '../../../composables/useStreamingPublication.js'
import { PROVIDER, SYNTHETIC_ITEM, DISPLAY_MODE } from '../../../constants'
import { useDataStore } from '../../../stores/data'
import { useSettingsStore } from '../../../stores/settings'
import JsonViewer from '../../json/JsonViewer.vue'
import ClaudeCodeMessage from './items/claude_code/Message.vue'
import ApiError from './items/ApiError.vue'
import CompactSummary from './items/CompactSummary.vue'
import CodexMessage from './items/codex/Message.vue'
import CodexToolUse from './items/codex/ToolUse.vue'
import CodexReasoning from './items/codex/Reasoning.vue'
import CodexImageGeneration from './items/codex/ImageGeneration.vue'
import UnknownEntry from './items/UnknownEntry.vue'
import FailedSendBanner from './items/FailedSendBanner.vue'
import BackgroundWorkStatus from './items/BackgroundWorkStatus.vue'
import MessageTimestamp from './items/MessageTimestamp.vue'
import AppTooltip from '../../ui/AppTooltip.vue'
import CodeCommentsIndicator from '../../ui/CodeCommentsIndicator.vue'

const dataStore = useDataStore()
const settingsStore = useSettingsStore()

const props = defineProps({
    publicationIdentity: { type: Object, default: null },
    content: {
        type: Object,
        default: null
    },
    kind: {
        type: String,
        default: null
    },
    syntheticKind: {
        type: String,
        default: null
    },
    // Context for store lookups (propagated to Message/ContentList)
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
    // True when simplified mode already controls this whole item through a
    // session-level GroupToggle. Claude's ContentList must then render the
    // item's blocks directly instead of adding a second internal toggle.
    externallyGrouped: {
        type: Boolean,
        default: false
    },
    // Group props for ALWAYS items with prefix/suffix
    groupHead: {
        type: Number,
        default: null
    },
    groupTail: {
        type: Number,
        default: null
    },
    prefixSegmentRange: { type: Object, default: null },
    suffixSegmentRange: { type: Object, default: null },
    eventInternalControls: { type: Object, default: () => ({}) },
    prefixExpanded: {
        type: Boolean,
        default: false
    },
    suffixExpanded: {
        type: Boolean,
        default: false
    },
    // In conversation mode, the user_message line_num identifying the block this item's
    // detail toggle controls. Always set on the first non-user visual item after the last
    // user_message of a user block. null means no toggle on this item.
    detailToggleFor: {
        type: Number,
        default: null
    },
    blockCommentsCount: {
        type: Number,
        default: 0
    },
    // True when this item is the first of its conversation block (mirrors the
    // `.is-block-start` CSS class). Forwarded to the message renderers, which
    // use it with `isBlockEnd` to decide what an empty assistant message shows.
    isBlockStart: {
        type: Boolean,
        default: false
    },
    // True when this item is the last of its conversation block (mirrors the
    // `.is-block-end` CSS class). Drives the per-block timestamp below.
    isBlockEnd: {
        type: Boolean,
        default: false
    },
    // True when this item is the last real message of a block that still ends
    // with a live placeholder (agent working): it carries the block's time
    // until the turn ends (see markLiveTimestampAnchor).
    isLiveTimestampAnchor: {
        type: Boolean,
        default: false
    },
    // Height budget for a user bubble in the experimental chat mode.
    clampMaxHeight: { type: Number, default: null },
    clampExpanded: { type: Boolean, default: false },
})

const emit = defineEmits(['toggle-suffix', 'toggle-clamp'])

// User-message clamp: "Show more" shows only when the clamp actually cuts
// the message. The wrapper keeps its max height when its content grows, so
// the resize observer also watches the wrapper's element children. The
// message renderer is a fragment whose parts can appear later (attachment
// strip), so a mutation observer registers each child added to the wrapper.
// The same observers re-measure the first line of text (the attachment
// strip above it changes height as its images load).
const clampEl = ref(null)
const isOverflowing = ref(false)
// Bottom of the first line of text, from the wrapper's top (null: no text).
const textFloorPx = ref(null)
const lastVisibleLine = ref(null)
const clampEnabled = computed(() => props.clampMaxHeight !== null)
const clampActive = computed(() => clampEnabled.value && !props.clampExpanded)
const showClampToggle = computed(() => clampEnabled.value && isOverflowing.value)
const clampStyle = computed(() => ({
    '--anchored-clamp-budget': `${props.clampMaxHeight}px`,
    '--anchored-clamp-floor': textFloorPx.value === null ? null : `${textFloorPx.value}px`,
    '--anchored-clamp-fade-start': lastVisibleLine.value ? `${lastVisibleLine.value.top}px` : null,
    '--anchored-clamp-fade-end': lastVisibleLine.value ? `${lastVisibleLine.value.bottom}px` : null,
    '--anchored-clamp-trailing-space': lastVisibleLine.value ? `${lastVisibleLine.value.trailingSpace}px` : null,
}))
let clampResizeObserver = null
let clampChildObserver = null
let clampMeasureFrame = null

// Measure the first line even if attachments push it past the budget. When
// clipped, also find the last full line so the fade lands on text, not on
// paragraph spacing or the top of a partially visible line.
function measureClampLines(el, overflowing) {
    const bounds = el.getBoundingClientRect()
    let firstLineBottom = null
    let lastLine = null
    let line = null
    function recordLine() {
        firstLineBottom ??= line.bottom
        if (line.bottom <= bounds.height && (!lastLine || line.bottom > lastLine.bottom)) {
            lastLine = { ...line, trailingSpace: bounds.height - line.bottom }
        }
    }

    const range = document.createRange()
    for (const text of el.querySelectorAll('.text-content')) {
        if (line && text.getBoundingClientRect().top >= bounds.bottom) break
        const walker = document.createTreeWalker(text, NodeFilter.SHOW_TEXT, {
            acceptNode: node => (node.data.trim() && !node.parentElement?.closest('.markdown-toolbar, .markdown-toc')
                ? NodeFilter.FILTER_ACCEPT
                : NodeFilter.FILTER_SKIP),
        })
        for (let node = walker.nextNode(); node; node = walker.nextNode()) {
            range.selectNodeContents(node)
            const rects = range.getClientRects()
            if (!rects.length) continue
            const computedStyle = getComputedStyle(node.parentElement)
            const lineHeight = parseFloat(computedStyle.lineHeight) || parseFloat(computedStyle.fontSize) * 1.2
            for (const rect of rects) {
                if (!rect.width || !rect.height) continue
                const center = rect.top + rect.height / 2 - bounds.top
                const top = Math.floor(center - lineHeight / 2)
                const bottom = Math.ceil(center + lineHeight / 2)
                // Inline formatting can give several fragments different bounds on one line.
                if (line && center > line.top && center < line.bottom) {
                    line.top = Math.min(line.top, top)
                    line.bottom = Math.max(line.bottom, bottom)
                    continue
                }
                if (line) {
                    recordLine()
                    if (!overflowing) return { firstLineBottom, lastLine: null }
                }
                line = { top, bottom }
            }
        }
    }
    if (line) recordLine()
    return { firstLineBottom, lastLine }
}

function stopClampObserver() {
    if (clampMeasureFrame !== null) cancelAnimationFrame(clampMeasureFrame)
    clampMeasureFrame = null
    clampResizeObserver?.disconnect()
    clampResizeObserver = null
    clampChildObserver?.disconnect()
    clampChildObserver = null
}

function measureClamp(el) {
    const clipped = clampActive.value && el.scrollHeight > el.clientHeight + 1
    const { firstLineBottom, lastLine } = measureClampLines(el, clipped)
    textFloorPx.value = firstLineBottom
    lastVisibleLine.value = lastLine
    if (clampActive.value) {
        isOverflowing.value = clipped
    } else {
        const limit = parseFloat(getComputedStyle(el, '::before').height)
        const floor = firstLineBottom ?? parseFloat(getComputedStyle(el).lineHeight)
        isOverflowing.value = el.scrollHeight > Math.max(limit, floor) + 1
    }
}

watch([clampEl, clampEnabled], ([el, enabled]) => {
    stopClampObserver()
    isOverflowing.value = false
    textFloorPx.value = null
    lastVisibleLine.value = null
    if (!el || !enabled) return
    // Never resize the wrapper inside the observer ("ResizeObserver loop"): measure
    // in the next frame, once per frame. A new floor changes the wrapper height:
    // the observer runs again and updates the overflow state.
    const resizeObserver = new ResizeObserver(() => {
        if (clampMeasureFrame !== null) return
        clampMeasureFrame = requestAnimationFrame(() => {
            clampMeasureFrame = null
            measureClamp(el)
        })
    })
    resizeObserver.observe(el)
    for (const child of el.children) resizeObserver.observe(child)
    clampChildObserver = new MutationObserver((records) => {
        for (const record of records) {
            for (const node of record.addedNodes) {
                if (node.nodeType === Node.ELEMENT_NODE) resizeObserver.observe(node)
            }
        }
    })
    clampChildObserver.observe(el, { childList: true })
    clampResizeObserver = resizeObserver
}, { flush: 'post' })

onBeforeUnmount(stopClampObserver)

// Measure the retained text after the toggle patch, before the list restores
// the reading position. An expanded body also needs to check budget changes.
watch([() => props.clampExpanded, () => props.clampMaxHeight], ([expanded], [wasExpanded]) => {
    if (clampEl.value && clampEnabled.value && (expanded || expanded !== wasExpanded)) {
        measureClamp(clampEl.value)
    }
}, { flush: 'post' })

const rootEl = ref(null)
function toggleClamp() {
    const body = clampEl.value
    emit('toggle-clamp', {
        bubble: rootEl.value,
        body,
        getRetainedRange: () => ({
            end: lastVisibleLine.value?.bottom ?? body.clientHeight,
            lineTop: lastVisibleLine.value?.top ?? Math.max(0, body.clientHeight - parseFloat(getComputedStyle(body).lineHeight)),
        }),
    })
}

// Conversation mode per-block detail toggle.
// detailToggleFor is set by computeVisualItems to indicate this item should show the toggle.
const showDetailToggle = computed(() => props.detailToggleFor != null)

const isBlockDetailed = computed(() => {
    if (!showDetailToggle.value) return false
    return dataStore.isBlockDetailed(props.sessionId, props.detailToggleFor)
})

function toggleBlockDetailed() {
    dataStore.toggleBlockDetailedMode(props.sessionId, props.detailToggleFor)
}

// Toggle for showing raw JSON
const showJson = ref(false)
const liveBlock = computed(() => {
    const identity = props.publicationIdentity
    if (props.syntheticKind !== SYNTHETIC_ITEM.STREAMING_BLOCK.kind || !identity || identity.sessionId !== props.sessionId) return null
    const stream = dataStore.localState.streamingBlocks[props.sessionId]
    if (stream?.messageId !== identity.messageId) return null
    const block = stream.blocks.find(block => block.blockIndex === identity.blockIndex)
    return block?.publicationIdentity === identity ? block : null
})
const publicationIdentity = computed(() => liveBlock.value?.publicationIdentity || null)
provide(STREAMING_BLOCK_CONTEXT, publicationIdentity)
useStreamingPublication({ identity: publicationIdentity,
    bodyActive: () => !!liveBlock.value && (showJson.value || liveBlock.value.blockType === 'text') })

// Get the entry type from parsed JSON (for unknown kind display)
const entryType = computed(() => props.content?.type || 'unknown')

const sessionProvider = computed(() => dataStore.getSession(props.sessionId)?.provider)

// Eligibility and native grouping come only from the backend descriptor.
const summaryVisit = inject(MESSAGE_SUMMARY_VISIT, null)
const summary = useMessageSummary(() => {
    if (!summaryVisit || props.kind !== 'assistant_message' || props.syntheticKind || props.content?.syntheticKind
        || !Number.isInteger(props.lineNum) || props.lineNum < 1) return null
    return { session_id: props.sessionId, line_num: props.lineNum }
}, summaryVisit)
provide(MESSAGE_SUMMARY_CONTEXT, summary)

// Only persisted assistant rows from the owning regular session carry publication coordinates.
const providedInlineContext = inject(INLINE_ARTIFACT_CONTEXT, null)
const inlineContext = computed(() => {
    const context = unref(providedInlineContext)
    if (!context?.runtime || context.sourceSessionId !== props.sessionId || props.parentSessionId
        || dataStore.getSession(props.sessionId)?.type !== 'session'
        || props.kind !== 'assistant_message' || props.syntheticKind || props.content?.syntheticKind
        || !Number.isInteger(props.lineNum) || props.lineNum < 1) return null
    return { sessionId: props.sessionId, lineNum: props.lineNum, sourceOffset: 0,
        finalized: true, publicationAllowed: true, recognizedSpans: [] }
})

// Whether this item's session renders in debug mode (the per-session dev-mode
// override, the only way in) — drives the "show JSON" toggle visibility.
const isEffectiveDebug = computed(() => dataStore.getEffectiveDisplayMode(props.sessionId) === DISPLAY_MODE.DEBUG)
// Lets nested Markdown toolbars close when CSS hides them (debug view), including tool output.
provide('markdownToolbarEnabled', computed(() => !isEffectiveDebug.value))

// Failed-send bubble (messaging pattern): shows the failure banner under the
// regular user-message rendering.
const isFailedSend = computed(() => props.syntheticKind === SYNTHETIC_ITEM.FAILED_USER_MESSAGE.kind)

// USER_TURN bottom status line (background shells, active crons): provider-
// agnostic, rendered here rather than through the provider message renderers.
const isBackgroundWorkStatus = computed(() => props.syntheticKind === SYNTHETIC_ITEM.BACKGROUND_WORK_STATUS.kind)

// Timestamp (date/time) shown at the very bottom of the LAST item of each
// conversation block (the one rendered with `.is-block-end`), so a multi-item
// turn carries a single timestamp at its end rather than one per message.
// Skipped for synthetic / optimistic / streaming placeholders (no real
// timestamp). While the agent works, the block-end is such a placeholder, so
// the last real message of the block shows its own time instead.
const showTimestamp = computed(() =>
    settingsStore.areMessageTimestampsShown
    && (props.isBlockEnd || props.isLiveTimestampAnchor)
    && !props.content?.syntheticKind
    && !!props.content?.timestamp
)

// Track collapsed state for JSON view
const collapsedPaths = ref(new Set())

function toggleCollapse(path) {
    if (collapsedPaths.value.has(path)) {
        collapsedPaths.value.delete(path)
    } else {
        collapsedPaths.value.add(path)
    }
}

function toggleJsonView() {
    showJson.value = !showJson.value
}
</script>

<template>
    <div ref="rootEl" class="session-item" :class="{ 'effective-debug': isEffectiveDebug }"
        :data-kind="kind" :data-synthetic-kind="syntheticKind" :data-line-num="lineNum">
        <div><!-- all non-content stuff must be in this div for complex css rules of content stuff assuming they always start at 2nd place-->
            <!-- Detail toggle button for conversation mode (on assistant_message when collapsed,
                 or on first visible item of block when detailed) -->
            <div v-if="showDetailToggle" class="detail-toggle-wrapper" :class="{ 'detail-toggle-wrapper--comments': blockCommentsCount > 0 }">
                <wa-button
                    :id="`detail-toggle-${sessionId}-${detailToggleFor}`"
                    class="detail-toggle"
                    :variant="isBlockDetailed ? 'brand' : 'neutral'"
                    size="small"
                    @click="toggleBlockDetailed"
                >
                    <wa-icon :name="isBlockDetailed ? 'compress' : 'expand'"></wa-icon>
                </wa-button>
                <CodeCommentsIndicator :count="blockCommentsCount" :show-tooltip="false" class="detail-toggle-comments" />
            </div>
            <AppTooltip deferred v-if="showDetailToggle" :for="`detail-toggle-${sessionId}-${detailToggleFor}`">
                {{ isBlockDetailed ? $t('session.items.showConversation') : $t('session.items.showDetails') }}
            </AppTooltip>

            <!-- JSON toggle button (visible on hover), only in debug mode: the CSS hides it
                 everywhere else, so it is not mounted there, nor its tooltip. -->
            <div class="json-toggle-container">
                <wa-button
                    v-if="isEffectiveDebug && !showJson"
                    :id="`json-toggle-${sessionId}-${lineNum}`"
                    class="json-toggle"
                    :variant="showJson ? 'warning' : 'neutral'"
                    size="small"
                    @click="toggleJsonView"
                >
                    <wa-icon name="code"></wa-icon>
                </wa-button>
                <AppTooltip v-if="isEffectiveDebug && !showJson" :for="`json-toggle-${sessionId}-${lineNum}`">{{ $t('session.items.showJson') }}</AppTooltip>
            </div>
        </div>

        <!-- JSON view -->
        <wa-callout variant="neutral" v-if="showJson" class="json-view">
            <wa-button
                :id="`json-toggle-hide-${sessionId}-${lineNum}`"
                class="json-toggle"
                :variant="showJson ? 'warning' : 'neutral'"
                size="small"
                @click="toggleJsonView"
            >
                <wa-icon name="code"></wa-icon>
            </wa-button>
            <AppTooltip :for="`json-toggle-hide-${sessionId}-${lineNum}`">{{ $t('session.items.hideJson') }}</AppTooltip>
            <wa-tag :id="`line-number-${sessionId}-${lineNum}`" size="small" variant="brand" class="line-number">{{ lineNum }}</wa-tag>
            <AppTooltip :for="`line-number-${sessionId}-${lineNum}`">{{ $t('session.items.lineNumber') }}</AppTooltip>
            <div class="json-tree">
                <JsonViewer
                    :data="content"
                    :path="'root'"
                    :collapsed-paths="collapsedPaths"
                    @toggle="toggleCollapse"
                />
            </div>
        </wa-callout>

        <!-- Formatted view based on kind -->
        <template v-else>
            <MessageSummaryView v-if="summary.isHost && summary.hasSummary" :summary="summary" />
            <BackgroundWorkStatus v-if="isBackgroundWorkStatus" :lines="content?.lines || []" />
            <template v-else-if="sessionProvider === PROVIDER.CLAUDE_CODE">
                <!-- Keep the renderer mounted when the clamp is removed. Rebuilding its
                     Markdown briefly shrinks the row and can clamp the scroll position. -->
                <div v-if="kind === 'user_message'" ref="clampEl" class="user-message-body"
                    :class="{ 'anchored-clamp': clampActive, 'is-overflowing': clampActive && showClampToggle, 'has-clamp-toggle': showClampToggle, 'is-clamp-expanded': clampEnabled && clampExpanded }"
                    :style="clampEnabled ? clampStyle : null">
                    <ClaudeCodeMessage
                        :data="content"
                        role="user"
                        :inline-context="inlineContext"
                        :project-id="projectId"
                        :session-id="sessionId"
                        :parent-session-id="parentSessionId"
                        :line-num="lineNum"
                        :externally-grouped="externallyGrouped"
                        :group-head="groupHead"
                        :group-tail="groupTail"
                        :prefix-segment-range="prefixSegmentRange"
                        :suffix-segment-range="suffixSegmentRange"
                        :event-internal-controls="eventInternalControls"
                        :prefix-expanded="prefixExpanded"
                        :suffix-expanded="suffixExpanded"
                        :is-block-start="isBlockStart"
                        :is-block-end="isBlockEnd"
                        @toggle-suffix="emit('toggle-suffix')"
                    />
                </div>
                <ClaudeCodeMessage
                    v-else-if="kind === 'assistant_message'"
                    :data="content"
                    role="assistant"
                    :inline-context="inlineContext"
                    :project-id="projectId"
                    :session-id="sessionId"
                    :parent-session-id="parentSessionId"
                    :line-num="lineNum"
                    :externally-grouped="externallyGrouped"
                    :group-head="groupHead"
                    :group-tail="groupTail"
                    :prefix-segment-range="prefixSegmentRange"
                    :suffix-segment-range="suffixSegmentRange"
                    :event-internal-controls="eventInternalControls"
                    :prefix-expanded="prefixExpanded"
                    :suffix-expanded="suffixExpanded"
                    :is-block-start="isBlockStart"
                    :is-block-end="isBlockEnd"
                    @toggle-suffix="emit('toggle-suffix')"
                />
                <ClaudeCodeMessage
                    v-else-if="kind === 'content_items'"
                    :data="content"
                    role="items"
                    :project-id="projectId"
                    :session-id="sessionId"
                    :parent-session-id="parentSessionId"
                    :line-num="lineNum"
                />
                <ApiError
                    v-else-if="kind === 'api_error'"
                    :data="content"
                    :project-id="projectId"
                    :session-id="sessionId"
                    :line-num="lineNum"
                />
                <CompactSummary
                    v-else-if="kind === 'compact_summary'"
                    :content="content?.message?.content || ''"
                    :provider="sessionProvider"
                    :session-id="sessionId"
                    :detail-key="`compact:${lineNum}`"
                />
                <UnknownEntry
                    v-else
                    :type="entryType"
                    :data="content"
                    :session-id="sessionId"
                    :detail-key="`line:${lineNum}`"
                />
            </template>
            <template v-else-if="sessionProvider === PROVIDER.CODEX">
                <div v-if="kind === 'user_message'" ref="clampEl" class="user-message-body"
                    :class="{ 'anchored-clamp': clampActive, 'is-overflowing': clampActive && showClampToggle, 'has-clamp-toggle': showClampToggle, 'is-clamp-expanded': clampEnabled && clampExpanded }"
                    :style="clampEnabled ? clampStyle : null">
                    <CodexMessage
                        :data="content"
                        kind="user_message"
                        :inline-context="inlineContext"
                        :session-id="sessionId"
                        :line-num="lineNum"
                        :is-block-start="isBlockStart"
                        :is-block-end="isBlockEnd"
                    />
                </div>
                <CodexMessage
                    v-else-if="kind === 'assistant_message'"
                    :data="content"
                    kind="assistant_message"
                    :inline-context="inlineContext"
                    :session-id="sessionId"
                    :line-num="lineNum"
                    :is-block-start="isBlockStart"
                    :is-block-end="isBlockEnd"
                />
                <CodexToolUse
                    v-else-if="kind === 'tool_use'"
                    :content="content"
                    :project-id="projectId"
                    :session-id="sessionId"
                    :parent-session-id="parentSessionId"
                    :line-num="lineNum"
                />
                <CodexReasoning
                    v-else-if="kind === 'reasoning'"
                    :data="content"
                    :session-id="sessionId"
                    :line-num="lineNum"
                />
                <CodexImageGeneration
                    v-else-if="kind === 'image'"
                    :data="content"
                    :session-id="sessionId"
                    :line-num="lineNum"
                />
                <ApiError
                    v-else-if="kind === 'api_error'"
                    :data="content"
                    :project-id="projectId"
                    :session-id="sessionId"
                    :line-num="lineNum"
                />
                <CompactSummary
                    v-else-if="kind === 'compact_summary'"
                    :content="content?.payload?.message || ''"
                    :provider="sessionProvider"
                    :session-id="sessionId"
                    :detail-key="`compact:${lineNum}`"
                />
                <UnknownEntry
                    v-else
                    :type="entryType"
                    :sub-type="content?.payload?.type || null"
                    :data="content"
                    :session-id="sessionId"
                    :detail-key="`line:${lineNum}`"
                />
            </template>
            <UnknownEntry
                v-else
                :type="entryType"
                :data="content"
                :session-id="sessionId"
                :detail-key="`line:${lineNum}`"
            />

            <!-- Failed-send banner (messaging pattern): reason + Retry /
                 Edit / Delete under the bubble, provider-agnostic -->
            <FailedSendBanner
                v-if="isFailedSend"
                :content="content"
                :project-id="projectId"
                :session-id="sessionId"
            />

            <div v-if="showClampToggle" class="anchored-clamp-footer">
                <button type="button" class="anchored-clamp-more" :aria-expanded="clampExpanded" @click="toggleClamp">
                    {{ clampExpanded ? $t('session.anchoredMessage.showLess') : $t('session.anchoredMessage.showMore') }}
                    <wa-icon :name="clampExpanded ? 'chevron-up' : 'chevron-down'" aria-hidden="true"></wa-icon>
                </button>
                <MessageTimestamp v-if="showTimestamp" :timestamp="content.timestamp" />
            </div>
            <!-- Per-block timestamp: very last, after the rendered markdown -->
            <MessageTimestamp v-else-if="showTimestamp" :timestamp="content.timestamp" />
        </template>
    </div>
</template>

<style scoped>
.session-item {
    position: relative;
    font-size: var(--wa-font-size-s);
    line-height: 1.5;
}

.detail-toggle-wrapper {
    position: absolute;
    top: calc(-1 * var(--wa-space-xs));
    right: calc(-1 * var(--wa-space-xs));
    z-index: 2;
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    scale: 0.6;
    transform-origin: top right;
    &.detail-toggle-wrapper--comments {
        right: calc(-1 * var(--wa-space-l));
    }
}

.detail-toggle {
    opacity: 0.5;
    transition: opacity 0.2s;
    &::part(label) {
        scale: 1.3;
    }
    &:hover {
        opacity: 1;
    }
}
/* The inactive toggle shows only while the item is hovered (or the toggle has keyboard
   focus), like the markdown toolbar; once active (details shown) it stays visible. */
.session-item:not(:hover) .detail-toggle[variant="neutral"]:not(:focus-within) {
    opacity: 0;
}

.detail-toggle-comments {
    font-size: var(--wa-font-size-xs);
    scale: 1.6;
    transform-origin: center;
}

.json-toggle {
    position: absolute;
    top: -.75em;
    right: -1.75em;
    opacity: 0;
    transition: opacity 0.2s;
    z-index: 1;
    transform-origin: top center;
    scale: 0.5;
    &::part(label) {
        scale: 1.5;
    }
    &[variant="warning"] {
        opacity: 1 !important;
    }
}
.session-item:not(.effective-debug) .json-toggle {
    display: none;
}

.session-item:hover .json-toggle {
    opacity: .5;
}

.session-item:hover .json-toggle:hover {
    opacity: 1;
}

.json-view {
    display: flex;
    background: var(--wa-color-surface-default);

    .json-viewer {
        position: static;
    }
    :deep(.json-viewer-wrap-toggle) {
        top: -1.51em;
        opacity: 1;
    }

}

.line-number {
    position: absolute;
    left: 5px;
    top: 5px;
    translate: -50% -50%;
    height: 2em;
    padding: 0 0.5em;
}

.json-tree {
    flex: 1;
    min-width: 0;
    overflow: auto;
}
</style>


<style>


.session-items-list {
    container-type: inline-size;
    container-name: session-items-list;
}

.session-items {
    --card-spacing: var(--wa-space-l);
    --max-card-width: 85%;
    /* Breathing room the block navigation leaves above a block it pins to the
       top of the viewport — the same gap the cards keep between them (a user
       card's own top margin, below). It only matters for blocks that carry no
       such margin: everything the agent writes spaces itself with padding, so
       pinned flush it would touch the top edge, while a user card would not.
       Declared as scroll-padding because that is exactly what it means, and
       because it is then readable in pixels whatever the container query says
       --card-spacing is. */
    scroll-padding-top: calc(var(--card-spacing) - var(--main-shadow-size));
    .session-item, .group-toggle {
        max-width: calc(var(--max-card-width) - var(--card-spacing) * 2);
        margin-left: var(--card-spacing);
    }
}

/* Style user message as a whole */
.session-items .session-item[data-kind="user_message"] {
    --user-card-border-width: 1.5px;
    --anchored-clamp-gap: var(--wa-space-2xs);
    /* style from wa-card except color that we redefine later */
    border-style: var(--wa-panel-border-style);
    padding-inline: var(--card-spacing);
    border-radius: var(--wa-panel-border-radius);
    border-width: var(--user-card-border-width);
    padding: var(--card-spacing);

    width: max-content;
    /* A minimum width, never beyond the maximum the items share (--max-card-width, below): a
       min-width wins over a max-width, so it is capped by the same expression. */
    min-width: min(12rem, calc(var(--max-card-width) - var(--card-spacing) * 2));
    margin:
        calc(var(--card-spacing) - var(--main-shadow-size))  /* size of box-shadow of previous card */
        var(--card-spacing)
        calc(var(--card-spacing) * 2)
        auto;
    /* A lifted bubble: a firm accent border and a shadow that floats it; it stands out of the
       cards around it without recolouring what is inside it (the text stays dark in light mode).
       Light: a pale centre, the edges tinted, a faint inner glow. Dark (below): a strong tint. */
    --user-card-solid: var(--surface-solid, var(--wa-color-surface-default));
    /* Rounded, but for one squared corner (bottom right), in both schemes. */
    border-radius: 18px 18px 4px 18px;
    border-color: color-mix(in oklab, var(--wa-color-brand-60) 72%, transparent);
    background-color: var(--user-card-solid);
    background-image: radial-gradient(120% 140% at 50% 45%, color-mix(in oklab, var(--wa-color-brand-60) 4%, var(--user-card-solid)) 40%, color-mix(in oklab, var(--wa-color-brand-60) 15%, var(--user-card-solid)));
    box-shadow: 0 8px 22px -8px color-mix(in oklab, var(--wa-color-brand-60) 45%, transparent),
        inset 0 0 18px -6px color-mix(in oklab, var(--wa-color-brand-60) 18%, transparent);
}
.wa-dark .session-items .session-item[data-kind="user_message"] {
    border-color: color-mix(in oklab, var(--wa-color-brand-60) 70%, transparent);
    background-image: linear-gradient(180deg, color-mix(in oklab, var(--wa-color-brand-60) 38%, var(--user-card-solid)), color-mix(in oklab, var(--wa-color-brand-60) 26%, var(--user-card-solid)));
    box-shadow: 0 8px 22px -8px color-mix(in oklab, var(--wa-color-brand-60) 80%, transparent),
        inset 0 1px 0 oklch(1 0 0 / 0.15);
    /* The attachment strip's tiles (AttachmentStrip.vue): the same recipe as the bubble and the
       quote cards, the accent mixed into the solid surface, so they stand out of the tinted bubble. */
    --strip-tile-bg: color-mix(in oklab, var(--wa-color-brand-60) 20%, var(--user-card-solid));
    --strip-tile-border: color-mix(in oklab, var(--wa-color-brand-60) 45%, transparent);
    --strip-icon-color: var(--wa-color-text-normal);
    --strip-tile-accent: var(--wa-color-text-normal);
}
/* Light only: a solid lit bubble, the accent itself (a little lighter at the top) with white text: the
   only filled surface of the chat. Its other content (quotes, code, links) is not adapted yet. */
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] {
    color: #fff;
    border-color: transparent;
    background-color: transparent;
    background-image: linear-gradient(180deg, oklch(from var(--wa-color-brand-60) calc(l + 0.005) c h), oklch(from var(--wa-color-brand-60) calc(l - 0.06) c h));
    box-shadow: 0 6px 16px -8px color-mix(in oklab, var(--wa-color-brand-60) 80%, transparent),
        inset 0 1px 0 oklch(1 0 0 / 0.35);
}
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .markdown-body {
    color: #fff;
}
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .message-timestamp {
    color: oklch(1 0 0 / 0.78);
}
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .anchored-clamp-more {
    outline-color: #fff;
}
/* The attachment strip (AttachmentStrip.vue) sits in the message but outside its markdown: the
   same white-on-accent colours, read through its custom properties. Names inherit the white text;
   an openable file reads as a link (white, underlined), each tile is the frosted white of inline code,
   and its hover border and focus ring are white. */
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] {
    --strip-link-color: #fff;
    --strip-icon-color: #fff;
    --strip-tile-bg: oklch(1 0 0 / 0.2);
    --strip-tile-border: oklch(1 0 0 / 0.45);
    --strip-tile-accent: #fff;
}
/* What sits directly on the filled bubble (not in a quote, a container, a `::` line or a code
   block, which are light cards with their own colours): links, inline code, rules and tables read in white. */
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .markdown-body a:not(blockquote *, .md-container *, .md-line *, .code-tools *, pre *) {
    color: #fff;
    text-decoration: underline;
    text-underline-offset: 2px;
}
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .markdown-body code:not(blockquote *, .md-container *, .md-line *, .code-tools *, pre *) {
    background: oklch(1 0 0 / 0.2);
    color: #fff;
}
/* The leading /command chip: the same frosted white as inline code, with a thin white border, instead of
   the pale accent chip of the cards (which read as a hole in the filled bubble). */
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .markdown-body .slash-command-tag:not(blockquote *, .md-container *, .md-line *, .code-tools *, pre *) {
    background: oklch(1 0 0 / 0.2);
    border-color: oklch(1 0 0 / 0.45);
    color: #fff;
}
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .markdown-body hr:not(blockquote *, .md-container *, .md-line *, .code-tools *, pre *) {
    height: 1px;
    border: 0;
    background: oklch(1 0 0 / 0.45);
}
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .markdown-body table:not(blockquote *, .md-container *, .md-line *, .code-tools *, pre *) tr {
    background: transparent;
}
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .markdown-body table:not(blockquote *, .md-container *, .md-line *, .code-tools *, pre *) tr:nth-child(2n) {
    background: oklch(1 0 0 / 0.1);
}
html:not(.wa-dark) .session-items .session-item[data-kind="user_message"] .markdown-body table:not(blockquote *, .md-container *, .md-line *, .code-tools *, pre *) :is(th, td) {
    border-color: oklch(1 0 0 / 0.35);
}
/* More room above a user message that follows another item; the first message of the session
   needs none. */
.session-items .virtual-scroller-item + .virtual-scroller-item .session-item[data-kind="user_message"] {
    margin-top: calc(var(--card-spacing) * 2.25 - var(--main-shadow-size));
}

.session-items {
    --markdown-toolbar-offset: -2.5rem;
    /* The assistant block keeps only a right padding: its toolbars move left by half of
       it. */
    --assistant-markdown-toolbar-offset: calc(var(--markdown-toolbar-offset) - var(--card-spacing) / 2);
}
/* React to the chat's own width (center zone / dock), not the viewport. */
@container session-items-list (width < 40rem) {
    .session-items {
        --markdown-toolbar-offset: -3rem;
    }
}

.session-items .session-item[data-kind="user_message"] .text-content > .markdown-content-wrapper > .markdown-toolbar {
    right: calc(100% + var(--markdown-toolbar-offset) + 1.25rem);
    top: -1rem;
    width: 6rem;
}

.session-items .session-item[data-kind="assistant_message"] > .text-content > .markdown-content-wrapper > .markdown-toolbar {
    right: auto;
    left: calc(100% + var(--assistant-markdown-toolbar-offset));
    top: 0;
    width: 6rem;
    display: flex;
    justify-content: flex-end;
}

/* Hide the floating markdown toolbar (raw toggle + copy) when the session
   renders in debug view (the per-session override).
   !important overrides the `display: flex` set by the positioning rules above. */
.session-item.effective-debug .markdown-content-wrapper .markdown-toolbar {
    display: none !important;
}

.session-items .session-item[data-kind="content_items"] {
    .thinking-body, .compact-summary-body {
        > .markdown-content-wrapper > .markdown-toolbar {
            right: auto;
            left: calc(100% + var(--assistant-markdown-toolbar-offset));
            top: 0;
            width: 7rem;
            display: flex;
            justify-content: flex-end;
        }
    }
}

/* Codex reasoning renders as its own item kind: same placement as Thinking. */
.session-items .session-item[data-kind="reasoning"] .reasoning-body > .markdown-content-wrapper > .markdown-toolbar {
    right: auto;
    left: calc(100% + var(--assistant-markdown-toolbar-offset));
    top: 0;
    width: 7rem;
    display: flex;
    justify-content: flex-end;
}

/* Style assistant messages in parts, the whole looking like a wa-card
   But as we have many items, the first one handles the top, the last one handles the bottom, and all have left/right sides
 */
/* Row classes (utils/chatRowClasses.js) replace the former :has() tests on the rows. A class is
   repeated to keep the specificity of the :has() it replaces, so the cascade does not change. */
.session-items {
    .virtual-scroller-item:not(.chat-row--user.chat-row--user) {

        /* define our own properties */
        /* No card chrome: the assistant block sits straight on the session background
           (no border, no inner spacing but on the right; background and shadow cleared
           below). The card
           structure stays, so the per-row variables keep working (e.g. the gap above
           the working pill). */
        --assistant-card-border-width: 0;
        --assistant-card-border-radius: var(--wa-panel-border-radius);
        --assistant-card-spacing: 0;

        /* by default no radius because default style is only for "inner" (not first/last) rows */
        --assistant-card-border-top-left-radius: 0;
        --assistant-card-border-top-right-radius: 0;
        --assistant-card-border-bottom-left-radius: 0;
        --assistant-card-border-bottom-right-radius: 0;

        /* by default no top/bottom border because default style is only for "inner" (not first/last) rows */
        --assistant-card-border-top-width: 0;
        --assistant-card-border-bottom-width: 0;

        /* by default no block spacing because default style is only for "inner" (not first/last) rows */
        --assistant-card-top-spacing: 0;
        --assistant-card-bottom-spacing: 0;

        /* by default no shadow because default style is only for "inner" (not last) rows.
           A transparent layer, not `none`: the row's box-shadow is a list (shadow, edge). */
        --assistant-card-shadow: 0 0 transparent;
        /* Dark-mode top edge: only on the first row (set with the top radius below). */
        --assistant-card-edge: 0 0 transparent;

        /* To be able to apply some style differently on components for items at start/middle/end */
        --content-card-start-item: 0;
        --content-card-inner-item: 1;
        --content-card-end-item: 0;
        --content-card-not-start-item: 1;
        --content-card-not-inner-item: 0;
        --content-card-not-end-item: 1;

        & > .session-item, & > .group-toggle {

            /* common styles */
            --assistant-card-bg-color: var(--assistant-card-base-color);
            --xxxassistant-card-bg-color: oklch(from var(--assistant-card-base-color) calc(l*1.025) c h);
            --assistant-card-border-color: oklch(from var(--assistant-card-bg-color) calc(l / 1.05) c h);
            /* Transparent: the session background shows through. */
            background: transparent;
            border-color: var(--assistant-card-border-color);
            border-style: var(--wa-panel-border-style);
            /* No card shadow (a transparent layer: the row's box-shadow is a list). */
            --assistant-card-default-shadow: 0 0 transparent;

            border-radius:
                var(--assistant-card-border-top-left-radius)
                var(--assistant-card-border-top-right-radius)
                var(--assistant-card-border-bottom-right-radius)
                var(--assistant-card-border-bottom-left-radius);

            border-width:
                var(--assistant-card-border-top-width)
                var(--assistant-card-border-width)
                var(--assistant-card-border-bottom-width)
                var(--assistant-card-border-width);

            /* The right padding keeps the card's spacing. */
            padding:
                var(--assistant-card-top-spacing)
                var(--card-spacing)
                var(--assistant-card-bottom-spacing)
                var(--assistant-card-spacing);

            box-shadow: var(--assistant-card-shadow), var(--assistant-card-edge);

        }
    }
    .virtual-scroller-item.chat-row--user.chat-row--user,
    .virtual-scroller-item.chat-row--day {
        + .virtual-scroller-item:not(.chat-row--user.chat-row--user) {
            /* First non-user after a user message (or a day separator, which
               breaks the direct user→assistant adjacency) */
            .session-item.is-block-start, .group-toggle.is-block-start {
                --content-card-start-item: 1;
                --content-card-inner-item: 0;
                --content-card-not-start-item: 0;
                --content-card-not-inner-item: 1;

                --assistant-card-border-top-left-radius: var(--assistant-card-border-radius);
                --assistant-card-border-top-right-radius: var(--assistant-card-border-radius);
                --assistant-card-border-top-width: var(--assistant-card-border-width);
                --assistant-card-top-spacing: var(--assistant-card-spacing);
            }
        }
    }

    .virtual-scroller-item:not(.chat-row--user.chat-row--user) {
        /* Last non-user wih nothing after */
        &.chat-row--last,
        /* Last non-user before a user message */
        &.chat-row--next-user.chat-row--next-user.chat-row--next-user,
        /* Last non-user before a day separator (which precedes the next block) */
        &.chat-row--next-day.chat-row--next-day
        {
            .session-item.is-block-end, .group-toggle.is-block-end {
                --content-card-end-item: 1;
                --content-card-inner-item: 0;
                --content-card-not-end-item: 0;
                --content-card-not-inner-item: 1;

                --assistant-card-border-bottom-left-radius: var(--assistant-card-border-radius);
                --assistant-card-border-bottom-right-radius: var(--assistant-card-border-radius);
                --assistant-card-border-bottom-width: var(--assistant-card-border-width);
                --assistant-card-bottom-spacing: var(--assistant-card-spacing);
                --assistant-card-shadow: var(--assistant-card-default-shadow);
                /* For the shadow to appear on the last element with virtual scroller "cropping" if
                   we don't have this. */
                margin-bottom: calc(var(--depth-card-reach) + 1px);
            }
        }
    }

    .virtual-scroller-item.chat-row--user.chat-row--user {
        + .virtual-scroller-item.chat-row--day {
            .day-separator {
                margin-top: calc(-1 * (var(--card-spacing) - var(--main-shadow-size)) / 2);
            }
        }
    }
    .virtual-scroller-item.chat-row--day {
        &.chat-row--next-user.chat-row--next-user.chat-row--next-user {
            .day-separator {
                margin-bottom: calc(-1 * (var(--card-spacing) - var(--main-shadow-size)) / 2);
            }
        }
    }

}

.session-items .session-item > *:nth-child(n + 2):not(:last-child) {    /* 1 is json toggle and its tooltip */
    margin-bottom: var(--wa-space-s);
}
/* Assistant side: half the gap above the block's timestamp. */
.session-items .session-item:not([data-kind="user_message"]) > *:nth-child(n + 2):has(+ .message-timestamp) {
    margin-bottom: calc(var(--wa-space-s) / 2);
}

/* Reserve space for both borders, card padding (the footer sinks into half the
   bottom padding), and the footer line with its gap. The text floor wins. */
.session-items .session-item .user-message-body {
    --clamp-content-limit: calc(var(--anchored-clamp-budget) - 2 * var(--user-card-border-width) - 1.5 * var(--card-spacing) - 1lh - var(--anchored-clamp-gap));
}
.session-items .session-item .anchored-clamp {
    max-height: max(var(--clamp-content-limit), var(--anchored-clamp-floor, 1lh));
}
/* Resolve the same CSS limit while expanded. Keep the probe out of the body's
   scrollable overflow so it cannot make a short message look long. */
.session-items .session-item .user-message-body.is-clamp-expanded::before {
    content: "";
    position: absolute;
    bottom: 100%;
    width: 0;
    height: max(0px, var(--clamp-content-limit));
    visibility: hidden;
    pointer-events: none;
}
/* The message renderer is a fragment. Restore spacing between its parts. */
.session-items .session-item .user-message-body > *:not(:last-child) {
    margin-bottom: var(--wa-space-s);
}
.session-items .session-item .user-message-body:empty {
    display: none;
}
/* Clip and fade only when the clamp cuts the message: a short message keeps its markdown
   toolbar, which sits outside the bubble. `clip`, not `hidden`: the box is not a scroll
   container, so focus or find-in-page cannot scroll it to a middle slice. Its scrollHeight
   still reports the overflow, which drives isOverflowing. Remove any sliver below the
   last full line from the visible area and close the gap above the footer. */
.session-items .session-item .anchored-clamp.is-overflowing {
    overflow: clip;
    --anchored-clamp-cut: var(--anchored-clamp-fade-end, 100%);
    clip-path: inset(0 0 calc(100% - var(--anchored-clamp-cut)) 0);
    mask-image: linear-gradient(
        to bottom,
        #000 max(var(--anchored-clamp-fade-start, calc(100% - 1lh)), var(--anchored-clamp-floor, 0px)),
        transparent var(--anchored-clamp-cut)
    );
}
.session-items .session-item > .anchored-clamp.is-overflowing {
    margin-bottom: calc(var(--anchored-clamp-gap) - var(--anchored-clamp-trailing-space, 0px));
}
.session-items .session-item > .user-message-body.is-clamp-expanded.has-clamp-toggle {
    margin-bottom: var(--anchored-clamp-gap);
}
/* The clamped message's footer line: "Show more" on the left edge of the text, the time on the
   right (MessageTimestamp), on one baseline. The line takes over the time's sink into the card's
   bottom padding (see MessageTimestamp), so both sit where the time alone sits. */
.session-items .session-item .anchored-clamp-footer {
    display: flex;
    align-items: baseline;
    gap: var(--wa-space-s);
    margin-bottom: calc(-1 * var(--card-spacing) / 2 * var(--content-card-end-item, 1));
}
.session-items .session-item .anchored-clamp-footer .message-timestamp {
    margin-bottom: 0;
}
.session-items .session-item .anchored-clamp-more {
    position: relative;
    appearance: none;
    padding: 0;
    /* A taller tap target, without moving the line. */
    padding-block: 0.375rem;
    margin-block: -0.375rem;
    border: 0;
    background: none;
    font: inherit;
    color: var(--markdown-text-color, inherit);
    margin-inline-end: 1.25em;
    cursor: pointer;
}
.session-items .session-item .anchored-clamp-more wa-icon {
    position: absolute;
    inset-inline-start: calc(100% + 0.35em);
    inset-block-start: 50%;
    transform: translateY(-50%);
    font-size: 0.8em;
}
.session-items .session-item .anchored-clamp-more:hover {
    text-decoration: underline;
}
.session-items .session-item .anchored-clamp-more:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}

/* Handle many wa-details one after the other */
wa-details {
    &:has(+wa-details) {
        padding-bottom: 0;
        &::part(base) {
            border-bottom-left-radius: 0;
            border-bottom-right-radius: 0;
            border-bottom-width: 0;
        }
    }
    & + wa-details {
        padding-top: 0;
        &::part(base) {
            border-top-left-radius: 0;
            border-top-right-radius: 0;
        }
    }
}
/* A tool card joined to the next one casts no shadow: only the last card of a run does.
   Needs .item-details to beat `wa-details.item-details::part(base)` below (0,1,3 > 0,1,2). */
wa-details.item-details:has(+ wa-details)::part(base) {
    box-shadow: 0 0 transparent;
}
/* Same but in different items */
.session-items {
    .virtual-scroller-item:has(wa-details.item-details:last-child) {
        &:has(
            + .virtual-scroller-item wa-details.item-details:nth-child(2)  /* 1 is json toggle and its tooltip */
        ),
        &:not(:has(+ .virtual-scroller-item)):not(:has(.session-item.is-block-end)) {
            wa-details.item-details:last-child {
                padding-bottom: 0;
                &::part(base) {
                    border-bottom-left-radius: 0;
                    border-bottom-right-radius: 0;
                    border-bottom-width: 0;
                    box-shadow: 0 0 transparent;
                }
            }
        }
        & + .virtual-scroller-item
        wa-details.item-details:nth-child(2) {  /* 1 is json toggle and its tooltip */
            padding-top: 0;
            &::part(base) {
                border-top-left-radius: 0;
                border-top-right-radius: 0;
            }
        }
    }
    .virtual-scroller-spacer-before + .virtual-scroller-item > .session-item:not(.is-block-start) > wa-details.item-details:nth-child(2) {
        padding-top: var(--spacing-top);
    }

}

/* Common style for wa-detail and wa-detail.items-details */
wa-details {
    /* Fall back to --wa-space-m when --card-spacing is undefined (e.g. a
       wa-details outside a session card, like the hybrid dialog): without the
       fallback, var(--card-spacing) resolves to nothing, the whole min() is
       invalid, and --spacing collapses to 0 — leaving the details with no
       padding. */
    --spacing: min(var(--card-spacing, var(--wa-space-m)), var(--wa-space-m));
}

wa-details.item-details {
    font-size: var(--wa-font-size-s);
    --spacing-top: calc(var(--content-card-not-start-item, 1) * var(--spacing));
    --spacing-bottom: calc(var(--content-card-not-end-item, 1) * var(--spacing));
    padding-top: var(--spacing-top);
    padding-bottom: var(--spacing-bottom);
    /* Downward only, like chat cards: the next card of a joined run touches its top edge.
       No dark top edge (it would draw a seam at each join). */
    &::part(base) {
        box-shadow: var(--depth-card);
    }
    --header-padding: 6px;

    &::part(content) {
        padding-top: 0;
    }

    &[disabled]::part(header) {
        cursor: default;
    }

    &::part(header) {
        -webkit-user-select: text;
        user-select: text;
    }
    /* `.item-details--summary-button`: the summary's right block holds a button (set by
       ToolUseContent.vue, hasSummaryButton). */
    &.item-details--summary-button {
        &::part(header) {
            padding-block: var(--header-padding);
            padding-right: var(--header-padding);
        }
    }

    .items-details-summary {
        display: flex;
        min-width: 0; /* Allow shrinking as flex item in wa-details shadow DOM header */
        align-items: center;
        column-gap: var(--wa-space-m);
        width: 100%;

        wa-button {
            margin-left: auto; /* Stay right-aligned when wrapped */
        }
        wa-spinner {
            font-size: 1.2em;
        }
    }
    .items-details-summary-left {
        display: inline-flex;
        align-items: center;
        flex-wrap: wrap;
        gap: var(--wa-space-xs);
        max-width: 100%; /* Constrain to parent width so text can wrap */
        /* Without this, `min-width: auto` floors the block at its min-content
           width — and a `nowrap` summary (DescriptionSummary's `truncate`
           mode) contributes its FULL text width there, whatever its own
           `overflow: hidden` / `min-width: 0`. Clamped by `max-width: 100%`,
           that floor becomes the whole row, leaving nothing for the right
           block: the spinner then renders outside the card while the text
           still ellipsises, hiding the cause. */
        min-width: 0;
    }
    /* Compact right-hand indicators (running spinner, diff stats, error icon)
       must share the summary's first line. With the default `flex-basis: auto`
       the left block's hypothetical size fills the whole row, so the narrow
       container's `flex-wrap: wrap` (see the container query below) breaks the
       line and drops them underneath. A zero basis keeps the line unbroken and
       lets the left block take whatever is left. Rows whose right block holds a
       button keep the historical wrapping — the `row-gap` rule below styles it. */
    &:not(.item-details--summary-button) {
        .items-details-summary-left {
            flex: 1 1 0;
        }
    }
    &.item-details--summary-button {
        .items-details-summary {
            row-gap: var(--wa-space-s);
        }
        .items-details-summary-left {
            margin-block: calc(var(--spacing) - 2 * var(--header-padding));
        }
    }

    .items-details-summary-right {
        margin-left: auto;
        display: flex;
        align-items: center;
        column-gap: var(--wa-space-xs);
        flex-shrink: 0; /* Indicators and buttons keep their place; the left block shrinks */

        & > :not(wa-button, wa-icon, wa-spinner):last-child {
            margin-right: var(--spacing);
        }
    }

    .items-details-summary-name {
        color: var(--wa-color-text-normal);
    }
    .items-details-summary-separator {
        color: var(--wa-color-text-quiet);
    }
    .items-details-summary-description {
        color: var(--wa-color-text-normal);
        font-weight: normal;
        overflow-wrap: anywhere; /* Break long strings that have no spaces */
    }
}

/* checked "toggles" (usually) before wa-details must have some removed space to keep spacing harmonious */
/* The :not() never excludes anything: it keeps the specificity (0,5,0) of the former
   `:not(:has(+ .session-item > .json-view:first-child))`, which never matched either (SessionItem's
   JSON view is always its second child, after the toggles' div). */
.group-toggle[aria-expanded="true"]:not(.session-item.json-view:first-child) {
    margin-bottom: calc(var(--card-spacing) * -1/4);
    z-index: 1;
}

/* Two successive "markdown" blocks should have a space between them to improve readability */
.session-items {
    .virtual-scroller-item:has( > .session-item[data-kind="assistant_message"] > .text-content:last-child)
    + .virtual-scroller-item > .session-item[data-kind="assistant_message"] > .text-content:nth-child(2) {
        padding-top: var(--wa-space-xl);
    }
    /* The working pill after a text block: same gap, as the card's own top padding (a pill
       margin would collapse out of the card). */
    .virtual-scroller-item:has( > .session-item[data-kind="assistant_message"] > .text-content:last-child)
    + .virtual-scroller-item > .session-item[data-kind="assistant_message"]:has(> .working-assistant-message:nth-child(2)) {
        --assistant-card-top-spacing: var(--wa-space-xl);
    }
    /* The USER_TURN background-work status line, or a live placeholder while
       the agent works (see markLiveTimestampAnchor), under a timestamped
       message: the time keeps its own line (see MessageTimestamp), the next
       row starts below it. The same for the footer line of a clamped message. */
    .virtual-scroller-item:has( > .session-item > :is(.message-timestamp, .anchored-clamp-footer):last-child)
    + .virtual-scroller-item > .session-item:is(
        [data-synthetic-kind="background-work-status"],
        [data-synthetic-kind="starting-assistant-message"],
        [data-synthetic-kind="working-assistant-message"],
        [data-synthetic-kind="streaming-block"]
    ) > .text-content:nth-child(2) {
        padding-top: var(--wa-space-s);
    }
}

/* Responsive styles for narrow containers */
@container session-items-list (width <= 50rem) {
    .session-items {
        --max-card-width: 95%;
    }
}
@container session-items-list (width <= 40rem) {
    .session-items {
        --card-spacing: var(--wa-space-m) !important;
    }
}
@container session-items-list (width <= 25rem) {
    .session-items {
        --card-spacing: var(--wa-space-s) !important;
    }
}
@container session-items-list (width <= 25rem) {
    .items-details-summary {
        flex-wrap: wrap;
    }
}

.session-item {
    .jhv-pre, .jhv-markdown .markdown-body {
        max-height: 20rem;
    }
}

</style>
