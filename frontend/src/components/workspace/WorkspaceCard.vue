<script setup>
/**
 * WorkspaceCard - Card component for displaying a workspace on the Home page.
 *
 * Renders a wa-card with: workspace name, project badges of visible projects,
 * aggregate session count, archived tag, and a context menu dropdown.
 *
 * When the workspace has no visible projects (not activable), the card is
 * shown in a disabled state with reduced opacity and no interaction.
 */
import { computed, ref } from 'vue'
import { useHomeCardEntrance } from '../../composables/useHomeCardCascade'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { useWorkspacesStore } from '../../stores/workspaces'
import { formatDate } from '../../utils/date'
import { SESSION_TIME_FORMAT } from '../../constants'
import { aggregateWeeklyActivity } from '../../utils/activityAggregation'
import ProjectBadge from '../project/ProjectBadge.vue'
import NewSessionButton from '../project/NewSessionButton.vue'
import AggregatedProcessIndicator from '../ui/AggregatedProcessIndicator.vue'
import CodeCommentsIndicator from '../ui/CodeCommentsIndicator.vue'
import CostDisplay from '../ui/CostDisplay.vue'
import ActivitySparkline from '../activity/ActivitySparkline.vue'
import AppTooltip from '../ui/AppTooltip.vue'

const props = defineProps({
    workspace: {
        type: Object,
        required: true,
    },
})

const emit = defineEmits(['select', 'menu-select'])

const dataStore = useDataStore()
const settingsStore = useSettingsStore()
const workspacesStore = useWorkspacesStore()

// Home card cascade (step 7b): the card enters when the home shows it.
const cardRef = ref(null)
useHomeCardEntrance(cardRef)

const visibleProjectIds = computed(() =>
    workspacesStore.getVisibleProjectIds(props.workspace.id)
)
// Project badges exclude worktrees (they're subordinate to their main repo and
// surfaced separately). Session aggregates and the activity indicators
// below keep the full visible set — a worktree's sessions belong to the whole.
const listableProjectIds = computed(() =>
    visibleProjectIds.value.filter(pid => !dataStore.getProject(pid)?.worktree_of)
)
// Cost and sparkline include archived projects so the workspace history
// reflects the full activity, not just what is currently visible.
const statsProjectIds = computed(() =>
    workspacesStore.getAllProjectIds(props.workspace.id)
)

const isActivable = computed(() =>
    workspacesStore.isActivable(props.workspace.id)
)

/** Visible project objects (cached for aggregation). */
const visibleProjects = computed(() =>
    visibleProjectIds.value.map(pid => dataStore.getProject(pid)).filter(Boolean)
)

const totalSessionsCount = computed(() =>
    visibleProjects.value.reduce((sum, p) => sum + (p.sessions_count || 0), 0)
)

const totalCost = computed(() =>
    statsProjectIds.value.reduce((sum, id) => sum + (dataStore.getProject(id)?.total_cost || 0), 0)
)

const showCosts = computed(() => settingsStore.areCostsShown)

const workspaceWeeklyActivity = computed(() =>
    aggregateWeeklyActivity(statsProjectIds.value, dataStore.weeklyActivity)
)

/** Most recent mtime across visible projects (Unix seconds), or null. */
const lastMtime = computed(() => {
    let max = 0
    for (const p of visibleProjects.value) {
        if (p.mtime > max) max = p.mtime
    }
    return max || null
})

const sessionTimeFormat = computed(() => settingsStore.getSessionTimeFormat)
const useRelativeTime = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ||
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_NARROW
)
const relativeTimeFormat = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ? 'short' : 'narrow'
)

function timestampToDate(timestamp) {
    return new Date(timestamp * 1000)
}

function handleSelect() {
    if (!isActivable.value) return
    emit('select', props.workspace)
}

function handleMenuSelect(event) {
    emit('menu-select', event, props.workspace)
}
</script>

