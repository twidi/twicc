<script setup>
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useDataStore } from '../../stores/data'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { getSessionDisplayName } from '../../utils/sessionTitle'
import { usePickerScope } from '../../composables/usePickerScope'
import ProjectBadge from '../project/ProjectBadge.vue'
import ProjectTargetSelect from '../project/ProjectTargetSelect.vue'
import ProjectTrustFields from '../project/ProjectTrustFields.vue'
import { moveProjectOptions, resolveMoveTrust } from '../project/sessionMoveOptions.js'

const props = defineProps({ move: { type: Object, required: true } })
const s = props.move.state
const store = useDataStore()
const { activeWorkspace } = usePickerScope()
const mounted = ref(false)
onMounted(() => nextTick(() => { mounted.value = true }))
const selector = ref(null)
const cancelButton = ref(null)
const formId = 'session-move-form'
const session = computed(() => store.getSession(s.session.id) || s.session)
const destination = computed(() => store.getProject(s.destination))
const currentProject = computed(() => s.source)
const options = computed(() => moveProjectOptions(store.projects, s.targets, store.projectListComparator))
watch([() => s.destination, () => destination.value?.directory, () => destination.value?.archived,
    () => destination.value?.stale, () => store.getProject(destination.value?.worktree_of)?.archived],
([id], [previousId]) => {
    if (id && id === previousId) props.move.destinationChanged()
})
const resolvedTrust = computed(() => {
    const draft = resolveMoveTrust(store.projects, s.destination, s.choice, s.propagation)
    const inherited = s.preview?.inherited_trust
    return s.choice === 'inherit' && inherited
        ? { state: inherited.state, sourceId: inherited.source_id, via: inherited.via } : draft
})
const choosing = computed(() => ['choosing', 'previewing', 'ready', 'loading', 'unavailable'].includes(s.phase))
const checking = computed(() => s.phase === 'checking' || s.phase === 'awaiting_observation')
const repair = computed(() => !!s.progress?.can_reconcile)
const closeOnly = computed(() => !choosing.value && (!s.owner || !['starting', 'waiting', 'checking'].includes(s.phase)))
const submitLabel = computed(() => {
    if (repair.value) return s.progress.busy ? 'session.move.repairAfterTurn' : 'session.move.repair'
    if (s.challenge?.challenge_id) return s.preview?.busy ? 'session.move.reapplyAfterTurn' : 'session.move.reapply'
    return s.preview?.busy ? 'session.move.afterTurn' : 'session.move.submit'
})
function focusForm() {
    const select = selector.value?.$el
    if (select && !select.disabled) select.focus()
    else cancelButton.value?.focus()
}
function onHide(event) {
    if (!s.visible) return
    props.move.cancel()
    if (s.visible) event.preventDefault()
}
</script>

