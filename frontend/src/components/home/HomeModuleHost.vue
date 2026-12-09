<script setup>
// HomeModuleHost.vue - One module of a home grid while it loads, then the module
// itself (design: docs/plans/2026-12-06-home-modules-design.md, "Loading").
//
// Until the module is ready, a placeholder holds its place, `placeholderRem` high:
// the grid lays the home out at once, and nothing starts from an unmeasured place.
// The module renders under it, hidden and out of the flow, so it mounts and loads
// its data. It is ready once its component has mounted and nothing inside holds it
// (`holdHomeModuleUntil`, composables/useHomeModuleReady.js), or after READY_TIMEOUT_MS
// at most. Then the module takes its real height and enters (the home cards' fade
// and rise); the placeholder fades out.
//
// The placeholder itself fades in after SKELETON_DELAY_MS: a module ready sooner (its
// code and data already there, e.g. back on the home) shows at once, with no
// placeholder and no entrance.
import { computed, inject, onBeforeUnmount, onMounted, provide, ref, shallowRef } from 'vue'
import { HOME_MODULE_READY } from '../../composables/useHomeModuleReady'
import { loadedHomeModuleComponent, loadHomeModuleComponent } from '../../homes/moduleComponents.js'
import { getHomeModuleType } from '../../homes/moduleRegistry.js'
import { HOME_MODULE_ENTER } from '../../homes/moduleEnter.js'

/** The placeholder shows only past this delay (keep in sync with the CSS below). */
const SKELETON_DELAY_MS = 150
/** A module still held after this long shows anyway. */
const READY_TIMEOUT_MS = 4000
/** How long the placeholder takes to fade out once the module is ready. */
const SKELETON_FADE_MS = 260

const props = defineProps({
    type: { type: String, required: true },
    /** The placeholder's height, in rem (title included). */
    placeholderRem: { type: Number, required: true },
    /** The stored module, given to the component only when its type takes it (`moduleProp`). */
    module: { type: Object, default: null },
})
const emit = defineEmits(['ready'])

const enter = inject(HOME_MODULE_ENTER, null)

const component = shallowRef(loadedHomeModuleComponent(props.type))
// The type never changes for a host: read once. Other types get no `module` (it would fall through as an attribute).
const takesModule = !!getHomeModuleType(props.type)?.moduleProp
const componentProps = computed(() => (takesModule ? { module: props.module } : null))
const ready = ref(false)
const entering = ref(false)
const enterIndex = ref(0)
const skeletonShown = ref(true)

let mountedAt = 0
let componentMounted = false
let holds = 0
let disposed = false
const timers = new Set()

function later(fn, ms) {
    const timer = setTimeout(() => {
        timers.delete(timer)
        fn()
    }, ms)
    timers.add(timer)
}

provide(HOME_MODULE_READY, {
    hold() {
        holds++
        let released = false
        return () => {
            if (released) return
            released = true
            holds--
            check()
        }
    },
})

function markReady() {
    if (ready.value || disposed) return
    ready.value = true
    // The placeholder was on screen: the module enters, and the placeholder fades out.
    if (performance.now() - mountedAt >= SKELETON_DELAY_MS) {
        entering.value = true
        enterIndex.value = enter ? enter.next() : 0
        later(() => { skeletonShown.value = false }, SKELETON_FADE_MS)
    } else {
        skeletonShown.value = false
    }
    emit('ready')
}

function check() {
    if (componentMounted && holds === 0) markReady()
}

function onComponentMounted() {
    componentMounted = true
    check()
}

if (!component.value) {
    loadHomeModuleComponent(props.type)
        .then((loaded) => {
            if (!disposed) component.value = loaded
        })
        // A module whose code fails to load shows nothing, as a module that renders nothing.
        .catch(() => markReady())
}

onMounted(() => {
    mountedAt = performance.now()
    later(markReady, READY_TIMEOUT_MS)
})

onBeforeUnmount(() => {
    disposed = true
    for (const timer of timers) clearTimeout(timer)
    timers.clear()
})
</script>

<template>
    <div class="home-module-host" :class="{ 'is-ready': ready, 'is-entering': entering }">
        <div
            class="home-module-content"
            :style="entering ? { '--home-module-enter-index': enterIndex } : null"
            :aria-hidden="ready ? undefined : 'true'"
        >
            <component :is="component" v-if="component" v-bind="componentProps" @vue:mounted="onComponentMounted" />
        </div>
        <div
            v-if="skeletonShown"
            class="home-module-skeleton"
            :style="{ height: `${placeholderRem}rem` }"
            aria-hidden="true"
        >
            <template v-if="placeholderRem > 0">
                <span class="home-module-skeleton-title"></span>
                <span class="home-module-skeleton-box"></span>
            </template>
        </div>
    </div>
</template>

<style scoped>
.home-module-host {
    position: relative;
}

/* Not ready: the module renders, hidden and out of the flow (as wide as its place, so it
   lays out as it will show); the placeholder gives the height. */
.home-module-host:not(.is-ready) > .home-module-content {
    position: absolute;
    inset-inline: 0;
    top: 0;
    visibility: hidden;
    pointer-events: none;
}

/* Ready: the module enters with the home cards' fade and rise (styles/motion.css,
   `home-card-in`), a little after the module before it. */
.home-module-host.is-entering > .home-module-content {
    animation: home-card-in 420ms var(--motion-ease-out) backwards;
    animation-delay: calc(var(--home-module-enter-index, 0) * 50ms);
}

/* The placeholder: a module title and the home cards' box, quiet. It fades in after a short
   delay (SKELETON_DELAY_MS): a module ready at once never shows it. */
.home-module-skeleton {
    display: flex;
    flex-direction: column;
    gap: var(--wa-space-s);
    box-sizing: border-box;
    animation: home-module-skeleton-in 200ms ease 150ms backwards;
}
.home-module-host.is-ready > .home-module-skeleton {
    position: absolute;
    inset-inline: 0;
    top: 0;
    opacity: 0;
    transition: opacity 260ms ease;
    pointer-events: none;
}
.home-module-skeleton-title {
    flex: none;
    width: 40%;
    height: 0.75rem;
    border-radius: var(--wa-border-radius-s);
    background: color-mix(in oklab, var(--wa-color-text-normal) 10%, transparent);
}
.home-module-skeleton-box {
    position: relative;
    flex: 1;
    overflow: hidden;
    background-color: color-mix(in oklab, var(--block-card-bg) 60%, transparent);
    border: var(--wa-panel-border-width) var(--wa-panel-border-style) var(--block-card-border);
    border-radius: var(--wa-panel-border-radius);
}
/* A slow light sweep: something is coming. */
.home-module-skeleton-box::after {
    content: '';
    position: absolute;
    inset: 0;
    translate: -100% 0;
    background: linear-gradient(90deg, transparent, color-mix(in oklab, var(--wa-color-text-normal) 6%, transparent), transparent);
    animation: home-module-skeleton-sweep 1.6s ease-in-out infinite;
}
:root.reduce-motion .home-module-skeleton-box::after,
:root.reduce-effects .home-module-skeleton-box::after {
    animation: none;
    display: none;
}

@keyframes home-module-skeleton-in {
    from {
        opacity: 0;
    }
}
@keyframes home-module-skeleton-sweep {
    to {
        translate: 100% 0;
    }
}
</style>
