<script setup>
import { computed, nextTick, onMounted, ref, shallowRef, watch } from 'vue'
import { useDataStore } from '../../stores/data'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { canOfferSessionMove } from '../../utils/sessionMoveEligibility.js'
import { getSessionDisplayName } from '../../utils/sessionTitle'
import { usePickerScope } from '../../composables/usePickerScope'
import ProjectBadge from '../project/ProjectBadge.vue'
import NewSessionProjectPicker from '../project/NewSessionProjectPicker.vue'
import ProjectEditDialog from '../project/ProjectEditDialog.vue'
import WorktreeDialog from '../project/WorktreeDialog.vue'
import ProjectTrustFields from '../project/ProjectTrustFields.vue'
import { moveProjectOptions, resolveMoveTrust } from '../project/sessionMoveOptions.js'
import SessionMoveCopySection from './SessionMoveCopySection.vue'

const props = defineProps({ move: { type: Object, required: true } })
const s = props.move.state
const store = useDataStore()
const { activeWorkspace } = usePickerScope()
const mounted = ref(false)
onMounted(() => nextTick(() => { mounted.value = true }))
const destinationTrigger = ref(null)
const returnTarget = ref(null)
const child = shallowRef(null)
let interaction = 0
const cancelButton = ref(null)
const formId = 'session-move-form'
const liveSession = computed(() => store.getSession(s.session?.id))
const session = computed(() => liveSession.value || s.session)
// Legacy of the removed hybrid CLI mode (D1): a former hybrid session cannot move.
const eligible = computed(() => canOfferSessionMove(liveSession.value, store) && !liveSession.value.hybrid)
const destination = computed(() => store.getProject(s.destination))
const currentProject = computed(() => s.source)
const options = computed(() => moveProjectOptions(store.projects, s.targets, store.projectListComparator, s.worktreeParentIds))
const canPick = computed(() => eligible.value && liveSession.value.project_id === s.source && props.move.canCreateDestination &&
    (s.phase !== 'loading' || !!s.pendingCreatedId))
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
// A queued action from a retired menu cannot act on the next source or invocation.
const picker = computed(() => {
    const key = Symbol([s.invocationId, s.source, liveSession.value?.project_id, eligible.value].join('/'))
    const guard = action => value => {
        if (picker.value.key === key) action(value)
    }
    return {
        key,
        events: {
            'select-project': guard(selectDestination),
            'create-project': guard(() => openChild()),
            'create-worktree': guard(openChild),
        },
    }
})
const choosing = computed(() => ['choosing', 'previewing', 'ready', 'loading', 'unavailable'].includes(s.phase))
const checking = computed(() => s.phase === 'checking' || s.phase === 'awaiting_observation')
const repair = computed(() => !!s.progress?.can_reconcile)
const closeOnly = computed(() => !choosing.value && (!s.owner || !['starting', 'waiting', 'checking'].includes(s.phase)))
const showCopy = computed(() => s.phase === 'ready' && s.copy.available && !!destination.value)
// What a failed move copied before it stopped. The counts are exact; the lists are capped.
const copyReportParts = computed(() => {
    const report = s.copy.report
    if (!report) return []
    return [['copied', 'session.move.copy.failedCopied'], ['overwritten', 'session.move.copy.failedOverwritten']]
        .map(([name, label]) => {
            const paths = report[name] ?? []
            const count = report[`${name}_count`] ?? paths.length
            return { name, label, paths, count, more: Math.max(count - paths.length, 0) }
        })
        .filter(part => part.count > 0)
})
const submitLabel = computed(() => {
    if (repair.value) return s.progress.busy ? 'session.move.repairAfterTurn' : 'session.move.repair'
    if (s.challenge?.challenge_id) return s.preview?.busy ? 'session.move.reapplyAfterTurn' : 'session.move.reapply'
    return s.preview?.busy ? 'session.move.afterTurn' : 'session.move.submit'
})
function focusForm() {
    const trigger = destinationTrigger.value
    if (trigger && !trigger.disabled) trigger.focus({ preventScroll: true })
    else cancelButton.value?.focus({ preventScroll: true })
}

function selectDestination(id) {
    if (!canPick.value || child.value) return
    interaction++
    props.move.selectDestination(id)
}

