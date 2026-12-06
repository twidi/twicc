<script setup>
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import { useI18n } from 'vue-i18n'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
const { t } = useI18n()
// WorktreeDialog.vue - Dialog to start a session in a git worktree of a
// project: either CREATE a new worktree (the "New" tab) or OPEN an EXISTING
// worktree of the repo that has no session yet (the "Existing" tab).
// A single mounted instance serves every project row: the parent project is
// passed to open(project), not as a prop. Emits `resolved` with the worktree's
// project (created, adopted, or already-known) — the caller opens the session.
import { ref, computed, watch, nextTick, onBeforeUnmount, useId } from 'vue'
import { useDataStore } from '../../stores/data'
import { useSettingsStore } from '../../stores/settings'
import { autoFocusInput } from '../../utils/autoFocusInput'
import { useHelpStore } from '../../stores/help'
import { apiFetch } from '../../utils/api'
import { expandWorktreeTemplate } from '../../utils/worktreePath'
import DirectoryPickerPopup from '../files/DirectoryPickerPopup.vue'
import ProjectBadge from './ProjectBadge.vue'
import TabBar from '../ui/TabBar.vue'
import FilterableSelect from '../ui/FilterableSelect.vue'

const props = defineProps({
    moveSessionId: { type: String, default: null },
    canUseDiskWorktree: { type: Function, default: null },
})
const isMove = computed(() => !!props.moveSessionId)
let moveOpening = 0

function currentMoveOpening() {
    const opening = moveOpening
    const sessionId = props.moveSessionId
    return () => !sessionId || (moveOpening === opening && props.moveSessionId === sessionId)
}

const emit = defineEmits(['resolved', 'hide', 'after-hide'])

const store = useDataStore()
const settingsStore = useSettingsStore()
const helpStore = useHelpStore()

const dialogRef = ref(null)
const branchInputRef = ref(null)
const createButtonRef = ref(null)

// Parent project (set by open()); the worktree is created from / adopted into
// its repo.
const parentProject = ref(null)

// Active tab: 'new' (create a worktree) or 'existing' (pick one on disk).
const activeTab = ref('new')

const localBranch = ref('')
const localPath = ref('')
const localStartFrom = ref('')
const branches = ref([]) // [{ name, checked_out }]
const isCreating = ref(false)
const errorMessage = ref('')

// --- Existing-worktree tab state ---------------------------------------------
const worktrees = ref([]) // enriched entries from GET .../worktrees/
const worktreesLoaded = ref(false) // fetched once per open (lazy, on first show)
const loadingWorktrees = ref(false)
const existingError = ref('')
const selectedPath = ref('')
const visibleWorktrees = computed(() => isMove.value
    ? worktrees.value.map(resolveMoveWorktree).filter(Boolean)
    : worktrees.value)
const selectedWorktree = computed(() => visibleWorktrees.value.find(wt => wt.path === selectedPath.value))
const isOpening = ref(false)

// --- Path auto-fill -----------------------------------------------------------
// When a base worktree directory is available (the project's own setting, the
// global default, or a folder picked via the directory picker), the path's last
// segment tracks the branch name automatically — no manual "Append" click.
// `pathBase` is that parent directory; `pathAutoFill` is true while we own the
// path. Typing in the path field by hand hands control back to the user (auto
// off, the "Append" button takes over as a fallback); the picker re-arms it.
const pathBase = ref('')
const pathAutoFill = ref(false)

// Unique form ID per instance to avoid conflicts when multiple dialog instances coexist in the DOM
const instanceId = useId()
const formId = `worktree-new-form-${instanceId}`


const trimmedBranch = computed(() => localBranch.value.trim())

// True when the typed branch name doesn't match any local branch (=> git will
// create it with -b, and the "start from" select becomes meaningful).
const branchIsNew = computed(
    () => !!trimmedBranch.value && !branches.value.some(b => b.name === trimmedBranch.value)
)

