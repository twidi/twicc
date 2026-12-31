<script setup>
import { computed } from 'vue'
import { createInlineTextContext } from '../../../../../inline-artifacts/rendering.js'
import { useDataStore } from '../../../../../stores/data'
import { useCodeCommentsStore } from '../../../../../stores/codeComments'
import { DISPLAY_MODE } from '../../../../../constants'
import { isNativeStripMedia, nativeMediaStripItems } from '../../../../../utils/attachmentStrip'
import { getInternalCollapsibleGroups, getPrefixSuffixBoundaries, isVisibleItem } from '../../../../../utils/contentVisibility'
import ToolCount from '../../ToolCount.vue'
import GroupToggle from '../../GroupToggle.vue'
import TextContent from '../TextContent.vue'
import AttachmentStrip from '../../../../media/AttachmentStrip.vue'
import ToolUseContent from '../ToolUseContent.vue'
import ThinkingContent from './ThinkingContent.vue'
import UnknownEntry from '../UnknownEntry.vue'

const store = useDataStore()
const codeCommentsStore = useCodeCommentsStore()

// Check if we're in simplified mode (only mode with collapsible groups).
// Uses the session's effective mode so a per-session debug override wins.
const isSimplifiedMode = computed(() => store.getEffectiveDisplayMode(props.sessionId) === DISPLAY_MODE.SIMPLIFIED)

const props = defineProps({
    inlineContext: { type: Object, default: null },
    items: {
        type: Array,
        required: true
    },
    role: {
        type: String,
        required: true,
        validator: (value) => ['user', 'assistant', 'items'].includes(value)
    },
    // Context for store lookups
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
    // The whole SessionItem is already behind a session-level GroupToggle.
    // Once that group is expanded, render its content without another nested
    // toggle. Internal groups remain available for ALWAYS messages.
    externallyGrouped: {
        type: Boolean,
        default: false
    },
    timestamp: {
        type: String,
        default: null
    },
    // Props for external groups (connected prefix/suffix)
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
    // Indices of entries rendered elsewhere: the native media blocks an
    // attachment strip already shows (they are not repeated in this list's
    // own strip), and blank text of an attachments-only message.
    hiddenIndices: {
        type: Array,
        default: () => []
    }
})

const textContexts = computed(() => props.items.map((item, textBlockIndex) =>
    props.role === 'assistant' && item.type === 'text'
        ? createInlineTextContext(props.inlineContext, [{ textBlockIndex: item.sharedTextIndex ?? textBlockIndex, text: item.text }]) : null))

const emit = defineEmits(['toggle-suffix'])

/**
 * Build the ``extra`` prop forwarded to ``ToolUseContent`` for tool_use
 * blocks. Surfaces the backend-spliced task payload so the Claude Code
 * tool helpers can render the Task* summary / detail without an extra
 * round-trip:
 *   - ``twiccTaskData`` / ``twiccTasksTotal`` — single task lookup for
 *     ``TaskCreate`` / ``TaskUpdate`` / ``TaskGet``;
 *   - ``twiccTasksData`` — full task list snapshot, attached to
 *     ``TaskList`` as well as to the by-id tools (frozen at the moment
 *     of the call so historical statuses are preserved across recompute).
 * Returns ``null`` when nothing is attached, keeping the prop shape clean
 * for tools that don't need it.
 */
function getToolExtra(item) {
    const taskData = item?.twiccTaskData
    const tasksTotal = item?.twiccTasksTotal
    const tasksData = item?.twiccTasksData
    if (taskData == null && tasksTotal == null && tasksData == null) return null
    return {
        twiccTaskData: taskData ?? null,
        twiccTasksTotal: tasksTotal ?? null,
        twiccTasksData: tasksData ?? null,
    }
}

// Get expanded internal groups from store
const expandedInternalGroups = computed(() => {
    const groups = store.getInternalExpandedGroups(props.sessionId, props.lineNum)
    return new Set(groups)
})

function internalExpanded(startIndex) {
    return props.eventInternalControls?.[startIndex]?.expanded ?? expandedInternalGroups.value.has(startIndex)
}

