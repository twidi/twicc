<script setup>
/**
 * CopyPreviewTree - what the copy of a projectless session folder would do.
 *
 * Shows the entries of a `copy_preview` answer as an expandable tree, with the
 * look of the Files tab tree. A conflicting file has an "Overwrite" checkbox;
 * an excluded entry is dimmed with its reason.
 *
 * A preview can list thousands of excluded entries (a dependency tree). The tree
 * is built once per answer and rendered as one flat list of plain rows: only the
 * rows of open directories exist. Directories start closed, except the path to
 * each conflict when there are few conflicts.
 *
 * Props:
 *   entries: `[{ path, kind, status, reason }]` of the answer
 *   overwrite: paths of the conflicts to overwrite
 *   newCount, truncated: the total of new files, and whether some are not listed
 *
 * Events:
 *   toggle(path), select-all(), deselect-all()
 */
import { computed, shallowRef, watch } from 'vue'
import { ancestorPaths, buildCopyTree, conflictPaths, visibleCopyRows } from '../../utils/copyPreviewTree.js'
import { getFileIconId, getFolderIconId, getIconUrl } from '../../utils/fileIcons'

// Above this number of conflicts, opening the path to each one would render too many rows.
const OPEN_CONFLICTS_LIMIT = 200

const props = defineProps({
    entries: { type: Array, default: () => [] },
    overwrite: { type: Array, default: () => [] },
    newCount: { type: Number, default: 0 },
    truncated: { type: Boolean, default: false },
})
const emit = defineEmits(['toggle', 'select-all', 'deselect-all'])

const reasonKeys = {
    symlink: 'session.move.copy.excluded.symlink',
    vcs: 'session.move.copy.excluded.vcs',
    type_clash: 'session.move.copy.excluded.type_clash',
}

const roots = computed(() => buildCopyTree(props.entries))
const conflicts = computed(() => conflictPaths(props.entries))
const open = shallowRef(new Set())
watch(() => props.entries, () => {
    open.value = conflicts.value.length <= OPEN_CONFLICTS_LIMIT ? ancestorPaths(conflicts.value) : new Set()
}, { immediate: true })
const rows = computed(() => visibleCopyRows(roots.value, open.value))
const overwriteSet = computed(() => new Set(props.overwrite))
const notListed = computed(() => props.truncated
    ? Math.max(props.newCount - props.entries.reduce((count, entry) => count + (entry.status === 'new' && entry.kind === 'file' ? 1 : 0), 0), 0)
    : 0)

function toggleDirectory(path) {
    const next = new Set(open.value)
    if (!next.delete(path)) next.add(path)
    open.value = next
}

function iconUrl(node) {
    return getIconUrl(node.kind === 'directory' ? getFolderIconId(node.name, open.value.has(node.path)) : getFileIconId(node.name))
}
</script>

