<script setup>
// HomeProjectTreeNode.vue - A row of the home project tree, then its children
// when open (recursive).
//
// - Folder row: chevron, folder icon, path (quiet prefix, bold last folder),
//   then, when closed, the state of its projects as one aggregated indicator;
//   its project count on the right. A click opens or closes it.
// - Project row: a chevron only when it has projects inside, the project's
//   mark and folder name, its state right after the name, its menu on the
//   right. When closed, the state covers the projects inside too. A project
//   without activity for 26 weeks is dimmed. A click opens the project.
//
// No state mark (trust, missing directory) on the rows: the menu says when the
// directory is gone. Guide lines show the depth.
import { computed, inject } from 'vue'
import { useDataStore } from '../../stores/data'
import { useProjectMark } from '../../composables/useProjectMark'
import { HOME_PROJECT_TREE_KEY } from '../../composables/useHomeProjectTreeOpenState'
import ProjectMark from '../project/ProjectMark.vue'
import AggregatedProcessIndicator from '../ui/AggregatedProcessIndicator.vue'
import CodeCommentsIndicator from '../ui/CodeCommentsIndicator.vue'
import HomeProjectMenu from './HomeProjectMenu.vue'

const props = defineProps({
    // A node of buildProjectGroups (or the group itself, with `label`).
    node: { type: Object, required: true },
    depth: { type: Number, required: true },
    // Displayed path, in place of the node's segment (the group's label).
    label: { type: String, default: null },
})

const DIM_SECONDS = 26 * 7 * 24 * 3600

const tree = inject(HOME_PROJECT_TREE_KEY)
const store = useDataStore()

const project = computed(() => props.node.project)
const hasChildren = computed(() => props.node.children.length > 0)
const open = computed(() => hasChildren.value && tree.isOpen(props.node.path, props.node.projectIds))

// The path shown: every folder quiet but the last one.
const text = computed(() => props.label ?? props.node.segment)
const prefix = computed(() => text.value.slice(0, text.value.lastIndexOf('/') + 1))
const last = computed(() => text.value.slice(text.value.lastIndexOf('/') + 1))

// Closed: the state of everything inside. Open: the project's own (a folder has none).
const indicatorIds = computed(() => {
    if (!open.value) return props.node.projectIds
    return project.value ? [project.value.id] : []
})

const { iconUrl, dotColor } = useProjectMark(computed(() => project.value?.id ?? null))
const dimmed = computed(() => !!project.value && store.getProjectActivity(project.value.id) < Date.now() / 1000 - DIM_SECONDS)

function toggle() {
    tree.toggle(props.node.path, open.value)
}

function handleRowClick() {
    if (project.value) tree.select(project.value)
    else if (hasChildren.value) toggle()
}
</script>

<template>
    <div
        class="tree-row"
        :class="{ 'tree-row--folder': !project, 'tree-row--dimmed': dimmed }"
        :style="{ '--depth': depth }"
        @click="handleRowClick"
    >
        <button
            v-if="hasChildren"
            type="button"
            class="tree-chevron"
            :class="{ 'tree-chevron--open': open }"
            :aria-expanded="open"
            :aria-label="open ? $t('project.tree.collapseFolder') : $t('project.tree.expandFolder')"
            @click.stop="toggle"
        >
            <wa-icon name="chevron-right"></wa-icon>
        </button>
        <span v-else class="tree-chevron-spacer"></span>

        <template v-if="project">
            <ProjectMark :icon-url="iconUrl" :color="dotColor" />
            <span
                class="tree-name"
                :title="node.path"
                role="link"
                tabindex="0"
                @keydown.enter="tree.select(project)"
            ><span v-if="prefix" class="tree-name-prefix">{{ prefix }}</span>{{ last }}</span>
            <wa-icon v-if="project.archived" name="box-archive" class="tree-archived" :label="$t('common.status.archived')" :title="$t('common.status.archived')"></wa-icon>
            <CodeCommentsIndicator :project-ids="indicatorIds" />
            <AggregatedProcessIndicator :project-ids="indicatorIds" size="small" />
            <HomeProjectMenu :project-id="project.id" class="tree-menu" @menu-select="tree.menuSelect" />
        </template>
        <template v-else>
            <wa-icon class="tree-folder-icon" :name="open ? 'folder-open' : 'folder'" variant="regular"></wa-icon>
            <span class="tree-path" :title="node.path"><span class="tree-path-prefix">{{ prefix }}</span><strong>{{ last }}</strong></span>
            <template v-if="!open">
                <CodeCommentsIndicator :project-ids="indicatorIds" />
                <AggregatedProcessIndicator :project-ids="indicatorIds" size="small" />
            </template>
            <span class="tree-count-slot">
                <span class="tree-count" :title="$t('project.tree.projectCount', node.projectIds.length)">{{ node.projectIds.length }}</span>
            </span>
        </template>
    </div>
    <template v-if="open">
        <HomeProjectTreeNode v-for="child in node.children" :key="child.path" :node="child" :depth="depth + 1" />
    </template>