// Branch suggestions: the full list when the field is empty (so existing
// branches are discoverable as soon as the dialog opens), then filtered by the
// typed text (case-insensitive). Hidden once the field is an exact match.
const branchSuggestions = computed(() => {
    const typed = trimmedBranch.value.toLowerCase()
    if (branches.value.some(b => b.name === trimmedBranch.value)) return []
    if (!typed) return branches.value
    return branches.value.filter(b => b.name.toLowerCase().includes(typed))
})

const pathPlaceholder = computed(() => {
    const root = parentProject.value?.git_root || '/path/to/repo'
    return t('project.worktrees.pathExample', { path: `${root}/.worktrees/<branch>` })
})

// Branch name turned into a single safe folder name (the project convention:
// slashes and whitespace become dashes, e.g. "feature/add-x" → "feature-add-x").
const branchDirName = computed(() =>
    trimmedBranch.value
        .replace(/[/\s]+/g, '-')
        .replace(/-+/g, '-')
        .replace(/^[-.]+|[-.]+$/g, '')
)

// "Append branch name" is offered when both fields are usable and the path
// doesn't already end with the resolved folder name. With auto-fill on, the
// segment is always present, so this stays hidden — it only resurfaces as a
// manual fallback once the user has taken control of the path field.
const canAppendBranch = computed(() => {
    const dir = branchDirName.value
    const base = localPath.value.trim().replace(/\/+$/, '')
    return !!dir && !!base && !base.endsWith(`/${dir}`)
})

// Join a base directory and a (possibly empty) branch folder segment, dropping
// any trailing slashes on the base. An empty segment yields the bare base.
function joinPath(base, seg) {
    const b = (base || '').replace(/\/+$/, '')
    return seg ? `${b}/${seg}` : b
}

function appendBranchToPath() {
    if (!canAppendBranch.value) return
    localPath.value = joinPath(localPath.value.trim(), branchDirName.value)
}

// Auto-fill: while in auto mode, keep the path as `<base>/<branch-folder>` as the
// user types the branch, replacing the last segment (not appending). Falls back
// to the bare base when the branch is emptied.
watch(branchDirName, (seg) => {
    if (!pathAutoFill.value || !pathBase.value) return
    localPath.value = joinPath(pathBase.value, seg)
})

// Shown under the path field when no base directory could be resolved (no
// per-project worktree directory and no global default) and the user hasn't
// typed or picked a path yet — points them to where a default can be set.
const showNoDefaultHint = computed(() => !pathBase.value && !localPath.value.trim())

/**
 * Set form attribute on the create button when the dialog opens (or the New
 * tab is (re)shown). wa-button doesn't expose `form` as a property, so we must
 * use setAttribute.
 */
function syncFormState() {
    nextTick(() => {
        if (createButtonRef.value) {
            createButtonRef.value.setAttribute('form', formId)
        }
    })
}

// Guard the dialog's show/after-show handlers against events bubbling up from
// child wa-select (its dropdown emits the same wa-show / wa-after-show events).
function handleDialogShow(e) {
    if (e.target !== dialogRef.value) return
    syncFormState()
}

function invalidateMoveOpening() {
    if (isMove.value) moveOpening++
}

onBeforeUnmount(invalidateMoveOpening)

function handleDialogHide(event) {
    invalidateMoveOpening()
    emit('hide', event)
}

function handleDialogAfterShow(e) {
    if (e.target !== dialogRef.value) return
    if (activeTab.value === 'new') autoFocusInput(branchInputRef.value)
}

// Tab switch: track the active tab, lazily load the worktree list the first
// time the Existing tab is shown, and re-bind the create button's form when
// the New tab comes back (it unmounts while Existing is active).
function onTabShow(e) {
    const name = e.detail?.name
    if (!name) return
    activeTab.value = name
    if (name === 'existing') {
        if (!worktreesLoaded.value) {
            worktreesLoaded.value = true
            fetchWorktrees()
        }
    } else if (name === 'new') {
        syncFormState()
    }
}

async function fetchBranches() {
    branches.value = []
    const projectId = parentProject.value?.id
    if (!projectId) return
    let response
    try {
        response = await apiFetch(`/api/projects/${projectId}/branches/`)
    } catch (error) {
        return // autocomplete just stays empty; creation still works
    }
    if (!response.ok) return
    const data = await response.json()
    // Guard against a stale response after the dialog was reopened for
    // another project while the fetch was in flight.
    if (parentProject.value?.id !== projectId) return
    branches.value = Array.isArray(data.branches) ? data.branches : []
}

