<script setup>
// HomeWorkspaceTile.vue - The compact workspace tile of the home modules: the
// workspace's name followed by its status, its menu on the right, the marks of
// its projects, and its weekly activity drawn faintly behind. A workspace
// without a visible project cannot be opened: the tile is dimmed and inert
// (its menu still works).
import { computed, ref, useId } from 'vue'
import { useHomeCardEntrance } from '../../composables/useHomeCardCascade'
import { useDataStore } from '../../stores/data'
import { useWorkspacesStore } from '../../stores/workspaces'
import { aggregateWeeklyActivity, padWeeklyActivity } from '../../utils/activityAggregation'
import ProjectMark from '../project/ProjectMark.vue'
import AggregatedProcessIndicator from '../ui/AggregatedProcessIndicator.vue'
import CodeCommentsIndicator from '../ui/CodeCommentsIndicator.vue'
import ActivitySparkline from '../activity/ActivitySparkline.vue'
import AppTooltip from '../ui/AppTooltip.vue'

// Beyond this many projects, the tile shows "+N" instead of more marks.
const MAX_MARKS = 12

const props = defineProps({
    workspace: { type: Object, required: true },
})

const emit = defineEmits(['select', 'menu-select'])

const dataStore = useDataStore()
const workspacesStore = useWorkspacesStore()

// Same project sets as the former workspace card: the status covers every
// visible project (worktrees included), the marks skip worktrees, and the
// activity includes archived projects (the workspace's whole history).
const visibleProjectIds = computed(() => workspacesStore.getVisibleProjectIds(props.workspace.id))
const markedProjects = computed(() =>
    visibleProjectIds.value
        .map(pid => dataStore.getProject(pid))
        .filter(project => project && !project.worktree_of)
)
const shownMarks = computed(() => markedProjects.value.slice(0, MAX_MARKS))
const hiddenMarksCount = computed(() => markedProjects.value.length - shownMarks.value.length)
// Padded to the weeks of the global activity, like the project tiles: every
// tile's sparkline shares one time scale.
const weeklyActivity = computed(() =>
    padWeeklyActivity(
        aggregateWeeklyActivity(workspacesStore.getAllProjectIds(props.workspace.id), dataStore.weeklyActivity),
        dataStore.weeklyActivity._global?.length || 0,
    )
)
const isActivable = computed(() => workspacesStore.isActivable(props.workspace.id))

const menuTriggerId = `home-workspace-menu-${useId()}`

function handleSelect() {
    if (isActivable.value) emit('select', props.workspace)
}

function handleMenuSelect(event) {
    emit('menu-select', event, props.workspace)
}

// Home card cascade: the tile enters with the other home cards.
const tileRef = ref(null)
useHomeCardEntrance(tileRef)
</script>

<template>
    <wa-card
        ref="tileRef"
        class="home-tile"
        :class="{ disabled: !isActivable }"
        :style="{ '--tile-color': workspace.color || null }"
        appearance="outlined"
        @click="handleSelect"
    >
        <div class="home-tile-activity" aria-hidden="true">
            <ActivitySparkline stretch :id-suffix="`tile-ws-${workspace.id}`" :data="weeklyActivity" />
        </div>
        <div class="home-tile-row">
            <span class="home-tile-name workspace-tile-name">
                <wa-icon name="layer-group" auto-width :style="workspace.color ? { color: workspace.color } : null"></wa-icon>
                <span class="workspace-tile-label" :title="workspace.name">{{ workspace.name }}</span>
            </span>
            <CodeCommentsIndicator :project-ids="visibleProjectIds" />
            <AggregatedProcessIndicator :project-ids="visibleProjectIds" size="small" />
            <span class="home-tile-end" @click.stop>
                <wa-dropdown placement="bottom-end" @wa-select="handleMenuSelect">
                    <wa-button :id="menuTriggerId" slot="trigger" variant="neutral" appearance="plain" size="small" class="home-tile-menu">
                        <wa-icon name="ellipsis-v" :label="$t('workspace.card.menuLabel')"></wa-icon>
                    </wa-button>
                    <wa-dropdown-item value="manage">
                        <wa-icon slot="icon" name="gear"></wa-icon>
                        {{ $t('common.actions.manage') }}
                    </wa-dropdown-item>
                    <wa-dropdown-item v-if="!workspace.archived" value="archive">
                        <wa-icon slot="icon" name="box-archive"></wa-icon>
                        {{ $t('common.actions.archive') }}
                    </wa-dropdown-item>
                    <wa-dropdown-item v-else value="unarchive">
                        <wa-icon slot="icon" name="box-open"></wa-icon>
                        {{ $t('common.actions.unarchive') }}
                    </wa-dropdown-item>
                </wa-dropdown>
                <AppTooltip :for="menuTriggerId">{{ $t('workspace.card.actionsTooltip') }}</AppTooltip>
            </span>
        </div>
        <div v-if="markedProjects.length" class="workspace-tile-marks">
            <span
                v-for="project in shownMarks"
                :key="project.id"
                class="workspace-tile-mark"
                :title="dataStore.getProjectDisplayName(project.id)"
            >
                <ProjectMark :icon-url="dataStore.resolvedProjectIcons[project.id] || null" :color="project.color || null" />
            </span>
            <span v-if="hiddenMarksCount > 0" class="workspace-tile-more">+{{ hiddenMarksCount }}</span>
        </div>
        <div v-else class="workspace-tile-empty">{{ $t('workspace.card.noVisibleProjects') }}</div>
    </wa-card>
</template>

<!-- Shared with HomeProjectTile (scoped per component by the SFC compiler). -->
<style scoped src="./homeTile.css"></style>

<style scoped>
.workspace-tile-name {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
}

.workspace-tile-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.workspace-tile-marks {
    position: relative;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-2xs);
    margin-top: var(--wa-space-2xs);
}

.workspace-tile-mark {
    display: inline-flex;
}

.workspace-tile-more,
.workspace-tile-empty {
    position: relative;
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}

.workspace-tile-empty {
    margin-top: var(--wa-space-2xs);
}
</style>
