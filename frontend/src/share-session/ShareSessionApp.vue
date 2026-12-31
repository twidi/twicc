<script setup>
import { useI18n } from 'vue-i18n'
const { t, n } = useI18n()
import { ref, reactive, provide, onMounted, onUnmounted, computed, watch } from 'vue'
import ShareItemsList from './ShareItemsList.vue'
import FrameHost from '../components/frames/FrameHost.vue'
import InlineArtifactRuntimeHost from '../inline-artifacts/InlineArtifactRuntimeHost.vue'
import { useFramePoolStore } from '../stores/framePool.js'
import { INLINE_ARTIFACT_CONTEXT } from '../inline-artifacts/context.js'
import { createInlineArtifactRuntime } from '../inline-artifacts/runtime.js'
import { makeShareInlineAdapter } from './inlineAdapter.js'
import { createShareInlineCompletion } from './inlineCompletion.js'
import SharedSubagentView from './SharedSubagentView.vue'
import GlobalMediaPreview from '../components/media/GlobalMediaPreview.vue'
import ShareFooter from './ShareFooter.vue'
import { useDataStore } from '../stores/data'
import { useSettingsStore } from '../stores/settings'
import { getProviderIcon } from '../providers'
import ProviderIcon from '../components/ui/ProviderIcon.vue'
import { makeShareApi, setShareApi } from './shims/shareApi'
import { connectShareLive } from './shims/shareLive'
import { loadViewerPrefs } from './viewerPrefs'

const props = defineProps({ tokenPath: String, meta: Object })

const api = makeShareApi(props.tokenPath); setShareApi(api)
provide('shareApi', api)

const store = useDataStore()
store.sharedSessionId = props.meta.session_id
const settings = useSettingsStore()
const meta = reactive({ ...props.meta })
store.maxDisplayMode = meta.max_display_mode || 'normal'
// A new ceiling changes the wire representation, including already loaded
// bodies, child sessions and pending requests. Start with a clean store.
watch(() => meta.max_display_mode, () => location.reload())
const revoked = ref(false)
const passwordRequired = ref(false)
function closeAccess(needsPassword) {
    passwordRequired.value = needsPassword
    revoked.value = true
    // The link has a password that this viewer did not give: the server answers with its form.
    if (needsPassword) location.reload()
}
const ready = computed(() => meta.ready !== false)

// Seed a session-ish object the reused components read via getSession.
store.setSession({
    id: meta.session_id, provider: meta.provider, project_id: 'share',
    type: meta.inline_artifacts_supported === true ? 'session' : 'subagent',
    title: meta.title || null,
    last_line: meta.last_line, git_directory: null, cwd: null, artifacts_dir: null,
    created_at: meta.created_at, last_updated_at: meta.last_updated_at,
    last_started_at: meta.last_started_at, last_stopped_at: meta.last_stopped_at,
    compacted: meta.compacted === true,
})
// Show-timestamps: the viewer's persisted choice wins (carries across shares);
// otherwise fall back to this share's own default. Detail level is NOT persisted —
// it's re-derived from the share's max on every load (see defaultDisplayMode).
settings.areMessageTimestampsShown = loadViewerPrefs().showTimestamps ?? (meta.show_timestamps !== false)
settings.setDisplayMode(defaultDisplayMode())

const displayModes = computed(() => boundedModes(meta.max_display_mode || 'normal'))
function boundedModes(max) {
    const order = ['conversation', 'simplified', 'normal', 'debug']
    return order.slice(0, order.indexOf(max) + 1)
}
function clampMode(m) { return boundedModes(meta.max_display_mode || 'normal').includes(m) ? m : defaultDisplayMode() }
// Default detail level = the share's max, but never open a viewer straight into
// raw-JSON debug: cap the default at normal (debug stays selectable in the menu).
function defaultDisplayMode() {
    const max = meta.max_display_mode || 'normal'
    return max === 'debug' ? 'normal' : max
}
function displayModeLabel(mode) {
    const keys = { conversation: 'sharing.edit.conversation', simplified: 'sharing.edit.simplified', normal: 'sharing.edit.normal', debug: 'sharing.edit.debug' }
    return keys[mode] ? t(keys[mode]) : mode
}

