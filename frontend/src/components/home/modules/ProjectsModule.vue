<script setup>
// Home module: the named projects as compact tiles, then the others as a tree
// of their folders (HomeProjectTree), with a "new project" button. Archived
// projects are left out unless the app-wide "show archived projects" setting
// is on (its switch shows in the header when one exists); the details live on
// each project's page. Past its maximum height (30rem by default), the content scrolls
// under the header. Each project's menu (tile or tree row) edits (dialog owned
// here, one for all) or archives its project; its "New session" entry is the
// menu's own. The create
// dialog belongs to the home page: the module asks for it with the window
// event the command palette also uses.
import { computed, ref, useId } from 'vue'
import { useRouter } from 'vue-router'
import { useDataStore } from '../../../stores/data'
import { useSettingsStore } from '../../../stores/settings'
import HomeModuleHeader from '../HomeModuleHeader.vue'
import HomeProjectTile from '../HomeProjectTile.vue'
import HomeProjectTree from '../HomeProjectTree.vue'
import HelpIconButton from '../../help/HelpIconButton.vue'
import AppTooltip from '../../ui/AppTooltip.vue'
import ProjectEditDialog from '../../project/ProjectEditDialog.vue'

const router = useRouter()
const store = useDataStore()
const settingsStore = useSettingsStore()
const createButtonId = `home-projects-create-${useId()}`

const showArchived = computed(() => settingsStore.isShowArchivedProjects)
const hasArchived = computed(() => store.getListableProjects.some(project => project.archived))

// getListableProjects is ordered by activity: each group keeps that order.
const activeProjects = computed(() => store.getListableProjects.filter(project => showArchived.value || !project.archived))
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
            <template v-if="hasArchived" #after-label="{ compact }">
                <wa-switch
                    size="small"
                    class="home-show-archived"
                    :title="compact ? $t('common.filters.showArchived') : null"
                    :checked="showArchived"
                    @change="(event) => settingsStore.setShowArchivedProjects(event.target.checked)"
                >
                    <span :class="{ 'wa-visually-hidden-force': compact }">{{ $t('common.filters.showArchived') }}</span>
                </wa-switch>
            </template>
            <HelpIconButton help-key="projects" :label="$t('help.projects')" />
            <wa-button :id="createButtonId" variant="neutral" appearance="plain" size="small" @click="handleCreate">
                <wa-icon name="plus" :label="$t('project.actions.create')"></wa-icon>
            </wa-button>
            <AppTooltip :for="createButtonId">{{ $t('project.actions.create') }}</AppTooltip>
        </HomeModuleHeader>

        <div class="projects-module-body">
            <div v-if="namedProjects.length" class="home-tile-grid home-tile-grid--named">
                <HomeProjectTile v-for="project in namedProjects" :key="project.id" :project-id="project.id" @select="handleSelect" @menu-select="handleMenuSelect" />
            </div>

            <!-- Only unnamed projects: no "Other projects" title, the hint to name them instead. -->
            <wa-callout v-if="!namedProjects.length && otherProjects.length" variant="brand" size="small" class="projects-naming-hint">
                <wa-icon slot="icon" name="lightbulb"></wa-icon>
                <i18n-t keypath="project.list.namingHint" scope="global">
                    <template #menuIcon><wa-icon name="ellipsis-v" auto-width></wa-icon></template>
                </i18n-t>
            </wa-callout>

            <HomeProjectTree
                v-if="otherProjects.length"
                :projects="otherProjects"
                :title="namedProjects.length ? $t('project.list.otherSection') : null"
                :class="{ 'projects-tree--after-tiles': namedProjects.length }"
                @select="handleSelect"
                @menu-select="handleMenuSelect"
            />

            <div v-if="!activeProjects.length" class="home-tile-empty">{{ $t('project.list.empty') }}</div>
        </div>

        <ProjectEditDialog ref="editDialogRef" :project="editingProject" />
    </div>
</template>

<style scoped>
/* The header's text is bold and quiet: the switch keeps the normal look. */
.home-show-archived {
    font-weight: normal;
    color: var(--wa-color-text-normal);
}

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

/* The module stops at its maximum height (30rem by default): past it, its content scrolls under the header (which keeps
   the switch and the "new project" button in view). Below, the module keeps its natural height. The
   padding, taken back by the margin, keeps out of the scroll clip the tiles' focus ring and shadow and
   the tree's "Expand all / Collapse all" buttons (pulled to the edge by a negative margin of the same
   size). Never a horizontal scroll: what still goes past the padding is clipped. At the top, the gap to
   the title stays the header's own, outside the scroll box, so the scrolled tiles never touch the title:
   the padding there only covers what overflows the top row: a tile's hover lift (homeTile.css) and the
   tree's buttons (their negative block margin, HomeProjectTree), when the tree comes first. */
.projects-module-body {
    --projects-module-bleed: var(--wa-space-xs);
    --projects-module-bleed-top: var(--wa-space-2xs);
    max-height: var(--home-module-max-height, 30rem);
    overflow-x: hidden;
    overflow-y: auto;
    padding: var(--projects-module-bleed);
    padding-top: var(--projects-module-bleed-top);
    margin: calc(-1 * var(--projects-module-bleed));
    margin-top: calc(-1 * var(--projects-module-bleed-top));
}

.projects-tree--after-tiles {
    margin-top: var(--wa-space-m);
}

.projects-naming-hint {
    margin-bottom: var(--wa-space-s);
}

.home-tile-empty {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}
</style>
