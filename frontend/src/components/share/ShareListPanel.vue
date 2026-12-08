<script setup>
import { useI18n } from 'vue-i18n'
const { t } = useI18n()
import { ref, computed, useId } from 'vue'
import { useRoute } from 'vue-router'
import { useSharesStore } from '../../stores/shares'
import { shareAbsoluteUrl } from '../../utils/shareUrl'
import { shareCreatorBadge } from '../../utils/shareCreatorBadge'
import { isShareOutdated } from '../../utils/shareStatus'
import { toast } from '../../composables/useToast'
import AppTooltip from '../ui/AppTooltip.vue'
import LazyRowMenu from '../ui/LazyRowMenu.vue'
import AccessLogList from './AccessLogList.vue'

const props = defineProps({
    shares: { type: Array, required: true },
    // One "⋮" menu at the end of each row instead of the action icons (the
    // home's module: a narrow card). The row then stays on one line.
    actionsMenu: { type: Boolean, default: false },
})
const emit = defineEmits(['edit'])
const store = useSharesStore()

// Per-instance prefix so row-action tooltip ids stay unique even if two panels
// (the global manager and a per-target dialog) render the same share at once.
const uid = useId()

// This panel always renders one object's links, so a bulk "revoke all active"
// belongs here — it surfaces in both the per-target dialog and each group of the
// global manager. Only offered past a single active link (one link → its own row
// button is enough).
const activeShares = computed(() => props.shares.filter((s) => s.status === 'active'))
const revokingAll = ref(false)
const revokeAllConfirm = ref(false) // inline "Revoke all?" confirmation pending
async function revokeAll() {
    const active = activeShares.value
    if (active.length < 1 || revokingAll.value) return
    revokingAll.value = true
    try {
        await Promise.all(active.map((s) => store.revokeShare(s.id, true)))
        toast.success(t('sharing.links.revokedAll'))
    } finally {
        revokingAll.value = false
        revokeAllConfirm.value = false
    }
}

// Per-share expanded "Recent views" panel: id -> accesses[] (null = loading).
const accesses = ref({})
const route = useRoute()
function statusLabel(status) {
    const keys = { active: 'sharing.links.status.active', expired: 'sharing.links.status.expired', revoked: 'sharing.links.status.revoked' }
    return keys[status] ? t(keys[status]) : status
}
function creatorBadge(share) {
    return shareCreatorBadge(share.created_by, route)
}
function copy(s) {
    const url = shareAbsoluteUrl(s)
    if (!url) { toast.error?.(t('sharing.links.hostRequired')); return }
    navigator.clipboard.writeText(url); toast.success(t('sharing.edit.urlCopied'))
}
// Inline delete confirmation (same "Delete?" check/cross pattern as the workspace manager).
const deleteConfirmId = ref(null) // share ID pending delete confirmation
const deleting = ref(false)
async function confirmDelete(s) {
    if (deleting.value) return
    deleting.value = true
    try {
        await store.deleteShare(s.id)
    } finally {
        deleting.value = false
        deleteConfirmId.value = null
    }
}
// The "⋮" menu's actions (actionsMenu): the same as the icons.
function onMenuSelect(s, event) {
    const action = event.detail?.item?.value
    if (action === 'copy') copy(s)
    else if (action === 'push') store.propagateShare(s.id)
    else if (action === 'edit') emit('edit', s)
    else if (action === 'revoke') store.revokeShare(s.id, true)
    else if (action === 'unrevoke') store.revokeShare(s.id, false)
    else if (action === 'delete') deleteConfirmId.value = s.id
}
async function toggleViews(s) {
    if (s.id in accesses.value) { delete accesses.value[s.id]; return }
    accesses.value[s.id] = null
    accesses.value[s.id] = await store.fetchAccesses(s.id)
}
</script>

