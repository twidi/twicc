<script setup>
// ShareLinksContent — the body of the "Shared links" screen: every public link,
// grouped by the object it shares. One component for every place this list
// shows: ShareManagerDialog and the home's "Shared links" module. A change here
// reaches both.
//
// Rather than one flat list (where an unlabelled link gives no clue what it
// points at), links are grouped by the object they share — one session or one
// artifact. Each group is a card: the same ShareListPanel as the per-target
// dialog (reused once per shared object instead of once for all), headed by the
// object's kind icon (the kind is its tooltip), its title and its project
// (ProjectBadge: a worktree shows its main repository and its folder; it goes
// under the title when the width runs out). A cut title scrolls under the
// finger on a touch screen (ScrollableText); the whole title is its tooltip,
// as in the session header.
//
// `groupLimit` keeps the first groups (the newest), then the `more` slot (the
// home module's link to the full dialog). Null: every group.
//
// The root has `display: contents`: in the dialog, the groups sit directly in
// the dialog body.
import { ref, computed, useId } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSharesStore } from '../../stores/shares'
import { ARTIFACT_ICON } from '../../utils/artifactBookmark'
import ShareListPanel from './ShareListPanel.vue'
import ShareDialog from './ShareDialog.vue'
import ProjectBadge from '../project/ProjectBadge.vue'
import ScrollableText from '../ui/ScrollableText.vue'
import AppTooltip from '../ui/AppTooltip.vue'

const props = defineProps({
    // The groups shown, at most. Null: all of them.
    groupLimit: { type: Number, default: null },
    // Each link's actions in one "⋮" menu (see ShareListPanel's actionsMenu).
    actionsMenu: { type: Boolean, default: false },
})

const { t } = useI18n()
const store = useSharesStore()
const editing = ref(null)
// Per-instance prefix of the title anchors: several instances can be mounted
// (the global dialog, Settings › Sharing's own, the home module).
const uid = useId()

// Group the (already newest-first) flat list by shared object. Groups keep that
// order — a group appears where its newest link falls — and each group's links
// stay newest-first. Key is kind + object id so a session and an artifact can't
// collide on a shared numeric id.
const groups = computed(() => {
    const map = new Map()
    for (const s of store.list) {
        const isArtifact = s.kind === 'artifact'
        const objId = isArtifact ? s.bookmark_id : s.session_id
        const key = `${s.kind}:${objId}`
        let g = map.get(key)
        if (!g) {
            g = {
                key,
                kind: s.kind,
                objectId: objId,
                icon: isArtifact ? ARTIFACT_ICON : 'comment',
                kindLabel: isArtifact ? t('sharing.links.artifactKind') : t('sharing.links.sessionKind'),
                title: (isArtifact ? s.target_name : s.target_title) || '',
                // The session's or the bookmark's raw project (null: the target is gone).
                projectId: s.project_id || null,
                shares: [],
            }
            map.set(key, g)
        }
        g.shares.push(s)
    }
    return [...map.values()]
})
const shownGroups = computed(() => (props.groupLimit === null ? groups.value : groups.value.slice(0, props.groupLimit)))
const groupsCut = computed(() => shownGroups.value.length < groups.value.length)

function groupTitle(g) {
    return g.title || (g.kind === 'artifact' ? t('sharing.links.unnamedArtifact') : t('sharing.links.untitledSession'))
}
</script>

<template>
    <div class="share-links-content">
        <p v-if="!groups.length" class="sm-empty muted">{{ $t('sharing.links.empty') }}</p>
        <div v-if="shownGroups.length" class="sm-groups">
            <ShareListPanel v-for="g in shownGroups" :key="g.key" class="sm-group" :shares="g.shares" :actions-menu="actionsMenu" @edit="editing = $event">
                <template #header>
                    <div class="sm-group__header">
                        <wa-icon :id="`${uid}-${g.kind}-${g.objectId}-kind`" :name="g.icon" class="sm-group__icon"></wa-icon>
                        <AppTooltip deferred :for="`${uid}-${g.kind}-${g.objectId}-kind`">{{ g.kindLabel }}</AppTooltip>
                        <ScrollableText :id="`${uid}-${g.kind}-${g.objectId}`" class="sm-group__title" :text="groupTitle(g)" />
                        <AppTooltip deferred :for="`${uid}-${g.kind}-${g.objectId}`">{{ groupTitle(g) }}</AppTooltip>
                        <ProjectBadge v-if="g.projectId" :project-id="g.projectId" class="sm-group__project" />
                    </div>
                </template>
            </ShareListPanel>
        </div>
        <slot v-if="groupsCut" name="more" />
        <ShareDialog v-if="editing" :open="!!editing" :kind="editing.kind"
                     :session-id="editing.session_id" :bookmark-id="editing.bookmark_id"
                     :allowed-hosts="editing.allowed_hosts || {}"
                     :default-title="editing.target_title || editing.target_name || ''"
                     :edit="editing" @close="editing = null" />
    </div>
</template>

<style scoped>
.share-links-content { display: contents; }
.sm-empty { color: var(--wa-color-text-quiet); }
.sm-groups { display: flex; flex-direction: column; gap: var(--wa-space-xs); }
/* One card per shared object. */
.sm-group {
    background: var(--wa-color-surface-lowered);
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-m);
    padding: var(--wa-space-3xs) var(--wa-space-xs);
}
/* Icon, title, project: the project goes under the title when the width runs out. */
.sm-group__header {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--wa-space-3xs) var(--wa-space-xs);
    padding: var(--wa-space-2xs) 0;
}
.sm-group__icon { color: var(--wa-color-text-quiet); flex-shrink: 0; }
.sm-group__title {
    flex: 1 1 10rem;
    min-width: 0;
    font-size: var(--wa-font-size-s);
    font-weight: var(--wa-font-weight-semibold);
    color: var(--wa-color-brand-on-quiet);
}
.sm-group__project {
    min-width: 0;
    max-width: 100%;
    font-size: var(--wa-font-size-xs);
    color: var(--wa-color-text-quiet);
}
</style>
