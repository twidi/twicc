<script setup>
// ProjectlessSettings.vue - Settings section of projectless sessions: the trust
// decision a new projectless session starts with (human-only, synced setting),
// and whether the sidebar list of the "All projects" filter includes the
// projectless sessions (local to the device, like the Sessions list options).
//
// New projectless sessions use the general agent defaults: this section offers
// no agent defaults.
import { computed } from 'vue'
import { useSettingsStore } from '../../stores/settings'
import HelpFeatureLink from '../help/HelpFeatureLink.vue'

const settingsStore = useSettingsStore()

const trustByDefault = computed(() => settingsStore.isProjectlessTrustByDefault === true)
const inAllProjects = computed(() => settingsStore.isProjectlessInAllProjects)

function onTrustByDefaultChange(event) {
    settingsStore.setProjectlessTrustByDefault(event.target.checked)
}

function onInAllProjectsChange(event) {
    settingsStore.setProjectlessInAllProjects(event.target.checked)
}
</script>

<template>
    <section class="settings-section">
        <div class="settings-section-heading">
            <h3 class="settings-section-title">{{ $t('settings.sections.projectless') }}</h3>
            <HelpFeatureLink help-key="projectless" :label="$t('help.projectless')" />
        </div>
        <p class="setting-group-hint projectless-intro">{{ $t('settings.projectless.intro') }}</p>
        <div class="setting-group">
            <label class="setting-group-label">{{ $t('settings.projectless.trustByDefault.label') }} <wa-icon name="cloud" class="synced-icon"></wa-icon></label>
            <wa-switch
                :checked="trustByDefault"
                @change="onTrustByDefaultChange"
                size="small"
                class="setting-after-label"
            >{{ $t('common.status.enabled') }}</wa-switch>
            <span class="setting-group-hint setting-after-label">{{ $t('session.projectless.trustDescription') }} {{ $t('settings.projectless.trustByDefault.hint') }}</span>
        </div>
        <div class="setting-group">
            <label class="setting-group-label">{{ $t('settings.projectless.inAllProjects.label') }}</label>
            <wa-switch
                :checked="inAllProjects"
                @change="onInAllProjectsChange"
                size="small"
                class="setting-after-label"
            >{{ $t('common.status.enabled') }}</wa-switch>
            <span class="setting-group-hint setting-after-label">{{ $t('settings.projectless.inAllProjects.hint') }}</span>
        </div>
    </section>
</template>

<style scoped>
/* The section already spaces its blocks: the paragraph keeps no margin of its own. */
.projectless-intro {
    margin: 0;
}

/* Scoped styles of the parent popover do not reach this component. */
.synced-icon {
    color: var(--wa-color-brand);
}
</style>
