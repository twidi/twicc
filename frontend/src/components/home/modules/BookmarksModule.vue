<script setup>
// Home module: every bookmarked artifact, in the sidebar's own artifacts list
// (ArtifactBookmarkList, embedded): its rows, actions menu and compact mode.
// The home has no project context, so the scope does not filter: the bookmarks
// are grouped by the scope they name (everywhere, a workspace, a project; see
// utils/homeArtifactGroups.js), the groups ordered by their newest bookmark.
// The title leads to the "All projects" artifacts page. Hidden without
// bookmarks.
//
// The bookmarks are in the store from the app's boot (loadArtifactBookmarks)
// and kept current by the websocket: the module loads nothing.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute, useRouter } from 'vue-router'
import { useDataStore } from '../../../stores/data'
import { useSettingsStore } from '../../../stores/settings'
import { useWorkspacesStore } from '../../../stores/workspaces'
import { artifactBookmarkRouteLocation } from '../../../utils/artifactBookmark'
import { groupHomeBookmarks } from '../../../utils/homeArtifactGroups.js'
import ArtifactBookmarkList from '../../artifacts/ArtifactBookmarkList.vue'
import HomeModuleHeader from '../HomeModuleHeader.vue'

const { t } = useI18n()
const router = useRouter()
const route = useRoute()
const store = useDataStore()
const settingsStore = useSettingsStore()
const workspacesStore = useWorkspacesStore()

// Called inside the list's computed: the projects, workspaces and locale it reads are tracked there.
function bookmarkGroups(bookmarks) {
    return groupHomeBookmarks(bookmarks, {
        mainProjectId: id => store.getMainRepoProjectId(id),
        isArchivedProject: id => !!store.getProject(id)?.archived,
        workspaces: workspacesStore.workspaces.filter(ws => !ws.archived),
        workspaceContainsProject: workspacesStore.workspaceContainsProject,
        projectName: id => store.getProjectDisplayName(id),
        everywhereLabel: t('home.modules.bookmarks.everywhere'),
    })
}

// The list stays mounted to count its bookmarks: an empty module is only hidden.
const listRef = ref(null)
const isEmpty = computed(() => (listRef.value?.bookmarkCount ?? 0) === 0)

function openBookmark(bookmark) {
    router.push(artifactBookmarkRouteLocation(bookmark, route))
}
</script>

<template>
    <div v-show="!isEmpty" class="bookmarks-module">
        <HomeModuleHeader :label="t('home.modules.bookmarks.label')" :to="{ name: 'projects-artifacts' }" />
        <div class="bookmarks-module-list">
            <ArtifactBookmarkList
                ref="listRef"
                embedded
                :bookmark-groups="bookmarkGroups"
                :compact-view="settingsStore.isCompactSessionList"
                @select="openBookmark"
            />
        </div>
    </div>
</template>

<style scoped>
/* The home cards' look, as the session modules' list (HomeSessionListModule). */
.bookmarks-module-list {
    padding: 0 var(--wa-space-2xs) var(--wa-space-2xs);
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}

/* The list is as high as its rows, up to the box of the other list modules (600px, the card's
   padding and borders included): past it, the list scrolls. It sits in the card's padding, not the
   sidebar's gutter. The separator lines stop where the rows' content does. */
.bookmarks-module-list :deep(.bookmark-list) {
    max-height: calc(600px - var(--wa-space-2xs) - 2 * var(--wa-panel-border-width));
    overscroll-behavior: auto;
    padding-inline-start: 0;
    --sidebar-separator-inset: var(--wa-space-xs);
}

/* No room above the first separator: the card's top edge is close enough. */
.bookmarks-module-list :deep(.bookmark-entry:first-of-type > .sidebar-list-separator:first-child) {
    margin-top: 0;
}
</style>