async function fetchWorktrees({ preserveError = false } = {}) {
    const projectId = parentProject.value?.id
    if (!projectId) return
    const moveSessionId = props.moveSessionId
    const search = moveSessionId ? `?${new URLSearchParams({ move_session_id: moveSessionId })}` : ''
    const isCurrentMoveOpening = currentMoveOpening()
    const isCurrent = () => isCurrentMoveOpening() && parentProject.value?.id === projectId
    loadingWorktrees.value = true
    if (!preserveError) existingError.value = ''
    worktrees.value = []
    selectedPath.value = ''
    let response
    try {
        response = await apiFetch(`/api/projects/${projectId}/worktrees/${search}`)
    } catch (error) {
        if (isCurrent()) {
            if (!preserveError) existingError.value = localUiMessage('project.worktrees.loadFailed')
            loadingWorktrees.value = false
        }
        return
    }
    // Drop a stale response (dialog reopened for another project mid-flight).
    if (!isCurrent()) return
    if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        if (!isCurrent()) return
        if (!preserveError) {
            existingError.value = remoteUiMessage(data, data.error || localUiMessage('project.worktrees.loadFailed'))
        }
        loadingWorktrees.value = false
        return
    }
    const data = await response.json()
    if (!isCurrent()) return
    worktrees.value = Array.isArray(data.worktrees) ? data.worktrees : []
    loadingWorktrees.value = false
}

// Initial value for the path field: the project's own absolute worktree
// directory if set, else the global template expanded against this project
// (resolving placeholders and any "../"), else empty. When non-empty it becomes
// the auto-fill base, so the branch folder is appended live as the user types
// the branch.
function resolveInitialWorktreePath(project) {
    if (!project) return ''
    const projDir = (project.worktree_directory || '').trim()
    if (projDir) return projDir
    return expandWorktreeTemplate(settingsStore.getWorktreeDirectoryTemplate || '', project)
}

/**
 * Open the dialog for the given parent project (the repo to create a worktree
 * of, or whose existing worktrees to pick from). Always lands on the New tab.
 */
function open(project) {
    moveOpening++
    parentProject.value = project
    // First time the user opens the worktree dialog, surface the worktree
    // help (with the dismiss switch) over it. No-ops once seen.
    if (!isMove.value) {
        helpStore.maybeAutoShow('worktrees', {
            platform: settingsStore._isTouchDevice ? 'mobile' : 'desktop',
            os: settingsStore.os,
            enabledProviders: settingsStore.enabledProviders,
        })
    }
    activeTab.value = 'new'
    // New tab
    localBranch.value = ''
    const initialPath = resolveInitialWorktreePath(project)
    localPath.value = initialPath
    // Arm auto-fill only when we actually resolved a base directory; the branch
    // folder will then be appended/replaced live as the user types.
    pathBase.value = initialPath
    pathAutoFill.value = !!initialPath
    localStartFrom.value = ''
    errorMessage.value = ''
    isCreating.value = false
    // Existing tab (lazy: fetched the first time it is shown)
    worktrees.value = []
    worktreesLoaded.value = false
    loadingWorktrees.value = false
    existingError.value = ''
    selectedPath.value = ''
    isOpening.value = false
    syncFormState()
    fetchBranches()
    if (dialogRef.value) {
        dialogRef.value.open = true
    }
}

function close() {
    invalidateMoveOpening()
    if (dialogRef.value) {
        dialogRef.value.open = false
    }
}

function onBranchInput(event) {
    localBranch.value = event.target.value
}

function onPathInput(event) {
    localPath.value = event.target.value
    // Hand control back to the user: stop auto-deriving the last segment so we
    // never overwrite what they are typing. The "Append" button is the fallback.
    pathAutoFill.value = false
}

