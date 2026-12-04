<script setup>
// The session being dragged follows the pointer. Under a finger it sits above the touch
// point so the finger does not hide it.
import { computed } from 'vue'
import { sessionLinkDrag } from '../../../composables/useSessionLinkDrag.js'
import ProjectBadge from '../../project/ProjectBadge.vue'

const style = computed(() => ({ left: `${sessionLinkDrag.x}px`, top: `${sessionLinkDrag.y}px` }))
const touch = computed(() => sessionLinkDrag.pointerType !== 'mouse')
const grouping = computed(() => sessionLinkDrag.overSidebarSessionId !== null)
</script>

<template>
    <div
        v-if="sessionLinkDrag.session"
        class="session-link-drag-ghost"
        :class="{ 'session-link-drag-ghost--touch': touch, 'session-link-drag-ghost--grouping': grouping }"
        :style="style"
        aria-hidden="true"
    >
        <div class="session-link-drag-ghost-heading">
            <wa-icon v-if="grouping" name="sitemap"></wa-icon>
            <span class="session-link-drag-ghost-title">{{ sessionLinkDrag.session.title }}</span>
        </div>
        <ProjectBadge :project-id="sessionLinkDrag.session.projectId" class="session-link-drag-ghost-project" />
    </div>
</template>

<style scoped>
.session-link-drag-ghost {
    position: fixed;
    z-index: 10000;
    pointer-events: none;
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-3xs);
    max-width: 18rem;
    padding: var(--wa-space-xs) var(--wa-space-s);
    border-radius: var(--wa-border-radius-m);
    background: var(--wa-color-surface-raised);
    box-shadow: var(--wa-shadow-l);
    opacity: 0.95;
    /* Mouse: beside the cursor. */
    transform: translate(12px, 12px);
}

/* Touch: centered above the finger. */
.session-link-drag-ghost--touch {
    transform: translate(-50%, calc(-100% - 24px));
}

.session-link-drag-ghost--grouping {
    outline: 2px solid var(--wa-color-brand-border-loud);
}

.session-link-drag-ghost-heading {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
}

.session-link-drag-ghost-heading wa-icon {
    flex-shrink: 0;
}

.session-link-drag-ghost-title {
    font-weight: var(--wa-font-weight-semibold);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

.session-link-drag-ghost-project {
    font-size: var(--wa-font-size-xs);
}
</style>
