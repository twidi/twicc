<script setup>
// The edit mode toolbar of a page of home modules (a custom home, the artifacts
// widget board): its title, the hint, the add control (slot `add`), the column
// limit and the Done button. It sticks to the top of the page: a module dragged
// under it is already at the page's top edge, for the auto-scroll. The page reads
// its root element (`element`) for that edge.
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { MAX_COLUMNS } from '../../homes/masonry.js'
import SegmentedControl from '../ui/SegmentedControl.vue'

defineProps({
    /** The text after the pen icon (e.g. "Editing “My home”"). */
    title: { type: String, required: true },
    /** The page's column limit (1 to MAX_COLUMNS). */
    maxColumns: { type: Number, required: true },
})
const emit = defineEmits(['update:maxColumns', 'done'])
const { t } = useI18n()

const maxColumnsOptions = computed(() => Array.from({ length: MAX_COLUMNS }, (_, index) => ({
    value: String(index + 1),
    label: String(index + 1),
    title: t('home.edit.maxColumnsOption', { count: index + 1 }, index + 1),
})))

const element = ref(null)
defineExpose({ element })
</script>

<template>
    <div ref="element" class="home-edit-bar" role="toolbar" :aria-label="$t('home.edit.toolbar')">
        <span class="home-edit-title">
            <wa-icon name="pen"></wa-icon>
            {{ title }}
        </span>
        <span class="home-edit-hint">{{ $t('home.edit.hint') }}</span>
        <div class="home-edit-actions">
            <slot name="add"></slot>
            <span class="home-edit-columns">
                <span class="home-edit-columns-label" aria-hidden="true">{{ $t('home.edit.maxColumns') }}</span>
                <SegmentedControl
                    :label="$t('home.edit.maxColumns')"
                    :model-value="String(maxColumns)"
                    :options="maxColumnsOptions"
                    @update:model-value="emit('update:maxColumns', Number($event))"
                />
            </span>
            <wa-button size="small" variant="brand" @click="emit('done')">
                <wa-icon slot="start" name="check"></wa-icon>
                {{ $t('home.edit.done') }}
            </wa-button>
        </div>
    </div>
</template>

<style scoped>
.home-edit-bar {
    position: sticky;
    top: 0;
    z-index: 3;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-s) var(--wa-space-m);
    margin-bottom: var(--wa-space-l);
    padding: var(--wa-space-s) var(--wa-space-m);
    border: 1px solid var(--wa-color-brand-border-normal, var(--wa-color-brand));
    border-radius: var(--wa-border-radius-l);
    background: var(--wa-color-surface-raised, var(--wa-color-surface-default));
    box-shadow: var(--wa-shadow-s);
}

.home-edit-title {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
    font-weight: 600;
}

.home-edit-hint {
    flex: 1;
    min-width: 12rem;
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
}

.home-edit-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--wa-space-s);
}

.home-edit-columns {
    display: inline-flex;
    align-items: center;
    gap: var(--wa-space-xs);
}

.home-edit-columns-label {
    font-size: var(--wa-font-size-s);
    color: var(--wa-color-text-quiet);
    white-space: nowrap;
}
</style>
