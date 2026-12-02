<script setup>
import { ref, watch } from 'vue'

const props = defineProps({
    visible: Boolean,
    x: { type: Number, default: 0 },
    y: { type: Number, default: 0 },
    header: { type: String, required: true },
    wrapHeader: Boolean,
})

const emit = defineEmits(['select', 'close'])
const dropdown = ref(null)

watch([dropdown, () => props.visible], async ([element, visible]) => {
    if (!element) return
    // Let Web Awesome render its initially closed popup before opening it.
    // Its initial open render skips the document handlers for outside clicks and Escape.
    if (visible) await element.updateComplete
    if (dropdown.value === element && props.visible === visible) element.open = visible
}, { flush: 'post' })

function handleSelect(event) {
    const value = event.detail?.item?.value
    if (!value) return
    emit('select', value)
}
</script>

<template>
    <Teleport to="body">
        <wa-dropdown
            ref="dropdown"
            placement="bottom-start"
            :distance="0"
            class="context-menu-dropdown"
            @wa-select="handleSelect"
            @wa-after-hide.self="visible && $emit('close')"
        >
            <span slot="trigger" class="context-menu-trigger" :style="{ left: x + 'px', top: y + 'px' }"></span>
            <wa-dropdown-item disabled class="context-menu-header" :class="{ 'wrap-header': wrapHeader }">
                <span class="context-menu-title">{{ header }}</span>
                <slot name="header-details"></slot>
            </wa-dropdown-item>
            <wa-divider></wa-divider>
            <slot></slot>
        </wa-dropdown>
    </Teleport>
</template>

<style scoped>
.context-menu-trigger {
    position: fixed;
    width: 0;
    height: 0;
    overflow: hidden;
    pointer-events: none;
}

.context-menu-header {
    font-size: var(--wa-font-size-s);
}

.wrap-header {
    max-inline-size: min(26rem, calc(100vw - 3rem));
}

.wrap-header .context-menu-title {
    display: block;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
}
</style>
