<script setup>
import { remoteUiErrors } from '../../i18n/remoteMessages.js'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages'
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
/**
 * PeersManagerDialog - manage peer instances (cross-instance messaging).
 *
 * Mounted once in App.vue, opened by the `twicc:open-peers-manager`
 * CustomEvent (settings section, toasts, inbox). REST mutations normally reach
 * the store through WS broadcasts. A manual GET resolves unknown results.
 *
 * Rendering rule: handshake-supplied strings (remote_display_name, base_url)
 * come from an unauthenticated endpoint and are attacker-controlled — text
 * interpolation ONLY, never v-html.
 */
import { ref, computed, watch } from 'vue'
import { usePeersStore } from '../../stores/peers'
import { useSettingsStore } from '../../stores/settings'
import { SESSION_TIME_FORMAT } from '../../constants'
import { formatDate } from '../../utils/date'
import { apiFetch } from '../../utils/api'
import { mutatePeer, reloadPeers } from '../../utils/peerManagerRequests'
import { focusPeerRow } from '../../utils/peerFocus'
import PeerHelpLink from './PeerHelpLink.vue'
import { useDeferredBody } from '../../composables/useDeferredBody'

const props = defineProps({
    open: Boolean,
    /** The peer whose row is scrolled to and highlighted on open (a timeline row on that peer). A peer that no longer
     *  exists (a refused or removed request) has no row: the dialog opens with no focus. */
    focusPeerId: { type: String, default: null },
})
const emit = defineEmits(['close'])

const peersStore = usePeersStore()
const settingsStore = useSettingsStore()
const dialogRef = ref(null)
// The peer lists and the add form are built at the first idle period or when `open` goes
// true, whichever comes first (useDeferredBody), then stay mounted.
const { bodyMounted } = useDeferredBody(() => props.open)

const peerBaseUrl = computed(() => settingsStore.getUsablePeerBaseUrl)
const peerDisplayName = computed(() => settingsStore.getPeerDisplayName || '')
const pendingReceived = computed(() => peersStore.peers.filter(p => p.state === 'pending_received'))
const pendingSent = computed(() => peersStore.peers.filter(p => p.state === 'pending_sent'))
const reconnectReceived = computed(() => peersStore.peers.filter(p => p.reconnect_direction === 'received'))
const reconnectSent = computed(() => peersStore.peers.filter(p => p.reconnect_direction === 'sent'))
const incomingRequests = computed(() => [...pendingReceived.value, ...reconnectReceived.value])
const sentRequests = computed(() => [...pendingSent.value, ...reconnectSent.value])
const peerSortMode = ref('recent')  // 'recent' | 'name' | 'created'
const peerDisplayLabel = (p) => p.name || p.remote_display_name || ''
// ISO strings of one format compare correctly as text. Missing dates sort last.
const compareDatesDesc = (a, b) => (b || '').localeCompare(a || '')
const peerComparators = {
    // Last interaction first; peers never contacted fall back to creation date.
    recent: (a, b) => compareDatesDesc(a.last_contact_at, b.last_contact_at)
        || compareDatesDesc(a.created_at, b.created_at),
    name: (a, b) => peerDisplayLabel(a).localeCompare(peerDisplayLabel(b), undefined, { sensitivity: 'base' })
        || compareDatesDesc(a.created_at, b.created_at),
    created: (a, b) => compareDatesDesc(a.created_at, b.created_at),
}
const establishedPeers = computed(() => peersStore.peers.filter(p =>
    ['active', 'broken', 'revoked'].includes(p.state) && !p.reconnect_direction
).sort(peerComparators[peerSortMode.value]))