async function openChild(project = null) {
    if (!canPick.value || child.value) return
    if (project && !options.value.worktreeParentIds.has(project.id)) return
    const token = props.move.beginCreation()
    if (!token) return

    const opening = {
        token, interaction: ++interaction, invocationId: s.invocationId,
        source: s.source, component: null, targetSnapshot: s.targets,
    }
    const hide = () => {
        opening.closing = true
        props.move.cancelCreation(token)
    }
    const resolve = result => {
        if (!ownsChild(opening) || !eligible.value || s.creationToken !== token) return
        opening.resolved = true
        props.move.resolveCreation(token, result?.id)
    }
    opening.events = {
        hide, 'after-hide': event => finishChild(opening, event),
        ...(project ? { resolved: resolve } : { saved: resolve }),
    }
    opening.bindings = project ? {
        moveSessionId: liveSession.value.id,
        canUseDiskWorktree: ({ destination_id: id }, reportedDestinationId) => {
            if (!eligible.value || !ownsChild(opening) || s.creationToken !== token || s.releasing ||
                (s.hasTargetDiscovery && !options.value.worktreeParentIds.has(project.id))) return false
            const host = store.getProject(project.id)
            if (!host || host.archived || host.stale || host.worktree_of) return false
            if (id === null) return true
            // A fresh disk GET can authorize an exact ID beyond the cached targets.
            // A newer target snapshot supersedes that answer.
            if (!s.targets.includes(id) && !(reportedDestinationId === id && s.targets === opening.targetSnapshot)) return false
            const target = store.getProject(id)
            const parent = target?.worktree_of && store.getProject(target.worktree_of)
            return id !== s.source && !!target && !target.archived && !target.stale &&
                (!target.worktree_of || (!!parent && !parent.archived && !parent.worktree_of))
        },
    } : { showIntroHelp: false, moveSessionId: liveSession.value.id }
    opening.kind = project ? WorktreeDialog : ProjectEditDialog
    opening.setRef = component => { opening.component = component }
    child.value = opening
    await nextTick()
    if (child.value !== opening) return
    if (!ownsChild(opening) || !eligible.value || s.creationToken !== token) {
        closeChild()
        return
    }
    returnTarget.value?.focus({ preventScroll: true })
    opening.opened = true
    opening.component?.open(project)
}

function ownsChild(opening) {
    return child.value === opening && s.visible && s.invocationId === opening.invocationId &&
        s.source === opening.source && liveSession.value?.project_id === opening.source
}

async function finishChild(opening, event) {
    if (child.value !== opening) return
    const target = returnTarget.value
    const document = target?.ownerDocument
    const focused = document?.activeElement
    const returnFocus = !document || focused === target || focused === document.body ||
        focused === event?.target || event?.target?.contains(focused)

    // Removing this opening's target prevents Web Awesome's scheduled return
    // from taking focus after the move dialog or its chooser has changed.
    child.value = null
    await nextTick()
    if (returnFocus && interaction === opening.interaction && !child.value && eligible.value &&
        s.visible && s.invocationId === opening.invocationId && choosing.value) focusForm()
}

function closeChild() {
    const opening = child.value
    if (!opening || opening.closing) return
    if (opening.opened) opening.closing = true
    props.move.cancelCreation(opening.token)
    if (opening.opened) opening.component?.close()
    else child.value = null
}

watch([eligible, () => liveSession.value?.project_id, () => s.source, () => s.invocationId,
    () => s.releasing, () => s.visible, () => s.creationToken],
    ([allowed], [wasAllowed, rowSource, source, invocation, release]) => {
        const sourceChanged = liveSession.value?.project_id !== rowSource || s.source !== source
        const hasCreation = !!s.creationToken || !!s.pendingCreatedId
        if (s.visible && s.invocationId === invocation && ((!allowed && wasAllowed) || (sourceChanged && hasCreation))) {
            props.move.invalidateCreation()
        }
        if (allowed && liveSession.value.project_id === s.source && s.visible && s.invocationId === invocation &&
            (!wasAllowed || (release && !s.releasing))) props.move.resumeTargetDiscovery()
        if (child.value && (!allowed || !ownsChild(child.value) ||
            (!child.value.closing && !child.value.resolved && s.creationToken !== child.value.token))) {
            interaction++
            closeChild()
        }
    })

function onHide(event) {
    if (!s.visible) return
    props.move.cancel()
    if (s.visible) event.preventDefault()
}

