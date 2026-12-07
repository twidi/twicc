<script setup>
// Home module: the composer of the chat (MessageInput, whole: snippets, agent
// settings, attachments) with a project selector, to start a session from the
// home. Any later change of the composer applies here too.
//
// The module shows one draft, its "slot":
// - Empty slot: a virtual draft (store.createDraftSession `virtual`), in the
//   store only, never stored nor listed, in the most active project. Choosing
//   another project replaces it, at no cost.
// - From its first character or attachment, the draft is materialized: stored
//   and listed like any draft. Choosing another project moves it
//   (store.moveDraftToProject), text and attachments kept.
// - Send opens the session; Cancel deletes the draft; "Keep as draft" leaves it
//   among the drafts. Each empties the slot. A draft sent or deleted elsewhere
//   empties it too.
// - The "Drafts" menu lists every draft; one picked shows in the slot (the
//   previous one stays a draft).
// The slot's draft id survives a reload (localStorage, per browser like the
// drafts). Files and text dropped anywhere on the home go to this composer
// (HomeView, useComposerDrop).
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, useId, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { useDataStore } from '../../../stores/data'
import { usePickerScope } from '../../../composables/usePickerScope'
import { handleDraftNeedsTitle, requestRenameDialog } from '../../../composables/draftTitleRequest.js'
import { PROJECTLESS_PROJECT_ID } from '../../../constants'
import { getSessionDisplayName } from '../../../utils/sessionTitle.js'
import { isProjectlessProjectId } from '../../../utils/projectless.js'
import { PROJECTLESS_ICON_SRC } from '../../../utils/projectlessIcon'
import { HOME_COMPOSER_DRAFT_KEY, HOME_COMPOSER_DROP_TARGET, draftPreview, sortDraftsByRecency, userDrafts } from '../../../utils/homeComposer.js'
import MessageInput from '../../message/MessageInput.vue'
import ProjectBadge from '../../project/ProjectBadge.vue'
import ProjectMark from '../../project/ProjectMark.vue'
import NewSessionProjectPicker from '../../project/NewSessionProjectPicker.vue'

const { n } = useI18n()
const router = useRouter()
const store = useDataStore()
const { newSessionProjects } = usePickerScope()
const draftsMenuId = `home-composer-drafts-${useId()}`

const draftId = ref(null)
const session = computed(() => (draftId.value ? store.getSession(draftId.value) : null))
const projectId = computed(() => session.value?.project_id || '')
// "New session in <project>", or "New <projectless> session": the link is the
// part of the sentence that opens the project picker, where each language puts it.
const isProjectless = computed(() => isProjectlessProjectId(projectId.value))
const targetKeypath = computed(() => (isProjectless.value
    ? 'home.modules.composer.newProjectlessSession'
    : 'home.modules.composer.newSessionIn'))
const composerRef = ref(null)

// The most active project (the selectable projects come ordered by activity),
// read when the slot empties: never while the user works in it.
function defaultProjectId() {
    return newSessionProjects.value[0]?.id || PROJECTLESS_PROJECT_ID
}

function rememberDraft(id) {
    if (id) localStorage.setItem(HOME_COMPOSER_DRAFT_KEY, id)
    else localStorage.removeItem(HOME_COMPOSER_DRAFT_KEY)
}

/** Leave the current draft (a virtual one goes away) and show `nextId`. */
function showDraft(nextId) {
    const previousId = draftId.value
    if (previousId && previousId !== nextId) store.discardVirtualDraft(previousId)
    draftId.value = nextId
}

/** Empty the slot: a new virtual draft in `targetProjectId` (default: the most active project). */
function emptySlot(targetProjectId = defaultProjectId()) {
    rememberDraft(null)
    showDraft(store.createDraftSession(targetProjectId, undefined, null, { virtual: true }))
}

function init() {
    const storedId = localStorage.getItem(HOME_COMPOSER_DRAFT_KEY)
    const stored = storedId ? store.getSession(storedId) : null
    if (stored?.draft && !stored.virtual) showDraft(storedId)
    else emptySlot()
}

// The selectable projects arrive with the home data: wait for them, so the
// empty slot starts in the most active project.
let stopInitWatch = null
onMounted(() => {
    if (store.projectsLoaded) {
        init()
        return
    }
    stopInitWatch = watch(() => store.projectsLoaded, (loaded) => {
        if (!loaded) return
        stopInitWatch()
        stopInitWatch = null
        init()
    })
})

onBeforeUnmount(() => {
    stopInitWatch?.()
    if (draftId.value) store.discardVirtualDraft(draftId.value)
})

// First character or attachment: the virtual draft becomes a real one.
const hasContent = computed(() => !!draftId.value
    && (!!store.getDraftMessage(draftId.value)?.message || store.getAttachmentCount(draftId.value) > 0))
watch(hasContent, (content) => {
    if (!content || !session.value?.virtual) return
    store.materializeDraft(draftId.value)
    rememberDraft(draftId.value)
})

// The draft was sent or deleted elsewhere (or by Cancel here): empty the slot.
watch(() => !!session.value?.draft, (isDraft) => {
    if (draftId.value && !isDraft) emptySlot()
})