<template>
    <div class="copy-preview">
        <div v-if="conflicts.length" class="copy-conflicts">
            <span>{{ $t('session.move.copy.conflicts', { count: conflicts.length }, conflicts.length) }}</span>
            <!-- One group: the two buttons wrap together, never one per line. -->
            <span class="copy-conflicts-actions">
                <wa-button size="small" appearance="plain" type="button" @click="emit('select-all')">
                    {{ $t('session.move.copy.selectAll') }}
                </wa-button>
                <wa-button size="small" appearance="plain" type="button" @click="emit('deselect-all')">
                    {{ $t('session.move.copy.deselectAll') }}
                </wa-button>
            </span>
        </div>
        <div v-if="rows.length" class="copy-tree" role="tree" :aria-label="$t('session.move.copy.tree')">
            <div
                v-for="{ node, depth } in rows" :key="node.path"
                class="node-label"
                :class="[
                    node.kind === 'directory' ? 'is-directory' : 'is-file',
                    { 'is-excluded': node.status === 'excluded', 'is-conflict': node.status === 'conflict' },
                ]"
                :style="{ '--level': depth }"
                role="treeitem"
                :aria-expanded="node.children ? open.has(node.path) : undefined"
            >
                <button
                    v-if="node.children" type="button" class="node-toggle"
                    @click="toggleDirectory(node.path)"
                >
                    <img :src="iconUrl(node)" alt="" class="node-icon" loading="lazy" width="16" height="16" />
                    <span class="node-name">{{ node.name }}</span>
                </button>
                <template v-else>
                    <img :src="iconUrl(node)" alt="" class="node-icon" loading="lazy" width="16" height="16" />
                    <span class="node-name">{{ node.name }}</span>
                </template>
                <span v-if="node.status === 'excluded'" class="node-meta">
                    {{ reasonKeys[node.reason] ? $t(reasonKeys[node.reason]) : '' }}
                </span>
                <wa-checkbox
                    v-else-if="node.status === 'conflict'" class="node-meta" size="small"
                    :checked="overwriteSet.has(node.path)"
                    @change.stop="emit('toggle', node.path)"
                >{{ $t('session.move.copy.overwrite') }}</wa-checkbox>
            </div>
        </div>
        <p v-else-if="!truncated" class="copy-note">{{ $t('session.move.copy.empty') }}</p>
        <p v-if="truncated" class="copy-note">
            {{ $t('session.move.copy.truncated', { count: notListed }, notListed) }}
        </p>
    </div>
</template>

<style scoped>
.copy-preview {
    display: grid;
    gap: var(--wa-space-xs);
}

.copy-conflicts {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--wa-space-2xs) var(--wa-space-s);
    font-size: var(--wa-font-size-s);
}

.copy-conflicts-actions {
    display: inline-flex;
    gap: var(--wa-space-2xs);
    white-space: nowrap;
}

.copy-tree {
    max-height: 300px;
    overflow: auto;
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-m);
    user-select: none;
    font-size: var(--wa-font-size-m);
    display: flex;
    flex-direction: column;
    align-items: stretch;
}

/* Row look copied from FileTree.vue. */
.node-label {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    padding: var(--wa-space-3xs) var(--wa-space-xs) var(--wa-space-3xs) calc(var(--level) * var(--wa-space-m) + var(--wa-space-2xs));
    line-height: 1.6;
    cursor: default;
    white-space: nowrap;
    width: fit-content;
    min-width: 100%;
    position: relative;
    --node-bg-color: var(--row-bg, var(--wa-color-surface-default));
    background-color: var(--node-bg-color);
}

.node-label:hover {
    --node-bg-color: var(--row-hover-bg, var(--wa-color-surface-raised));
}

.node-label.is-directory {
    color: var(--wa-color-text-normal);
    font-weight: 500;
}

.node-label.is-file {
    color: var(--wa-color-text-quiet);
}

.node-label.is-excluded .node-icon,
.node-label.is-excluded .node-name {
    opacity: 0.5;
}

.node-label.is-excluded .node-name {
    text-decoration: line-through;
}

.node-label.is-conflict .node-name {
    color: var(--wa-color-warning-on-quiet);
}

.node-toggle {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    border: 0;
    padding: 0;
    margin: 0;
    background: none;
    box-shadow: none;
    height: auto;
    color: inherit;
    font: inherit;
    cursor: pointer;
}

.node-toggle:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: 1px;
}

.node-icon {
    flex-shrink: 0;
    width: var(--wa-space-m);
    height: var(--wa-space-m);
}

/* Pinned to the right like the size and git badges of the Files tab. */
.node-meta {
    position: sticky;
    right: 0;
    flex-shrink: 0;
    margin-left: auto;
    padding-inline: var(--wa-space-m) var(--wa-space-2xs);
    background-color: var(--node-bg-color);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-s);
    font-weight: normal;
}

.copy-note {
    margin: 0;
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-s);
}
</style>