const providerIcon = computed(() => getProviderIcon(meta.provider))

// Subagent overlay stack (design §8.6). Opening one is reflected in the URL hash
// (#agent=<id>[,<nested>…]) through the History API — the share bundle has no
// router — so browser Back closes the drawer instead of leaving the share page.
const subagentStack = ref([])
const inlinePool = useFramePoolStore()
const inlineAdapter = meta.inline_artifacts_supported === true
    ? makeShareInlineAdapter({ api, tokenPath: props.tokenPath, store,
        canAcceptManifest: manifestRowsReady, onNeedsReconcile: () => beginReconciliation(),
    }) : null
const inlineRuntime = inlineAdapter ? createInlineArtifactRuntime({
    viewId: `share:${props.tokenPath}`, pool: inlinePool, adapter: inlineAdapter,
}) : null
if (inlineRuntime) {
    inlinePool.hostMounted = true
    inlineAdapter.subscribe(manifest => inlineRuntime.reconcile(manifest))
}
provide(INLINE_ARTIFACT_CONTEXT, inlineRuntime ? { sourceSessionId: meta.session_id, runtime: inlineRuntime } : null)
watch(() => revoked.value || !ready.value || meta.include_inline_artifacts === false || subagentStack.value.length > 0,
    suppressed => inlineRuntime?.setActive(!suppressed), { immediate: true, flush: 'sync' })
let disconnectLive = null, disposed = false, mounted = false
const snapshotRowsReady = ref(true)
let reconnectOwner = null, reconnectTimer = null, liveMetaGeneration = 0
const inlineCompletion = inlineAdapter ? createShareInlineCompletion({
    adapter: inlineAdapter, isSnapshot: () => meta.mode === 'snapshot',
    accessClosed: () => revoked.value || !ready.value || meta.include_inline_artifacts === false || !snapshotRowsReady.value,
    onAccessClosed: status => closeAccess(status === 401),
    // Completion uses the same metadata boundary as focus and mode adoption.
    refresh: () => beginReconciliation({ forceRows: false, allowMetaFailure: true, replaceOwner: false }),
}) : null
watch(() => [meta.mode, revoked.value, ready.value, meta.include_inline_artifacts, snapshotRowsReady.value],
    () => inlineCompletion?.accessChanged(), { flush: 'sync' })
watch(() => [meta.mode, revoked.value], syncLiveTransport, { flush: 'sync' })

