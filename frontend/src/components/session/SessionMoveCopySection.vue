<script setup>
/**
 * SessionMoveCopySection - the optional file copy of a projectless session move.
 *
 * A checkbox enables the copy of the session folder into the destination. The
 * user picks the target folder in the destination tree, and can add one new
 * subfolder name (created at copy time, not before). The preview tree shows
 * the conflicts, with one "Overwrite" checkbox each, and the excluded entries.
 *
 * All state lives in the move controller (`move.state.copy`): this component
 * only calls `setCopyEnabled`, `setCopyTarget`, `toggleOverwrite`,
 * `selectAllOverwrite` and `clearOverwrite`.
 *
 * The folder chooser is inline, inside the move form: an Enter key in it never
 * submits the move.
 */
import { computed, ref, watch } from 'vue'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { apiFetch } from '../../utils/api'
import { readDirectoryListing } from '../../utils/directoryListing'
import FileTreePanel from '../files/FileTreePanel.vue'
import ProjectlessPathText from '../project/ProjectlessPathText.vue'
import CopyPreviewTree from './CopyPreviewTree.vue'

const props = defineProps({
    move: { type: Object, required: true },
    // Absolute path of the session folder.
    sourcePath: { type: String, default: '' },
    // The destination project (`id`, `directory`).
    destination: { type: Object, default: null },
})
const s = props.move.state

const chooserOpen = ref(false)
const tree = ref(null)
const treeLoading = ref(false)
const treeError = ref(null)
const selectedDir = ref('')
const subfolder = ref('')
const subfolderError = ref(null)
let treeRequest = 0

const rootPath = computed(() => props.destination?.directory || null)
const treeUrl = path => `/api/projects/${encodeURIComponent(props.destination.id)}/directory-tree/` +
    `?path=${encodeURIComponent(path)}&directories_only=1`

const copyError = computed(() => s.copy.error &&
    resolveUiMessage(remoteUiMessage(s.copy.error, localUiMessage('backend.sessionMove.failed'))))

// Another destination, or the end of the copy: the chooser belongs to the old tree.
watch([() => props.destination?.id, () => s.copy.enabled], () => closeChooser())

async function loadTree() {
    const request = ++treeRequest
    treeLoading.value = true
    treeError.value = null
    tree.value = null
    try {
        const listing = await readDirectoryListing(await apiFetch(treeUrl(rootPath.value)))
        if (request === treeRequest) tree.value = listing
    } catch (error) {
        if (request === treeRequest) treeError.value = error?.uiMessage || localUiMessage('files.errors.network')
    } finally {
        if (request === treeRequest) treeLoading.value = false
    }
}

async function lazyLoadDir(path) {
    return await readDirectoryListing(await apiFetch(treeUrl(path)))
}

function openChooser() {
    if (!rootPath.value) return
    chooserOpen.value = true
    selectedDir.value = s.copy.target
    subfolder.value = ''
    subfolderError.value = null
    loadTree()
}

function closeChooser() {
    treeRequest++
    chooserOpen.value = false
    tree.value = null
    treeLoading.value = false
    treeError.value = null
}

// The tree gives the root as an absolute path and other folders relative to it.
function onDirSelect(path) {
    const root = rootPath.value
    if (path === root) selectedDir.value = ''
    else if (path.startsWith(root + '/')) selectedDir.value = path.slice(root.length + 1)
    else if (!path.startsWith('/')) selectedDir.value = path
}

function applyChooser() {
    const name = subfolder.value.trim()
    if (name && (name.includes('/') || name === '.' || name === '..')) {
        subfolderError.value = localUiMessage('session.move.copy.invalidSubfolder')
        return
    }
    props.move.setCopyTarget(name ? (selectedDir.value ? `${selectedDir.value}/${name}` : name) : selectedDir.value)
    closeChooser()
}