function submit() {
    if (!child.value && (!choosing.value || eligible.value)) props.move.submit()
}
</script>
<template>
    <wa-dialog
        :open="mounted && s.visible" :label="$t('session.move.title')" class="move-dialog" :class="{ 'with-copy': showCopy }"
        @wa-after-show.self="focusForm" @wa-hide.self="onHide"
    >
        <form :id="formId" @submit.prevent="submit">
            <strong>{{ getSessionDisplayName(session) }}</strong>
            <div class="project-line">
                {{ $t('session.move.current') }}
                <ProjectBadge :project-id="currentProject" />
            </div>
            <div v-if="choosing || s.destination" class="project-line">
                {{ $t('session.move.destination') }}
                <NewSessionProjectPicker
                    v-if="choosing" :key="picker.key" class="move-destination-picker"
                    :move-options="options" :move-workspace="activeWorkspace" v-on="picker.events"
                >
                    <template #trigger>
                        <wa-button
                            slot="trigger" ref="destinationTrigger" class="move-destination-trigger" type="button" with-caret
                            :disabled="!canPick || !!child"
                        >
                            <ProjectBadge v-if="s.destination" :project-id="s.destination" />
                            <template v-else>{{ $t('session.move.chooseDestination') }}</template>
                        </wa-button>
                    </template>
                </NewSessionProjectPicker>
                <ProjectBadge v-else :project-id="s.destination" />
                <span v-if="child" :key="child.token" ref="returnTarget" class="move-child-return" tabindex="-1"></span>
            </div>
            <code v-if="destination?.directory">{{ destination.directory }}</code>
            <div role="status" aria-live="polite">
                <template v-if="['loading', 'previewing', 'checking'].includes(s.phase)">{{ $t('common.status.loading') }}</template>
                <template v-else-if="s.phase === 'choosing' && !s.targets.length">{{ $t('session.move.empty') }}</template>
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
            <!-- Entering a trusted project is information; the other notices ask for a decision. -->
            <wa-callout v-if="move.trustNotice" :variant="move.trustNotice === 'enterTrusted' ? 'brand' : 'warning'">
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
                <wa-button v-if="!canPick && !s.releasing && !child" size="small" type="button" @click="move.chooseAnother()">
                    {{ $t('project.sessions.chooseAnotherProject') }}
                </wa-button>
            </wa-callout>
            <SessionMoveCopySection
                v-if="showCopy" :move="move" :destination="destination"
            />
            <wa-callout v-if="s.error && s.error !== s.challenge" variant="danger">
                {{ resolveUiMessage(remoteUiMessage(s.error, localUiMessage('backend.sessionMove.failed'))) }}
            </wa-callout>
            <div v-if="s.error && copyReportParts.length" class="copy-report">
                <div v-for="part in copyReportParts" :key="part.name">
                    <strong>{{ $t(part.label, { count: part.count }) }}</strong>
                    <code>{{ part.paths.join('\n') }}</code>
                    <p v-if="part.more">{{ $t('session.move.copy.andMore', { count: part.more }, part.more) }}</p>
                </div>
            </div>
            <section v-if="s.held.length && choosing" class="held">
                <strong>{{ $t('session.move.held') }}</strong>
                <div v-for="entry in s.held" :key="entry.ticket_id" class="held-send">
                    <span>{{ store.getFailedSend(session.id, entry.request_id)?.text || entry.request_id || entry.ticket_id }}</span>
                    <small v-if="entry.delivery_state === 'uncertain'">{{ $t('session.move.uncertainSend') }}</small>
                    <wa-button size="small" type="button" :disabled="!!s.releasing" @click="move.releaseSend(entry.ticket_id, currentProject)">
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
        <wa-button v-if="eligible && move.canRetryCreatedDestination" slot="footer" @click="move.retryCreatedDestination()">{{ $t('common.actions.retry') }}</wa-button>
        <wa-button v-else-if="s.phase === 'unavailable' && !s.pendingCreatedId && !s.releasing && !child" slot="footer" @click="move.refresh()">{{ $t('common.actions.retry') }}</wa-button>
        <wa-button
            v-if="choosing || repair" slot="footer" variant="brand" type="submit"
            :ref="button => button?.setAttribute('form', formId)" :disabled="!move.canSubmit || !!child || (choosing && !eligible)"
        >{{ $t(submitLabel) }}</wa-button>
    </wa-dialog>
    <Teleport v-if="child" to="body">
        <component :is="child.kind" :key="child.token" :ref="child.setRef" v-bind="child.bindings" v-on="child.events" />
    </Teleport>
</template>

<style scoped>
.move-dialog { --width: min(35rem, calc(100vw - 2rem)); }
.move-dialog.with-copy { --width: min(45rem, calc(100vw - 2rem)); }
.copy-report { display: grid; gap: var(--wa-space-xs); font-size: var(--wa-font-size-s); }
.copy-report code { max-height: 10rem; overflow: auto; }
form, .held, .held-send { display: grid; gap: var(--wa-space-s); }
form { overflow-wrap: anywhere; }
.move-child-return { position: absolute; }
.project-line { display: flex; align-items: center; flex-wrap: wrap; gap: var(--wa-space-s); }
code { display: block; white-space: pre-wrap; overflow-wrap: anywhere; }
p { margin: var(--wa-space-xs) 0 0; }
[role="status"]:empty { display: none; }
.held-send wa-button { justify-self: start; }
</style>