function manifestRowsReady(wire) {
    const boundary = store.getSession(meta.session_id)?.last_line ?? 0
    return (wire.artifacts || []).every(item => {
        const publication = item.publication
        if (item.source_session_id !== meta.session_id || !Array.isArray(publication) || publication.length !== 4
            || publication[0] !== meta.session_id || !publication.slice(1).every(Number.isInteger)) return true
        return publication[1] <= boundary && !!store.getSessionItem(meta.session_id, publication[1])
    })
}
async function refreshInline() {
    if (!inlineAdapter || disposed || revoked.value) return
    try { await inlineAdapter.refresh() }
    catch (error) {
        if (!disposed && [401, 403, 404].includes(error.status)) closeAccess(error.status === 401)
    }
}
function onWindowFocus() {
    if (meta.mode !== 'snapshot' || disposed) return
    return beginReconciliation({ forceRows: false, allowMetaFailure: true })
}
function stopReconnect() {
    clearTimeout(reconnectTimer)
    reconnectTimer = null
    reconnectOwner?.controller.abort()
    reconnectOwner = null
}
function onReconnect() { return beginReconciliation() }
function beginReconciliation({ forceRows = true, allowMetaFailure = false, replaceOwner = true } = {}) {
    if (disposed || revoked.value) return
    if (!replaceOwner && reconnectOwner) return reconnectOwner.promise
    stopReconnect()
    inlineAdapter?.pauseManifests()
    const owner = { controller: new AbortController(), forceRows, allowMetaFailure, promise: null }
    reconnectOwner = owner
    owner.promise = reconcileReconnect(owner)
    return owner.promise
}
async function reconcileReconnect(owner) {
    const current = () => !disposed && !revoked.value && reconnectOwner === owner && !owner.controller.signal.aborted
    if (!current()) return
    const retry = () => {
        if (current()) reconnectTimer = setTimeout(() => {
            reconnectTimer = null
            owner.promise = reconcileReconnect(owner)
        }, 1000)
    }
    try {
        const metaGeneration = liveMetaGeneration
        let fresh
        try { fresh = await api.fetchMeta({ signal: owner.controller.signal }) }
        catch (error) {
            // Completion can finish an already-authorized placement during meta503.
            // The adapter still buffers every publication without a cached source row.
            if (!owner.allowMetaFailure || !snapshotRowsReady.value || [401, 403, 404].includes(error.status)) throw error
        }
        if (!current()) return
        if (fresh) {
            const { last_line: lastLine, ...freshState } = fresh
            // A newer channel decision must not be undone by an older HTTP response.
            if (metaGeneration === liveMetaGeneration) Object.assign(meta, freshState)
            if (fresh.ready === false) { retry(); return }
            if (owner.forceRows || !snapshotRowsReady.value || lastLine !== store.getSession(meta.session_id)?.last_line) {
                snapshotRowsReady.value = false
                const metadata = await api.fetchItemsMetadata(null, { signal: owner.controller.signal })
                if (!current()) return
                store.initSessionItemsFromMetadata(meta.session_id, metadata)
                const boundary = metadata.reduce((line, row) => Math.max(line, row.line_num), lastLine)
                store.setSession({ ...store.getSession(meta.session_id), last_line: boundary })
                meta.last_line = boundary
                snapshotRowsReady.value = true
            }
        }
        await inlineAdapter?.refresh({ signal: owner.controller.signal })
        if (!current()) return
        const resumed = inlineAdapter?.resumeManifests(manifestRowsReady) ?? true
        if (!resumed) { owner.forceRows = true; retry(); return }
        reconnectOwner = null
    } catch (error) {
        if (!current()) return
        if ([401, 403, 404].includes(error.status)) {
            closeAccess(error.status === 401)
            stopReconnect()
        } else retry()
    }
}

function seedAgentSession(id, slug = null) {
    // Seed the subagent as a store session so the reused SessionItem dispatch can
    // resolve its provider (subagents inherit the root's) AND its display label.
    // Without it getSession returns null → provider undefined → every item falls to
    // UnknownEntry ("Unhandled event").
    store.setSession({
        ...store.getSession(id),
        id, type: 'subagent', provider: meta.provider, slug: slug || store.getSession(id)?.slug || null,
        project_id: 'share', title: null, last_line: 0,
        git_directory: null, cwd: null, artifacts_dir: null,
    })
}

function agentUrl(stack) {
    const base = location.pathname + location.search
    return stack.length ? `${base}#agent=${stack.join(',')}` : base
}
function openSubagent(agentId) {
    if (!store.getSession(agentId)) seedAgentSession(agentId)
    subagentStack.value.push(agentId)
    history.pushState({ shareAgentStack: [...subagentStack.value] }, '', agentUrl(subagentStack.value))
}
function closeSubagent() { history.back() }                                  // pop one → popstate syncs
function clearSubagents() { if (subagentStack.value.length) history.go(-subagentStack.value.length) }
function onPopState(e) {
    subagentStack.value = Array.isArray(e.state?.shareAgentStack) ? e.state.shareAgentStack : []
}