function onProjectChange(nextProjectId) {
    if (!nextProjectId || nextProjectId === projectId.value) return
    if (session.value?.virtual) emptySlot(nextProjectId)
    else store.moveDraftToProject(draftId.value, nextProjectId)
}

function onNeedsTitle() {
    const id = draftId.value
    handleDraftNeedsTitle(id, projectId.value, () => requestRenameDialog(id))
}

function onSent({ sessionId, projectId: sentProjectId }) {
    rememberDraft(null)
    router.push({ name: 'projects-session', params: { projectId: sentProjectId, sessionId } })
}

function onKeepDraft() {
    emptySlot()
}

// ── Drafts menu ─────────────────────────────────────────────────────────────
// The count reads the root-session index the sidebar already keeps; the
// entries (sorted, with their first line) are built only while the menu is open.
const draftCount = computed(() => userDrafts(store.rootSessions).length)
const draftsMenuOpen = ref(false)
const draftEntries = computed(() => {
    if (!draftsMenuOpen.value) return []
    return sortDraftsByRecency(userDrafts(store.rootSessions)).map(draft => ({
        id: draft.id,
        projectId: draft.project_id,
        title: getSessionDisplayName(draft),
        preview: draftPreview(store.getDraftMessage(draft.id)?.message),
    }))
})

function onDraftSelect(event) {
    const id = event.detail?.item?.value
    if (!id || id === draftId.value || !store.getSession(id)?.draft) return
    showDraft(id)
    rememberDraft(id)
    nextTick(() => composerRef.value?.requestFocus?.())
}

// ── Drop target ─────────────────────────────────────────────────────────────
// Files and text dropped anywhere on the home come here (HomeView).
const dropTarget = inject(HOME_COMPOSER_DROP_TARGET, shallowRef(null))
const ownTarget = {
    sessionId: () => draftId.value,
    insertText: text => composerRef.value?.insertTextAtCursor(text),
}
dropTarget.value = ownTarget
onBeforeUnmount(() => {
    if (dropTarget.value === ownTarget) dropTarget.value = null
})
</script>

