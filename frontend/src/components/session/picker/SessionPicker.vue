<script setup>
/**
 * SessionPicker — pick an existing session: a project scope select, a text
 * filter, and the sidebar's session rows (peer-message review dialog, Android
 * share dialog).
 *
 * Presentational: the caller owns the scope, the filter, the selection and
 * the rows (`useSessionPickerRows`). A click on a row only SELECTS it; the
 * caller's own action (in the `header` slot) acts on the selection.
 *
 * Renders a fragment (header slot, filters, list) so the caller keeps its own
 * wrapper element and layout.
 */
import { computed, ref, toRef } from 'vue'
import { ALL_PROJECTS_ID } from '../../../stores/data'
import { isWorkspaceProjectId } from '../../../utils/workspaceIds'
import { useProjectMark } from '../../../composables/useProjectMark'
import ProjectMark from '../../project/ProjectMark.vue'
import ProjectSelectOptions from '../../project/ProjectSelectOptions.vue'
import SessionListItem from '../list/SessionListItem.vue'
import SidebarListSeparator from '../../sidebar/SidebarListSeparator.vue'

const props = defineProps({
    /** The scope the rows are built from: a project id, `workspace:<id>`, or all projects. */
    scope: { type: String, required: true },
    /** The filter text. */
    filter: { type: String, default: '' },
    /** The selected session id. */
    selected: { type: String, default: null },
    /** `useSessionPickerRows().rows`. */
    rows: { type: Array, required: true },
    loading: { type: Boolean, default: false },
    loadError: { type: Boolean, default: false },
    hasMore: { type: Boolean, default: false },
    /** The projects the scope select offers (`usePickerScope().selectableProjects`). */
    projects: { type: Array, required: true },
    /** The current sidebar frame's workspace, offered as a scope and as the priority group. */
    activeWorkspace: { type: Object, default: null },
})
const emit = defineEmits(['update:scope', 'update:filter', 'update:selected', 'load-more', 'toggle-tree'])

// v-model on the wa-select itself, as before the extraction.
const scopeModel = computed({
    get: () => props.scope,
    set: value => emit('update:scope', value),
})

// Icon + dot of the picked scope, for the select's own button (a wa-select
// shows the option's label as plain text, never its rendered content).
const { iconUrl: scopeIconUrl, dotColor: scopeDotColor } = useProjectMark(toRef(props, 'scope'))

const listRef = ref(null)

function onListScroll(event) {
    const el = event.target
    if (el.scrollTop + el.clientHeight >= el.scrollHeight - 100) {
        emit('load-more')
    }
}

/** Bring the row of `sessionId` into view, when it is rendered. */
function scrollToSession(sessionId) {
    const list = listRef.value
    if (!list) return
    const expectedId = `session-button-${sessionId}`
    const row = [...list.querySelectorAll('.session-item')]
        .find(candidate => candidate.id === expectedId)
    row?.scrollIntoView({ block: 'nearest' })
}

defineExpose({ scrollToSession })
</script>

