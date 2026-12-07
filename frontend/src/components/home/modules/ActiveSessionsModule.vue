<script setup>
// Home module: the sessions with a live process, as the rail lists them (an
// idle session whose only activity is a cron is left out), in the sidebar's own
// list (HomeSessionListModule): its order, sections, date separators and tree.
// Hidden when there is none.
//
// The store always holds these sessions: the startup load fetches every
// session with a live process, and the websocket keeps them current. The module
// loads no page of sessions.
import { useI18n } from 'vue-i18n'
import { useDataStore } from '../../../stores/data'
import { activeSessions } from '../../../utils/homeSessionRows.js'
import HomeSessionListModule from '../HomeSessionListModule.vue'

const { t } = useI18n()
const store = useDataStore()

const keepActive = sessions => activeSessions(sessions, store.processStates)
</script>

<template>
    <HomeSessionListModule :label="t('home.modules.active.label')" :session-filter="keepActive" />
</template>