// Compute connected prefix/suffix boundaries
const prefixSuffixBoundaries = computed(() => {
    return getPrefixSuffixBoundaries(props.items, props.groupHead, props.groupTail)
})

// Compute internal collapsible groups (reuses boundaries from above)
const internalGroups = computed(() => {
    return getInternalCollapsibleGroups(props.items, prefixSuffixBoundaries.value)
})

// Compute visibility for each item
const visibleItems = computed(() => {
    const result = []

    // In non-simplified modes, show everything without toggles
    if (!isSimplifiedMode.value || props.role === 'items' || props.externallyGrouped || store.toolsHidden) {
        for (let itemIndex = 0; itemIndex < props.items.length; itemIndex++) {
            result.push({ index: itemIndex, item: props.items[itemIndex], show: true })
        }
        return result
    }

    // Simplified mode: apply group visibility logic
    const { prefixEndIndex, suffixStartIndex } = prefixSuffixBoundaries.value
    const groups = internalGroups.value

    // Track current internal group as we iterate
    let groupIndex = 0
    let currentGroup = groups[groupIndex] || null

    for (let itemIndex = 0; itemIndex < props.items.length; itemIndex++) {
        const item = props.items[itemIndex]

        // Visible content types are always shown, no toggle logic needed
        if (isVisibleItem(item)) {
            result.push({ index: itemIndex, item, show: true })
            continue
        }

        // Non-visible item: determine visibility and toggle
        let show = false
        let showToggleBefore = false
        let toggleType = null
        let groupStartIndex = null
        let groupSize = 0

        // Check if part of connected prefix (external group ending here)
        if (prefixEndIndex != null && itemIndex <= prefixEndIndex) {
            show = props.prefixExpanded
            // No toggle for prefix - it's managed at session level by the group_head item
        }
        // Check if part of connected suffix (external group starting here)
        else if (suffixStartIndex != null && itemIndex >= suffixStartIndex) {
            show = props.suffixExpanded
            // Show toggle BEFORE first suffix element (collapsed or expanded)
            if (itemIndex === suffixStartIndex) {
                showToggleBefore = true
                toggleType = 'suffix'
                groupSize = props.items.length - suffixStartIndex
            }
        }
        // Otherwise check internal groups
        else if (currentGroup) {
            // Advance to next group if we've passed the current one
            while (currentGroup && itemIndex > currentGroup.endIndex) {
                groupIndex++
                currentGroup = groups[groupIndex] || null
            }

            // Check if we're in the current group
            if (currentGroup && itemIndex >= currentGroup.startIndex && itemIndex <= currentGroup.endIndex) {
                const isExpanded = internalExpanded(currentGroup.startIndex)
                show = isExpanded
                groupStartIndex = currentGroup.startIndex
                // Show toggle BEFORE the first element of the group (collapsed or expanded)
                if (itemIndex === currentGroup.startIndex) {
                    showToggleBefore = true
                    toggleType = 'internal'
                    groupSize = currentGroup.endIndex - currentGroup.startIndex + 1
                }
            }
        }

        // Determine if toggle should show expanded state
        let toggleExpanded = false
        if (toggleType === 'suffix') {
            toggleExpanded = props.suffixExpanded
        } else if (toggleType === 'internal' && groupStartIndex != null) {
            toggleExpanded = internalExpanded(groupStartIndex)
        }

        result.push({
            index: itemIndex,
            item,
            show,
            showToggleBefore,
            groupStartIndex,
            groupSize,
            toggleType,
            toggleExpanded
        })
    }

    return result
})

// =============================================================================
// Attachments: collect every image and document entry into a single strip
// =============================================================================

// The image and document entries not shown by the message's manifest strip (a
// message without manifest, or more native media than its inline entries),
// each with its index in the content array.
const hiddenIndexSet = computed(() => new Set(props.hiddenIndices))

const allMediaEntries = computed(() => {
    return props.items
        .map((item, index) => ({ item, index }))
        .filter(({ item, index }) => isNativeStripMedia(item) && !hiddenIndexSet.value.has(index))
})

