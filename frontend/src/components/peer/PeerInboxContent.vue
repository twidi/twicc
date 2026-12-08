<script setup>
/**
 * PeerInboxContent — the body of the peer inbox: the filters (peer, project,
 * text), the pending peer requests, the inbound messages awaiting review and
 * the recent history. One component for every place the inbox shows: the
 * PeerInboxDialog and the home's "Peer inbox" module. A change here reaches
 * both.
 *
 * `active` says the inbox is on screen: the dialog passes its `open`, the home
 * module `true`. While inactive, no request leaves (project list, searches).
 *
 * The home module turns off `filters` (no filter row, so no search) and
 * `soloTitle` (a section alone shows no title: the titles only tell the
 * sections apart), and sets `historyLimit`: the history keeps its first rows,
 * then the `history-more` slot (a link to the full inbox). The pending
 * requests and the messages awaiting review are never cut: they are the
 * actions.
 *
 * Emits `review(messageId)` on a message row and `open-manager` on a pending
 * request row; the host decides what follows (the dialog closes itself first).
 * Exposes `selectedPeerId`: the host's "New message" uses it as the default
 * recipient.
 *
 * The root has `display: contents`: in the dialog, the blocks sit directly in
 * the dialog body, as before the extraction.
 */
import { ref, computed, watch, onBeforeUnmount } from 'vue'
import { useDataStore } from '../../stores/data'
import { usePeersStore } from '../../stores/peers'
import { useProjectMark } from '../../composables/useProjectMark'
import { apiFetch } from '../../utils/api'
import { debounce } from '../../utils/debounce'
import { isProjectlessProjectId } from '../../utils/projectless.js'
import { PROJECTLESS_PROJECT_ID } from '../../constants'
import {
    buildPeerInboxSearchUrl,
    peerInboxFiltersActive,
    peerInboxSelectablePeers,
    peerInboxSelectableProjects,
    peerInboxVisibleMessages,
    peerInboxView,
} from '../../utils/peerInboxFilter'
import PeerInboxRow from './PeerInboxRow.vue'
import ProjectMark from '../project/ProjectMark.vue'
import ProjectSelectOptions from '../project/ProjectSelectOptions.vue'

const props = defineProps({
    active: Boolean,
    // The peer, project and text filters. Without them, no search ever runs.
    filters: { type: Boolean, default: true },
    // A section alone keeps its title. Off: titles only when several sections show.
    soloTitle: { type: Boolean, default: true },
    // The history rows shown, at most. Null: all of them.
    historyLimit: { type: Number, default: null },
    // The rows' routing lines (see PeerInboxRow's showRoutes).
    routes: { type: Boolean, default: true },
})
const emit = defineEmits(['review', 'open-manager'])

const dataStore = useDataStore()
const peersStore = usePeersStore()
const selectedPeerId = ref('')
// Always "All projects" when the inbox opens: a filter pre-set from the
// current route would hide messages the user never asked to hide.
const selectedProjectId = ref('')
const textFilter = ref('')
const filteredMessages = ref([])
const searching = ref(false)
const searchError = ref('')
const historyHasMore = ref(false)
let searchGeneration = 0
let searchController = null

const pendingRequests = computed(() => peersStore.pendingRequests)
const selectablePeers = computed(() =>
    peerInboxSelectablePeers(peersStore.peers, peersStore.messages)
)
// The same wa-select + ProjectSelectOptions as the review dialog's delivery
// pickers (non-stale, non-archived, each repository's worktrees listed under
// it), restricted to the projects that own messages — themselves or through
// a worktree — so the list stays short. The set comes from the server, which
// resolves reply chains over the whole history; it is fetched when the inbox
// becomes active and again whenever the messages change. Picking a repository
// matches it and its worktrees; picking a worktree matches only that worktree
// (server-side `project_scope_ids`).
const projectIdsWithMessages = ref(new Set())
const selectableProjects = computed(() =>
    peerInboxSelectableProjects(
        dataStore.getListableProjects.filter(p => !p.archived && !p.stale),
        projectIdsWithMessages.value,
        dataStore.getWorktreesOf,
    )
)

// The projectless project is never in the listable projects: the select offers
// it apart, only while it owns messages.
const includeProjectless = computed(() => projectIdsWithMessages.value.has(PROJECTLESS_PROJECT_ID))

async function loadProjectIdsWithMessages() {
    try {
        const response = await apiFetch('/api/peer-messages/projects/')
        if (!response.ok) return
        const payload = await response.json()
        projectIdsWithMessages.value = new Set(payload.project_ids || [])
    } catch {
        // The filter keeps its last list; the next activation or message refreshes it.
    }
}

