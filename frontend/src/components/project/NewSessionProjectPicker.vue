<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { useWorkspacesStore } from '../../stores/workspaces'
import { splitProjectsByPriority } from '../../utils/projectSort'
import { flatProjectGroups } from '../../utils/projectTree'
import { useHomeDirectory } from '../../composables/useHomeDirectory'
import { useDeferredBody } from '../../composables/useDeferredBody'
import { PROJECTLESS_PROJECT_ID } from '../../constants'
import { PROJECTLESS_ICON_SRC } from '../../utils/projectlessIcon'
import ProjectBadge from './ProjectBadge.vue'
import ProjectMark from './ProjectMark.vue'
import WorktreePickerRows from './WorktreePickerRows.vue'
import WorktreeButton from './WorktreeButton.vue'
import WorktreeDialog from './WorktreeDialog.vue'
import ProjectEditDialog from './ProjectEditDialog.vue'

const { t } = useI18n()

defineOptions({ inheritAttrs: false })
const props = defineProps({
    // Move mode uses the server-authorized rows and delegates creation to its caller.
    moveOptions: { type: Object, default: null },
    moveWorkspace: { type: Object, default: null },
})
const emit = defineEmits(['select-project', 'create-project', 'create-worktree'])
const isMove = computed(() => props.moveOptions != null)
const store = useDataStore()
const homeDirectory = useHomeDirectory()
const settingsStore = useSettingsStore()
const workspacesStore = useWorkspacesStore()
const route = useRoute()
const dropdownRef = ref(null)
// The menu rows are built at the first idle period or at the first opening, whichever comes
// first (useDeferredBody), then stay mounted.
const { bodyMounted: menuMounted, mountBody: mountMenu } = useDeferredBody()

// Web Awesome sizes the menu with `max-height: var(--auto-size-available-height) !important`, so
// only that variable can cap it. The popup sets it to the room around the trigger. We mirror it
// into --picker-available-height on the host, then the CSS caps the menu at the smaller of that
// room and half the viewport (a CSS variable cannot read the value it overrides).
let availableHeightObserver = null
function syncAvailableHeight(popup) {
    const value = popup.style.getPropertyValue('--auto-size-available-height')
    const host = dropdownRef.value
    if (!host) return
    if (value) host.style.setProperty('--picker-available-height', value)
    else host.style.removeProperty('--picker-available-height')
}
function trackAvailableHeight() {
    const popup = dropdownRef.value?.shadowRoot?.querySelector('wa-popup')
    if (!popup || availableHeightObserver) return
    availableHeightObserver = new MutationObserver(() => syncAvailableHeight(popup))
    availableHeightObserver.observe(popup, { attributes: true, attributeFilter: ['style'] })
    syncAvailableHeight(popup)
}
function handleShow() {
    mountMenu()
    trackAvailableHeight()
}
onBeforeUnmount(() => {
    availableHeightObserver?.disconnect()
    availableHeightObserver = null
})
const createProjectDialogRef = ref(null)
const worktreeDialogRef = ref(null)
const showArchivedProjects = computed(() => settingsStore.isShowArchivedProjects)
const routeWorkspaceId = computed(() => route.query.workspace || null)
const activeWorkspace = computed(() => {
    if (isMove.value) return props.moveWorkspace
    return routeWorkspaceId.value ? workspacesStore.getWorkspaceById(routeWorkspaceId.value) : null
})
const activeWorkspaceId = computed(() => isMove.value ? activeWorkspace.value?.id : routeWorkspaceId.value)
const activeWsLabel = computed(() =>
    activeWorkspace.value ? t('project.picker.workspaceProjects', { workspace: activeWorkspace.value.name }) : null
)
function isLiveDestination(project) {
    return !project.stale && (!project.archived || (!isMove.value && showArchivedProjects.value))
}
function pickableWorktreesOf(id) {
    return store.getWorktreesOf(id).filter(project =>
        isLiveDestination(project) && (!isMove.value || props.moveOptions.onlyWorktreeIds.has(project.id))
    )
}
const visibleProjects = computed(() => {
    // The project at the projectless root is read-only: never a new-session target.
    if (!isMove.value) return store.getListableProjects.filter(project => isLiveDestination(project) && store.isSessionTargetProject(project))
    return props.moveOptions.projects.filter(project => isLiveDestination(project) || pickableWorktreesOf(project.id).length)
})
const workspaceSplit = computed(() => {
    const visibleIds = activeWorkspaceId.value ? new Set(workspacesStore.getVisibleProjectIds(activeWorkspaceId.value)) : null
    return splitProjectsByPriority(visibleProjects.value, activeWorkspace.value?.projectIds, visibleIds)
})
const splitFlatTree = computed(() => {
    const flatten = projects => flatProjectGroups(projects.filter(project => project.name === null), homeDirectory.value)
    return { prioritized: flatten(workspaceSplit.value.prioritized), others: flatten(workspaceSplit.value.others) }
})
const splitNamedProjects = computed(() => {
    function flatRows(projects, tree) {
        if (!isMove.value) return projects.filter(project => project.name !== null)
        // The trie omits null paths and keeps one project per path.
        const treeIds = new Set(tree.filter(item => !item.isFolder).map(item => item.project.id))
        return projects.filter(project => !treeIds.has(project.id))
    }
    return {
        prioritized: flatRows(workspaceSplit.value.prioritized, splitFlatTree.value.prioritized),
        others: flatRows(workspaceSplit.value.others, splitFlatTree.value.others),
    }
})
const sections = computed(() => ['prioritized', 'others'].map(key => {
    const named = splitNamedProjects.value[key]
    const tree = splitFlatTree.value[key]
    const label = key === 'prioritized' ? activeWsLabel.value : activeWsLabel.value && t('project.list.otherSection')
    const rows = [...named.map(project => ({ key: project.id, project, depth: 0 })), ...tree]
    return { key, label, rows, treeStart: named.length }
}).filter(section => section.rows.length))