if (ready.value && meta.include_subagents) {
    provide('openSubagent', openSubagent)
    // On at setup only; a live share_meta may turn it off for good (onMeta).
    store.runStatesAvailable = true
    const linkFetch = store.beginAgentFetch(meta.session_id)
    api.fetchSubagents().then((links) => {
        store.applyAgentSnapshot(meta.session_id, links, linkFetch)
        // Seed each subagent's slug so the drawer names them like the owner UI
        // (see utils/agentLabel.js — the snapshot's own display name wins).
        for (const l of links) if (l.agent_id) seedAgentSession(l.agent_id, l.agent_slug)
    }).catch(() => {})
}
provide('sessionActive', ref(true))
provide('sharedSessionId', meta.session_id)
// A snapshot (or a share closed under the viewer) is a frozen transcript: no tool
// can be running, so the reused tree drops its running spinners / result polling.
// Live shares keep the real state (tool-states fetch + WS share_tool_state).
provide('transcriptFrozen', computed(() => meta.mode !== 'live' || revoked.value))

onMounted(() => {
    mounted = true
    window.addEventListener('popstate', onPopState)
    window.addEventListener('focus', onWindowFocus)
    refreshInline()
    // Anchor a base history entry (stack empty), then re-open any agents encoded in
    // the URL on load/reload — so Back from a deep-linked agent returns to the session.
    const hash = /#agent=([^&]*)/.exec(location.hash)
    history.replaceState({ shareAgentStack: [] }, '', location.pathname + location.search)
    if (meta.include_subagents && hash && hash[1]) {
        for (const id of hash[1].split(',').filter(Boolean)) openSubagent(id)
    }
    syncLiveTransport()
})
function syncLiveTransport() {
    if (!mounted || disposed) return
    if (revoked.value) stopReconnect()
    // Compute readiness suspends execution, but the channel owns readiness recovery.
    if (revoked.value || meta.mode !== 'live') {
        disconnectLive?.()
        disconnectLive = null
        store.setLiveAssistantTurn(meta.session_id, false)
        return
    }
    if (!disconnectLive) {
        disconnectLive = connectShareLive({
            tokenPath: props.tokenPath, sessionId: meta.session_id,
            // The consumer forwards subagent traffic too — route by the message's
            // own session_id, never assume the root.
            onInlineArtifacts: manifest => { if (!disposed && !revoked.value) inlineAdapter?.acceptManifest(manifest) },
            onReconnect,
            onItems: (items, sid, updatedMetadata) => store.addSessionItems(sid || meta.session_id, items, updatedMetadata),
            // Fresh meta can carry a TIGHTENED max_display_mode: re-clamp the
            // viewer's current mode so the select never sits on a now-invalid value.
            onMeta: (m) => {
                liveMetaGeneration++
                const modeChanged = m.mode !== undefined && m.mode !== meta.mode
                if (modeChanged) inlineAdapter?.pauseManifests()
                const { last_line: lastLine, ...freshState } = m
                Object.assign(meta, freshState)
                if (!modeChanged && lastLine !== undefined) meta.last_line = lastLine
                if (modeChanged) beginReconciliation()
                // include_subagents turned off live: no run state is relayed any
                // more, so stop reading the stored ones (never back on before reload).
                if (store.runStatesAvailable && !m.include_subagents) store.disableRunStates(meta.session_id)
                store.setSession({ ...store.getSession(meta.session_id),
                    last_started_at: meta.last_started_at, last_stopped_at: meta.last_stopped_at,
                })
                settings.setDisplayMode(clampMode(settings.displayMode))
            },
            onToolState: (m) => store.setToolState(
                m.session_id, m.tool_use_id, m.result_count, m.completed_at,
                m.error ?? null, m.extra ?? null, m.tool_result_line_nums || [],
            ),
            // Assistant-turn indicator: inject/drop the reused "<Provider> is
            // thinking" synthetic message (root session only).
            onProcessState: (m) => store.setLiveAssistantTurn(meta.session_id, m.state === 'assistant_turn'),
            // A subagent spawned live becomes openable (seed its link + session so
            // the tool card's "View Agent" resolves it).
            onAgentIdle: (msg) => store.markAgentIdle(msg.agent_session_id, msg.agent_stopped_at, msg.root_session_id),
            onAgentStopped: (msg) => store.markAgentStopped(msg.agent_session_id, msg.stopped_at, msg.root_session_id),
            onAgentRunState: (msg) => store.setAgentRunState(msg),
            onAgentInteraction: (msg) => store.setAgentInteraction(msg),
            onAgentLink: (link) => {
                if (!link?.agent_id) return
                store.addAgentLink(meta.session_id, link)
                seedAgentSession(link.agent_id, link.agent_slug)
            },
            onClosed: (reason) => { closeAccess(reason === 'password_required'); stopReconnect(); store.setLiveAssistantTurn(meta.session_id, false) },
        })
    }
}
onUnmounted(() => {
    disposed = true
    stopReconnect()
    disconnectLive?.()
    window.removeEventListener('popstate', onPopState)
    window.removeEventListener('focus', onWindowFocus)
    inlineCompletion?.dispose()
    inlineRuntime?.dispose()
    if (inlineRuntime) inlinePool.hostMounted = false
})
</script>