// Timestamps follow the global time-format setting, like every other list
// (PeerInboxRow is the reference). One set of computeds for the whole dialog.
const sessionTimeFormat = computed(() => settingsStore.getSessionTimeFormat)
const useRelativeTime = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ||
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_NARROW
)
const relativeTimeFormat = computed(() =>
    sessionTimeFormat.value === SESSION_TIME_FORMAT.RELATIVE_SHORT ? 'short' : 'narrow'
)
function toDate(iso) {
    return iso ? new Date(iso) : null
}
function absoluteTime(iso) {
    const date = toDate(iso)
    return date ? formatDate(Math.floor(date.getTime() / 1000), { smart: true }) : ''
}
// An initial request shows when it was made — a request nobody answers stays
// there forever, and its age is the only thing that says so. Reconnect rows
// are excluded: they reuse an old row, whose `created_at` predates the
// reconnect attempt by weeks and would read as a lie.
function requestDate(peer) {
    return peer.reconnect_direction ? null : peer.created_at
}

// Per-peer transient UI state (inputs, errors, busy flags), keyed by peer id.
const acceptNames = ref({})

// Local-name input for an incoming request: seeded with the locally-chosen
// alias (crossed rows) or the name the requester claims — the user just
// confirms or adjusts it before accepting. `??` keeps a deliberate clear.
function acceptNameValue(peer) {
    return acceptNames.value[peer.id] ?? (peer.name || peer.remote_display_name || '')
}
const verifyCodes = ref({})
const rowErrors = ref({})
const busy = ref({})
const confirmingRemoval = ref(null)
const renaming = ref(null)
const renameValue = ref('')

// Add-peer form state.
const addName = ref('')
const addUrl = ref('')
const addError = ref('')
const addBusy = ref(false)
const unknownResult = ref(false)
const reloadBusy = ref(false)

// Reset transient state on every open. A confirmation armed during a previous
// visit must not survive a dismissal.
watch(() => props.open, (open) => {
    if (!open) return
    confirmingRemoval.value = null
    renaming.value = null
    rowErrors.value = {}
    addError.value = ''
})

function errorText(payload) {
    return remoteUiErrors(payload, localUiMessage('peer.compose.errors.request'))
}

async function post(url, body) {
    const result = await mutatePeer(apiFetch, url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {}),
    })
    if (result.unknown) unknownResult.value = true
    return result
}

async function reloadPeerList() {
    reloadBusy.value = true
    try {
        const ok = await reloadPeers(apiFetch, peers => peersStore.applyPeers(peers))
        if (ok) unknownResult.value = false
    } finally {
        reloadBusy.value = false
    }
}

async function addPeer() {
    addError.value = ''
    const name = addName.value.trim()
    const url = addUrl.value.trim()
    if (!name || !url) {
        addError.value = localUiMessage('peer.manager.errors.nameAddressRequired')
        return
    }
    addBusy.value = true
    try {
        const { ok, payload, unknown } = await post('/api/peers/', { name, base_url: url })
        if (!ok && !unknown) {
            addError.value = errorText(payload)
            return
        }
        if (!ok) return
        addName.value = ''
        addUrl.value = ''
    } finally {
        addBusy.value = false
    }
}

async function acceptPeer(peer) {
    rowErrors.value = { ...rowErrors.value, [peer.id]: '' }
    busy.value = { ...busy.value, [peer.id]: true }
    try {
        const name = acceptNameValue(peer).trim() || peer.name || peer.remote_display_name
        const { ok, payload, unknown } = await post(`/api/peers/${peer.id}/accept/`, { name })
        if (!ok && !unknown) rowErrors.value = { ...rowErrors.value, [peer.id]: errorText(payload) }
    } finally {
        busy.value = { ...busy.value, [peer.id]: false }
    }
}

async function refusePeer(peer) {
    rowErrors.value = { ...rowErrors.value, [peer.id]: '' }
    busy.value = { ...busy.value, [peer.id]: true }
    try {
        const { ok, payload, unknown } = await post(`/api/peers/${peer.id}/refuse/`)
        if (!ok && !unknown) rowErrors.value = { ...rowErrors.value, [peer.id]: errorText(payload) }
    } finally {
        busy.value = { ...busy.value, [peer.id]: false }
    }
}

