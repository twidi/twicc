<script setup>
/**
 * ProjectSelectOptions — Renders wa-option elements for a list of projects,
 * split into named projects (with ProjectBadge) and unnamed projects
 * (as a flattened directory tree with folder separators).
 *
 * Designed to be placed inside a <wa-select> parent. Each consumer provides
 * its own wa-select wrapper and any extra options (e.g. "All Projects").
 *
 * A wa-divider is rendered between the named and unnamed sections when both
 * are present. The consumer is responsible for any leading divider.
 *
 * With `includeProjectless`, the projectless project is the first option,
 * followed by a divider when other options come after it.
 */

import { computed } from 'vue'
import { useDataStore } from '../../stores/data'
import { PROJECTLESS_PROJECT_ID } from '../../constants'
import { PROJECTLESS_ICON_SRC } from '../../utils/projectlessIcon'
import { splitProjectsByPriority } from '../../utils/projectSort'
import { flatProjectGroups } from '../../utils/projectTree'
import { useHomeDirectory } from '../../composables/useHomeDirectory'
import ProjectBadge from './ProjectBadge.vue'
import ProjectMark from './ProjectMark.vue'
import WorktreeSelectOptions from './WorktreeSelectOptions.vue'
import AggregatedProcessIndicator from '../ui/AggregatedProcessIndicator.vue'
import CodeCommentsIndicator from '../ui/CodeCommentsIndicator.vue'

const props = defineProps({
    /** Array of project objects to display as options */
    projects: {
        type: Array,
        required: true,
    },
    /** Whether to show the process indicator (running/waiting) next to each project */
    showProcessIndicator: {
        type: Boolean,
        default: false,
    },
    /** Ordered array of project IDs to display first (e.g. workspace projects). When provided, these appear before all other projects with a divider. */
    priorityProjectIds: {
        type: Array,
        default: null,
    },
    /** Label for the priority section header (e.g. "Sprint 14 projects"). Shown as a disabled option before priority projects. */
    priorityLabel: {
        type: String,
        default: null,
    },
    /** Color for the workspace icon shown in the priority section header. */
    priorityColor: {
        type: String,
        default: null,
    },
    /** List each project's git worktrees under it (the sidebar "New session"
     *  picker's behaviour). Off by default: most selects target a repository,
     *  not one of its worktrees. */
    includeWorktrees: {
        type: Boolean,
        default: false,
    },
    /** With `includeWorktrees`, list only the worktrees whose id is in this
     *  Set (the consumer restricts `projects` itself). Null lists every
     *  worktree. */
    onlyWorktreeIds: {
        type: Set,
        default: null,
    },
    /** Parent rows shown only to group worktrees. */
    disabledProjectIds: {
        type: Set,
        default: null,
    },
    /** Offer the projectless project as the first option. `projects` never
     *  holds it (the listable projects exclude it). */
    includeProjectless: {
        type: Boolean,
        default: false,
    },
})

const store = useDataStore()
const homeDirectory = useHomeDirectory()

// When priorityProjectIds is provided, split projects into prioritized (workspace) and others
const hasPriority = computed(() => props.priorityProjectIds?.length > 0)

const prioritySplit = computed(() => {
    if (!hasPriority.value) return null
    return splitProjectsByPriority(props.projects, props.priorityProjectIds)
})

// Named/unnamed split applies to "others" when priority is active, or all projects otherwise
const projectsForDefaultSplit = computed(() =>
    hasPriority.value ? prioritySplit.value.others : props.projects
)

const flatTree = computed(() => {
    const unnamed = projectsForDefaultSplit.value.filter(p => p.name === null)
    return flatProjectGroups(unnamed, homeDirectory.value)
})

const namedProjects = computed(() => {
    const projects = projectsForDefaultSplit.value
    if (!props.disabledProjectIds) return projects.filter(p => p.name !== null)

    // Move rows can share a path or have no directory. Keep rows omitted by
    // the path tree in the flat section so their targets remain available.
    const treeProjectIds = new Set(flatTree.value.filter(item => !item.isFolder).map(item => item.project.id))
    return projects.filter(p => !treeProjectIds.has(p.id))
})

// Whether any project option follows the projectless option (for its divider).
const hasProjectOptions = computed(() => props.projects.length > 0)
</script>