function canCreateWorktree(project) {
    return !project.worktree_of && (!isMove.value ||
        (isLiveDestination(project) && props.moveOptions.worktreeParentIds.has(project.id)))
}
function canSelectParent(project) {
    return !isMove.value || (isLiveDestination(project) && !props.moveOptions.disabledProjectIds.has(project.id))
}
function canSelectMoveProject(id) {
    const parent = visibleProjects.value.find(project => project.id === id)
    if (parent) return canSelectParent(parent)
    const worktree = store.getProject(id)
    return worktree && isLiveDestination(worktree) && props.moveOptions.onlyWorktreeIds.has(id)
}

// Each selector keeps its own ephemeral expansion state.
const expandedWorktrees = ref(new Set())
function isNewSessionWorktreesExpanded(id) {
    return expandedWorktrees.value.has(id)
}
function handleNewSessionSelect(event) {
    const value = event.detail?.item?.value
    if (!value) return
    if (value.startsWith('worktrees-toggle:')) {
        const id = value.slice('worktrees-toggle:'.length)
        if (expandedWorktrees.value.has(id)) expandedWorktrees.value.delete(id)
        else expandedWorktrees.value.add(id)
        event.preventDefault()
        return
    }
    if (value === '__new_project__') {
        if (isMove.value) closeForMoveAction(() => emit('create-project'))
        else createProjectDialogRef.value?.open()
    } else if (isMove.value && !canSelectMoveProject(value)) {
        event.preventDefault()
    } else {
        emit('select-project', value)
    }
}
function handleProjectResolved(project) {
    emit('select-project', project.id)
}
function openWorktreeDialog(project) {
    if (isMove.value) {
        if (canCreateWorktree(project)) closeForMoveAction(() => emit('create-worktree', project))
        return
    }
    if (dropdownRef.value) dropdownRef.value.open = false
    worktreeDialogRef.value?.open(project)
}

let pendingMoveAction = null
function closeForMoveAction(action) {
    const dropdown = dropdownRef.value
    if (!dropdown?.open) return
    pendingMoveAction = action
    dropdown.open = false
}
function guardPendingMoveClick(event) {
    if (!pendingMoveAction) return
    // The trigger can still receive clicks during the hide animation.
    event.preventDefault()
    event.stopPropagation()
}
function finishMoveAction(event) {
    if (event.target !== event.currentTarget || !pendingMoveAction) return
    if (event.currentTarget.open) {
        // A programmatic reopen can leave the popup active after wa-after-hide.
        event.currentTarget.open = false
        return
    }
    const action = pendingMoveAction
    pendingMoveAction = null
    // wa-select restores trigger focus before the hide animation completes.
    action()
}
function focusWorktreeAction(event) {
    if (!isMove.value || event.key !== 'ArrowRight' || event.target !== event.currentTarget) return
    const button = event.currentTarget.querySelector('.worktree-button-trigger')
    if (!button) return
    event.preventDefault()
    event.stopPropagation()
    button.focus({ preventScroll: true })
}
</script>