// The directory picker selected a folder: treat it as a fresh base and re-arm
// auto-fill. If the picked folder already ends with the current branch segment
// (the user clicked the worktree folder itself), unwrap it so we don't end up
// with `<base>/<branch>/<branch>`.
function onPickerPath(picked) {
    const trimmed = (picked || '').replace(/\/+$/, '')
    const seg = branchDirName.value
    const base = seg && trimmed.endsWith(`/${seg}`)
        ? trimmed.slice(0, -(seg.length + 1))
        : trimmed
    pathBase.value = base
    pathAutoFill.value = true
    localPath.value = joinPath(base, seg)
}

function applySuggestion(suggestion) {
    if (suggestion.checked_out) return
    localBranch.value = suggestion.name
    branchInputRef.value?.focus()
}

// Options of the "Start from" picker: Current HEAD first, then the branches in
// the order given by the backend (most recently committed first).
const startFromOptions = computed(() => [
    { value: '', label: t('project.worktrees.currentHead') },
    ...branches.value.map(b => ({ value: b.name, label: b.name })),
])

// Options of the "Existing worktree" picker, in the backend order.
const worktreeOptions = computed(() =>
    visibleWorktrees.value.map(wt => ({
        value: wt.path,
        label: wt.branch || worktreeLeaf(wt),
        tag: optionTag(wt),
        disabled: !wt.usable,
    })),
)

// Last path segment — the display name for a detached worktree (no branch).
function worktreeLeaf(wt) {
    const p = wt.relative_path || wt.path || ''
    const seg = p.split('/').filter(Boolean).pop()
    return seg || p
}

// Short, muted tag shown after the branch in the dropdown: "unavailable" when
// the worktree's folder is gone, "detached" when it has no branch, else none.
function optionTag(wt) {
    if (!wt.usable) return t('project.worktrees.unavailableTag')
    if (!wt.branch) return t('project.worktrees.detachedTag')
    return ''
}

function resolveMoveWorktree(wt) {
    const sourceId = store.getSession(props.moveSessionId)?.project_id
    if (!wt.usable || wt.archived || !sourceId) return null

    const paths = [wt.path, wt.canonical_path, wt.registered_directory, wt.ordinary_registered_directory]
        .filter(Boolean)
    if (paths.includes(store.getProject(sourceId)?.directory)) return null

    const id = wt.destination_id || wt.registration_id
    const registered = store.getProject(id)
    const ordinary = wt.ordinary_registration_id && store.getProject(wt.ordinary_registration_id)
    if (id === sourceId || ordinary?.id === sourceId || registered?.archived) return null
    if (ordinary && !paths.includes(ordinary.directory)) return null
    if (registered && !paths.includes(registered.directory)) return null
    if (!registered && (wt.destination_id || wt.project_id)) return null

    if (!registered && Object.values(store.projects).some(project => paths.includes(project.directory))) {
        return null
    }

    const row = { ...wt, destination_id: registered ? id : null }
    return props.canUseDiskWorktree?.(row, wt.destination_id) ? row : null
}

function onSelectWorktree(path) {
    selectedPath.value = visibleWorktrees.value.some(wt => wt.path === path) ? path : ''
}

