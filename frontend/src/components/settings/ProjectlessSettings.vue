<script setup>
// ProjectlessSettings.vue - Settings section of projectless sessions: the trust
// decision a new session folder starts with (human-only, synced setting), and the
// agent defaults of the projectless project.
//
// The projectless project accepts only `default_provider` and
// `default_agent_settings` in `PUT /api/projects/projectless/`: any other field is
// refused, so Save sends only what ProjectAgentDefaultsSection reports as changed.
import { ref, computed } from 'vue'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { apiFetch } from '../../utils/api'
import { PROJECTLESS_PROJECT_ID } from '../../constants.js'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import ProjectAgentDefaultsSection from '../project/ProjectAgentDefaultsSection.vue'

// The only fields the projectless project accepts.
const EDITABLE_FIELDS = ['default_provider', 'default_agent_settings']

const store = useDataStore()
const settingsStore = useSettingsStore()

const trustByDefault = computed(() => settingsStore.isProjectlessTrustByDefault === true)

function onTrustByDefaultChange(event) {
    settingsStore.setProjectlessTrustByDefault(event.target.checked)
}

const agentDefaultsRef = ref(null)
const isSaving = ref(false)
const errorMessage = ref('')

function changedFields() {
    const changed = agentDefaultsRef.value?.getChangedFields?.() || {}
    return Object.fromEntries(Object.entries(changed).filter(([field]) => EDITABLE_FIELDS.includes(field)))
}

// getChangedFields() reads the section's reactive draft: the button follows the edits.
const hasChanges = computed(() => Object.keys(changedFields()).length > 0)

async function saveAgentDefaults() {
    if (isSaving.value) return
    const body = changedFields()
    if (!Object.keys(body).length) return
    isSaving.value = true
    errorMessage.value = ''
    let response
    try {
        response = await apiFetch(`/api/projects/${PROJECTLESS_PROJECT_ID}/`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        })
    } catch (error) {
        errorMessage.value = localUiMessage('settings.projectless.agentDefaults.saveFailed')
        isSaving.value = false
        return
    }
    if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        errorMessage.value = remoteUiMessage(data, data.error || localUiMessage('settings.projectless.agentDefaults.saveFailed'))
        isSaving.value = false
        return
    }
    store.updateProject(await response.json())
    isSaving.value = false
}
</script>

<template>
    <section class="settings-section">
        <h3 class="settings-section-title">{{ $t('settings.sections.projectless') }} <wa-icon name="cloud" class="synced-icon"></wa-icon></h3>
        <div class="setting-group">
            <label class="setting-group-label">{{ $t('settings.projectless.trustByDefault.label') }} <wa-icon name="cloud" class="synced-icon"></wa-icon></label>
            <wa-switch
                :checked="trustByDefault"
                @change="onTrustByDefaultChange"
                size="small"
                class="setting-after-label"
            >{{ $t('common.status.enabled') }}</wa-switch>
            <span class="setting-group-hint setting-after-label">{{ $t('settings.projectless.trustByDefault.hint') }}</span>
        </div>
        <template v-if="store.projectlessProject">
            <h4 class="settings-group-title">{{ $t('settings.projectless.agentDefaults.title') }}</h4>
            <div class="projectless-agent-defaults">
                <ProjectAgentDefaultsSection ref="agentDefaultsRef" :project="store.projectlessProject" />
                <wa-callout v-if="errorMessage" variant="danger" size="small">
                    {{ resolveUiMessage(errorMessage) }}
                </wa-callout>
                <div class="projectless-agent-defaults-actions">
                    <wa-button size="small" variant="brand" :loading="isSaving" :disabled="isSaving || !hasChanges" @click="saveAgentDefaults">
                        {{ $t('common.actions.save') }}
                    </wa-button>
                </div>
            </div>
        </template>
    </section>
</template>

<style scoped>
.projectless-agent-defaults {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-m);
}

.projectless-agent-defaults-actions {
    display: flex;
    justify-content: flex-end;
}

/* Scoped styles of the parent popover do not reach this component. */
.synced-icon {
    color: var(--wa-color-brand);
}
</style>