<template>
    <div class="share-shell">
        <header class="share-header glass-sticky">
            <div class="share-title">
                <ProviderIcon v-if="providerIcon" :provider="meta.provider" />
                <strong>{{ meta.title || $t('sharing.session.fallbackTitle') }}</strong>
            </div>
            <wa-button id="share-menu-trigger" size="small" appearance="plain" class="share-menu-button">
                <wa-icon name="bars" :label="$t('sharing.session.viewOptions')"></wa-icon>
            </wa-button>
            <wa-popover for="share-menu-trigger" placement="bottom-end" class="share-menu">
                <div class="share-menu-content">
                    <label v-if="displayModes.length > 1" class="share-menu-field">{{ $t('sharing.session.detailLevel') }}
                        <wa-select size="small" :value="settings.displayMode"
                                   @change.stop="settings.setDisplayMode($event.target.value)">
                            <wa-option v-for="m in displayModes" :key="m" :value="m">{{ displayModeLabel(m) }}</wa-option>
                        </wa-select>
                    </label>
                    <wa-switch size="small" :checked="settings.areMessageTimestampsShown"
                               @change.stop="settings.setMessageTimestampsShown($event.target.checked)">{{ $t('sharing.session.showTimestamps') }}</wa-switch>
                    <!-- Above: per-share view options. Below: the viewer's own -->
                    <!-- persisted preferences (carry across every share). -->
                    <wa-divider></wa-divider>
                    <label class="share-menu-field">{{ $t('settings.general.colorScheme.label') }}
                        <wa-select size="small" :value="settings._colorScheme"
                                   @change.stop="settings.setColorScheme($event.target.value)">
                            <wa-option value="system">{{ $t('settings.general.colorScheme.system') }}</wa-option>
                            <wa-option value="light">{{ $t('settings.general.colorScheme.light') }}</wa-option>
                            <wa-option value="dark">{{ $t('settings.general.colorScheme.dark') }}</wa-option>
                        </wa-select>
                    </label>
                    <label class="share-menu-field">{{ $t('sharing.session.fontSize', { size: n(settings.getFontSize) }) }}
                        <wa-slider size="small" :min.prop="12" :max.prop="32" :step.prop="1"
                                   :value.prop="settings.getFontSize"
                                   @input.stop="settings.setFontSize($event.target.value)"></wa-slider>
                    </label>
                </div>
            </wa-popover>
        </header>

        <wa-callout v-if="revoked && !passwordRequired" variant="warning" class="share-banner">
            {{ $t('sharing.session.unavailable') }}
        </wa-callout>

        <wa-callout v-else-if="!ready" variant="neutral" class="share-banner">
            {{ $t('sharing.session.preparing') }}
        </wa-callout>

        <ShareItemsList
            v-else
            :session-id="meta.session_id"
            :last-line="meta.last_line"
        />

        <Transition name="subagent-drawer">
            <SharedSubagentView v-if="ready && subagentStack.length"
                :stack="subagentStack" @close="closeSubagent" @clear="clearSubagents" />
        </Transition>

        <InlineArtifactRuntimeHost v-if="inlineRuntime" :runtime="inlineRuntime" :pool="inlinePool" :fullscreen-z-index="19" />
        <FrameHost v-if="inlineRuntime" :z-tiers="{ base: 2, overlay: 11, fullscreen: 18 }" />
        <GlobalMediaPreview />
        <ShareFooter class="glass-sticky" />
    </div>
