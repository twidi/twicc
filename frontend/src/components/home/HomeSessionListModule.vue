<script setup>
// HomeSessionListModule.vue - Base of the home modules that list sessions
// ("Recent sessions", "Needs your attention", "Drafts", "Projectless
// sessions"). The list is the sidebar's own `SessionList` for "All projects"
// (or the module's `projectId`), always in compact rows (a home card has no
// room for the full rows), with the sidebar's other settings (tree, provider
// icons, projectless sessions in "All projects"),
// embedded (see its prop: no next page, no selection or drag; the rows keep
// their actions menu). A module only
// says which sessions it keeps (`sessionFilter`, see utils/homeSessionRows.js).
//
// A click opens the session. Without sessions, `emptyText` shows; without
// `emptyText`, the module is hidden and the grid gives it no room.
//
// With `limit`, the list keeps that many sessions of the natural block at most.
// Once the list holds `limit` rows, the `end` slot (a "view all" link) shows
// after its last row.
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ALL_PROJECTS_ID } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { sessionRouteLocation } from '../../utils/sessionRoute'
import SessionList from '../session/list/SessionList.vue'
import HomeModuleHeader from './HomeModuleHeader.vue'

const props = defineProps({
    label: { type: String, required: true },
    /** The scope of the list: "All projects", or one project. */
    projectId: { type: String, default: ALL_PROJECTS_ID },
    /** Show each row's project (pointless when every row has the same one). */
    showProjectName: { type: Boolean, default: true },
    /** At most this many sessions of the natural block, or null for all of them. */
    limit: { type: Number, default: null },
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
const sessionCount = computed(() => listRef.value?.sessionCount ?? 0)
const isEmpty = computed(() => sessionCount.value === 0)
const full = computed(() => props.limit !== null && sessionCount.value >= props.limit)

// A new function only when the filter or the limit changes: the list reruns its filter stage on a new one.
const limitedFilter = computed(() => {
    const { sessionFilter, limit } = props
    return limit === null ? sessionFilter : (sessions) => sessionFilter(sessions).slice(0, limit)
})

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
                :project-id="projectId"
                :show-project-name="showProjectName"
                :show-archived="false"
                :show-archived-projects="false"
                :compact-view="true"
                :show-as-tree="settingsStore.isShowSessionsAsTree"
                :show-provider-icons="settingsStore.isShowProviderIcons"
                :session-filter="limitedFilter"
                embedded
                @select="openSession"
            >
                <template v-if="full && $slots.end" #end><slot name="end" /></template>
            </SessionList>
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

/* The list is as high as its rows, up to the module's maximum height (30rem
   by default, the card's padding and borders included): past it, the list
   scrolls (the sidebar's own scroller). At its ends, the wheel goes on with the
   home: the scroller's `contain` (no chaining, right in the sidebar) would stop
   the page over any list, even one that does not scroll. */
.home-session-list :deep(.session-list) {
    max-height: calc(var(--home-module-max-height, 30rem) - var(--wa-space-2xs) - 2 * var(--wa-panel-border-width));
    overscroll-behavior: auto;
    /* The separator lines stop where the rows' content does (the row's own padding): at the
       project icon on the left, at the state icon on the right. */
    --sidebar-separator-inset: var(--wa-space-xs);
}

/* No room above the list's first separator: the card's top edge is close enough. The
   item right after the top spacer is the first session while the list's top is rendered. */
.home-session-list :deep(.virtual-scroller-spacer-before + .virtual-scroller-item > .sidebar-list-separator:first-child) {
    margin-top: 0;
}

.home-session-list-empty {
    margin: 0;
    color: var(--wa-color-text-quiet);
}
</style>