<template>
    <!-- No module title: the composer speaks for itself. One card, with the look
         of the home's cards, holds the project, the drafts and the composer. -->
    <div class="composer-module">
        <div v-if="session" class="composer-module-card">
            <div class="composer-module-top">
                <!-- "New session in <project>" or "New <projectless> session": the
                     link reads as a link, not a button, and opens the new-session
                     project picker (the rail's "+"): projectless session, new
                     project, worktrees and their creation. -->
                <i18n-t tag="span" class="composer-module-target" scope="global" :keypath="targetKeypath">
                    <template #target>
                        <NewSessionProjectPicker class="composer-module-project" placement="bottom-start" @select-project="onProjectChange">
                            <template #trigger>
                                <button slot="trigger" type="button" class="composer-module-project-trigger">
                                    <span v-if="isProjectless" class="composer-module-projectless">
                                        <ProjectMark :icon-url="PROJECTLESS_ICON_SRC" />
                                        {{ $t('home.modules.composer.projectless') }}
                                    </span>
                                    <ProjectBadge v-else :project-id="projectId" :trust="false" />
                                    <wa-icon name="chevron-down" class="composer-module-project-caret" aria-hidden="true"></wa-icon>
                                </button>
                            </template>
                        </NewSessionProjectPicker>
                    </template>
                </i18n-t>
                <wa-dropdown
                    v-if="draftCount"
                    placement="bottom-end"
                    class="composer-module-drafts"
                    @wa-show.self="draftsMenuOpen = true"
                    @wa-after-hide.self="draftsMenuOpen = false"
                    @wa-select="onDraftSelect"
                >
                    <wa-button :id="draftsMenuId" slot="trigger" variant="neutral" appearance="plain" size="small" with-caret>
                        <wa-icon slot="start" name="file-pen"></wa-icon>
                        {{ $t('home.modules.composer.drafts', { count: n(draftCount) }, draftCount) }}
                    </wa-button>
                    <wa-dropdown-item v-for="draft in draftEntries" :key="draft.id" :value="draft.id" class="composer-draft-item">
                        <span class="composer-draft">
                            <span class="composer-draft-head">
                                <ProjectBadge :project-id="draft.projectId" :trust="false" class="composer-draft-project" />
                                <span class="composer-draft-title">{{ draft.title }}</span>
                            </span>
                            <span v-if="draft.preview" class="composer-draft-preview">{{ draft.preview }}</span>
                        </span>
                        <wa-icon
                            v-if="draft.id === draftId"
                            slot="details"
                            name="pen"
                            :label="$t('home.modules.composer.current')"
                            :title="$t('home.modules.composer.current')"
                        ></wa-icon>
                    </wa-dropdown-item>
                </wa-dropdown>
            </div>
            <!-- Keyed on the project too: a moved draft remounts the composer, which
                 reads the agent settings resolved for its new project. -->
            <MessageInput
                ref="composerRef"
                :key="`${draftId}:${projectId}`"
                :session-id="draftId"
                :project-id="projectId"
                :autofocus="false"
                stay-on-cancel
                keep-draft-action
                :collapsible="false"
                class="composer-module-input"
                @needs-title="onNeedsTitle"
                @sent="onSent"
                @keep-draft="onKeepDraft"
                @request-expand="composerRef?.expand()"
            />
        </div>
    </div>
</template>

<style scoped>
/* The module takes the span the user chose; the card stays at a readable
   width, centered in it. Its look is the home cards' one (block-card colours,
   wa-card border and radius), as HomeProjectTreeGroup. */
/* The module's width decides the card's padding (below). */
.composer-module {
    container: composer-module / inline-size;
}

/* `--composer-module-padding`: the space between the card's edges and its content, the same on every side (the
   sentence's top, the input's sides and bottom). It grows with the module: more room around a wide composer. */
.composer-module-card {
    --composer-module-padding: var(--wa-space-s);
    max-width: 50rem;
    margin-inline: auto;
    padding-top: var(--composer-module-padding);
    background-color: var(--block-card-bg);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}

/* The project and the drafts, aligned with the textarea (the composer's own
   inline padding). */
/* One line of text high, with or without the drafts button (as high as the line, below): the gap to the input
   never changes. Its content lines up with the inside of the text area's border: the text at the left, the
   drafts caret at the right (see below). When the sentence and the drafts button do not fit on one line (a long
   project or worktree name), the button goes to a line of its own, still at the right. */
.composer-module-top {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    column-gap: var(--wa-space-s);
    row-gap: var(--wa-space-2xs);
    min-height: 1lh;
    /* The gap above is measured to the top of the capitals, as the card's other gaps to their content: the line's
       room above its capitals ((1lh - 1cap) / 2) is taken back. */
    margin-top: calc((1cap - 1lh) / 2);
    /* The gap to the input grows with the card's padding, by as much (none at the smallest padding). */
    margin-bottom: calc(var(--composer-module-padding) - var(--wa-space-s));
    padding-inline: calc(var(--composer-module-padding) + var(--wa-form-control-border-width));
}

/* "New session in" then the project, as a link: no button look. */
/* The sentence: its words and the link. Centered, not baseline-aligned: the
   link's baseline would be its icon's. */
.composer-module-target {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    min-width: 0;
    max-width: 100%;
    white-space: nowrap;
}

/* Same layout as a ProjectBadge: mark, then the word. */
.composer-module-projectless {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
}

/* A native button shown as a link. Web Awesome's native styles give every <button> the form-control height
   (styles/native.css): the link is as high as its text. */
.composer-module-project-trigger {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-3xs);
    /* It can get narrower than its names (its dropdown has no box: it is the sentence's flex item): the
       names end with an ellipsis. */
    min-width: 0;
    max-width: 100%;
    height: auto;
    padding: 0;
    border: none;
    background: none;
    font: inherit;
    color: var(--wa-color-text-link);
    cursor: pointer;
    text-decoration: underline;
    text-decoration-color: color-mix(in oklab, currentColor 40%, transparent);
    text-underline-offset: 0.2em;
}

.composer-module-project-trigger:hover {
    text-decoration-color: currentColor;
}

.composer-module-project-trigger:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
    border-radius: var(--wa-border-radius-s);
}

.composer-module-project-caret {
    flex: none;
    font-size: 0.75em;
}

/* The drafts button (its dropdown has no box: the button is the row's flex item): at the right, on the
   sentence's line or on its own. Its caret ends at the row's edge. The button's padding and border (styles of
   wa-button: `--wa-form-control-padding-inline`, `--wa-border-width-s`) go past the edge, its hover background
   with them. */
.composer-module-drafts wa-button {
    flex: none;
    margin-inline-start: auto;
    margin-inline-end: calc(-1 * (var(--wa-form-control-padding-inline) + var(--wa-border-width-s)));
}

/* The drafts button: as high as the line (the project link's height), not the form-control height. */
.composer-module-drafts wa-button::part(base) {
    height: auto;
    min-height: 0;
    padding-block: 0;
    line-height: inherit;
}

/* The card gives the background and the radius. */
.composer-module-input {
    background: transparent;
    border-radius: inherit;
}
@container composer-module (width >= 32rem) {
    .composer-module-card {
        --composer-module-padding: var(--wa-space-m);
    }
}
@container composer-module (width >= 44rem) {
    .composer-module-card {
        --composer-module-padding: var(--wa-space-l);
    }
}

/* The input's sides and bottom: the card's padding (its top keeps the room of the focus ring). */
.composer-module-card .composer-module-input {
    padding-inline: var(--composer-module-padding);
    padding-bottom: var(--composer-module-padding);
}

.composer-draft {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-3xs);
    min-width: 0;
    max-width: 24rem;
}

.composer-draft-head {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    min-width: 0;
}

.composer-draft-project {
    flex: none;
}

.composer-draft-title,
.composer-draft-preview {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.composer-draft-title {
    color: var(--wa-color-text-quiet);
}

.composer-draft-preview {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}
</style>