async function submitCode(peer) {
    rowErrors.value = { ...rowErrors.value, [peer.id]: '' }
    const code = (verifyCodes.value[peer.id] || '').trim()
    if (!/^\d{6}$/.test(code)) {
        rowErrors.value = { ...rowErrors.value, [peer.id]: localUiMessage('peer.manager.errors.code') }
        return
    }
    busy.value = { ...busy.value, [peer.id]: true }
    try {
        const { ok, payload, unknown } = await post(`/api/peers/${peer.id}/verify/`, { code })
        if (!ok && !unknown) {
            rowErrors.value = { ...rowErrors.value, [peer.id]: errorText(payload) }
        } else if (ok) {
            verifyCodes.value = { ...verifyCodes.value, [peer.id]: '' }
        }
    } finally {
        busy.value = { ...busy.value, [peer.id]: false }
    }
}

async function removePeer(peer) {
    rowErrors.value = { ...rowErrors.value, [peer.id]: '' }
    busy.value = { ...busy.value, [peer.id]: true }
    try {
        const { ok, payload, unknown } = await mutatePeer(
            apiFetch, `/api/peers/${peer.id}/`, { method: 'DELETE' },
        )
        if (unknown) unknownResult.value = true
        if (ok) confirmingRemoval.value = null
        else if (!unknown) rowErrors.value = { ...rowErrors.value, [peer.id]: errorText(payload) }
    } finally {
        busy.value = { ...busy.value, [peer.id]: false }
    }
}

function startRename(peer) {
    renaming.value = peer.id
    renameValue.value = peer.name
}

async function _patch(peer, body) {
    const { ok, payload, unknown } = await mutatePeer(apiFetch, `/api/peers/${peer.id}/`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    })
    if (unknown) unknownResult.value = true
    else if (!ok) rowErrors.value = { ...rowErrors.value, [peer.id]: errorText(payload) }
}

async function applyRename(peer) {
    const name = renameValue.value.trim()
    renaming.value = null
    if (!name || name === peer.name) return
    await _patch(peer, { name })
}

async function reconnectPeer(peer) {
    rowErrors.value = { ...rowErrors.value, [peer.id]: '' }
    busy.value = { ...busy.value, [peer.id]: true }
    try {
        const { ok, payload, unknown } = await post(`/api/peers/${peer.id}/reconnect/`)
        if (!ok && !unknown) rowErrors.value = { ...rowErrors.value, [peer.id]: errorText(payload) }
    } finally {
        busy.value = { ...busy.value, [peer.id]: false }
    }
}

async function cancelReconnect(peer) {
    rowErrors.value = { ...rowErrors.value, [peer.id]: '' }
    busy.value = { ...busy.value, [peer.id]: true }
    try {
        const { ok, payload, unknown } = await post(`/api/peers/${peer.id}/reconnect/cancel/`)
        if (!ok && !unknown) rowErrors.value = { ...rowErrors.value, [peer.id]: errorText(payload) }
    } finally {
        busy.value = { ...busy.value, [peer.id]: false }
    }
}

function openInbox() {
    emit('close')
    window.dispatchEvent(new CustomEvent('twicc:open-peer-inbox'))
}

function composeTo(peer) {
    // This dialog is being REPLACED, not dismissed: wa-dialog would restore
    // focus to its own trigger on a `setTimeout`, landing after the composer
    // has focused its first field and stealing it (CommandPalette.vue hits the
    // same internal). Clearing the trigger makes that restoration a no-op.
    if (dialogRef.value) dialogRef.value.originalTrigger = null
    emit('close')
    window.dispatchEvent(new CustomEvent('twicc:open-peer-compose', {
        detail: { peerId: peer.id, returnTo: 'manager' },
    }))
}

function brokenReasonText(reason) {
    return {
        remote_credential_rejected: t('peer.manager.broken.credentials'),
        local_address_changed: t('peer.manager.broken.addressChanged'),
        local_address_disabled: t('peer.manager.broken.addressDisabled'),
    }[reason] || reason
}