<template>
    <div class="share-list">
        <!-- Head: the caller's header (the grouped list's object title), then the
             bulk revoke — an icon beside a header, a labelled button alone. -->
        <div v-if="$slots.header || activeShares.length >= 2" class="share-list-head">
            <slot name="header" />
            <template v-if="activeShares.length >= 2 && !revokeAllConfirm">
                <template v-if="$slots.header">
                    <wa-button :id="`${uid}-revoke-all`" class="share-list-revoke-all" size="small" appearance="plain" variant="warning" @click="revokeAllConfirm = true"><wa-icon name="ban"></wa-icon></wa-button>
                    <AppTooltip :for="`${uid}-revoke-all`">{{ $t('sharing.links.revokeAll', { count: activeShares.length }) }}</AppTooltip>
                </template>
                <wa-button v-else class="share-list-revoke-all" size="small" appearance="plain" variant="warning" @click="revokeAllConfirm = true">
                    <wa-icon slot="start" name="ban"></wa-icon>{{ $t('sharing.links.revokeAll', { count: activeShares.length }) }}
                </wa-button>
            </template>
        </div>
        <div v-if="revokeAllConfirm" class="share-list-confirm">
            <span class="revoke-confirm-label">{{ $t('sharing.links.revokeAllQuestion', { count: activeShares.length }) }}</span>
            <wa-button :id="`${uid}-revoke-all-ok`" size="small" appearance="plain" variant="warning" :loading="revokingAll" @click="revokeAll"><wa-icon name="check"></wa-icon></wa-button>
            <AppTooltip :for="`${uid}-revoke-all-ok`">{{ $t('sharing.links.confirmRevokeAll') }}</AppTooltip>
            <wa-button :id="`${uid}-revoke-all-no`" size="small" appearance="plain" :disabled="revokingAll" @click="revokeAllConfirm = false"><wa-icon name="xmark"></wa-icon></wa-button>
            <AppTooltip :for="`${uid}-revoke-all-no`">{{ $t('sharing.links.cancelRevokeAll') }}</AppTooltip>
        </div>
        <div v-for="s in shares" :key="s.id" class="share-row" :class="`share-row--${s.status}`">
            <!-- One line: status dot, label, badges, views, then the actions
                 (they wrap under the label when the width runs out). -->
            <div class="share-row-main" :class="{ 'share-row-main--menu': actionsMenu && deleteConfirmId !== s.id }">
                <span :id="`${uid}-status-${s.id}`" class="share-status" :class="`share-status--${s.status}`"
                      role="img" :aria-label="statusLabel(s.status)"></span>
                <AppTooltip :for="`${uid}-status-${s.id}`">{{ statusLabel(s.status) }}</AppTooltip>
                <span class="share-label" :class="{ 'share-label--none': !s.label }">{{ s.label || $t('sharing.links.noLabel') }}</span>
                <wa-tag v-if="creatorBadge(s)" size="small" variant="brand" class="share-agent-badge">
                    <wa-icon name="robot"></wa-icon>
                    <router-link v-if="creatorBadge(s).to" :to="creatorBadge(s).to">
                        {{ creatorBadge(s).label }}
                    </router-link>
                    <template v-else>{{ creatorBadge(s).label }}</template>
                </wa-tag>
                <wa-tag v-if="s.has_password" size="small" variant="neutral"><wa-icon name="lock"></wa-icon></wa-tag>
                <wa-tag v-if="isShareOutdated(s)" size="small" variant="warning">{{ $t('sharing.links.outdated') }}</wa-tag>
                <button class="share-views" type="button" @click="toggleViews(s)">{{ $t('sharing.links.views', { count: s.view_count }, s.view_count) }}</button>
                <div class="share-row-actions">
                    <template v-if="deleteConfirmId === s.id">
                        <span class="delete-confirm-label">{{ $t('sharing.links.deleteQuestion') }}</span>
                        <wa-button :id="`${uid}-del-ok-${s.id}`" size="small" appearance="plain" variant="danger" :loading="deleting" @click="confirmDelete(s)"><wa-icon name="check"></wa-icon></wa-button>
                        <AppTooltip :for="`${uid}-del-ok-${s.id}`">{{ $t('sharing.links.confirmDelete') }}</AppTooltip>
                        <wa-button :id="`${uid}-del-no-${s.id}`" size="small" appearance="plain" :disabled="deleting" @click="deleteConfirmId = null"><wa-icon name="xmark"></wa-icon></wa-button>
                        <AppTooltip :for="`${uid}-del-no-${s.id}`">{{ $t('sharing.links.cancelDelete') }}</AppTooltip>
                    </template>
                    <LazyRowMenu
                        v-else-if="actionsMenu"
                        :trigger-id="`${uid}-menu-${s.id}`"
                        :label="$t('sharing.links.actionsLabel')"
                        menu-class="share-row-menu"
                        deferred-tooltip
                        @select="onMenuSelect(s, $event)"
                    >
                        <wa-dropdown-item value="copy">
                            <wa-icon slot="icon" name="copy"></wa-icon>{{ $t('sharing.links.copyUrl') }}
                        </wa-dropdown-item>
                        <wa-dropdown-item v-if="isShareOutdated(s)" value="push">
                            <wa-icon slot="icon" name="arrow-up-from-bracket"></wa-icon>{{ $t('sharing.links.pushUpdate') }}
                        </wa-dropdown-item>
                        <wa-dropdown-item value="edit">
                            <wa-icon slot="icon" name="pen"></wa-icon>{{ $t('sharing.links.edit') }}
                        </wa-dropdown-item>
                        <wa-dropdown-item v-if="s.status === 'revoked'" value="unrevoke">
                            <wa-icon slot="icon" name="rotate-left"></wa-icon>{{ $t('sharing.links.unrevoke') }}
                        </wa-dropdown-item>
                        <wa-dropdown-item v-else value="revoke">
                            <wa-icon slot="icon" name="ban"></wa-icon>{{ $t('sharing.links.revoke') }}
                        </wa-dropdown-item>
                        <wa-dropdown-item value="delete" variant="danger">
                            <wa-icon slot="icon" name="trash"></wa-icon>{{ $t('common.actions.delete') }}
                        </wa-dropdown-item>
                    </LazyRowMenu>
                    <template v-else>
                        <wa-button :id="`${uid}-copy-${s.id}`" size="small" appearance="plain" @click="copy(s)"><wa-icon name="copy"></wa-icon></wa-button>
                        <AppTooltip :for="`${uid}-copy-${s.id}`">{{ $t('sharing.links.copyUrl') }}</AppTooltip>
                        <template v-if="isShareOutdated(s)">
                            <wa-button :id="`${uid}-push-${s.id}`" size="small" appearance="plain" variant="warning" @click="store.propagateShare(s.id)"><wa-icon name="arrow-up-from-bracket"></wa-icon></wa-button>
                            <AppTooltip :for="`${uid}-push-${s.id}`">{{ $t('sharing.links.pushUpdateHint') }}</AppTooltip>
                        </template>
                        <wa-button :id="`${uid}-edit-${s.id}`" size="small" appearance="plain" @click="emit('edit', s)"><wa-icon name="pen"></wa-icon></wa-button>
                        <AppTooltip :for="`${uid}-edit-${s.id}`">{{ $t('sharing.links.edit') }}</AppTooltip>
                        <template v-if="s.status === 'revoked'">
                            <wa-button :id="`${uid}-unrevoke-${s.id}`" size="small" appearance="plain" @click="store.revokeShare(s.id, false)"><wa-icon name="rotate-left"></wa-icon></wa-button>
                            <AppTooltip :for="`${uid}-unrevoke-${s.id}`">{{ $t('sharing.links.unrevokeHint') }}</AppTooltip>
                        </template>
                        <template v-else>
                            <wa-button :id="`${uid}-revoke-${s.id}`" size="small" appearance="plain" @click="store.revokeShare(s.id, true)"><wa-icon name="ban"></wa-icon></wa-button>
                            <AppTooltip :for="`${uid}-revoke-${s.id}`">{{ $t('sharing.links.revokeHint') }}</AppTooltip>
                        </template>
                        <wa-button :id="`${uid}-del-${s.id}`" class="share-delete" size="small" appearance="plain" @click="deleteConfirmId = s.id"><wa-icon name="trash"></wa-icon></wa-button>
                        <AppTooltip :for="`${uid}-del-${s.id}`">{{ $t('sharing.links.deleteHint') }}</AppTooltip>
                    </template>
                </div>
            </div>
            <!-- Recent views expand right under their row. -->
            <div v-if="s.id in accesses" class="share-views-panel">
                <p v-if="accesses[s.id] === null" class="muted">{{ $t('sharing.links.loading') }}</p>
                <p v-else-if="!accesses[s.id].length" class="muted">{{ $t('sharing.links.noViews') }}</p>
                <AccessLogList v-else :entries="accesses[s.id]" />
            </div>
        </div>
        <p v-if="!shares.length" class="share-empty muted">{{ $t('sharing.links.empty') }}</p>
    </div>
