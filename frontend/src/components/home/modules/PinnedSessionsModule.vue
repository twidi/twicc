<script setup>
// Home module: the pinned sessions of every project, in the sidebar's own list
// (HomeSessionListModule): its order, sections, date separators and tree.
// Hidden when there is none.
//
// The store always holds these sessions: the startup load fetches every pinned
// session, and the websocket keeps them current. The module loads no page of
// sessions.
import { useI18n } from 'vue-i18n'
import { pinnedSessions } from '../../../utils/homeSessionRows.js'
import HomeSessionListModule from '../HomeSessionListModule.vue'

const { t } = useI18n()
</script>

<template>
    <HomeSessionListModule :label="t('home.modules.pinned.label')" :session-filter="pinnedSessions" />
</template>