<template>
    <!-- The projectless project, first, when the consumer offers it -->
    <template v-if="includeProjectless">
        <wa-option
            :value="PROJECTLESS_PROJECT_ID"
            :label="store.getProjectDisplayName(PROJECTLESS_PROJECT_ID)"
        >
            <span class="project-option">
                <span class="projectless-option-name">
                    <ProjectMark :icon-url="PROJECTLESS_ICON_SRC" />
                    {{ store.getProjectDisplayName(PROJECTLESS_PROJECT_ID) }}
                </span>
                <span class="project-option-indicators">
                    <AggregatedProcessIndicator v-if="showProcessIndicator" :project-ids="[PROJECTLESS_PROJECT_ID]" size="small" />
                </span>
            </span>
        </wa-option>
        <wa-divider v-if="hasProjectOptions"></wa-divider>
    </template>

    <!-- Priority projects (workspace) — shown first when priorityProjectIds is provided -->
    <template v-if="hasPriority">
        <wa-option v-if="priorityLabel && prioritySplit.prioritized.length" disabled class="section-header-option">
            <wa-icon name="layer-group" auto-width class="ws-header-icon" :style="priorityColor ? { color: priorityColor } : null"></wa-icon>
            {{ priorityLabel }}
        </wa-option>
        <template v-for="p in prioritySplit.prioritized" :key="p.id">
            <wa-option
                :value="p.id"
                :label="store.getProjectDisplayName(p.id)"
                :disabled="disabledProjectIds?.has(p.id)"
            >
                <span class="project-option">
                    <ProjectBadge :project-id="p.id" />
                    <span class="project-option-indicators">
                        <CodeCommentsIndicator :project-ids="[p.id]" :show-tooltip="false" />
                        <AggregatedProcessIndicator v-if="showProcessIndicator" :project-ids="[p.id]" size="small" />
                    </span>
                </span>
            </wa-option>
            <WorktreeSelectOptions v-if="includeWorktrees" :parent-id="p.id" :only-project-ids="onlyWorktreeIds" />
        </template>

        <!-- Divider + "Other projects" header between priority and remaining projects -->
        <template v-if="prioritySplit.prioritized.length && (namedProjects.length || flatTree.length)">
            <wa-divider></wa-divider>
            <wa-option v-if="priorityLabel" disabled class="section-header-option">{{ $t('project.list.otherSection') }}</wa-option>
        </template>
    </template>

    <!-- Named projects and move rows omitted by the path tree -->
    <template v-for="p in namedProjects" :key="p.id">
        <wa-option
            :value="p.id"
            :label="store.getProjectDisplayName(p.id)"
            :disabled="disabledProjectIds?.has(p.id)"
        >
            <span class="project-option">
                <ProjectBadge :project-id="p.id" />
                <span class="project-option-indicators">
                    <CodeCommentsIndicator :project-ids="[p.id]" :show-tooltip="false" />
                    <AggregatedProcessIndicator v-if="showProcessIndicator" :project-ids="[p.id]" size="small" />
                </span>
            </span>
        </wa-option>
        <WorktreeSelectOptions v-if="includeWorktrees" :parent-id="p.id" :only-project-ids="onlyWorktreeIds" />
    </template>

    <!-- Divider between named and unnamed sections (only when both exist) -->
    <wa-divider v-if="namedProjects.length && flatTree.length"></wa-divider>

    <!-- Unnamed projects (flattened directory tree) -->
    <template v-for="item in flatTree" :key="item.key">
        <wa-option
            v-if="item.isFolder"
            disabled
            class="tree-folder-option"
        >
            <span class="tree-folder-label" :title="item.path" :style="{ paddingLeft: `${item.depth * 12}px` }">
                {{ item.segment }}
            </span>
        </wa-option>
        <template v-else>
            <wa-option
                :value="item.project.id"
                :label="item.label ?? store.getProjectDisplayName(item.project.id)"
                :disabled="disabledProjectIds?.has(item.project.id)"
            >
                <span class="project-option" :style="{ paddingLeft: `${item.depth * 12}px` }">
                    <ProjectBadge :project-id="item.project.id" :label="item.label" />
                    <span class="project-option-indicators">
                        <CodeCommentsIndicator :project-ids="[item.project.id]" :show-tooltip="false" />
                        <AggregatedProcessIndicator v-if="showProcessIndicator" :project-ids="[item.project.id]" size="small" />
                    </span>
                </span>
            </wa-option>
            <WorktreeSelectOptions v-if="includeWorktrees" :parent-id="item.project.id" :base-depth="item.depth" :only-project-ids="onlyWorktreeIds" />
        </template>
    </template>
</template>

<style scoped>
.project-option {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    width: 100%;
    justify-content: space-between;
}
.projectless-option-name {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
    min-width: 0;
}
.project-option-indicators {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
}
wa-divider {
    --width: var(--divider-size);
    --spacing: 4px;
}

.tree-folder-option {
}

.tree-folder-label {
    font-family: var(--wa-font-family-code);
    font-size: var(--wa-font-size-s);
}

.section-header-option {
    font-size: var(--wa-font-size-xs);
    font-weight: var(--wa-font-weight-semibold);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--wa-color-text-quiet);
}

.ws-header-icon {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-normal);
    margin-inline: 0.2em;
}
</style>
