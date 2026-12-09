<script setup>
// The Orchestration tab's header: the view switch (or the mode tag when only one view exists), the "Show inactive"
// switch, the Refresh button and the summary tiles. The panel owns the state: this component shows it and emits the
// user's changes. In a wide pane it sits above the lists; in a narrow one it is the first row of the shown list, so it
// scrolls away with the cards (OrchestrationPanel.vue).
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import OrchestrationSummary from './OrchestrationSummary.vue'
import OrchestrationTabActivity from './OrchestrationTabActivity.vue'
import SegmentedControl from '../ui/SegmentedControl.vue'

const { t } = useI18n()
defineProps({
    // Both views exist: the switch replaces the mode tag.
    canSwitchView: { type: Boolean, default: false },
    view: { type: String, required: true, validator: value => ['sessions', 'agents'].includes(value) },
    // The tab label's indicators, repeated on the switch's inactive segment.
    orchestrationActivity: { type: Object, default: null },
    showInactive: { type: Boolean, default: true },
    // A read is in flight: the Refresh button spins.
    refreshing: { type: Boolean, default: false },
    // The tiles' props (OrchestrationSummary), ``null`` while there is nothing to summarise.
    summary: { type: Object, default: null },
    showCosts: { type: Boolean, default: false },
})
const emit = defineEmits(['update:view', 'update:showInactive', 'refresh'])

const VIEW_OPTIONS = computed(() => [
    { value: 'sessions', label: t('common.entities.sessions'), icon: 'diagram-project' },
    { value: 'agents', label: t('session.orchestration.subagents'), icon: 'robot' },
])
</script>

<template>
    <div class="orch-header">
        <div class="orch-toolbar">
            <SegmentedControl
                v-if="canSwitchView"
                class="orch-view-switch"
                :label="$t('session.orchestration.treeLabel')"
                :model-value="view"
                :options="VIEW_OPTIONS"
                @update:model-value="emit('update:view', $event)"
            >
                <!-- Only the view NOT shown: the other category, when it is busy. -->
                <template #option-sessions>
                    <OrchestrationTabActivity v-if="view !== 'sessions'" class="orch-switch-activity" only="sessions" :activity="orchestrationActivity" />
                </template>
                <template #option-agents>
                    <OrchestrationTabActivity v-if="view !== 'agents'" class="orch-switch-activity" only="subagents" :activity="orchestrationActivity" />
                </template>
            </SegmentedControl>
            <span v-else class="orch-mode-tag">
                <wa-icon :name="view === 'agents' ? 'robot' : 'diagram-project'"></wa-icon>
                {{ view === 'agents' ? $t('session.orchestration.subagents') : $t('common.entities.sessions') }}
            </span>
            <wa-switch
                class="orch-inactive-switch"
                size="small"
                :checked="showInactive"
                @change="emit('update:showInactive', $event.target.checked)"
            >{{ $t('session.orchestration.showInactive') }}</wa-switch>
            <wa-button
                size="small"
                appearance="plain"
                :title="$t('session.orchestration.refresh')"
                :loading="refreshing"
                :disabled="refreshing"
                @click="emit('refresh')"
            >
                <wa-icon slot="start" name="arrow-rotate-right"></wa-icon>
                {{ $t('session.orchestration.refresh') }}
            </wa-button>
        </div>
        <OrchestrationSummary v-if="summary" v-bind="summary" :show-costs="showCosts" />
    </div>
</template>

<style scoped>
/* The status icon on the view switch's inactive segment sits 2px lower, on both segments. */
.orch-switch-activity {
    transform: translateY(2px);
}

.orch-header {
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
    padding: var(--wa-space-s) var(--wa-space-m) var(--wa-space-m);
    border-bottom: var(--divider-size, 1px) solid var(--wa-color-surface-border);
}

.orch-toolbar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: var(--wa-space-s);
    /* The switch and Refresh sit on the right. The view switch (or the mode tag) takes the free space of its
       own line, and every other line packs to the right, so each of them wraps alone and stays on the right. */
    justify-content: flex-end;
}

.orch-view-switch,
.orch-mode-tag {
    margin-inline-end: auto;
}

.orch-inactive-switch {
    white-space: nowrap;
}

.orch-view-switch {
    flex-shrink: 0;
}

.orch-mode-tag {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
    font-weight: 600;
}

.orch-mode-tag wa-icon {
    color: var(--wa-color-brand-60);
}
</style>