<template>
    <wa-dialog
        :open="mounted && s.visible" :label="$t('session.move.title')" class="move-dialog"
        @wa-after-show.self="focusForm" @wa-hide.self="onHide"
    >
        <form :id="formId" @submit.prevent="move.submit()">
            <strong>{{ getSessionDisplayName(session) }}</strong>
            <div class="project-line">
                {{ $t('session.move.current') }}
                <ProjectBadge :project-id="currentProject" />
            </div>
            <ProjectTargetSelect
                v-if="choosing" ref="selector" :model-value="s.destination" v-bind="options"
                :active-workspace="activeWorkspace" :label="$t('session.move.destination')"
                :disabled="!options.projects.length || s.phase === 'loading' || !!s.releasing"
                @update:model-value="move.selectDestination"
            />
            <div v-else-if="s.destination" class="project-line">
                {{ $t('session.move.destination') }}
                <ProjectBadge :project-id="s.destination" />
            </div>
            <code v-if="destination?.directory">{{ destination.directory }}</code>
            <div role="status" aria-live="polite">
                <template v-if="['loading', 'previewing', 'checking'].includes(s.phase)">{{ $t('common.status.loading') }}</template>
                <template v-else-if="s.phase === 'choosing' && !options.projects.length">{{ $t('session.move.empty') }}</template>
                <template v-else-if="s.phase === 'waiting'">
                    <p>{{ $t('session.move.waiting') }}</p>
                    <p v-if="s.progress.queued_count">{{ $t('session.move.queued', { count: s.progress.queued_count }) }}</p>
                    <p v-if="s.progress.requires_response">{{ $t('session.move.response') }}</p>
                    <p v-if="s.owner && s.progress.queued_count">{{ $t('session.move.cancelQueue') }}</p>
                </template>
                <template v-else-if="['starting', 'moving'].includes(s.phase)">{{ $t('session.move.moving') }}</template>
                <template v-else-if="s.phase === 'awaiting_observation'">
                    {{ $t('backend.sessionMove.pending') }}
                    <p v-if="repair">{{ $t('session.move.policy') }}</p>
                </template>
            </div>
            <wa-callout v-if="move.trustNotice" variant="warning">
                {{ $t(`session.move.${move.trustNotice}`) }}
            </wa-callout>
            <ProjectTrustFields
                v-if="move.showTrustFields && destination" :project="destination" :resolved-trust="resolvedTrust"
                v-model:choice="s.choice" v-model:propagation="s.propagation"
            />
            <wa-callout v-if="s.challenge" variant="warning">
                {{ $t('session.move.nativeTrust') }}
                <code>{{ s.challenge.directory }}</code>
                <p v-if="s.challenge.trust_root">{{ $t('session.move.root') }} <code>{{ s.challenge.trust_root }}</code></p>
                <p v-if="!s.challenge.challenge_id">{{ $t('session.move.manageTrust') }}</p>
                <wa-button v-if="!options.projects.length" size="small" @click="move.chooseAnother()">
                    {{ $t('project.sessions.chooseAnotherProject') }}
                </wa-button>
            </wa-callout>
            <wa-callout v-if="s.error && s.error !== s.challenge" variant="danger">
                {{ resolveUiMessage(remoteUiMessage(s.error, localUiMessage('backend.sessionMove.failed'))) }}
            </wa-callout>
            <section v-if="s.held.length && choosing" class="held">
                <strong>{{ $t('session.move.held') }}</strong>
                <div v-for="entry in s.held" :key="entry.ticket_id" class="held-send">
                    <span>{{ store.getFailedSend(session.id, entry.request_id)?.text || entry.request_id || entry.ticket_id }}</span>
                    <small v-if="entry.delivery_state === 'uncertain'">{{ $t('session.move.uncertainSend') }}</small>
                    <wa-button size="small" :disabled="!!s.releasing" @click="move.releaseSend(entry.ticket_id, currentProject)">
                        {{ $t('session.move.sendHere', { project: store.getProjectDisplayName(currentProject) }) }}
                    </wa-button>
                </div>
            </section>
        </form>
        <wa-button slot="footer" ref="cancelButton" :disabled="s.cancelling" @click="move.cancel()">
            {{ closeOnly ? $t('common.actions.close') : $t('common.actions.cancel') }}
        </wa-button>
        <wa-button v-if="checking && (s.progress?.settled || s.error)" slot="footer" @click="move.checkStatus()">
            {{ $t('session.move.check') }}
        </wa-button>
        <wa-button v-if="s.phase === 'unavailable'" slot="footer" @click="move.refresh()">{{ $t('common.actions.retry') }}</wa-button>
        <wa-button
            v-if="choosing || repair" slot="footer" variant="brand" type="submit"
            :ref="button => button?.setAttribute('form', formId)" :disabled="!move.canSubmit"
        >{{ $t(submitLabel) }}</wa-button>
    </wa-dialog>
</template>

<style scoped>
.move-dialog { --width: min(520px, calc(100vw - 2rem)); }
form, .held, .held-send { display: grid; gap: var(--wa-space-s); }
form { overflow-wrap: anywhere; }
.project-line { display: flex; align-items: center; flex-wrap: wrap; gap: var(--wa-space-s); }
code { display: block; white-space: pre-wrap; overflow-wrap: anywhere; }
p { margin: var(--wa-space-xs) 0 0; }
[role="status"]:empty { display: none; }
.held-send wa-button { justify-self: start; }
</style>