// Scope dialog events to the dialog itself — nested wa-* children bubble the
// same event names (CLAUDE.md "Bubbling custom events").
// No auto-focus on open: the Add-peer form sits at the BOTTOM of the dialog,
// and focusing it would scroll the incoming request's verification code (the
// usual reason to open this dialog) out of view.
function onHide(event) {
    if (event.target !== dialogRef.value) return
    emit('close')
}

function onAfterShow(event) {
    if (event.target !== event.currentTarget) return
    focusPeerRow(event.currentTarget, props.focusPeerId)
}
</script>

<template>
    <wa-dialog
        ref="dialogRef" :open="open" :label="$t('peer.manager.title')"
        style="--width: min(50rem, calc(100vw - 2rem))"
        @wa-hide="onHide"
        @wa-after-show="onAfterShow"
    >
        <div slot="label" class="peer-dialog-title">
            <span>{{ $t('peer.manager.title') }}</span>
            <PeerHelpLink />
        </div>

        <template v-if="bodyMounted">
            <!-- Own address recap -->
            <wa-callout v-if="!peerBaseUrl" variant="warning" size="small" class="pm-block">
                {{ $t('peer.manager.disabledHint') }}
            </wa-callout>
            <p v-else class="pm-own-address">
                <i18n-t v-if="peerDisplayName" scope="global" keypath="peer.manager.ownAddressNamed">
                    <template #address><code>{{ peerBaseUrl }}</code></template>
                    <template #name><strong>{{ peerDisplayName }}</strong></template>
                </i18n-t>
                <i18n-t v-else scope="global" keypath="peer.manager.ownAddress">
                    <template #address><code>{{ peerBaseUrl }}</code></template>
                </i18n-t>
            </p>

            <wa-callout v-if="unknownResult" variant="warning" size="small" class="pm-block">
                <div class="pm-confirm-body">
                    <span>{{ $t('peer.manager.unknownResult') }}</span>
                    <wa-button size="small" :loading="reloadBusy" @click="reloadPeerList">{{ $t('peer.manager.reload') }}</wa-button>
                </div>
            </wa-callout>

            <!-- Pending incoming requests -->
            <template v-if="incomingRequests.length">
                <h4 class="pm-section-title">{{ $t('peer.manager.incomingRequests') }}</h4>
                <div v-for="peer in incomingRequests" :key="peer.id" class="pm-request" :data-peer-id="peer.id">
                    <div class="pm-request__claim">
                        <span class="pm-request__name">{{ peer.remote_display_name || $t('peer.common.unnamedInstance') }}</span>
                        <span class="pm-request__url">{{ peer.base_url }}</span>
                        <wa-tag v-if="peer.reconnect_direction" size="small">{{ $t('peer.manager.reconnect') }}</wa-tag>
                        <span v-if="requestDate(peer)" class="pm-request__time">
                            <wa-relative-time
                                v-if="useRelativeTime"
                                :date.prop="toDate(requestDate(peer))" :format="relativeTimeFormat"
                                numeric="always" sync
                            ></wa-relative-time>
                            <template v-else>{{ absoluteTime(requestDate(peer)) }}</template>
                        </span>
                    </div>
                    <div class="pm-request__code-block">
                        <span class="pm-request__code">{{ peer.verification_code }}</span>
                        <wa-tag v-if="peer.verified_at" variant="success" size="small">{{ $t('peer.manager.verified') }}</wa-tag>
                    </div>
                    <p class="pm-hint">
                        {{ $t('peer.manager.shareCodeHint') }}
                    </p>
                    <!-- Crossed handshake: this row also carries OUR outbound request.
                         Verification is symmetric — the peer shows a code too, and it
                         must be enterable HERE or the crossed flow deadlocks. -->
                    <template v-if="peer.crossed">
                        <wa-tag v-if="peer.code_confirmed_at" variant="success" size="small">{{ $t('peer.manager.codeConfirmed') }}</wa-tag>
                        <template v-else>
                            <div class="pm-request__actions">
                                <wa-input
                                    class="pm-code-input"
                                    size="small" :placeholder="$t('peer.manager.codePlaceholder')" maxlength="6" inputmode="numeric"
                                    :value="verifyCodes[peer.id] || ''"
                                    @input="verifyCodes = { ...verifyCodes, [peer.id]: $event.target.value }"
                                    @keydown.enter="submitCode(peer)"
                                ></wa-input>
                                <wa-button
                                    size="small" variant="brand"
                                    :disabled="busy[peer.id]"
                                    @click="submitCode(peer)"
                                >{{ $t('peer.manager.verify') }}</wa-button>
                            </div>
                            <p class="pm-hint">{{ $t('peer.manager.crossedHint') }}</p>
                        </template>
                    </template>
                    <div class="pm-request__actions">
                        <wa-input
                            size="small" :placeholder="$t('peer.manager.localName')"
                            :value="acceptNameValue(peer)"
                            @input="acceptNames = { ...acceptNames, [peer.id]: $event.target.value }"
                        ></wa-input>
                        <wa-button
                            size="small" variant="brand"
                            :disabled="!peer.verified_at || busy[peer.id]"
                            @click="acceptPeer(peer)"
                        >{{ $t('peer.manager.accept') }}</wa-button>
                        <wa-button
                            size="small" variant="danger" appearance="outlined"
                            :disabled="busy[peer.id]"
                            @click="refusePeer(peer)"
                        >{{ $t('peer.manager.refuse') }}</wa-button>
                    </div>
                    <wa-callout v-if="rowErrors[peer.id]" variant="danger" size="small">{{ resolveUiMessage(rowErrors[peer.id]) }}</wa-callout>
                </div>
            </template>

            <!-- Pending sent requests -->
            <template v-if="sentRequests.length">
                <h4 class="pm-section-title">{{ $t('peer.manager.sentRequests') }}</h4>
                <p v-if="reconnectSent.length" class="pm-hint">
                    {{ $t('peer.manager.crossedReconnectHint') }}
                </p>
                <div v-for="peer in sentRequests" :key="peer.id" class="pm-request" :data-peer-id="peer.id">
                    <div class="pm-request__claim">
                        <span class="pm-request__name">{{ peer.name }}</span>
                        <span class="pm-request__url">{{ peer.base_url }}</span>
                        <wa-tag v-if="peer.reconnect_direction" size="small">{{ $t('peer.manager.reconnect') }}</wa-tag>
                        <span v-if="requestDate(peer)" class="pm-request__time">
                            <wa-relative-time
                                v-if="useRelativeTime"
                                :date.prop="toDate(requestDate(peer))" :format="relativeTimeFormat"
                                numeric="always" sync
                            ></wa-relative-time>
                            <template v-else>{{ absoluteTime(requestDate(peer)) }}</template>
                        </span>
                    </div>
                    <wa-callout
                        v-if="peer.remote_accepted_at && !peer.code_confirmed_at"
                        variant="warning" size="small"
                    >
                        {{ $t('peer.manager.remoteAcceptedWarning') }}
                    </wa-callout>
                    <template v-if="peer.code_confirmed_at">
                        <wa-tag variant="success" size="small">{{ $t('peer.manager.codeConfirmed') }}</wa-tag>
                    </template>
                    <template v-else>
                        <div class="pm-request__actions">
                            <wa-input
                                class="pm-code-input"
                                size="small" :placeholder="$t('peer.manager.codePlaceholder')" maxlength="6" inputmode="numeric"
                                :value="verifyCodes[peer.id] || ''"
                                @input="verifyCodes = { ...verifyCodes, [peer.id]: $event.target.value }"
                                @keydown.enter="submitCode(peer)"
                            ></wa-input>
                            <wa-button
                                size="small" variant="brand"
                                :disabled="busy[peer.id]"
                                @click="submitCode(peer)"
                            >{{ $t('peer.manager.verify') }}</wa-button>
                        </div>
                        <p class="pm-hint">{{ $t('peer.manager.enterCodeHint') }}</p>
                    </template>
                    <div class="pm-request__actions">
                        <wa-button
                            v-if="peer.reconnect_direction === 'sent'"
                            size="small" appearance="outlined"
                            :disabled="busy[peer.id]"
                            @click="reconnectPeer(peer)"
                        >{{ $t('common.actions.retry') }}</wa-button>
                        <wa-button
                            size="small" variant="danger" appearance="outlined"
                            :disabled="busy[peer.id]"
                            @click="peer.reconnect_direction ? cancelReconnect(peer) : confirmingRemoval = peer.id"
                        >{{ $t('common.actions.cancel') }}</wa-button>
                    </div>
                    <wa-callout v-if="confirmingRemoval === peer.id" variant="warning" size="small">
                        <div class="pm-confirm-body">
                            <span>{{ $t('peer.manager.removeRequest') }}</span>
                            <span class="pm-confirm__actions">
                                <wa-button size="small" variant="danger" @click="removePeer(peer)">{{ $t('peer.manager.remove') }}</wa-button>
                                <wa-button size="small" appearance="outlined" @click="confirmingRemoval = null">{{ $t('peer.manager.keep') }}</wa-button>
                            </span>
                        </div>
                    </wa-callout>
                    <wa-callout v-if="rowErrors[peer.id]" variant="danger" size="small">{{ resolveUiMessage(rowErrors[peer.id]) }}</wa-callout>
                </div>
            </template>

            <!-- Established peers -->
            <h4 class="pm-section-title">{{ $t('peer.manager.title') }}</h4>
            <div v-if="establishedPeers.length > 1" class="pm-sort">
                <span class="pm-sort__label">{{ $t('peer.manager.sort.label') }}</span>
                <wa-button-group
                    class="pm-sort__group" :label="$t('peer.manager.sort.label')"
                >
                    <wa-button
                        v-for="mode in ['recent', 'name', 'created']" :key="mode"
                        size="small"
                        :variant="peerSortMode === mode ? 'brand' : 'neutral'"
                        :appearance="peerSortMode === mode ? 'accent' : 'outlined'"
                        :aria-pressed="peerSortMode === mode"
                        @click="peerSortMode = mode"
                    >{{ $t(`peer.manager.sort.${mode}`) }}</wa-button>
                </wa-button-group>
            </div>
            <p v-if="!establishedPeers.length" class="pm-empty">{{ $t('peer.manager.noPeers') }}</p>
            <div v-for="peer in establishedPeers" :key="peer.id" class="pm-peer" :data-peer-id="peer.id">
                <div class="pm-peer__main">
                    <template v-if="renaming === peer.id">
                        <wa-input
                            size="small" :value="renameValue"
                            @input="renameValue = $event.target.value"
                            @keydown.enter="applyRename(peer)"
                        ></wa-input>
                        <wa-button size="small" @click="applyRename(peer)">{{ $t('peer.manager.confirmRename') }}</wa-button>
                    </template>
                    <template v-else>
                        <span class="pm-peer__name">{{ peer.name || peer.remote_display_name || $t('peer.manager.unnamed') }}</span>
                        <wa-tag :variant="peer.state === 'active' ? 'success' : 'danger'" size="small">
                            {{ $t(`peer.manager.state.${peer.state}`) }}
                        </wa-tag>
                        <span v-if="peer.last_contact_at" class="pm-peer__contact">
                            <wa-relative-time
                                v-if="useRelativeTime"
                                :date.prop="toDate(peer.last_contact_at)" :format="relativeTimeFormat"
                                numeric="always" sync
                            ></wa-relative-time>
                            <template v-else>{{ absoluteTime(peer.last_contact_at) }}</template>
                        </span>
                    </template>
                </div>
                <div class="pm-peer__url-row">
                    <span class="pm-peer__url">{{ peer.base_url }}</span>
                    <span v-if="peer.broken_reason" class="pm-peer__reason">
                        {{ brokenReasonText(peer.broken_reason) }}
                    </span>
                </div>
                <div class="pm-peer__actions">
                    <wa-button
                        v-if="peer.state === 'active'"
                        size="small" variant="brand" appearance="plain"
                        @click="composeTo(peer)"
                    >
                        <wa-icon name="paper-plane" slot="start"></wa-icon>
                        {{ $t('peer.manager.sendMessage') }}
                    </wa-button>
                    <wa-button size="small" appearance="plain" @click="startRename(peer)">{{ $t('common.actions.rename') }}</wa-button>
                    <wa-button
                        v-if="peer.state !== 'active'"
                        size="small" variant="brand" appearance="plain"
                        :disabled="busy[peer.id] || !peerBaseUrl"
                        @click="reconnectPeer(peer)"
                    >{{ $t('peer.manager.reconnect') }}</wa-button>
                    <wa-button
                        v-if="peer.state !== 'revoked'"
                        size="small" variant="danger" appearance="plain"
                        @click="confirmingRemoval = peer.id"
                    >{{ $t('peer.manager.revoke') }}</wa-button>
                </div>
                <wa-callout v-if="confirmingRemoval === peer.id" variant="warning" size="small">
                    <div class="pm-confirm-body">
                        <span>
                            {{ $t('peer.manager.revokeHint') }}
                        </span>
                        <span class="pm-confirm__actions">
                            <wa-button size="small" variant="danger" :disabled="busy[peer.id]" @click="removePeer(peer)">{{ $t('peer.manager.revoke') }}</wa-button>
                            <wa-button size="small" appearance="outlined" @click="confirmingRemoval = null">{{ $t('peer.manager.keep') }}</wa-button>
                        </span>
                    </div>
                </wa-callout>
                <wa-callout v-if="rowErrors[peer.id]" variant="danger" size="small">{{ resolveUiMessage(rowErrors[peer.id]) }}</wa-callout>
            </div>

            <!-- Add peer -->
            <h4 class="pm-section-title">{{ $t('peer.manager.addPeer') }}</h4>
            <form id="pm-add-form" class="pm-add-form" @submit.prevent="addPeer">
                <wa-input
                    size="small" :placeholder="$t('peer.manager.namePlaceholder')"
                    :value="addName" @input="addName = $event.target.value"
                ></wa-input>
                <!-- eslint-disable @intlify/vue-i18n/no-raw-text -- This URL demonstrates the address format and stays literal. -->
                <wa-input
                    size="small" placeholder="https://their-instance.example.com"
                    :value="addUrl" @input="addUrl = $event.target.value"
                ></wa-input>
                <!-- eslint-enable @intlify/vue-i18n/no-raw-text -->
                <wa-button size="small" variant="brand" type="submit" :disabled="addBusy || !peerBaseUrl">
                    <wa-icon name="plus" slot="start"></wa-icon>
                    {{ $t('peer.manager.sendRequest') }}
                </wa-button>
            </form>
            <wa-callout v-if="addError" variant="danger" size="small">{{ resolveUiMessage(addError) }}</wa-callout>
        </template>

        <div slot="footer" class="pm-footer">
            <wa-button appearance="outlined" @click="openInbox">
                <wa-icon name="envelope" slot="start"></wa-icon>
                {{ $t('peer.manager.inbox') }}
            </wa-button>
            <wa-button @click="emit('close')">{{ $t('common.actions.close') }}</wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.peer-dialog-title {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: var(--wa-space-3xs);
}
/* Callouts sitting directly in the dialog body are block-flow siblings, and
   which one renders depends on state — so the separation belongs to the
   callout, never to the block that happens to precede it. Adjacent margins
   collapse, so two stacked callouts still keep a single gap. Row-level
   callouts are nested in a flex row and keep that row's gap instead. */
