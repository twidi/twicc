<script setup>
/**
 * ArchivePreview - read-only tree of what an archive contains, listed by the
 * backend. Nothing is extracted. The tree is the FileTree of the Files tab.
 */
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { apiFetch } from '../../utils/api'
import { localUiMessage, resolveUiMessage } from '../../i18n/uiMessages.js'
import { remoteUiMessage } from '../../i18n/remoteMessages.js'
import { buildListingTree, filterListingTree, OPEN_ALL_BELOW, SEARCH_LIMIT, singleChildPaths } from '../../utils/archiveListing'
import { formatSize } from '../../utils/formatSize'
import FileTree from './FileTree.vue'

const props = defineProps({
    /** file-content URL of the archive, without the `archive` parameter. */
    url: { type: String, required: true },
    fileName: { type: String, required: true },
    /** Bumped by the owner each time the file is to be read again. */
    revision: { type: Number, default: 0 },
})

const { t, locale } = useI18n()

const payload = shallowRef(null)
const error = ref(null)
// Bumped on each successful load: the tree restarts from its initial state.
const generation = ref(0)
let requestSequence = 0

async function load() {
    const sequence = ++requestSequence
    try {
        const res = await apiFetch(`${props.url}&archive=1`)
        const data = await res.json()
        if (sequence !== requestSequence) return
        if (!res.ok || data.error) {
            error.value = remoteUiMessage(data, data.error || localUiMessage('files.errors.load'))
            payload.value = null
            return
        }
        error.value = null
        payload.value = data
        generation.value++
    } catch {
        if (sequence !== requestSequence) return
        error.value = localUiMessage('files.errors.loadNetwork')
        payload.value = null
    }
}

watch(() => [props.url, props.revision], load, { immediate: true })
onBeforeUnmount(() => { requestSequence++ })

const archive = computed(() => payload.value && buildListingTree(payload.value.entries, props.fileName))
const openAll = computed(() => (payload.value?.entries.length ?? 0) < OPEN_ALL_BELOW)
const openPaths = computed(() =>
    archive.value ? singleChildPaths(archive.value.root, props.fileName) : new Set())

const search = ref('')
// The filtered tree is a separate one, so that clearing the search brings back
// the main tree with the directories the user had opened.
const matches = computed(() => {
    const query = search.value.trim()
    return query && archive.value ? filterListingTree(archive.value.root, query) : null
})

const summary = computed(() => {
    const { root, fileCount, folderCount } = archive.value
    return [
        t('files.archive.fileCount', { count: fileCount }, fileCount),
        t('files.archive.folderCount', { count: folderCount }, folderCount),
        t('files.archive.sizes', { size: size(root.size), archiveSize: size(payload.value.archive_size) }),
    ].join(' · ')
})

function size(bytes) {
    return formatSize(bytes, locale.value)
}
</script>

<template>
    <div class="archive-preview">
        <wa-spinner v-if="!payload && !error" class="centered"></wa-spinner>
        <wa-callout v-else-if="error" variant="danger" size="small" class="archive-error">
            {{ resolveUiMessage(error) }}
        </wa-callout>
        <template v-else>
            <div class="archive-toolbar">
                <wa-input
                    class="archive-search"
                    size="small"
                    with-clear
                    :value="search"
                    :placeholder="$t('files.archive.search')"
                    @input="search = $event.target.value ?? ''"
                    @wa-clear="search = ''"
                >
                    <wa-icon slot="start" name="magnifying-glass"></wa-icon>
                </wa-input>
                <span class="quiet">{{ summary }}</span>
            </div>

            <div class="archive-body">
                <div v-if="!archive.root.children.length" class="centered quiet">
                    {{ $t('files.archive.empty') }}
                </div>
                <div v-else-if="matches && !matches.root" class="centered quiet">
                    {{ $t('files.archive.noMatch') }}
                </div>
                <div v-show="!search.trim()" class="archive-tree" role="tree">
                    <FileTree
                        :key="generation"
                        :node="archive.root"
                        :path="fileName"
                        mode="archive"
                        is-root
                        :all-open="openAll"
                        :revealed-paths="openPaths"
                        :format-size="size"
                    />
                </div>
                <div v-if="matches?.truncated" class="archive-truncated quiet">
                    {{ $t('files.archive.truncatedSearch', { count: SEARCH_LIMIT }) }}
                </div>
                <div v-if="matches?.root" class="archive-tree" role="tree">
                    <FileTree
                        :key="`${generation}:${search.trim()}`"
                        :node="matches.root"
                        :path="fileName"
                        mode="archive"
                        is-root
                        all-open
                        :format-size="size"
                    />
                </div>
            </div>
        </template>
    </div>
</template>

<style scoped>
.archive-preview {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    background: var(--wa-color-surface-default);
}

.quiet {
    color: var(--wa-color-text-quiet);
}

.centered {
    margin: var(--wa-space-l) auto;
    text-align: center;
}

.archive-error {
    margin: var(--wa-space-m);
}

.archive-toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-xs);
    border-bottom: 1px solid var(--wa-color-surface-border);
    font-size: var(--wa-font-size-s);
}

.archive-search {
    width: min(16rem, 100%);
}

.archive-truncated {
    position: sticky;
    left: 0;
    padding: var(--wa-space-2xs) var(--wa-space-xs);
    border-bottom: 1px solid var(--wa-color-surface-border);
    font-size: var(--wa-font-size-s);
}

.archive-body {
    flex: 1;
    min-height: 0;
    overflow: auto;
}

/* As wide as the longest row, so that every size sits on the same right edge.
   This replaces the oversized width FileTree rows have in the side panel. */
.archive-tree {
    width: max-content;
    min-width: 100%;
    padding-block: var(--wa-space-2xs);
}

.archive-tree :deep(.file-tree-node) {
    width: auto;
}
</style>
