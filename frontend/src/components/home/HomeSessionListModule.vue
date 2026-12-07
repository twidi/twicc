<script setup>
// HomeSessionListModule.vue - Base of the home modules that list sessions
// ("Recent sessions", "Needs your attention", "Drafts"). The list is the
// sidebar's own `SessionList` for "All projects", with the sidebar's settings
// (compact rows, tree, provider icons, projectless sessions in "All projects"),
// embedded (see its prop: no next page, no selection or drag; the rows keep
// their actions menu). A module only
// says which sessions it keeps (`sessionFilter`, see utils/homeSessionRows.js).
//
// A click opens the session. Without sessions, `emptyText` shows; without
// `emptyText`, the module is hidden and the grid gives it no room.
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ALL_PROJECTS_ID } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { sessionRouteLocation } from '../../utils/sessionRoute'
import SessionList from '../session/list/SessionList.vue'
import HomeModuleHeader from './HomeModuleHeader.vue'

defineProps({
    label: { type: String, required: true },
    /** The route the label leads to (see HomeModuleHeader), or null. */
    to: { type: [Object, String], default: null },
    /** `(sessions) => sessions`: the sessions the module keeps (see SessionList). */
    sessionFilter: { type: Function, required: true },
    /** Shown when there is no session. Null: the module is hidden. */
    emptyText: { type: String, default: null },
})

const router = useRouter()
const route = useRoute()
const settingsStore = useSettingsStore()

// The list stays mounted to count its sessions: an empty module is only hidden.
const listRef = ref(null)
const isEmpty = computed(() => (listRef.value?.sessionCount ?? 0) === 0)

function openSession(session) {
    router.push(sessionRouteLocation(session, route))
}
</script>

<template>
    <div v-show="!isEmpty || emptyText" class="home-session-list-module">
        <HomeModuleHeader :label="label" :to="to" />
        <p v-if="isEmpty" class="home-session-list-empty">{{ emptyText }}</p>
        <div v-show="!isEmpty" class="home-session-list">
            <SessionList
                ref="listRef"
                :project-id="ALL_PROJECTS_ID"
                show-project-name
                :show-archived="false"
                :show-archived-projects="false"
                :compact-view="settingsStore.isCompactSessionList"
                :show-as-tree="settingsStore.isShowSessionsAsTree"
                :show-provider-icons="settingsStore.isShowProviderIcons"
                :session-filter="sessionFilter"
                embedded
                @select="openSession"
            />
        </div>
    </div>
</template>

<style scoped>
/* The card of the composer module: the home's card look. */
.home-session-list {
    padding: 0 var(--wa-space-2xs) var(--wa-space-2xs);
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}

/* The list is as high as its rows, up to the box of the projects and timeline
   modules (600px, the card's padding and borders included): past it, the list
   scrolls (the sidebar's own scroller). At its ends, the wheel goes on with the
   home: the scroller's `contain` (no chaining, right in the sidebar) would stop
   the page over any list, even one that does not scroll. */
.home-session-list :deep(.session-list) {
    max-height: calc(600px - var(--wa-space-2xs) - 2 * var(--wa-panel-border-width));
    overscroll-behavior: auto;
    /* The separator lines stop where the rows' content does (the row's own padding): at the
       project icon on the left, at the state icon on the right. */
    --sidebar-separator-inset: var(--wa-space-xs);
}

/* No room above the list's first separator: the card's top edge is close enough. The list
   holds a few rows only, all rendered: its first item is the first session. */
.home-session-list :deep(.virtual-scroller-spacer-before + .virtual-scroller-item > .sidebar-list-separator:first-child) {
    margin-top: 0;
}

.home-session-list-empty {
    margin: 0;
    color: var(--wa-color-text-quiet);
}
</style>