// A project that just lost its last message (or a worktree that did) leaves
// the list: fall back to "All projects" rather than keep a filter the select
// no longer offers.
watch([selectableProjects, projectIdsWithMessages], () => {
    const id = selectedProjectId.value
    if (!id) return
    if (isProjectlessProjectId(id)) {
        if (!includeProjectless.value) selectedProjectId.value = ''
        return
    }
    const project = dataStore.getProject(id)
    const parentId = project?.worktree_of || null
    const offered = parentId
        ? projectIdsWithMessages.value.has(id) && selectableProjects.value.some(p => p.id === parentId)
        : selectableProjects.value.some(p => p.id === id)
    if (!offered) selectedProjectId.value = ''
})
// Icon + dot of the selected project for the select's own button (a wa-select
// shows the option's label as plain text, never its rendered content).
const { iconUrl: projectIconUrl, dotColor: projectDotColor } = useProjectMark(selectedProjectId)
const filtersActive = computed(() =>
    peerInboxFiltersActive(selectedPeerId.value, textFilter.value, selectedProjectId.value)
)
const activeMessages = computed(() => {
    if (filtersActive.value) return filteredMessages.value
    return peerInboxVisibleMessages(peersStore.messages, peersStore.peers)
})
const inboxView = computed(() => peerInboxView(activeMessages.value, filtersActive.value))
const receivedMessages = computed(() => inboxView.value.received)
const history = computed(() => inboxView.value.history)
const shownHistory = computed(() => (props.historyLimit === null ? history.value : history.value.slice(0, props.historyLimit)))
const historyCut = computed(() => shownHistory.value.length < history.value.length)
const emptyMessage = computed(() => inboxView.value.emptyMessage)
const showResults = computed(() => !searching.value && !searchError.value)
const showTitles = computed(() => props.soloTitle || [
    pendingRequests.value.length > 0,
    showResults.value && receivedMessages.value.length > 0,
    showResults.value && history.value.length > 0,
].filter(Boolean).length > 1)

function invalidateSearch() {
    searchGeneration += 1
    searchController?.abort()
    searchController = null
}

async function searchMessages(generation) {
    if (!props.active || !filtersActive.value || generation !== searchGeneration) return
    const controller = new AbortController()
    searchController = controller
    try {
        const response = await apiFetch(
            buildPeerInboxSearchUrl(selectedPeerId.value, textFilter.value, selectedProjectId.value),
            { signal: controller.signal },
        )
        if (!response.ok) throw new Error(`Search failed with status ${response.status}`)
        const payload = await response.json()
        if (generation !== searchGeneration || controller.signal.aborted) return
        filteredMessages.value = payload.messages || []
        historyHasMore.value = !!payload.history_has_more
    } catch (error) {
        if (controller.signal.aborted || generation !== searchGeneration) return
        searchError.value = 'peer.inbox.searchError'
    } finally {
        if (generation === searchGeneration) {
            searching.value = false
            searchController = null
        }
    }
}

const debouncedSearch = debounce(() => searchMessages(searchGeneration), 300)

function prepareSearch(immediate) {
    debouncedSearch.cancel()
    invalidateSearch()
    filteredMessages.value = []
    historyHasMore.value = false
    searchError.value = ''
    if (!props.active || !filtersActive.value) {
        searching.value = false
        return
    }
    searching.value = true
    if (immediate) searchMessages(searchGeneration)
    else debouncedSearch()
}

watch(selectedPeerId, () => prepareSearch(true))
watch(selectedProjectId, () => prepareSearch(true))
watch(textFilter, () => prepareSearch(false))
// Immediate: the home module is active from its mount on.
watch(() => props.active, (active) => {
    if (active) {
        loadProjectIdsWithMessages()
        if (filtersActive.value) prepareSearch(true)
        return
    }
    debouncedSearch.cancel()
    invalidateSearch()
    searching.value = false
}, { immediate: true })
watch(
    () => peersStore.messages.map(message =>
        `${message.id}:${message.status}:${message.title}:${message.text_preview}`
    ).join('|'),
    () => {
        if (!props.active) return
        loadProjectIdsWithMessages()
        if (filtersActive.value) prepareSearch(true)
    },
)

onBeforeUnmount(() => {
    debouncedSearch.cancel()
    invalidateSearch()
})

defineExpose({ selectedPeerId })
</script>