</template>

<style>
/* App-shell layout: the viewer fills the viewport so the transcript list scrolls
   INTERNALLY. The VirtualScroller needs a bounded-height parent (it uses
   height:100% + overscroll-behavior:contain); without one it grows to full
   content height and swallows the wheel over the content, leaving only the page
   margins scrollable. This mirrors the SPA's SessionItemsList flex chain. */
html, body { height: 100%; margin: 0; }
/* Dynamic viewport so the pinned footer stays within the visible area even as
   mobile browser chrome shows/hides (matches the HTML-artifact share shell). */
#app { height: 100vh; height: 100dvh; }
.share-shell { position: relative; max-width: 60rem; margin: 0 auto; padding: 0 1rem; height: 100%;
    display: flex; flex-direction: column; }
.share-header { flex: 0 0 auto; display: flex; justify-content: space-between;
    align-items: center; gap: 1rem; }
/* Full-bleed glass bars. Both the header and the footer are glass (the .glass-sticky layer of glass.css:
   the tinted translucent fill with its blur, painted by ::before); the layer is pushed to the viewport
   edges with margin-inline: calc(50% - 50vw), while the content stays within the centered .share-shell
   (max-width 60rem). The page never scrolls vertically (the transcript scrolls internally), so 50vw has
   no scrollbar gap. Same height for both. */
.share-header, .share-footer { --share-bar-height: 3rem; min-height: var(--share-bar-height);
    position: relative; z-index: 1; }
.share-header::before, .share-footer::before { margin-inline: calc(50% - 50vw); }
.share-header::before { border-bottom: 1px solid var(--glass-border); box-shadow: var(--depth-2); }
.share-footer::before { border-top: 1px solid var(--glass-border);
    box-shadow: 0 -2px 8px -4px color-mix(in oklab, var(--wa-color-brand-60) 25%, transparent); }
/* Indented to roughly line up with the transcript cards. Kept on the title, not
   .share-header, so the header box stays centred and the full-bleed ::before
   surface/shadow still reaches both viewport edges. */
.share-title { display: flex; align-items: center; gap: .5rem; min-width: 0; padding-left: 1.5rem; }
.share-title strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.share-menu-button { flex: 0 0 auto; }
.share-menu-content { display: flex; flex-direction: column; gap: .75rem; min-width: 13rem; }
/* Neutralise the divider's own block margin so only the flex gap spaces it. */
.share-menu-content wa-divider { margin-block: 0; }
.share-menu-field { display: flex; flex-direction: column; gap: .3rem;
    font-size: var(--wa-font-size-s); font-weight: 600; }
.share-menu-field wa-select { font-weight: 400; }
.share-menu-field wa-slider { margin-top: .5rem; }
.share-banner { flex: 0 0 auto; }
/* A card, like the chat of the app (.panel-card, surfaces.css): inside it the surface token is
   transparent, so the lit looks of the tool cards, quotes and details show instead of an opaque fill. */
.share-items-list { flex: 1 1 auto; min-height: 0; display: flex; flex-direction: column;
    overflow: hidden; position: relative; margin-block: .5rem; }
.share-items-list .session-items { flex: 1; min-height: 0; }
/* Print: let everything flow (the scroller still only renders its virtualized
   window, but at least it isn't clipped to one viewport). */
@media print {
    html, body, #app, .share-shell { height: auto; }
    .share-items-list, .share-items-list .session-items { overflow: visible; min-height: 0; }
    .share-header, .share-footer { display: none; }
}
</style>