</template>

<style scoped>
.share-list-head { display: flex; align-items: center; gap: var(--wa-space-xs); }
.share-list-revoke-all { margin-left: auto; flex-shrink: 0; }
.share-list-confirm { display: flex; align-items: center; justify-content: flex-end; flex-wrap: wrap; gap: var(--wa-space-3xs); }
.revoke-confirm-label { font-size: var(--wa-font-size-xs); color: var(--wa-color-warning-60); }
.share-row { padding: var(--wa-space-3xs) 0; }
.share-row + .share-row, .share-list-head + .share-row, .share-list-confirm + .share-row {
    border-top: 1px solid var(--wa-color-surface-border);
}
.share-row-main { display: flex; align-items: center; flex-wrap: wrap; column-gap: var(--wa-space-xs); }
/* Status dot: green active, orange expired, grey revoked. The word is its tooltip. */
.share-status { width: 0.55rem; height: 0.55rem; border-radius: 50%; flex-shrink: 0; }
.share-status--active { background: var(--wa-color-success-fill-loud); }
.share-status--expired { background: var(--wa-color-warning-fill-loud); }
.share-status--revoked { background: var(--wa-color-neutral-fill-loud); }
.share-label {
    flex: 1 1 6rem;
    min-width: 0;
    font-size: var(--wa-font-size-s);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.share-label--none { color: var(--wa-color-text-quiet); font-style: italic; }
/* A link that no longer works: quiet, and struck through. */
.share-row--revoked .share-label, .share-row--expired .share-label {
    color: var(--wa-color-text-quiet);
    text-decoration: line-through;
}
.share-agent-badge { flex-shrink: 0; }
/* Menu mode: one line, only the label gives way. */
.share-row-main--menu { flex-wrap: nowrap; }
.share-row-main--menu > :not(.share-label) { flex-shrink: 0; }
/* LazyRowMenu's shared class pins the menu at the top right of a sidebar row:
   here it sits in the row's flow, at its end. */
.share-row-actions :deep(.share-row-menu) { position: static; }
.share-row:hover :deep(.share-row-menu .sidebar-row-menu-trigger) { opacity: 0.6; }
.share-agent-badge a { color: inherit; }
/* WA's native.css sizes bare <button>s like form controls: reset to inline text. */
.share-views {
    display: inline;
    height: auto;
    padding: 0;
    background: none;
    border: none;
    color: var(--wa-color-text-quiet);
    cursor: pointer;
    font-size: var(--wa-font-size-xs);
    text-decoration: underline dotted;
    white-space: nowrap;
}
.share-row-actions { display: flex; align-items: center; margin-left: auto; }
.share-row-actions wa-button::part(base) { color: var(--wa-color-text-quiet); }
.share-row-actions wa-button[variant="warning"]::part(base) { color: var(--wa-color-warning-fill-loud); }
.share-row-actions wa-button:hover::part(base) { color: var(--wa-color-text-normal); }
.share-row-actions .share-delete:hover::part(base),
.share-row-actions wa-button[variant="danger"]::part(base) { color: var(--wa-color-danger-fill-loud); }
.delete-confirm-label { font-size: var(--wa-font-size-xs); color: var(--wa-color-danger-60); white-space: nowrap; }
/* The fetched log is capped server-side (newest 200); AccessLogList itself
   caps the panel height so a busy link scrolls instead of blowing up the dialog. */
.share-views-panel { margin: var(--wa-space-2xs) 0; font-size: 0.8rem; }
.muted { color: var(--wa-color-text-quiet); }
</style>