<template>
    <slot name="header"></slot>
    <!-- Two filters, coarse then fine: the project (the same selector as
         'new session', plus the current sidebar frame's scopes) narrows the
         list, the text input searches inside it. -->
    <div class="sp-picker-filters">
        <wa-select v-model="scopeModel" size="small" class="sp-picker-scope">
            <ProjectMark
                v-if="scope !== ALL_PROJECTS_ID && !isWorkspaceProjectId(scope)"
                slot="start"
                style="--project-mark-icon-size: var(--wa-space-m); --project-mark-size: 0.75em"
                :icon-url="scopeIconUrl"
                :color="scopeDotColor"
            />
            <wa-icon
                v-else-if="isWorkspaceProjectId(scope)" slot="start" name="layer-group"
                :style="activeWorkspace?.color ? { color: activeWorkspace.color } : null"
            ></wa-icon>
            <wa-option :value="ALL_PROJECTS_ID">{{ $t('session.picker.allProjects') }}</wa-option>
            <wa-option v-if="activeWorkspace" :value="`workspace:${activeWorkspace.id}`" :label="activeWorkspace.name">
                <span class="sp-scope-workspace">
                    <wa-icon name="layer-group" auto-width :style="activeWorkspace.color ? { color: activeWorkspace.color } : null"></wa-icon>
                    {{ activeWorkspace.name }}
                </span>
            </wa-option>
            <wa-divider></wa-divider>
            <ProjectSelectOptions
                :projects="projects"
                :priority-project-ids="activeWorkspace?.projectIds || null"
                :priority-label="activeWorkspace ? $t('session.picker.workspaceProjects', { workspace: activeWorkspace.name }) : null"
                :priority-color="activeWorkspace?.color || null"
                show-process-indicator
                include-worktrees
            />
        </wa-select>
        <!-- `with-clear`: the same one-click reset as the sidebar's filter,
             whose matching this reuses. -->
        <wa-input
            size="small" :placeholder="$t('session.picker.filterSessions')" class="sp-picker-search"
            with-clear
            :value="filter"
            @input="emit('update:filter', $event.target.value)"
        ></wa-input>
    </div>
    <!-- The REAL sidebar row component (compact mode): identical icons,
         colors, heights and active-session highlight. Its plain left click
         only emits `select` (no navigation); the session-actions menu is
         hidden (`show-menu` off). -->
    <div ref="listRef" class="sp-picker" @scroll="onListScroll">
        <template v-for="row in rows" :key="row.session.id">
            <SidebarListSeparator v-if="row.separator" v-bind="row.separator" />
            <SessionListItem
                :session="row.session"
                :active="selected === row.session.id"
                compact-view
                show-project-name
                :show-title-tooltip="false"
                :show-menu="false"
                :tree-row="row.treeRow ?? null"
                @toggle-tree="emit('toggle-tree', $event)"
                @select="emit('update:selected', row.session.id)"
            />
        </template>
        <div
            v-if="loading"
            class="sp-picker-more" role="status" aria-live="polite"
        >
            <wa-spinner></wa-spinner>
            {{ $t('session.picker.loadingSessions') }}
        </div>
        <div v-else-if="loadError" class="sp-picker-more">
            {{ $t('session.picker.sessionsFailed') }}
            <wa-button size="small" appearance="plain" @click="emit('load-more')">
                {{ $t('session.picker.tryAgain') }}
            </wa-button>
        </div>
        <template v-else>
            <p v-if="!rows.length" class="sp-empty">{{ $t('session.picker.noMatchingSession') }}</p>
            <!-- Also reachable when the rows do not fill the list, where no
                 scroll can reach the end. -->
            <div v-if="hasMore" class="sp-picker-more">
                <wa-button size="small" appearance="plain" @click="emit('load-more')">
                    {{ $t('session.picker.loadMoreSessions') }}
                </wa-button>
            </div>
        </template>
    </div>
</template>

<style scoped>
.sp-picker-filters {
    display: flex;
    gap: var(--wa-space-xs);
    align-items: center;
}
/* The project scope stays secondary: the text search takes the free space. */
.sp-picker-scope { flex: 0 1 40%; min-width: 0; }
.sp-picker-search { flex: 1 1 auto; min-width: 0; }
.sp-scope-workspace {
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
}
.sp-picker {
    max-height: 30vh;
    overflow: auto;
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-m);
    margin-top: var(--wa-space-xs);
    /* No bottom margin: the list is usually the last block of its dialog, whose
       footer already carries the spacing above the actions. */
    /* SidebarListSeparator's threshold labels expand to their full wording
       ("Older than 7 days" vs "7 days +") via an anonymous container query;
       without a container ancestor the query never matches and the compact
       form shows. The picker is always wide enough for the full form. */
    container-type: inline-size;
}
.sp-empty { color: var(--wa-color-text-quiet); padding: var(--wa-space-s); margin: 0; }
.sp-picker-more {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: var(--wa-space-xs);
    padding: var(--wa-space-xs);
    color: var(--wa-color-text-quiet);
}
</style>
