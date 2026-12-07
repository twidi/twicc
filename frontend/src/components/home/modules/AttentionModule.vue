<script setup>
// Home module: the sessions that wait for the user (a pending approval or
// question, new content to read), in the sidebar's own list
// (HomeSessionListModule): its order, sections, date separators and tree.
// Hidden when there is none.
//
// The store always holds these sessions: the startup load fetches every
// session with a live process or unread content, and the websocket keeps them
// current. The module loads no page of sessions.
import { useI18n } from 'vue-i18n'
import { useDataStore } from '../../../stores/data'
import { attentionSessions } from '../../../utils/homeSessionRows.js'
import HomeSessionListModule from '../HomeSessionListModule.vue'

const { t } = useI18n()
const store = useDataStore()

const keepWaiting = sessions => attentionSessions(sessions, store.processStates)
</script>

<template>
    <HomeSessionListModule :label="t('home.modules.attention.label')" :session-filter="keepWaiting" />
</template>
