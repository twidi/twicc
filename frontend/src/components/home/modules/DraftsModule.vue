<script setup>
// Home module: the user's drafts, in the sidebar's own list
// (HomeSessionListModule): its order and look. A click opens the draft.
// Hidden when there is none. The home composer's empty slot (a virtual draft)
// is not a draft of the user: it is left out (`userDrafts`). The composer's
// "Drafts" menu lists the same drafts: the two modules are independent.
//
// The store always holds every draft (they live in this browser): the module
// loads no page of sessions.
import { useI18n } from 'vue-i18n'
import { userDrafts } from '../../../utils/homeComposer.js'
import HomeSessionListModule from '../HomeSessionListModule.vue'

const { t } = useI18n()
</script>

<template>
    <HomeSessionListModule :label="t('home.modules.drafts.label')" :session-filter="userDrafts" />
</template>
