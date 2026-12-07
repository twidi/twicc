<script setup>
// Home module: the projects as compact tiles (named projects first, then the
// others), with a "new project" button. Archived projects are left out; the
// details live on each project's page. Each tile's menu edits (dialog owned
// here, one for every tile) or archives its project; its "New session" entry is
// the tile's own. The create dialog belongs to the home page: the module asks
// for it with the window event the command palette also uses.
import { computed, ref, useId } from 'vue'
import { useRouter } from 'vue-router'
import { useDataStore } from '../../../stores/data'
import HomeModuleHeader from '../HomeModuleHeader.vue'
import HomeProjectTile from '../HomeProjectTile.vue'
import HelpIconButton from '../../help/HelpIconButton.vue'
import AppTooltip from '../../ui/AppTooltip.vue'
import ProjectEditDialog from '../../project/ProjectEditDialog.vue'

const router = useRouter()
const store = useDataStore()
const createButtonId = `home-projects-create-${useId()}`

// getListableProjects is ordered by activity: each group keeps that order.
const activeProjects = computed(() => store.getListableProjects.filter(project => !project.archived))
const namedProjects = computed(() => activeProjects.value.filter(project => project.name !== null))
const otherProjects = computed(() => activeProjects.value.filter(project => project.name === null))

function handleSelect(project) {
    router.push({ name: 'project', params: { projectId: project.id } })
}

const editDialogRef = ref(null)
const editingProject = ref(null)

function handleMenuSelect(event, project) {
    const value = event.detail?.item?.value
    if (value === 'edit') {
        editingProject.value = project
        editDialogRef.value?.open()
    } else if (value === 'archive') {
        store.setProjectArchived(project.id, true)
    } else if (value === 'unarchive') {
        store.setProjectArchived(project.id, false)
    }
}

function handleCreate() {
    window.dispatchEvent(new CustomEvent('twicc:open-new-project-dialog'))
}
</script>

<template>
    <div class="projects-module">
        <HomeModuleHeader :label="$t('common.entities.projects')">
            <HelpIconButton help-key="projects" :label="$t('help.projects')" />
            <wa-button :id="createButtonId" variant="neutral" appearance="plain" size="small" @click="handleCreate">
                <wa-icon name="plus" :label="$t('project.actions.create')"></wa-icon>
            </wa-button>
            <AppTooltip :for="createButtonId">{{ $t('project.actions.create') }}</AppTooltip>
        </HomeModuleHeader>

        <div v-if="namedProjects.length" class="home-tile-grid home-tile-grid--named">
            <HomeProjectTile v-for="project in namedProjects" :key="project.id" :project-id="project.id" @select="handleSelect" @menu-select="handleMenuSelect" />
        </div>

        <template v-if="otherProjects.length">
            <div v-if="namedProjects.length" class="home-tile-subheader">{{ $t('project.list.otherSection') }}</div>
            <div class="home-tile-grid">
                <HomeProjectTile v-for="project in otherProjects" :key="project.id" :project-id="project.id" @select="handleSelect" @menu-select="handleMenuSelect" />
            </div>
        </template>

        <div v-if="!activeProjects.length" class="home-tile-empty">{{ $t('project.list.empty') }}</div>

        <ProjectEditDialog ref="editDialogRef" :project="editingProject" />
    </div>
</template>

<style scoped>
.home-tile-grid {
    --home-tile-gap: var(--wa-space-s);
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 13rem), 1fr));
    gap: var(--home-tile-gap);
}

/* The module's width decides how many named projects share a row (below). */
.projects-module {
    container: projects-module / inline-size;
}

/* The named projects: two per row at least from 20rem (320px: a phone), whatever the home's
   columns; more as soon as 13rem tiles fit. Narrower: one per row (the rule above). */
@container projects-module (width >= 20rem) {
    .home-tile-grid--named {
        grid-template-columns: repeat(auto-fill, minmax(min(calc((100% - var(--home-tile-gap)) / 2), 13rem), 1fr));
    }
}

.home-tile-subheader {
    margin: var(--wa-space-m) 0 var(--wa-space-xs);
    font-size: var(--wa-font-size-s);
    font-weight: 600;
    color: var(--wa-color-text-quiet);
}

.home-tile-empty {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}
</style>
