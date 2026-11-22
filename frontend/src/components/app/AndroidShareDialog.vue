<script setup>
/**
 * AndroidShareDialog — attach what the Android share sheet sent to a session
 * composer (spec 2026-11-21-android-share-to-session, section 6.6).
 *
 * Global (mounted in App.vue): a route change behind it does not close it.
 * All the state and the attempts live in `useAndroidShareFlow`; this
 * component wires the real dependencies and renders. No `<form>`: Enter in the
 * picker filter must not attach, and the Attach click must call the hidden
 * input's `click()` synchronously (the file prompt needs a user activation).
 */
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { resolveUiMessage } from '../../i18n/uiMessages'
import { useDataStore, ALL_PROJECTS_ID } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { getProviderOptions } from '../../providers'
import { getAndroidAppClient } from '../../utils/androidAppClient.js'
import { activeProviderForProject } from '../../utils/activeProvider'
import { formatAttachmentSize } from '../../utils/composerAttachments'
import { selectedRowSession } from '../../utils/sessionPickerRows'
import { sessionRouteLocation } from '../../utils/sessionRoute'
import { ensureProjectTrust } from '../../composables/useTrustGate'
import { useAttachFile } from '../../composables/useAttachFile'
import { useAndroidShareFlow } from '../../composables/useAndroidShareFlow'
import { usePickerScope } from '../../composables/usePickerScope'
import { useSessionPickerRows } from '../../composables/useSessionPickerRows'
import ProjectTargetSelect from '../project/ProjectTargetSelect.vue'
import SessionPicker from '../session/picker/SessionPicker.vue'

const props = defineProps({
    /** The pending share `{ id, files: [{ name, size }], hasText }` (AndroidAppMenu), or null. */
    share: { type: Object, default: null },
    /** The app is reconnecting to the backend: the dialog hides, the share stays pending. */
    connecting: { type: Boolean, default: false },
})

const dataStore = useDataStore()
const settingsStore = useSettingsStore()
const route = useRoute()
const router = useRouter()
const { attachFile } = useAttachFile()

/** `localStorage` can be denied (privacy modes): the handled set then reads empty. */
function pageStorage() {
    try { return window.localStorage } catch { return null }
}

const flow = useAndroidShareFlow({
    share: () => props.share,
    ready: computed(() => !props.connecting && dataStore.projectsLoaded),
    // Lazy: the bridge client is created only when a share needs it.
    client: { request: (command, args) => getAndroidAppClient().request(command, args) },
    storage: pageStorage(),
    attachFile,
    store: dataStore,
    ensureTrust: ensureProjectTrust,
    providerFor: projectId => activeProviderForProject(projectId, {
        projects: dataStore.projects,
        defaultProvider: settingsStore.defaultProvider,
        providerOptions: getProviderOptions(),
        isProviderAvailable: dataStore.isProviderAvailable,
    }),
    navigate: target => router.push(sessionRouteLocation(target, route)),
})
const { open, mode, target, textError, phase, error, canAttach, displayedShare, freshOpens } = flow

const dialogRef = ref(null)
const inputRef = ref(null)

// Pickers. The session list builds and loads only while it is shown.
const { selectableProjects, isSelectableProject, activeWorkspaceId, activeWorkspace } = usePickerScope()
const scopeId = ref(ALL_PROJECTS_ID)
const sessionFilter = ref('')
const {
    rows: sessionRows,
    loading: sessionsLoading,
    loadError: sessionsLoadError,
    hasMore: sessionsHaveMore,
    loadNextPage,
} = useSessionPickerRows({
    scopeId,
    filter: sessionFilter,
    enabled: computed(() => open.value && mode.value === 'existing'),
    activeWorkspaceId,
})
// A selection the filter hides selects nothing.
const selectedSession = computed(() => selectedRowSession(sessionRows.value, target.sessionId))

const attachDisabled = computed(() =>
    !canAttach.value || (mode.value === 'existing' && !selectedSession.value),
)

// A fresh opening (the flow emptied the target): the pickers start on their
// defaults — all projects for a session, the route's project for a new one.
// A ready toggle or a new share while open keeps what the user chose or typed.
function applyPickerDefaults() {
    scopeId.value = ALL_PROJECTS_ID
    sessionFilter.value = ''
    const routeProjectId = route.params.projectId
    if (typeof routeProjectId === 'string' && isSelectableProject(routeProjectId)) {
        target.projectId = routeProjectId
    }
}
watch(freshOpens, (count) => { if (count > 0) applyPickerDefaults() }, { immediate: true })

// The displayed share: a running attempt keeps its own until it ends.
const files = computed(() => (Array.isArray(displayedShare.value?.files) ? displayedShare.value.files : []))

function fileSize(size) {
    return Number.isFinite(size) ? formatAttachmentSize(size) : null
}

function onModeChange(event) {
    // A radio's own change bubbles here too: only the group's counts.
    if (event.target !== event.currentTarget) return
    mode.value = event.target.value
}