<template>
    <wa-dropdown
        v-bind="$attrs"
        ref="dropdownRef"
        @click.capture="guardPendingMoveClick"
        @wa-select="handleNewSessionSelect"
        @wa-show.self="handleShow"
        @wa-after-hide="finishMoveAction"
    >
        <slot name="trigger" />
        <template v-if="menuMounted">
            <!-- Projectless: the first row, in its own group. Each pick creates
                 a new session folder. Never a move destination. -->
            <template v-if="!isMove">
                <wa-dropdown-item :value="PROJECTLESS_PROJECT_ID" class="project-picker-row">
                    <span class="projectless-picker-label">
                        <ProjectMark :icon-url="PROJECTLESS_ICON_SRC" />
                        {{ $t('project.projectless.session') }}
                    </span>
                </wa-dropdown-item>
                <wa-divider></wa-divider>
            </template>
            <wa-dropdown-item value="__new_project__">
                <wa-icon slot="icon" name="plus"></wa-icon>
                {{ $t('project.actions.create') }}
            </wa-dropdown-item>

            <template v-for="section in sections" :key="section.key">
                <wa-divider></wa-divider>
                <wa-dropdown-item v-if="section.label" disabled class="section-header-item">
                    <wa-icon
                        v-if="section.key === 'prioritized'"
                        name="layer-group"
                        auto-width
                        :style="activeWorkspace?.color ? { color: activeWorkspace.color } : null"
                    ></wa-icon>
                    {{ section.label }}
                </wa-dropdown-item>
                <template v-for="(row, index) in section.rows" :key="row.key">
                    <wa-divider
                        v-if="section.key === 'others' && index === section.treeStart
                            && (index > 0 || (!isMove && section.label))"
                    ></wa-divider>
                    <wa-dropdown-item v-if="row.isFolder" disabled class="tree-folder-dropdown-item">
                        <span class="tree-folder-label" :title="row.path" :style="{ paddingLeft: `${row.depth * 12}px` }">
                            {{ row.segment }}
                        </span>
                    </wa-dropdown-item>
                    <template v-else>
                        <wa-dropdown-item
                            :value="row.project.id"
                            class="project-picker-row"
                            :disabled="!canSelectParent(row.project) && !canCreateWorktree(row.project)"
                            :aria-description="isMove && canCreateWorktree(row.project)
                                ? $t('project.worktrees.moveActionKeys') : undefined"
                            @keydown="focusWorktreeAction"
                        >
                            <span v-if="index >= section.treeStart" :style="{ paddingLeft: `${row.depth * 12}px` }">
                                <ProjectBadge :project-id="row.project.id" :label="row.label ?? null" />
                            </span>
                            <ProjectBadge v-else :project-id="row.project.id" />
                            <WorktreeButton
                                v-if="canCreateWorktree(row.project)"
                                :project-id="row.project.id"
                                :move-context="isMove"
                                slot="details"
                                @create="openWorktreeDialog(row.project)"
                            />
                        </wa-dropdown-item>
                        <WorktreePickerRows
                            :parent-id="row.project.id"
                            :worktrees="pickableWorktreesOf(row.project.id)"
                            :expanded="isNewSessionWorktreesExpanded(row.project.id)"
                            :base-depth="row.depth"
                        />
                    </template>
                </template>
            </template>
        </template>
    </wa-dropdown>
    <!-- Keep dialog controls outside a hosting wa-button-group's default slot. -->
    <Teleport v-if="!isMove" to="body">
        <ProjectEditDialog ref="createProjectDialogRef" @saved="handleProjectResolved" />
        <WorktreeDialog ref="worktreeDialogRef" @resolved="handleProjectResolved" />
    </Teleport>
</template>

<style scoped>
/* Reserve space for the worktree control on every project row. */
.project-picker-row {
    padding-inline-end: calc(2.25rem + 0.5em + var(--wa-space-2xs));
}
/* Same layout as a ProjectBadge: mark, then name. */
.projectless-picker-label {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
}
/* Cap the menu at half the viewport, but never above the room around the trigger
   (--picker-available-height, mirrored from the popup), so it scrolls instead of
   overlapping the trigger in a short dialog. */
wa-dropdown::part(menu) {
    --auto-size-available-height: min(50dvh, var(--picker-available-height, 50dvh));
}
.tree-folder-dropdown-item {
    opacity: 1;
    cursor: default;
}

.section-header-item {
    font-size: var(--wa-font-size-xs);
    font-weight: var(--wa-font-weight-semibold);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    opacity: 1;
    cursor: default;
    color: var(--wa-color-text-quiet);
    wa-icon {
        font-size: var(--wa-font-size-s);
        color: var(--wa-color-text-normal);
        margin-inline: 0.2em;
    }
}

.tree-folder-label {
    font-family: var(--wa-font-family-code);
    font-size: var(--wa-font-size-s);
    /* Intermediate directory nodes are not projects — italicize them so they
       read as grouping folders, distinct from the unnamed-project leaves below. */
    font-style: italic;
    /* Folder rows live inside a disabled <wa-dropdown-item>, whose host sets
       `pointer-events: none` — which would suppress the native `title` tooltip
       showing the full path. Re-enable pointer events on the label itself so the
       tooltip works on hover (the row stays non-selectable: it carries no value). */
    pointer-events: auto;
}
</style>
