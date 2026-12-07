<script setup>
// HomeProjectTile.vue - The compact project tile of the home modules: the
// project's mark and name followed by its status (code comments, live
// sessions, unread), then on the right a "new session" button and the project
// menu, with its weekly activity drawn faintly behind. The full details
// (directory, counts, cost) live on the project page. The projectless project
// has no menu (nothing to edit or archive).
import { computed, ref, useId } from 'vue'
import { useHomeCardEntrance } from '../../composables/useHomeCardCascade'
import { useProjectMark } from '../../composables/useProjectMark'
import { useDataStore } from '../../stores/data'
import { padWeeklyActivity } from '../../utils/activityAggregation'
import { isProjectlessProjectId } from '../../utils/projectless'
import ProjectBadge from '../project/ProjectBadge.vue'
import NewSessionButton from '../project/NewSessionButton.vue'
import AggregatedProcessIndicator from '../ui/AggregatedProcessIndicator.vue'
import CodeCommentsIndicator from '../ui/CodeCommentsIndicator.vue'
import ActivitySparkline from '../activity/ActivitySparkline.vue'
import AppTooltip from '../ui/AppTooltip.vue'

const props = defineProps({
    projectId: { type: String, required: true },
})

const emit = defineEmits(['select', 'menu-select'])

const store = useDataStore()
const project = computed(() => store.getProject(props.projectId))
const projectIds = computed(() => [props.projectId])
const hasMenu = computed(() => !isProjectlessProjectId(props.projectId))
const menuTriggerId = `home-project-menu-${useId()}`
const { dotColor } = useProjectMark(computed(() => props.projectId))

// Every tile's sparkline covers the weeks of the global activity (all of them
// end on the current week): the tiles share one time scale.
const activity = computed(() =>
    padWeeklyActivity(store.weeklyActivity[props.projectId] || [], store.weeklyActivity._global?.length || 0)
)

function handleMenuSelect(event) {
    emit('menu-select', event, project.value)
}

// Home card cascade: the tile enters with the other home cards.
const tileRef = ref(null)
useHomeCardEntrance(tileRef)
</script>

<template>
    <wa-card
        ref="tileRef"
        class="home-tile"
        :style="{ '--tile-color': dotColor || null }"
        appearance="outlined"
        @click="emit('select', project)"
    >
        <div class="home-tile-activity" aria-hidden="true">
            <ActivitySparkline stretch :id-suffix="`tile-${projectId}`" :data="activity" />
        </div>
        <div class="home-tile-row">
            <ProjectBadge :project-id="projectId" group class="home-tile-name" />
            <CodeCommentsIndicator :project-ids="projectIds" />
            <AggregatedProcessIndicator :project-ids="projectIds" size="small" />
            <span class="home-tile-end" @click.stop>
                <NewSessionButton v-if="project && !project.archived" :project-id="projectId" />
                <template v-if="hasMenu">
                    <wa-dropdown placement="bottom-end" @wa-select="handleMenuSelect">
                        <wa-button :id="menuTriggerId" slot="trigger" variant="neutral" appearance="plain" size="small" class="home-tile-menu">
                            <wa-icon name="ellipsis-v" :label="$t('project.card.menuLabel')"></wa-icon>
                        </wa-button>
                        <wa-dropdown-item value="edit">
                            <wa-icon slot="icon" name="pencil"></wa-icon>
                            {{ $t('common.actions.edit') }}
                        </wa-dropdown-item>
                        <wa-dropdown-item v-if="project && !project.archived" value="archive">
                            <wa-icon slot="icon" name="box-archive"></wa-icon>
                            {{ $t('common.actions.archive') }}
                        </wa-dropdown-item>
                        <wa-dropdown-item v-else value="unarchive">
                            <wa-icon slot="icon" name="box-open"></wa-icon>
                            {{ $t('common.actions.unarchive') }}
                        </wa-dropdown-item>
                    </wa-dropdown>
                    <AppTooltip :for="menuTriggerId">{{ $t('project.card.actionsTooltip') }}</AppTooltip>
                </template>
            </span>
        </div>
    </wa-card>
</template>

<!-- Shared with HomeWorkspaceTile (scoped per component by the SFC compiler). -->
<style scoped src="./homeTile.css"></style>