<template>
    <wa-card
        ref="cardRef"
        class="workspace-card"
        :class="{ disabled: !isActivable }"
        :style="{ '--card-glow-color': workspace.color || null }"
        appearance="outlined"
        @click="handleSelect"
    >
        <div class="workspace-info">
            <div class="workspace-title-row">
                <span class="workspace-name"><wa-icon name="layer-group" auto-width :style="workspace.color ? { color: workspace.color } : null"></wa-icon> {{ workspace.name }}</span>
                <CodeCommentsIndicator :project-ids="visibleProjectIds" />
                <AggregatedProcessIndicator :project-ids="visibleProjectIds" size="small" />
                <wa-tag v-if="workspace.archived" variant="neutral" size="small" class="archived-tag">{{ $t('common.status.archived') }}</wa-tag>
                <div class="workspace-menu" @click.stop>
                    <wa-dropdown
                        placement="bottom-end"
                        @wa-select="handleMenuSelect"
                    >
                        <wa-button
                            :id="`workspace-menu-trigger-${workspace.id}`"
                            slot="trigger"
                            variant="neutral"
                            appearance="plain"
                            size="small"
                        >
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
                        <wa-dropdown-item v-if="workspace.archived" value="unarchive">
                            <wa-icon slot="icon" name="box-open"></wa-icon>
                            {{ $t('common.actions.unarchive') }}
                        </wa-dropdown-item>
                    </wa-dropdown>
                    <AppTooltip :for="`workspace-menu-trigger-${workspace.id}`">{{ $t('workspace.card.actionsTooltip') }}</AppTooltip>
                </div>
            </div>
            <div v-if="listableProjectIds.length" class="workspace-projects">
                <span v-for="pid in listableProjectIds" :key="pid" class="workspace-project">
                    <ProjectBadge :project-id="pid" class="workspace-project-badge" />
                    <NewSessionButton
                        v-if="!dataStore.getProject(pid)?.archived"
                        :project-id="pid"
                        :workspace-id="workspace.id"
                    />
                </span>
            </div>
            <div v-else class="workspace-empty">
                {{ $t('workspace.card.noVisibleProjects') }}
            </div>
            <div class="workspace-meta-wrapper">
                <div class="workspace-meta">
                    <span :id="`workspace-sessions-${workspace.id}`" class="sessions-count">
                        <wa-icon auto-width name="folder-open" variant="regular"></wa-icon>
                        <span>{{ $t('common.sessionCount', { count: totalSessionsCount }, totalSessionsCount) }}</span>
                    </span>
                    <AppTooltip :for="`workspace-sessions-${workspace.id}`">{{ $t('workspace.card.sessionCountTooltip') }}</AppTooltip>
                    <template v-if="showCosts">
                        <CostDisplay :id="`workspace-cost-${workspace.id}`" :cost="totalCost" class="workspace-cost" />
                        <AppTooltip :for="`workspace-cost-${workspace.id}`">{{ $t('workspace.card.costTooltip') }}</AppTooltip>
                    </template>
                    <template v-if="lastMtime">
                        <span :id="`workspace-mtime-${workspace.id}`" class="workspace-mtime">
                            <wa-icon auto-width name="clock" variant="regular"></wa-icon>
                            <wa-relative-time v-if="useRelativeTime" :date.prop="timestampToDate(lastMtime)" :format="relativeTimeFormat" numeric="always" sync></wa-relative-time>
                            <span v-else>{{ formatDate(lastMtime) }}</span>
                        </span>
                        <AppTooltip :for="`workspace-mtime-${workspace.id}`">{{ useRelativeTime ? $t('workspace.card.lastActivityAt', { date: formatDate(lastMtime) }) : $t('session.stats.activity.tooltip') }}</AppTooltip>
                    </template>
                </div>
                <div :id="`workspace-sparkline-${workspace.id}`" class="workspace-graph">
                    <ActivitySparkline :id-suffix="`ws-${workspace.id}`" :data="workspaceWeeklyActivity" />
                </div>
                <AppTooltip :for="`workspace-sparkline-${workspace.id}`">{{ $t('workspace.card.activityTooltip') }}</AppTooltip>
            </div>
        </div>
    </wa-card>
</template>

<style scoped>
.workspace-card {
    cursor: pointer;
    transition:
        translate var(--motion-dur-2) var(--motion-ease-spring),
        box-shadow var(--motion-dur-2) var(--motion-ease),
        border-color var(--motion-dur-2) var(--motion-ease);
    &::part(body) {
        position: relative;
    }
}

/* While the card enters (home cascade, step 7b), its animation owns translate: a hover
   transition on it would make the card snap. */
.workspace-card.home-card-entering {
    transition:
        box-shadow var(--motion-dur-2) var(--motion-ease),
        border-color var(--motion-dur-2) var(--motion-ease);
}

/* Lift and glow in the workspace colour (accent when none). */
@media (hover: hover) {
    .workspace-card:hover {
        translate: 0 calc(-0.125rem * var(--motion-amount));
        border-color: color-mix(in oklab, var(--card-glow-color, var(--wa-color-brand-60)) 55%, transparent);
        box-shadow: var(--depth-2), 0 0.5rem 1.75rem -0.75rem color-mix(in oklab, var(--card-glow-color, var(--wa-color-brand-60)) 70%, transparent);
    }

    .workspace-card.disabled:hover {
        translate: none;
        border-color: var(--wa-color-surface-border);
        box-shadow: var(--wa-shadow-s);
    }
}

.workspace-card.disabled {
    opacity: 0.5;
    cursor: not-allowed;
}

.workspace-info {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-m);
}

.workspace-title-row {
    display: flex;
    align-items: center;
    column-gap: var(--wa-space-s);
}

@media (width <= 50rem) {
    .workspace-title-row {
        flex-wrap: wrap;
    }
}

.workspace-name {
    font-weight: 600;
    font-size: var(--wa-font-size-m);
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    > wa-icon {
        margin-right: var(--wa-space-2xs);
    }
}

.workspace-menu {
    margin-left: auto;
    translate: var(--wa-space-m) 0;
}

.workspace-projects {
    display: flex;
    flex-wrap: wrap;
    gap: var(--wa-space-xs) var(--wa-space-m);
    font-size: var(--wa-font-size-s);
}

.workspace-project {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    min-width: 0;
}

.workspace-project-badge {
    min-width: 0;
}

.workspace-empty {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    font-style: italic;
}

.workspace-meta-wrapper {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: var(--wa-space-s) var(--wa-space-m);
}

/* The sparkline SVG has a fixed intrinsic size and no viewBox: if the flex row shrinks it,
   the drawing is clipped, not scaled. Keep its size and let it wrap below the meta instead. */
.workspace-graph {
    flex: none;
}

.workspace-meta {
    display: flex;
    flex-wrap: wrap;
    justify-content: start;
    column-gap: var(--wa-space-m);
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);

    & > span {
        display: flex;
        align-items: center;
        gap: var(--wa-space-xs);
    }
}
</style>
