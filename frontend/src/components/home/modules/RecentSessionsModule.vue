<script setup>
// Home module: the last touched sessions of every project, in the sidebar's
// own list (HomeSessionListModule): its order, sections, date separators and
// tree. Its title leads to the "All projects" sessions list.
//
// The embedded list loads no page: the module loads the first page of "All
// projects" when nobody did, the same paginated load as the sidebar (one shared
// cursor). That page is sorted by recency: it holds the newest sessions.
import { onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { ALL_PROJECTS_ID, useDataStore } from '../../../stores/data'
import { recentSessions } from '../../../utils/homeSessionRows.js'
import { holdHomeModuleUntil } from '../../../composables/useHomeModuleReady'
import HomeSessionListModule from '../HomeSessionListModule.vue'

const { t } = useI18n()
const store = useDataStore()

onMounted(() => {
    if (store.areProjectSessionsFetched(ALL_PROJECTS_ID) || store.areSessionsLoading(ALL_PROJECTS_ID)) return
    store.loadSessions(ALL_PROJECTS_ID).catch(() => {})
})
// The home shows the module once its first page is here (or its load failed).
holdHomeModuleUntil(() => store.areProjectSessionsFetched(ALL_PROJECTS_ID) || !store.areSessionsLoading(ALL_PROJECTS_ID))
</script>

<template>
    <HomeSessionListModule
        :label="t('home.modules.recent.label')"
        :to="{ name: 'projects-all' }"
        :session-filter="recentSessions"
        :empty-text="t('home.modules.recent.empty')"
    />
</template>
