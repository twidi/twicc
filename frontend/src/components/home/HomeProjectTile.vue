<script setup>
// HomeProjectTile.vue - The compact project tile of the home modules: the
// project's mark and name followed by its activity (code comments, live
// sessions, unread), then on the right the project menu, with its weekly
// activity drawn faintly behind. No state mark (trust, missing directory) next
// to the name. The full details (directory, counts, cost) live on the project
// page.
//
// The menu (HomeProjectMenu) starts "New session" itself and emits "Edit"
// and "Archive" to the module.
import { computed, ref } from 'vue'
import { useHomeCardEntrance } from '../../composables/useHomeCardCascade'
import { useProjectMark } from '../../composables/useProjectMark'
import { useDataStore } from '../../stores/data'
import { padWeeklyActivity } from '../../utils/activityAggregation'
import ProjectBadge from '../project/ProjectBadge.vue'
import AggregatedProcessIndicator from '../ui/AggregatedProcessIndicator.vue'
import CodeCommentsIndicator from '../ui/CodeCommentsIndicator.vue'
import ActivitySparkline from '../activity/ActivitySparkline.vue'
import HomeProjectMenu from './HomeProjectMenu.vue'

const props = defineProps({
    projectId: { type: String, required: true },
})

const emit = defineEmits(['select', 'menu-select'])

const store = useDataStore()
const project = computed(() => store.getProject(props.projectId))
const projectIds = computed(() => [props.projectId])
const { dotColor } = useProjectMark(computed(() => props.projectId))

// Every tile's sparkline covers the weeks of the global activity (all of them
// end on the current week): the tiles share one time scale.
const activity = computed(() =>
    padWeeklyActivity(store.weeklyActivity[props.projectId] || [], store.weeklyActivity._global?.length || 0)
)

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
            <ProjectBadge :project-id="projectId" group :trust="false" class="home-tile-name" />
            <wa-icon v-if="project?.archived" name="box-archive" class="home-tile-archived" :label="$t('common.status.archived')" :title="$t('common.status.archived')"></wa-icon>
            <CodeCommentsIndicator :project-ids="projectIds" />
            <AggregatedProcessIndicator :project-ids="projectIds" size="small" />
            <span class="home-tile-end" @click.stop>
                <HomeProjectMenu :project-id="projectId" class="home-tile-menu" @menu-select="(event, selected) => emit('menu-select', event, selected)" />
            </span>
        </div>
    </wa-card>
</template>

<!-- Shared with HomeWorkspaceTile (scoped per component by the SFC compiler). -->
<style scoped src="./homeTile.css"></style>

