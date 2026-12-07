<script setup>
// HomeProjectMenu.vue - The ⋮ menu of a project on the home (tile or tree row).
//
// It starts with "New session" when a session can start in the project
// (handled here, wherever the menu is shown); on a project whose directory is
// gone, a warning line says why there is none. Then "Edit" and "Archive",
// emitted as `menu-select` (event, project) to the module. The projectless
// project has nothing to edit or archive: its menu holds "New session" only. A
// project without any entry gets no menu.
import { computed, ref, useId } from 'vue'
import { useNewSessionCreation } from '../../composables/useNewSessionCreation'
import { useDataStore } from '../../stores/data'
import { isProjectlessProjectId } from '../../utils/projectless'
import ProjectMissingDirectoryNote from '../project/ProjectMissingDirectoryNote.vue'
import AppTooltip from '../ui/AppTooltip.vue'

const props = defineProps({
    projectId: { type: String, required: true },
})

const emit = defineEmits(['menu-select'])

const store = useDataStore()
const project = computed(() => store.getProject(props.projectId))
const isProjectless = computed(() => isProjectlessProjectId(props.projectId))
// A session can start in an active project, except at the projectless root
// (read-only). A gone directory turns the entry into a warning line.
const canCreateSession = computed(() => !!project.value && !project.value.archived && store.isSessionTargetProject(project.value))
const isStale = computed(() => !!project.value?.stale)
const hasMenu = computed(() => !isProjectless.value || canCreateSession.value)
const triggerId = `home-project-menu-${useId()}`
// Open state, as the `home-project-menu--open` class: callers keep the menu shown while open.
const isOpen = ref(false)

const createNewSession = useNewSessionCreation()

function handleSelect(event) {
    if (event.detail?.item?.value === 'new-session') {
        // As the former "+" button: the draft opens in the project alone.
        createNewSession(props.projectId, { query: {} })
        return
    }
    emit('menu-select', event, project.value)
}
</script>

<template>
    <span v-if="hasMenu" class="home-project-menu" :class="{ 'home-project-menu--open': isOpen }" @click.stop>
        <wa-dropdown
            placement="bottom-end"
            @wa-select="handleSelect"
            @wa-show.self="isOpen = true"
            @wa-after-hide.self="isOpen = false"
        >
            <wa-button :id="triggerId" slot="trigger" variant="neutral" appearance="plain" size="small">
                <wa-icon name="ellipsis-v" :label="$t('project.card.menuLabel')"></wa-icon>
            </wa-button>
            <template v-if="canCreateSession">
                <ProjectMissingDirectoryNote v-if="isStale" :project-id="projectId" class="home-project-menu-note" />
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
        <AppTooltip :for="triggerId">{{ $t('project.card.actionsTooltip') }}</AppTooltip>
    </span>
</template>

<style scoped>
.home-project-menu {
    display: inline-flex;
    align-items: center;
}

/* The missing-directory line in place of "New session": the padding of a menu item. */
.home-project-menu-note {
    padding: var(--wa-space-xs) var(--wa-space-m);
}
</style>
