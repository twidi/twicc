<script setup>
// HomeProjectTile.vue - The compact project tile of the home modules: the
// project's mark and name followed by its activity (code comments, live
// sessions, unread), then on the right the project menu, with its weekly
// activity drawn faintly behind. No state mark (trust, missing directory) next
// to the name. The full details (directory, counts, cost) live on the project
// page.
//
// The menu starts with "New session" when a session can start in the project
// (handled here: the tile owns it wherever it is shown); on a project whose
// directory is gone, a warning line says why there is none. Then "Edit" and
// "Archive", emitted to the module. The projectless project has nothing to edit
// or archive: its menu holds "New session" only.
import { computed, ref, useId } from 'vue'
import { useHomeCardEntrance } from '../../composables/useHomeCardCascade'
import { useProjectMark } from '../../composables/useProjectMark'
import { useNewSessionCreation } from '../../composables/useNewSessionCreation'
import { useDataStore } from '../../stores/data'
import { padWeeklyActivity } from '../../utils/activityAggregation'
import { isProjectlessProjectId } from '../../utils/projectless'
import ProjectBadge from '../project/ProjectBadge.vue'
import ProjectMissingDirectoryNote from '../project/ProjectMissingDirectoryNote.vue'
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
const isProjectless = computed(() => isProjectlessProjectId(props.projectId))
// A session can start in an active project, except at the projectless root
// (read-only). A gone directory turns the entry into a warning line.
const canCreateSession = computed(() => !!project.value && !project.value.archived && store.isSessionTargetProject(project.value))
const isStale = computed(() => !!project.value?.stale)
const hasMenu = computed(() => !isProjectless.value || canCreateSession.value)
const menuTriggerId = `home-project-menu-${useId()}`
const { dotColor } = useProjectMark(computed(() => props.projectId))

// Every tile's sparkline covers the weeks of the global activity (all of them
// end on the current week): the tiles share one time scale.
const activity = computed(() =>
    padWeeklyActivity(store.weeklyActivity[props.projectId] || [], store.weeklyActivity._global?.length || 0)
)

const createNewSession = useNewSessionCreation()

function handleMenuSelect(event) {
    if (event.detail?.item?.value === 'new-session') {
        // As the former "+" button: the draft opens in the project alone.
        createNewSession(props.projectId, { query: {} })
        return
    }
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
            <ProjectBadge :project-id="projectId" group :trust="false" class="home-tile-name" />
            <CodeCommentsIndicator :project-ids="projectIds" />
            <AggregatedProcessIndicator :project-ids="projectIds" size="small" />
            <span class="home-tile-end" @click.stop>
                <template v-if="hasMenu">
                    <wa-dropdown placement="bottom-end" @wa-select="handleMenuSelect">
                        <wa-button :id="menuTriggerId" slot="trigger" variant="neutral" appearance="plain" size="small" class="home-tile-menu">
                            <wa-icon name="ellipsis-v" :label="$t('project.card.menuLabel')"></wa-icon>
                        </wa-button>
                        <template v-if="canCreateSession">
                            <ProjectMissingDirectoryNote v-if="isStale" :project-id="projectId" class="home-tile-menu-note" />
                            <wa-dropdown-item v-else value="new-session">
                                <wa-icon slot="icon" name="plus"></wa-icon>
                                {{ $t('session.actions.create') }}
                            </wa-dropdown-item>
                            <wa-divider v-if="!isProjectless"></wa-divider>
                        </template>
                        <template v-if="!isProjectless">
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
                        </template>
                    </wa-dropdown>
                    <AppTooltip :for="menuTriggerId">{{ $t('project.card.actionsTooltip') }}</AppTooltip>
                </template>
            </span>
        </div>
    </wa-card>
</template>

<!-- Shared with HomeWorkspaceTile (scoped per component by the SFC compiler). -->
<style scoped src="./homeTile.css"></style>

<style scoped>
/* The missing-directory line in place of "New session": the padding of a menu item. */
.home-tile-menu-note {
    padding: var(--wa-space-xs) var(--wa-space-m);
}
</style>