// Enter in a field of the chooser (tree search, subfolder name) must never submit the
// move form. Buttons and tree rows keep their own Enter behavior.
function onChooserEnter(event) {
    if (event.target?.tagName !== 'WA-INPUT') return
    event.preventDefault()
    if (event.isComposing) return
    if (event.target?.classList?.contains('copy-subfolder')) applyChooser()
}

function onSubfolderInput(event) {
    subfolder.value = event.target.value
    subfolderError.value = null
}
</script>

<template>
    <section class="move-copy">
        <wa-checkbox :checked="s.copy.enabled" @change.stop="move.setCopyEnabled($event.target.checked)">
            {{ $t('session.move.copy.enable') }}
        </wa-checkbox>
        <div v-if="sourcePath" class="copy-line">
            <i18n-t keypath="session.move.copy.from" scope="global">
                <template #path><ProjectlessPathText :path="sourcePath" class="copy-path" /></template>
            </i18n-t>
        </div>
        <template v-if="s.copy.enabled">
            <div class="copy-line copy-target">
                <i18n-t keypath="session.move.copy.target" scope="global">
                    <template #folder>
                        <span class="copy-path">{{ s.copy.target || $t('session.move.copy.targetRoot') }}</span>
                    </template>
                </i18n-t>
                <wa-button v-if="!chooserOpen" size="small" type="button" :disabled="!rootPath" @click="openChooser">
                    {{ $t('session.move.copy.chooseFolder') }}
                </wa-button>
            </div>
            <div v-if="chooserOpen" class="copy-chooser" @keydown.enter="onChooserEnter">
                <div class="tree-wrapper">
                    <FileTreePanel
                        :tree="tree"
                        :loading="treeLoading"
                        :error="resolveUiMessage(treeError)"
                        :root-path="rootPath"
                        :project-id="destination.id"
                        :lazy-load-fn="lazyLoadDir"
                        :show-refresh="false"
                        :show-shared-options="false"
                        directories-only
                        :compact-folders="false"
                        @file-select="onDirSelect"
                    />
                </div>
                <div class="copy-line">
                    <i18n-t keypath="session.move.copy.selectedFolder" scope="global">
                        <template #folder>
                            <span class="copy-path">{{ selectedDir || $t('session.move.copy.targetRoot') }}</span>
                        </template>
                    </i18n-t>
                </div>
                <wa-input
                    class="copy-subfolder" size="small" :label="$t('session.move.copy.newSubfolder')"
                    :value="subfolder" @input="onSubfolderInput"
                ></wa-input>
                <wa-callout v-if="subfolderError" variant="danger" size="small">
                    {{ resolveUiMessage(subfolderError) }}
                </wa-callout>
                <div class="chooser-actions">
                    <wa-button size="small" type="button" @click="closeChooser">
                        {{ $t('common.actions.cancel') }}
                    </wa-button>
                    <wa-button size="small" type="button" variant="brand" @click="applyChooser">
                        {{ $t('session.move.copy.useFolder') }}
                    </wa-button>
                </div>
            </div>
            <div v-if="s.copy.loading" role="status">{{ $t('common.status.loading') }}</div>
            <wa-callout v-else-if="copyError" variant="danger" size="small">{{ copyError }}</wa-callout>
            <CopyPreviewTree
                v-else
                :entries="s.copy.entries" :overwrite="s.copy.overwrite"
                :new-count="s.copy.newCount" :truncated="s.copy.truncated"
                @toggle="move.toggleOverwrite" @select-all="move.selectAllOverwrite()" @deselect-all="move.clearOverwrite()"
            />
        </template>
    </section>
</template>

<style scoped>
.move-copy,
.copy-chooser {
    display: grid;
    gap: var(--wa-space-s);
}

.copy-line {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    overflow-wrap: anywhere;
}

.copy-target {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--wa-space-s);
}

.copy-path {
    font-family: var(--wa-font-family-code);
    color: var(--wa-color-text-normal);
}

.tree-wrapper {
    height: 260px;
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-m);
    overflow: hidden;
}

.chooser-actions {
    display: flex;
    justify-content: flex-end;
    gap: var(--wa-space-s);
}
</style>