<template>
    <div class="peer-inbox-content">
        <div v-if="filters" class="pi-filters">
            <wa-select v-model="selectedPeerId" size="small" class="pi-filter-peer">
                <wa-option value="">{{ $t('peer.inbox.allPeers') }}</wa-option>
                <wa-option
                    v-for="peer in selectablePeers" :key="peer.id"
                    :value="peer.id" :label="peersStore.peerLabel(peer.id)"
                >{{ peersStore.peerLabel(peer.id) }}</wa-option>
            </wa-select>
            <wa-select v-model="selectedProjectId" size="small" class="pi-filter-project">
                <ProjectMark
                    v-if="selectedProjectId"
                    slot="start"
                    style="--project-mark-icon-size: var(--wa-space-m); --project-mark-size: 0.75em"
                    :icon-url="projectIconUrl"
                    :color="projectDotColor"
                />
                <wa-option value="">{{ $t('peer.inbox.allProjects') }}</wa-option>
                <ProjectSelectOptions
                    :projects="selectableProjects" include-worktrees
                    :only-worktree-ids="projectIdsWithMessages"
                    :include-projectless="includeProjectless"
                />
            </wa-select>
            <wa-input
                size="small" class="pi-filter-text" :placeholder="$t('peer.inbox.filter')"
                with-clear
                :value="textFilter"
                @input="textFilter = $event.target.value"
            ></wa-input>
        </div>

        <div v-if="searching" class="pi-searching" role="status" aria-live="polite">
            <wa-spinner></wa-spinner>
            <span>{{ $t('peer.inbox.searching') }}</span>
        </div>
        <wa-callout v-else-if="searchError" variant="danger" size="small">
            {{ $t(searchError) }}
        </wa-callout>

        <template v-if="pendingRequests.length">
            <h4 v-if="showTitles" class="pi-section-title">{{ $t('peer.inbox.pendingRequests') }}</h4>
            <button
                v-for="peer in pendingRequests" :key="peer.id"
                type="button" class="pi-row pi-row--clickable"
                @click="emit('open-manager')"
            >
                <wa-icon name="user-plus" class="pi-row__icon"></wa-icon>
                <span class="pi-row__title">{{ peer.remote_display_name || $t('peer.common.unnamedInstance') }}</span>
                <span class="pi-row__meta">{{ peer.base_url }}</span>
                <span class="pi-row__hint">{{ $t('peer.inbox.reviewInManager') }}</span>
            </button>
        </template>

        <template v-if="showResults">
            <template v-if="receivedMessages.length">
                <h4 v-if="showTitles" class="pi-section-title">{{ $t('peer.inbox.awaitingReview') }}</h4>
                <PeerInboxRow
                    v-for="message in receivedMessages" :key="message.id"
                    :message="message" :show-status="false" :show-routes="routes"
                    @click="emit('review', message.id)"
                />
            </template>

            <template v-if="history.length">
                <h4 v-if="showTitles" class="pi-section-title">{{ $t('peer.inbox.history') }}</h4>
                <!-- Re-openable: a resolved message stays readable, and a delivered
                     one can be routed again (wrong session picked, draft cleared). -->
                <PeerInboxRow
                    v-for="message in shownHistory" :key="message.id"
                    :message="message" :show-routes="routes"
                    @click="emit('review', message.id)"
                />
                <slot v-if="historyCut" name="history-more" />
                <wa-callout v-if="historyHasMore" variant="neutral" size="small">
                    {{ $t('peer.inbox.resultLimit') }}
                </wa-callout>
            </template>

            <p v-if="emptyMessage" class="pi-empty">{{ emptyMessage }}</p>
        </template>
    </div>
</template>

<style scoped>
.peer-inbox-content { display: contents; }
.pi-filters {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    margin-bottom: var(--wa-space-s);
}
.pi-filter-peer,
.pi-filter-project { flex: 0 1 30%; min-width: 0; }
.pi-filter-text { flex: 1 1 auto; min-width: 0; }
.pi-searching {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    min-height: 2.5rem;
    color: var(--wa-color-text-quiet);
}
.pi-searching wa-spinner { font-size: 1rem; }
/* Callouts sitting directly in the inbox body own their separation from the
   blocks around them, whatever renders next to them (see PeersManagerDialog). */
.peer-inbox-content > wa-callout { margin-block: var(--wa-space-s); }
.pi-section-title {
    margin: var(--wa-space-l) 0 var(--wa-space-s);
    border-bottom: 2px solid var(--wa-color-surface-border);
    padding-bottom: 0.35rem;
}
.pi-section-title:first-of-type { margin-top: 0; }
.pi-empty { color: var(--wa-color-text-quiet); }

.pi-row {
    display: flex;
    align-items: center;
    gap: var(--wa-space-s);
    width: 100%;
    padding: var(--wa-space-xs) 0;
    border-bottom: 1px solid var(--wa-color-surface-border);
    min-width: 0;
    background: none;
    border-left: none;
    border-right: none;
    border-top: none;
    color: inherit;
    font: inherit;
    text-align: left;
}
.pi-row:last-of-type { border-bottom: none; }
.pi-row--clickable { cursor: pointer; }
.pi-row--clickable:hover { background: var(--glass-item-hover); }

.pi-row__icon { color: var(--wa-color-text-quiet); flex-shrink: 0; }
.pi-row__title { font-weight: 600; flex-shrink: 0; }
.pi-row__meta {
    color: var(--wa-color-text-quiet);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
}
.pi-row__hint { margin-left: auto; color: var(--wa-color-text-quiet); font-size: 0.8rem; flex-shrink: 0; }

/* Narrow: one filter per line. The viewport in the dialog; the home module
   also stacks them by its own width (see PeerInboxModule). */
@media (max-width: 520px) {
    .pi-filters { align-items: stretch; flex-direction: column; }
    .pi-filter-peer,
    .pi-filter-project,
    .pi-filter-text { width: 100%; }
}
</style>