wa-dialog > wa-callout { margin-block: var(--wa-space-s); }

.pm-block { margin-bottom: var(--wa-space-m); }
.pm-own-address {
    margin: 0 0 var(--wa-space-m);
    color: var(--wa-color-text-quiet);
}
.pm-own-address code { user-select: all; }
.pm-section-title {
    margin: var(--wa-space-l) 0 var(--wa-space-s);
    border-bottom: 2px solid var(--wa-color-surface-border);
    padding-bottom: 0.35rem;
}
.pm-section-title:first-of-type { margin-top: 0; }
.pm-sort { display: flex; align-items: center; gap: var(--wa-space-s); margin-bottom: var(--wa-space-s); }
.pm-sort__label { color: var(--wa-color-text-quiet); font-size: var(--wa-font-size-s); }
.pm-empty { color: var(--wa-color-text-quiet); }

.pm-request, .pm-peer {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-s) 0;
    border-bottom: 1px solid var(--wa-color-surface-border);
    transition: background 0.3s, box-shadow 0.3s;
}
.pm-request:last-of-type, .pm-peer:last-of-type { border-bottom: none; }
/* The row a timeline row opened the dialog on (utils/peerFocus.js adds the class for 2 s). A tint, no layout change:
   a spread shadow of the same color widens it around the row. It fades out (the transition is on the row). */
