<script setup>
// Home module: the projectless sessions, in the sidebar's own list
// (HomeSessionListModule) scoped to the projectless project. Its title leads to
// that project's sessions list. The list keeps the first PROJECTLESS_LIMIT
// sessions; once it holds that many, a "view all" link after its last row leads
// to the same list. Without projectless sessions, the module is hidden.
//
// The embedded list loads no page: the module loads the first page of the
// projectless project when nobody did (the sidebar's paginated load, one shared
// cursor).
import { onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { PROJECTLESS_PROJECT_ID } from '../../../constants'
import { useDataStore } from '../../../stores/data'
import { holdHomeModuleUntil } from '../../../composables/useHomeModuleReady'
import HomeSessionListModule from '../HomeSessionListModule.vue'
import HomeViewAllLink from '../HomeViewAllLink.vue'

/** The number of sessions the module lists at most. */
const PROJECTLESS_LIMIT = 30

const { t } = useI18n()
const store = useDataStore()

const projectRoute = { name: 'project', params: { projectId: PROJECTLESS_PROJECT_ID } }

const allSessions = (sessions) => sessions

onMounted(() => {
    if (store.areProjectSessionsFetched(PROJECTLESS_PROJECT_ID) || store.areSessionsLoading(PROJECTLESS_PROJECT_ID)) return
    store.loadSessions(PROJECTLESS_PROJECT_ID).catch(() => {})
})
// The home shows the module once its first page is here (or its load failed).
holdHomeModuleUntil(() => store.areProjectSessionsFetched(PROJECTLESS_PROJECT_ID) || !store.areSessionsLoading(PROJECTLESS_PROJECT_ID))
</script>

<template>
    <HomeSessionListModule
        :label="t('home.modules.projectless.label')"
        :project-id="PROJECTLESS_PROJECT_ID"
        :show-project-name="false"
        :limit="PROJECTLESS_LIMIT"
        :to="projectRoute"
        :session-filter="allSessions"
    >
        <template #end>
            <HomeViewAllLink :to="projectRoute">{{ t('home.modules.projectless.viewAll') }}</HomeViewAllLink>
        </template>
    </HomeSessionListModule>
</template>
