<script setup>
// ComposerDropOverlay.vue - The veil over an area that feeds a composer while
// something is dragged onto it (useComposerDrop): files, text, or a sidebar
// session (a link). It covers its positioned parent; with `fixed`, the viewport.
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps({
    /** 'files' | 'text' | 'sessionLink' */
    kind: { type: String, required: true },
    fixed: { type: Boolean, default: false },
})

const { t } = useI18n()

const ICONS = { files: 'cloud-upload', text: 'text-indent-left', sessionLink: 'link' }

const icon = computed(() => ICONS[props.kind])
const label = computed(() => {
    if (props.kind === 'files') return t('session.drop.files')
    if (props.kind === 'text') return t('session.drop.text')
    return t('session.drop.sessionLink')
})
</script>

<template>
    <div
        class="drop-overlay"
        :class="{ 'drop-overlay--fixed': fixed }"
        :aria-hidden="kind === 'sessionLink' ? 'true' : null"
    >
        <div class="drop-overlay-content">
            <wa-icon :name="icon" style="font-size: 3rem;"></wa-icon>
            <span>{{ label }}</span>
        </div>
    </div>
</template>

<style scoped>
.drop-overlay {
    position: absolute;
    inset: 0;
    background: rgba(0, 0, 0, 0.5);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 100;
    pointer-events: none;
}

.drop-overlay--fixed {
    position: fixed;
}

.drop-overlay-content {
    display: flex;
    flex-direction: column;
    align-items: center;
    /* A narrow chat wraps the label: keep it off the edges. */
    padding-inline: var(--wa-space-l);
    text-align: center;
    gap: var(--wa-space-m);
    color: white;
    font-size: var(--wa-font-size-xl);
    font-weight: 500;
}
</style>
