<script setup>
/**
 * ProjectTargetSelect — pick the project (or worktree) a session goes to.
 *
 * The same selector as every new-session flow: ProjectSelectOptions with
 * badges, named/tree split, the active workspace's projects first, the
 * process indicator and each repository's worktrees. The root element is the
 * `wa-select` itself, so a caller's scoped rule on it keeps applying.
 */
import { computed, toRef } from 'vue'
import { useProjectMark } from '../../composables/useProjectMark'
import ProjectMark from './ProjectMark.vue'
import ProjectSelectOptions from './ProjectSelectOptions.vue'

const props = defineProps({
    /** The picked project id ('' for none). */
    modelValue: { type: String, default: '' },
    /** The parent rows offered (usually `usePickerScope().selectableProjects`). */
    projects: { type: Array, required: true },
    /** The current sidebar frame's workspace: its projects come first. */
    activeWorkspace: { type: Object, default: null },
    /** Parent rows shown only to group worktrees. */
    disabledProjectIds: { type: Set, default: null },
    /** Worktree IDs to offer. Null lists all selectable worktrees. */
    onlyWorktreeIds: { type: Set, default: null },
    /** Offer the projectless project as the first option. */
    includeProjectless: { type: Boolean, default: false },
})
const emit = defineEmits(['update:modelValue'])

// v-model on the wa-select itself, as before the extraction.
const model = computed({
    get: () => props.modelValue,
    set: value => emit('update:modelValue', value),
})

// The closed select shows the option's label as plain text: the picked
// project's mark rides the start slot.
const { iconUrl, dotColor } = useProjectMark(toRef(props, 'modelValue'))
</script>

<template>
    <wa-select
        v-model="model"
        size="small" :placeholder="$t('session.picker.pickProject')"
    >
        <ProjectMark
            v-if="modelValue"
            slot="start"
            style="--project-mark-icon-size: var(--wa-space-m); --project-mark-size: 0.75em"
            :icon-url="iconUrl"
            :color="dotColor"
        />
        <ProjectSelectOptions
            :projects="projects"
            :disabled-project-ids="disabledProjectIds"
            :only-worktree-ids="onlyWorktreeIds"
            :include-projectless="includeProjectless"
            :priority-project-ids="activeWorkspace?.projectIds || null"
            :priority-label="activeWorkspace ? $t('session.picker.workspaceProjects', { workspace: activeWorkspace.name }) : null"
            :priority-color="activeWorkspace?.color || null"
            show-process-indicator
            include-worktrees
        />
    </wa-select>
</template>
