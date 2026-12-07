<script setup>
// HomeWorkspaceTile.vue - The compact workspace tile of the home modules: the
// workspace's name followed by its status, its menu on the right, the marks of
// its projects, and its weekly activity drawn faintly behind. A workspace
// without a visible project cannot be opened: the tile is dimmed and inert
// (its menu still works).
//
// The menu lists the workspace's projects (each opens its page), then
// "Manage" and "Archive", then the workspace's stats (HomeMenuStats, rendered
// only while the menu is open) and a "View statistics" entry.
import { computed, ref, useId } from 'vue'
import { useRouter } from 'vue-router'
import { useHomeCardEntrance } from '../../composables/useHomeCardCascade'
import { useDataStore } from '../../stores/data'
import { useWorkspacesStore } from '../../stores/workspaces'
import { aggregateWeeklyActivity, padWeeklyActivity } from '../../utils/activityAggregation'
import ProjectBadge from '../project/ProjectBadge.vue'
import ProjectMark from '../project/ProjectMark.vue'
import AggregatedProcessIndicator from '../ui/AggregatedProcessIndicator.vue'
import CodeCommentsIndicator from '../ui/CodeCommentsIndicator.vue'
import ActivitySparkline from '../activity/ActivitySparkline.vue'
import AppTooltip from '../ui/AppTooltip.vue'
import HomeMenuStats from './HomeMenuStats.vue'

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
const isMenuOpen = ref(false)

// Stats: sessions, cost and activity of every project
// (archived included), and each listed project with its worktrees for the most
// active one of the week.
const statsProjectIds = computed(() => workspacesStore.getAllProjectIds(props.workspace.id))
const memberProjects = computed(() =>
    markedProjects.value.map(project => ({ id: project.id, ids: dataStore.getProjectScopeIds(project.id) }))
)

const router = useRouter()

function handleSelect() {
    if (isActivable.value) emit('select', props.workspace)
}

function handleMenuSelect(event) {
    const value = event.detail?.item?.value || ''
    if (value.startsWith('project:')) {
        router.push({ name: 'project', params: { projectId: value.slice('project:'.length) } })
        return
    }
    if (value === 'stats') {
        router.push({ name: 'projects-stats', query: { workspace: props.workspace.id } })
        return
    }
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
            <wa-icon v-if="workspace.archived" name="box-archive" class="home-tile-archived" :label="$t('common.status.archived')" :title="$t('common.status.archived')"></wa-icon>
            <CodeCommentsIndicator :project-ids="visibleProjectIds" />
            <AggregatedProcessIndicator :project-ids="visibleProjectIds" size="small" />
            <span class="home-tile-end" @click.stop>
                <wa-dropdown
                    placement="bottom-end"
                    @wa-select="handleMenuSelect"
                    @wa-show.self="isMenuOpen = true"
                    @wa-after-hide.self="isMenuOpen = false"
                >
                    <wa-button :id="menuTriggerId" slot="trigger" variant="neutral" appearance="plain" size="small" class="home-tile-menu">
                        <wa-icon name="ellipsis-v" :label="$t('workspace.card.menuLabel')"></wa-icon>
                    </wa-button>
                    <template v-if="markedProjects.length">
                        <wa-dropdown-item disabled class="workspace-menu-section">{{ $t('common.entities.projects') }}</wa-dropdown-item>
                        <wa-dropdown-item v-for="project in markedProjects" :key="project.id" :value="`project:${project.id}`">
                            <ProjectBadge :project-id="project.id" :trust="false" />
                            <AggregatedProcessIndicator slot="details" :project-ids="[project.id]" size="small" />
                        </wa-dropdown-item>
                        <wa-divider></wa-divider>
                    </template>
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
                    <template v-if="isMenuOpen">
                        <wa-divider></wa-divider>
                        <HomeMenuStats
                            :project-ids="visibleProjectIds"
                            :stats-project-ids="statsProjectIds"
                            :member-projects="memberProjects"
                            :id-suffix="`ws-${workspace.id}`"
                        />
                        <wa-dropdown-item value="stats">
                            <wa-icon slot="icon" name="chart-line"></wa-icon>
                            {{ $t('home.menuStats.open') }}
                        </wa-dropdown-item>
                    </template>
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
/* The "Projects" label above the workspace's projects in the menu. */
.workspace-menu-section {
    font-size: var(--wa-font-size-xs);
    font-weight: var(--wa-font-weight-semibold);
    text-transform: uppercase;
    letter-spacing: 0.05em;
    opacity: 1;
    cursor: default;
    color: var(--wa-color-text-quiet);
}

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