async function handleCreate() {
    if (isCreating.value) return

    const branch = trimmedBranch.value
    const path = localPath.value.trim()
    if (!branch) {
        errorMessage.value = localUiMessage('project.worktrees.branchRequired')
        return
    }
    if (!path || !path.startsWith('/')) {
        errorMessage.value = localUiMessage('project.worktrees.absolutePathRequired')
        return
    }

    const isCurrent = currentMoveOpening()
    isCreating.value = true
    errorMessage.value = ''

    const body = {
        ...(isMove.value ? { move_session_id: props.moveSessionId } : {}),
        path,
        branch,
        // Never leak a previously selected start-from into an existing-branch
        // submission (the field is hidden in that case).
        start_from: branchIsNew.value && localStartFrom.value ? localStartFrom.value : null,
    }

    let response
    try {
        response = await apiFetch(`/api/projects/${parentProject.value.id}/worktrees/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        })
    } catch (error) {
        if (!isCurrent()) return
        errorMessage.value = localUiMessage('project.worktrees.networkError')
        isCreating.value = false
        return
    }

    if (!response.ok) {
        const data = await response.json()
        if (!isCurrent()) return
        errorMessage.value = remoteUiMessage(data, data.error || localUiMessage('project.worktrees.createFailed'))
        isCreating.value = false
        return
    }

    const createdProject = await response.json()
    // Required before emitting: the follow-up flow (trust gate, draft session
    // settings resolution) reads the project from the store; the later WS
    // broadcast is an idempotent upsert.
    if (isCurrent() || !store.getProject(createdProject.id)) store.addProject(createdProject)
    if (!isCurrent()) return
    isCreating.value = false
    emit('resolved', createdProject)
    if (isCurrent()) close()
}

// Move can use a project already registered and eligible. Ordinary session
// creation adopts it so the backend can link it to the repo and unarchive it.
async function handleOpenExisting() {
    const wt = selectedWorktree.value
    if (!wt || isOpening.value) return
    const isCurrent = currentMoveOpening()
    if (isMove.value && wt.destination_id) {
        emit('resolved', store.getProject(wt.destination_id))
        if (isCurrent()) close()
        return
    }

    isOpening.value = true
    existingError.value = ''

    let response
    try {
        response = await apiFetch(`/api/projects/${parentProject.value.id}/worktrees/adopt/`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                path: wt.path,
                ...(isMove.value ? { move_session_id: props.moveSessionId } : {}),
            }),
        })
    } catch (error) {
        if (!isCurrent()) return
        existingError.value = localUiMessage('project.worktrees.networkError')
        isOpening.value = false
        return
    }

    if (!response.ok) {
        const data = await response.json().catch(() => ({}))
        if (!isCurrent()) return
        existingError.value = remoteUiMessage(data, data.error || localUiMessage('project.worktrees.openFailed'))
        if (isMove.value && response.status === 409) await fetchWorktrees({ preserveError: true })
        if (isCurrent()) isOpening.value = false
        return
    }

    const project = await response.json()
    if (isCurrent() || !store.getProject(project.id)) store.addProject(project)
    if (!isCurrent()) return
    isOpening.value = false
    emit('resolved', project)
    if (isCurrent()) close()
}

defineExpose({
    open,
    close,
})
</script>

<template>
    <wa-dialog ref="dialogRef" :label="$t('project.worktrees.title')" class="worktree-dialog" @wa-show="handleDialogShow" @wa-after-show="handleDialogAfterShow" @wa-hide.self="handleDialogHide" @wa-after-hide.self="emit('after-hide', $event)">
        <!-- Header: title with the parent project's badge pinned to the right,
             then the action description as a larger subtitle underneath. The
             badge gives the project context at a glance (same treatment as
             ProjectEditDialog's header). -->
        <div slot="label" class="dialog-title">
            <div class="dialog-title-main">
                <span class="dialog-title-text">{{ $t('project.worktrees.title') }}</span>
                <ProjectBadge
                    v-if="parentProject"
                    :project-id="parentProject.id"
                    class="dialog-title-badge"
                />
            </div>
            <span class="dialog-title-subtitle">{{ $t(isMove ? 'project.worktrees.moveDescription' : 'project.worktrees.description') }}</span>
        </div>

        <TabBar :active="activeTab" @wa-tab-show="onTabShow" class="worktree-tabs">
            <wa-tab panel="new">{{ $t('project.worktrees.newTab') }}</wa-tab>
            <wa-tab panel="existing">{{ $t('project.worktrees.existingTab') }}</wa-tab>

            <wa-tab-panel name="new">
                <form :id="formId" class="dialog-content" @submit.prevent="handleCreate">
                    <div class="form-group">
                        <label class="form-label">{{ $t('project.worktrees.branchLabel') }}</label>
                        <!-- eslint-disable @intlify/vue-i18n/no-raw-text -- This placeholder is a literal branch name example. -->
                        <wa-input
                            ref="branchInputRef"
                            :value.prop="localBranch"
                            @input="onBranchInput"
                            placeholder="feature/my-branch"
                        ></wa-input>
                        <!-- eslint-enable @intlify/vue-i18n/no-raw-text -->
                        <div v-if="branchSuggestions.length > 0" class="branch-suggestions">
                            <button
                                v-for="suggestion in branchSuggestions"
                                :key="suggestion.name"
                                type="button"
                                class="branch-suggestion"
                                :class="{ 'branch-suggestion-disabled': suggestion.checked_out }"
                                :disabled="suggestion.checked_out"
                                @click="applySuggestion(suggestion)"
                            >
                                <wa-icon name="code-branch" auto-width></wa-icon>
                                <span class="branch-suggestion-name">{{ suggestion.name }}</span>
                                <span v-if="suggestion.checked_out" class="branch-suggestion-hint">{{ $t('project.worktrees.branchInUse') }}</span>
                            </button>
                        </div>
                        <div class="form-hint">
                            {{ $t('project.worktrees.branchHint') }}
                        </div>
                    </div>

                    <div class="form-group">
                        <label class="form-label">{{ $t('project.worktrees.pathLabel') }}</label>
                        <div class="directory-input-row">
                            <wa-input
                                :value.prop="localPath"
                                @input="onPathInput"
                                :placeholder="pathPlaceholder"
                                class="directory-input"
                            ></wa-input>
                            <DirectoryPickerPopup
                                :model-value="localPath"
                                @update:model-value="onPickerPath"
                                :fallback-path="parentProject?.git_root || ''"
                            />
                        </div>
                        <div class="form-hint">
                            {{ $t('project.worktrees.pathHint') }}
                        </div>
                        <div v-if="showNoDefaultHint" class="form-hint path-no-default-hint">
                            <wa-icon name="circle-info" auto-width></wa-icon>
                            <span>
                                {{ $t('project.worktrees.noDefaultHint') }}
                            </span>
                        </div>
                        <wa-button
                            v-if="canAppendBranch"
                            type="button"
                            class="append-branch-btn"
                            variant="neutral"
                            size="small"
                            @click="appendBranchToPath"
                        >
                            <wa-icon slot="start" name="plus"></wa-icon>
                            {{ $t('project.worktrees.appendBranch', { branch: branchDirName }) }}
                        </wa-button>
                    </div>

                    <div v-if="branchIsNew && branches.length > 0" class="form-group">
                        <label class="form-label">{{ $t('project.worktrees.startFrom') }}</label>
                        <FilterableSelect
                            v-model="localStartFrom"
                            :options="startFromOptions"
                            size="small"
                        />
                        <div class="form-hint">{{ $t('project.worktrees.startFromHint') }}</div>
                    </div>

                    <wa-callout v-if="errorMessage" variant="danger" size="small" class="error-callout">
                        {{ resolveUiMessage(errorMessage) }}
                    </wa-callout>
                </form>
            </wa-tab-panel>

            <wa-tab-panel name="existing">
                <div class="existing-panel">
                    <div v-if="loadingWorktrees" class="existing-status">
                        <wa-spinner></wa-spinner>
                        <span>{{ $t('project.worktrees.loading') }}</span>
                    </div>

                    <template v-else>
                        <div v-if="visibleWorktrees.length" class="form-group">
                            <div class="form-hint">{{ $t(isMove ? 'project.worktrees.moveExistingHint' : 'project.worktrees.existingHint') }}</div>
                            <FilterableSelect
                                :model-value="selectedWorktree?.path || ''"
                                :label="$t('project.worktrees.selectPlaceholder')"
                                :options="worktreeOptions"
                                :placeholder="$t('project.worktrees.selectPlaceholder')"
                                @update:model-value="onSelectWorktree"
                            />
                            <div v-if="selectedWorktree" class="form-hint worktree-path-hint">{{ selectedWorktree.path }}</div>
                        </div>
                        <div v-else-if="!existingError" class="existing-empty">
                            {{ $t(isMove ? 'project.worktrees.moveEmpty' : 'project.worktrees.noExisting') }}
                        </div>
                    </template>

                    <wa-callout v-if="existingError" variant="danger" size="small" class="error-callout">
                        {{ resolveUiMessage(existingError) }}
                    </wa-callout>
                </div>
            </wa-tab-panel>
        </TabBar>

        <div slot="footer" class="dialog-footer">
            <wa-button variant="neutral" appearance="outlined" @click="close" :disabled="isCreating || isOpening">
                {{ $t('common.actions.cancel') }}
            </wa-button>
            <wa-button
                v-if="activeTab === 'new'"
                ref="createButtonRef"
                type="submit"
                variant="brand"
                :loading="isCreating"
                :disabled="isCreating"
            >
                {{ $t(isMove ? 'project.worktrees.moveCreate' : 'project.worktrees.create') }}
            </wa-button>
            <wa-button
                v-else
                variant="brand"
                :loading="isOpening"
                :disabled="!selectedWorktree || isOpening"
                @click="handleOpenExisting"
            >
                {{ $t(isMove ? 'project.worktrees.moveSelect' : 'project.worktrees.openSession') }}
            </wa-button>
        </div>
    </wa-dialog>
</template>

<style scoped>
.worktree-dialog {
    --width: min(550px, calc(100vw - 2rem));
}

.dialog-content {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-m);
}

/* Tabs sit directly under the header; trim the panels' default padding so the
   form/list align with the dialog body. */
.worktree-tabs wa-tab-panel::part(base) {
    padding-block: var(--wa-space-m) 0;
    padding-inline: 0;
}

.dialog-title {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-3xs);
    min-width: 0;
}

/* Title row: "Worktree" on the left, the parent project's badge pinned to
   the right edge (margin-left:auto). The gap is the minimum separation kept
   when a long badge leaves no free space. */
.dialog-title-main {
    display: flex;
    align-items: center;
    gap: var(--wa-space-m);
    flex-wrap: wrap;
    min-width: 0;
}

/* Project badge pinned to the right of the title — a touch smaller; min/max
   keep long names ellipsized rather than overflowing the header. */
.dialog-title-badge {
    margin-left: auto;
    font-size: 0.85em;
    min-width: 0;
    max-width: 100%;
}

/* Action description under the title. Larger than a small path line, since it
   no longer carries the project name (that moved to the badge). */
.dialog-title-subtitle {
    font-size: var(--wa-font-size-m);
    font-weight: var(--wa-font-weight-normal);
    color: var(--wa-color-text-quiet);
}

.form-group {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-xs);
}

.form-label {
    font-size: var(--wa-font-size-s);
    font-weight: var(--wa-font-weight-semibold);
}

.form-hint {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}

/* "No default worktree directory" notice: icon + text on one row, the icon
   pinned to the first line. */
.path-no-default-hint {
    display: flex;
    align-items: flex-start;
    gap: var(--wa-space-2xs);
}

.path-no-default-hint wa-icon {
    margin-top: 0.15em;
    flex-shrink: 0;
}

.directory-input-row {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
}

.directory-input {
    flex: 1;
    min-width: 0;
}

/* -- Branch autocomplete ------------------------------------------------------ */
.branch-suggestions {
    display: flex;
    flex-direction: column;
    max-height: 160px;
    overflow-y: auto;
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-m);
}

.branch-suggestion {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    padding: var(--wa-space-2xs) var(--wa-space-xs);
    background: none;
    border: none;
    cursor: pointer;
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-base);
    text-align: left;
}

.branch-suggestion:hover:not(:disabled) {
    background: var(--wa-color-surface-alt);
}

.branch-suggestion-disabled {
    cursor: not-allowed;
    color: var(--wa-color-text-quiet);
}

.branch-suggestion-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.branch-suggestion-hint {
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}

.append-branch-btn {
    margin-top: var(--wa-space-2xs);
    align-self: flex-start;
    max-width: 100%;
}

.append-branch-btn::part(label) {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

/* -- Existing-worktree tab ---------------------------------------------------- */
.existing-panel {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
}

.existing-status {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-m) 0;
    color: var(--wa-color-text-quiet);
}

.existing-empty {
    padding: var(--wa-space-l) var(--wa-space-s);
    text-align: center;
    color: var(--wa-color-text-quiet);
}

/* The selected worktree's absolute path, shown under the select for
   confirmation; wraps rather than overflowing the dialog. */
.worktree-path-hint {
    word-break: break-all;
}

.dialog-footer {
    display: flex;
    gap: var(--wa-space-s);
    justify-content: flex-end;
    width: 100%;
}
</style>