function onProjectChange(projectId) {
    target.projectId = projectId || null
}

/** Synchronous: `confirm` calls the hidden input's `click()` before any await. */
function onAttach() {
    flow.confirm(inputRef.value)
}

function onHide(event) {
    if (event.target !== event.currentTarget) return
    if (flow.onHide().prevent) event.preventDefault()
}

function onAfterHide(event) {
    if (event.target !== event.currentTarget) return
    // A reopen made during the hide: Vue's `open = true` changed nothing on the
    // element. The flow waits for Web Awesome's update, then shows it again.
    void flow.onAfterHide(dialogRef.value)
}

onMounted(() => flow.bindInput(inputRef.value))
</script>

<template>
    <wa-dialog
        ref="dialogRef"
        :label="$t('android.shareDialog.title')"
        :open="open"
        class="android-share-dialog"
        @wa-hide="onHide"
        @wa-after-hide="onAfterHide"
    >
        <div class="asd-content">
            <ul v-if="files.length" class="asd-files">
                <li v-for="(entry, index) in files" :key="index" class="asd-file">
                    <wa-icon name="file" class="asd-file__icon"></wa-icon>
                    <span class="asd-file__name">{{ entry.name || $t('android.shareDialog.unnamedFile') }}</span>
                    <span class="asd-file__size">{{ fileSize(entry.size) ?? $t('android.shareDialog.unknownSize') }}</span>
                </li>
            </ul>
            <p v-if="displayedShare?.hasText" class="asd-text-note">{{ $t('android.shareDialog.textNote') }}</p>

            <wa-radio-group
                size="small" orientation="horizontal"
                :value="mode" :disabled="phase !== 'idle'"
                @change="onModeChange"
            >
                <wa-radio value="existing">{{ $t('android.shareDialog.existingSession') }}</wa-radio>
                <wa-radio value="new">{{ $t('android.shareDialog.newSession') }}</wa-radio>
            </wa-radio-group>

            <div v-if="mode === 'existing'" class="asd-existing">
                <SessionPicker
                    v-model:scope="scopeId"
                    v-model:filter="sessionFilter"
                    v-model:selected="target.sessionId"
                    :rows="sessionRows"
                    :loading="sessionsLoading"
                    :load-error="sessionsLoadError"
                    :has-more="sessionsHaveMore"
                    :projects="selectableProjects"
                    :active-workspace="activeWorkspace"
                    @load-more="loadNextPage"
                />
            </div>
            <div v-else class="asd-new">
                <ProjectTargetSelect
                    :model-value="target.projectId || ''"
                    :projects="selectableProjects"
                    :active-workspace="activeWorkspace"
                    @update:model-value="onProjectChange"
                />
            </div>

            <div v-if="phase === 'files'" class="asd-busy" role="status" aria-live="polite">
                <wa-spinner></wa-spinner>
                <span>{{ $t('android.shareDialog.preparing') }}</span>
            </div>
            <wa-callout v-if="textError" variant="danger" size="small">
                <div class="asd-text-error">
                    <span>{{ resolveUiMessage(textError) }}</span>
                    <wa-button size="small" appearance="plain" @click="flow.retryText()">
                        {{ $t('session.picker.tryAgain') }}
                    </wa-button>
                </div>
            </wa-callout>
            <wa-callout v-if="error" variant="danger" size="small">{{ resolveUiMessage(error) }}</wa-callout>

            <!-- The share-only file prompt: the native side answers its token
                 `accept` with the shared files. Inside the dialog, always rendered. -->
            <input ref="inputRef" type="file" multiple class="asd-input" tabindex="-1" aria-hidden="true">
        </div>

        <div slot="footer" class="asd-footer">
            <wa-button appearance="outlined" :disabled="phase === 'attaching'" @click="flow.cancel()">
                {{ $t('common.actions.cancel') }}
            </wa-button>
            <wa-button variant="brand" :disabled="attachDisabled" :loading="phase === 'attaching'" @click="onAttach">
                <wa-icon slot="start" name="paperclip"></wa-icon>
                {{ $t('android.shareDialog.attach') }}
            </wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.android-share-dialog {
    --width: min(640px, calc(100vw - 2rem));
}
.asd-content {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
}
.asd-files {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-2xs);
}
.asd-file {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    min-width: 0;
}
.asd-file__icon { flex: none; color: var(--wa-color-text-quiet); }
.asd-file__name {
    flex: 1 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.asd-file__size { flex: none; color: var(--wa-color-text-quiet); font-size: var(--wa-font-size-s); }
.asd-text-note { margin: 0; color: var(--wa-color-text-quiet); }
.asd-text-error {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: var(--wa-space-xs);
}
.asd-new wa-select { width: 100%; }
.asd-busy {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    color: var(--wa-color-text-quiet);
}
.asd-input { display: none; }
.asd-footer {
    display: flex;
    justify-content: flex-end;
    gap: var(--wa-space-xs);
}
</style>
