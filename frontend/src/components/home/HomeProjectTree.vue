<script setup>
// HomeProjectTree.vue - The unnamed projects of the home's projects module, as
// a tree of their folders: one card per top-level folder (see
// buildProjectGroups), flowing in columns when the module is wide.
//
// A folder opens and closes. Its default: open when one of its projects was
// active in the last 4 weeks, has a live session or an unread one; else closed.
// The user's choices win and stay on the device (per path). "Expand all" and
// "Collapse all" set every folder.
import { computed, provide } from 'vue'
import { useDataStore } from '../../stores/data'
import { useHomeDirectory } from '../../composables/useHomeDirectory'
import { HOME_PROJECT_TREE_KEY, useHomeProjectTreeOpenState } from '../../composables/useHomeProjectTreeOpenState'
import { buildProjectGroups } from '../../utils/projectTree'
import HomeProjectTreeGroup from './HomeProjectTreeGroup.vue'

const props = defineProps({
    // Projects to show, each with a `directory`.
    projects: { type: Array, required: true },
    // Title above the tree (none when it is the only list of the module).
    title: { type: String, default: null },
})

const emit = defineEmits(['select', 'menu-select'])

const RECENT_SECONDS = 4 * 7 * 24 * 3600

const store = useDataStore()
const homeDirectory = useHomeDirectory()
const openState = useHomeProjectTreeOpenState()

const groups = computed(() => buildProjectGroups(props.projects, homeDirectory.value))

// Every path that opens: the groups and the nodes with children.
const togglablePaths = computed(() => {
    const paths = []
    const walk = (node) => {
        if (!node.children.length) return
        paths.push(node.path)
        node.children.forEach(walk)
    }
    groups.value.forEach(walk)
    return paths
})

function isDefaultOpen(projectIds) {
    const since = Date.now() / 1000 - RECENT_SECONDS
    if (projectIds.some(id => store.getProjectActivity(id) >= since)) return true
    // As the state indicators: a project's worktrees count with it.
    const scope = new Set(projectIds.flatMap(id => store.getProjectIndicatorScopeIds(id)))
    const summary = store.getProjectActivitySummary(scope)
    return summary.processCount > 0 || summary.pendingRequestCount > 0 || summary.unreadCount > 0
}

function isOpen(path, projectIds) {
    const stored = openState.value[path]
    return typeof stored === 'boolean' ? stored : isDefaultOpen(projectIds)
}

function toggle(path, open) {
    openState.value = { ...openState.value, [path]: !open }
}

// Also drops the choices of paths that are gone.
function setAll(open) {
    openState.value = Object.fromEntries(togglablePaths.value.map(path => [path, open]))
}

provide(HOME_PROJECT_TREE_KEY, {
    isOpen,
    toggle,
    select: (project) => emit('select', project),
    menuSelect: (event, project) => emit('menu-select', event, project),
})
</script>

<template>
    <div class="home-project-tree">
        <div v-if="title || togglablePaths.length" class="home-project-tree-header">
            <span v-if="title" class="home-project-tree-title">{{ title }}</span>
            <span v-if="togglablePaths.length" class="home-project-tree-tools">
                <wa-button variant="neutral" appearance="plain" size="small" @click="setAll(true)">
                    <wa-icon slot="start" name="angles-down"></wa-icon>
                    {{ $t('project.tree.expandAll') }}
                </wa-button>
                <wa-button variant="neutral" appearance="plain" size="small" @click="setAll(false)">
                    <wa-icon slot="start" name="angles-up"></wa-icon>
                    {{ $t('project.tree.collapseAll') }}
                </wa-button>
            </span>
        </div>
        <div class="home-project-groups">
            <HomeProjectTreeGroup v-for="group in groups" :key="group.path" :group="group" />
        </div>
    </div>
</template>

<style scoped>
/* In a narrow module the buttons go below the title, on the right. */
.home-project-tree-header {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-2xs) var(--wa-space-s);
    min-height: 1lh;
    margin-bottom: var(--wa-space-xs);
}

.home-project-tree-title {
    white-space: nowrap;
    font-size: var(--wa-font-size-s);
    font-weight: 600;
    color: var(--wa-color-text-quiet);
}

/* The buttons on the right; their own padding is drawn into the margins. */
.home-project-tree-tools {
    display: inline-flex;
    align-items: center;
    margin-left: auto;
    margin-block: calc(-1 * var(--wa-space-2xs));
    margin-right: calc(-1 * var(--wa-space-xs));

    wa-button {
        font-size: var(--wa-font-size-xs);
    }

    wa-button::part(base) {
        padding-inline: var(--wa-space-xs);
        color: var(--wa-color-text-quiet);
    }
}

/* One card per group; in a wide module the cards flow in columns. */
.home-project-groups {
    columns: 19rem;
    column-gap: var(--wa-space-s);
}
</style>