</template>

<style scoped>
.tree-row {
    --tree-indent: 1.1rem;
    --tree-chevron: 1rem;
    position: relative;
    display: flex;
    align-items: center;
    gap: var(--wa-space-xs);
    /* A fixed height: the menu button, taller, overflows the row evenly. */
    height: 2rem;
    padding-inline: calc(var(--wa-space-xs) + var(--depth) * var(--tree-indent)) var(--wa-space-2xs);
    border-radius: var(--wa-border-radius-m);
    cursor: pointer;
    min-width: 0;
}

@media (hover: hover) {
    .tree-row:hover {
        background-color: color-mix(in oklab, var(--wa-color-brand-fill-loud) 8%, transparent);
    }
}

/* Guide lines: one per ancestor level, under the ancestors' chevrons. */
.tree-row::before {
    content: "";
    position: absolute;
    inset-block: 0;
    left: calc(var(--wa-space-xs) + var(--tree-chevron) / 2);
    width: calc(var(--depth) * var(--tree-indent));
    pointer-events: none;
    background: repeating-linear-gradient(
        to right,
        color-mix(in oklab, var(--wa-color-brand-border-normal) 45%, transparent) 0 1px,
        transparent 1px var(--tree-indent)
    );
}

.tree-chevron,
.tree-chevron-spacer {
    flex: none;
    width: var(--tree-chevron);
}

.tree-chevron {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    height: var(--tree-chevron);
    padding: 0;
    border: 0;
    background: none;
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-2xs);
    cursor: pointer;

    wa-icon {
        transition: rotate var(--motion-dur-2) var(--motion-ease);
    }
}

.tree-chevron--open wa-icon {
    rotate: 90deg;
}

.tree-folder-icon {
    flex: none;
    color: var(--wa-color-text-quiet);
}

/* Folder path, in mono: the parent folders quiet, the last one bold. */
.tree-path {
    flex: 0 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-family: var(--wa-font-family-code);
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);

    strong {
        color: var(--wa-color-text-normal);
        font-weight: 600;
    }
}

/* The project name shrinks (ellipsis) but does not grow: the state follows it. */
.tree-name {
    flex: 0 1 auto;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    font-weight: 600;
}

.tree-archived {
    flex: none;
    /* Small and faint: many projects can carry it at once. */
    font-size: 0.7em;
    color: var(--wa-color-text-quiet);
    opacity: 0.6;
}

.tree-name-prefix {
    font-weight: 400;
    color: var(--wa-color-text-quiet);
}

.tree-row--dimmed .tree-name {
    font-weight: 500;
    color: var(--wa-color-text-quiet);
}

/* The count sits in a box as wide as the menu button of the project rows
   (a small icon-only wa-button: the form control height at the small font
   size), so its centre lines up with the ⋮ icons. */
.tree-count-slot {
    flex: none;
    display: inline-flex;
    justify-content: center;
    width: var(--wa-form-control-height);
    margin-left: auto;
    font-size: var(--wa-font-size-s);
}

.tree-count {
    padding: 0 0.45rem;
    border-radius: var(--wa-border-radius-pill);
    background-color: var(--wa-color-neutral-fill-quiet);
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-2xs);
    line-height: 1.4;
}

.tree-menu {
    flex: none;
    margin-left: auto;
}

/* With a pointer, the menu shows on the row's hover, on focus, and while open. */
@media (hover: hover) {
    .tree-menu {
        opacity: 0;
        transition: opacity var(--motion-dur-1) var(--motion-ease);
    }

    .tree-row:hover .tree-menu,
    .tree-menu:focus-within,
    .tree-menu.home-project-menu--open {
        opacity: 1;
    }
}
</style>