.pm-request.pm-row--focus, .pm-peer.pm-row--focus {
    background: var(--wa-color-brand-fill-quiet);
    box-shadow: 0 0 0 var(--wa-space-xs) var(--wa-color-brand-fill-quiet);
    border-radius: var(--wa-border-radius-s);
}

.pm-request__claim {
    display: flex;
    align-items: baseline;
    gap: var(--wa-space-s);
    min-width: 0;
}
.pm-request__name { font-weight: 600; }
/* Pushed to the end of the claim row, like an established peer's last
   contact — metadata, never competing with the name and the address. */
.pm-request__time {
    margin-left: auto;
    flex: none;
    color: var(--wa-color-text-quiet);
    font-size: 0.8rem;
}
.pm-request__url, .pm-peer__url {
    color: var(--wa-color-text-quiet);
    font-size: 0.85rem;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.pm-request__code-block {
    display: flex;
    align-items: center;
    gap: var(--wa-space-m);
}
.pm-request__code {
    font-family: var(--wa-font-family-code, monospace);
    font-size: 1.6rem;
    font-weight: 700;
    letter-spacing: 0.35em;
    user-select: all;
}
.pm-hint {
    margin: 0;
    font-size: 0.8rem;
    color: var(--wa-color-text-quiet);
}
.pm-request__actions, .pm-peer__actions {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    flex-wrap: wrap;
}
.pm-request__actions wa-input { flex: 1; min-width: 10rem; }
.pm-request__actions .pm-code-input {
    flex: 0 1 8rem;
    min-width: 0;
    max-width: 100%;
}

.pm-peer__main {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    min-width: 0;
}
.pm-peer__name { font-weight: 600; }
.pm-peer__contact {
    margin-left: auto;
    color: var(--wa-color-text-quiet);
    font-size: 0.8rem;
}
.pm-peer__url-row { display: flex; gap: var(--wa-space-xs); min-width: 0; }
.pm-peer__reason {
    color: var(--wa-color-text-quiet);
    font-size: 0.8rem;
}

.pm-add-form {
    display: flex;
    gap: var(--wa-space-xs);
    flex-wrap: wrap;
}
.pm-add-form wa-input { flex: 1; min-width: 12rem; }

.pm-footer {
    display: flex;
    justify-content: flex-end;
    gap: var(--wa-space-s);
    width: 100%;
}

/* Confirmation callouts: breathing room between the text and the buttons. */
.pm-confirm-body {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
}
.pm-confirm__actions {
    display: flex;
    gap: var(--wa-space-s);
}
</style>