// Their attachment strip items, in content order: image thumbnails (preview)
// and PDF / text tiles; names from the document title, else the default name
// of their position; no artifact link.
const mediaStripItems = computed(() => nativeMediaStripItems(allMediaEntries.value.map(({ item }) => item)))

// Index of the first image or document in the items array (the strip renders at this position)
const firstMediaIndex = computed(() => {
    return allMediaEntries.value.length > 0 ? allMediaEntries.value[0].index : -1
})

function toggleInternalGroup(startIndex) {
    const control = props.eventInternalControls?.[startIndex]
    if (control) store.toggleEventSegment(props.sessionId, control.segmentKey)
    else store.toggleInternalExpandedGroup(props.sessionId, props.lineNum, startIndex)
}

/** Count only comments owned by the displayed control. */
function controlCommentsCount(entry) {
    const rootSessionId = props.parentSessionId || props.sessionId
    if (codeCommentsStore.countBySession(props.projectId, rootSessionId) === 0) return 0
    if (codeCommentsStore.countBySource(props.projectId, rootSessionId, 'tool') === 0) return 0
    const subagentId = props.parentSessionId ? props.sessionId : ''
    const comments = codeCommentsStore.getCommentsBySession(props.projectId, rootSessionId)
        .filter(c => c.source === 'tool' && c.toolLineNum != null && c.subagentSessionId === subagentId)
    const range = entry.toggleType === 'suffix' ? props.suffixSegmentRange
        : props.eventInternalControls?.[entry.groupStartIndex]?.range
    const head = range?.head ?? props.lineNum
    const tail = range?.tail ?? (entry.toggleType === 'suffix' ? props.groupTail ?? props.lineNum : props.lineNum)
    return comments.filter(c => c.toolLineNum >= head && c.toolLineNum <= tail).length
}
</script>

<template>
    <template v-for="entry in visibleItems" :key="entry.index">
        <!-- Toggle BEFORE the first element of a group -->
        <GroupToggle
            v-if="entry.showToggleBefore && entry.toggleType === 'internal'"
            :expanded="entry.toggleExpanded"
            :item-count="entry.groupSize"
            :comments-count="controlCommentsCount(entry)"
            @toggle="toggleInternalGroup(entry.groupStartIndex)"
        />
        <!-- Toggle for suffix (emits to parent for session-level handling) -->
        <GroupToggle
            v-else-if="entry.showToggleBefore && entry.toggleType === 'suffix'"
            :expanded="entry.toggleExpanded"
            :item-count="entry.groupSize"
            :comments-count="controlCommentsCount(entry)"
            @toggle="emit('toggle-suffix')"
        />

        <!-- Content element -->
        <template v-if="entry.show && !hiddenIndexSet.has(entry.index)">
            <TextContent
                v-if="entry.item.type === 'text'"
                :text="entry.item.text"
                :inline-context="textContexts[entry.index]"
                :role="role"
            />
            <ToolCount v-else-if="store.toolsHidden && entry.item.type === 'shared_count'" :count="entry.item.count" />
            <!-- First image or document: render every one of them as one attachment strip -->
            <AttachmentStrip
                v-else-if="entry.index === firstMediaIndex"
                :items="mediaStripItems"
            />
            <!-- Subsequent images and documents: already rendered in the strip above, skip -->
            <template v-else-if="isNativeStripMedia(entry.item)">
            </template>
            <ToolUseContent
                v-else-if="entry.item.type === 'tool_use'"
                :name="entry.item.name"
                :input="entry.item.input"
                :tool-id="entry.item.id"
                :project-id="projectId"
                :session-id="sessionId"
                :parent-session-id="parentSessionId"
                :line-num="lineNum"
                :timestamp="timestamp"
                :extra="getToolExtra(entry.item)"
            />
            <ThinkingContent
                v-else-if="entry.item.type === 'thinking'"
                :thinking="entry.item.thinking"
                :session-id="sessionId"
                :detail-key="`line:${lineNum}:${entry.index}`"
                :streaming="entry.item.streaming || false"
            />
            <UnknownEntry
                v-else
                :type="entry.item.type"
                :data="entry.item"
                :session-id="sessionId"
                :detail-key="`line:${lineNum}:${entry.index}`"
            />
        </template>
    </template>
</template>
