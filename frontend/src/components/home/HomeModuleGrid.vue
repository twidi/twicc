<script setup>
// HomeModuleGrid.vue - The adaptive masonry grid of a home (design:
// docs/plans/2026-12-06-home-modules-design.md).
//
// The grid measures its width and each module's height, and places the modules
// with `layoutMasonry` (absolute positions, moved with transforms). The columns
// are chosen from each type's nominal height (`placeholderHeight`), not from the
// content of the moment: for a given home and column count, a module is always in
// the same column, and a module that grows, empties or fills moves only the
// modules below it, in its columns. In edit
// mode each module gets a toolbar (drag handle, size, remove), its content
// turns inert and is clipped, and the modules move by drag and drop:
// immediate with a mouse, after a long press on touch screens. The handle also
// moves its module with the keyboard.
//
// Loading: each module is a HomeModuleHost. Until the module is ready, a
// placeholder holds its place, as high as the module was last time on this
// device (homes/moduleHeightCache.js) or as its type's estimate: the home is laid
// out at once. A module moves with a transition only once it has been placed with
// a height: nothing glides from the grid's corner.
import { computed, nextTick, onBeforeUnmount, onMounted, provide, reactive, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { columnCount, columnWidth, effectiveSpan, FULL_SPAN, layoutMasonry, moveEntry, pickDropIndex } from '../../homes/masonry.js'
import { getHomeModuleType, homeModuleLabelKey } from '../../homes/moduleRegistry.js'
import { moduleHeightKey, readModuleHeight, writeModuleHeight } from '../../homes/moduleHeightCache.js'
import { createEnterCounter, HOME_MODULE_ENTER } from '../../homes/moduleEnter.js'
import HomeModuleHost from './HomeModuleHost.vue'
import { startDragGesture } from '../../homes/dragGesture.js'
import { HOME_GRID_COLUMNS } from '../../homes/gridColumns.js'

const props = defineProps({
    /** The home shown: the key of its modules' remembered heights. */
    homeId: { type: String, required: true },
    /** Modules to show, in order: `{ key, type, span }`, known types only. */
    modules: { type: Array, required: true },
    editing: { type: Boolean, default: false },
    /** Viewport pixels hidden at the top (the sticky edit bar): the drag's auto-scroll zone starts below them. */
    pageInsetTop: { type: Function, default: () => 0 },
})
const emit = defineEmits(['move', 'remove', 'span'])
const { t } = useI18n()

// The gap between two modules and the minimum width of a column, in CSS pixels:
// `--wa-space-xl` (2rem) and 18.75rem (300px at 16px), measured on sizer elements
// as wide as them (they follow the user's font size).
const COLUMN_MIN_REM = 18.75 // the width of `.home-module-sizer--column`
const gap = ref(0)
const columnMinWidth = ref(0)
const gapSizerRef = ref(null)
const columnSizerRef = ref(null)

// --- Measures ---------------------------------------------------------------
const gridRef = ref(null)
const gridWidth = ref(0)
const heights = reactive({})
const elements = new Map()
let gridObserver = null
const moduleObserver = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver((entries) => {
    for (const entry of entries) {
        const key = entry.target.dataset.moduleKey
        if (!key) continue
        heights[key] = entry.target.offsetHeight
        rememberHeight(key)
    }
})

function setModuleElement(key, element) {
    const previous = elements.get(key)
    if (previous === element) return
    if (previous) moduleObserver?.unobserve(previous)
    if (element) {
        elements.set(key, element)
        heights[key] = element.offsetHeight
        moduleObserver?.observe(element)
    } else {
        elements.delete(key)
    }
}

function measureGrid() {
    gridWidth.value = gridRef.value?.clientWidth || 0
    gap.value = gapSizerRef.value?.getBoundingClientRect().width || 0
    columnMinWidth.value = columnSizerRef.value?.getBoundingClientRect().width || 0
}

onMounted(() => {
    measureGrid()
    if (typeof ResizeObserver !== 'undefined') {
        // The sizers too: a change of the font size changes them, not always the grid's width.
        gridObserver = new ResizeObserver(measureGrid)
        gridObserver.observe(gridRef.value)
        for (const sizer of [gapSizerRef.value, columnSizerRef.value]) if (sizer) gridObserver.observe(sizer)
    }
    // Transitions start once the first placement is on screen: no fly-in on load.
    requestAnimationFrame(() => requestAnimationFrame(() => { animate.value = true }))
})

onBeforeUnmount(() => {
    gridObserver?.disconnect()
    moduleObserver?.disconnect()
    cancelGesture()
})

const animate = ref(false)
const columns = computed(() => columnCount(gridWidth.value, gap.value, columnMinWidth.value))

// --- Loading (placeholders, remembered heights, entrances) -------------------
const readyKeys = reactive(new Set())
provide(HOME_MODULE_ENTER, createEnterCounter())

function heightKey(module) {
    return moduleHeightKey(props.homeId, module.key, effectiveSpan(module.span, columns.value), columns.value)
}

/** The type's estimate of a module's height (rem): its placeholder by default, and its weight for the columns. */
function nominalRem(module) {
    return getHomeModuleType(module.type)?.placeholderHeight ?? 15
}

/** The placeholder's height (rem): the module's last measured height here, else its type's estimate. */
function placeholderRem(module) {
    const remembered = gridWidth.value > 0 ? readModuleHeight(heightKey(module)) : null
    return remembered ?? nominalRem(module)
}

function rootFontSize() {
    return parseFloat(getComputedStyle(document.documentElement).fontSize) || 16
}

/** Remember a ready module's height for its next placeholder (not while edited: its content is clipped). */
function rememberHeight(key) {
    if (!readyKeys.has(key) || props.editing || gridWidth.value <= 0) return
    const module = props.modules.find((entry) => entry.key === key)
    const element = elements.get(key)
    if (!module || !element) return
    writeModuleHeight(heightKey(module), element.offsetHeight / rootFontSize())
}

function onModuleReady(key) {
    readyKeys.add(key)
    // After the module's own render: its real height.
    nextTick(() => rememberHeight(key))
}

// A module moves with a transition only once it has been shown placed, with a height:
// its first place is set at once (no glide from the grid's corner).
const placedKeys = reactive(new Set())
watch(() => props.modules.map((module) => (heights[module.key] > 0 ? module.key : null)), (keys) => {
    const fresh = keys.filter((key) => key && !placedKeys.has(key))
    if (!fresh.length) return
    requestAnimationFrame(() => requestAnimationFrame(() => {
        for (const key of fresh) if (heights[key] > 0) placedKeys.add(key)
    }))
}, { immediate: true })
const grid = computed(() => ({ columns: columns.value, columnWidth: columnWidth(gridWidth.value, columns.value, gap.value), gap: gap.value }))
// For the modules: null until the grid has measured its width (columnCount gives 1 for a width of 0).
provide(HOME_GRID_COLUMNS, computed(() => (gridWidth.value > 0 ? columns.value : null)))

// --- Drag state ---------------------------------------------------------------
const drag = reactive({
    key: null,        // the dragged module
    from: -1,         // its index when the drag started
    target: -1,       // its index in the preview
    x: 0,             // its top-left corner, grid coordinates
    y: 0,
    grabX: 0,         // pointer offset inside the module
    grabY: 0,
})
const pressingKey = ref(null)
let cancelGesture = () => {}

/** The order shown: the stored order, or the drag preview. */
const displayed = computed(() => {
    if (drag.key === null) return props.modules
    return moveEntry(props.modules, drag.from, drag.target)
})

// CSS pixels per rem, from the column sizer (it follows the user's font size).
const remPx = computed(() => columnMinWidth.value / COLUMN_MIN_REM)

/** A module as `layoutMasonry` takes it: its measured height, and its nominal height as weight. */
function layoutItem(module) {
    return {
        key: module.key,
        span: module.span,
        height: heights[module.key] ?? 0,
        weight: nominalRem(module) * remPx.value,
    }
}

const items = computed(() => displayed.value.map(layoutItem))

const placement = computed(() => layoutMasonry(items.value, grid.value))

function moduleStyle(module) {
    const position = placement.value.positions[module.key]
    if (!position) return { visibility: 'hidden' }
    if (module.key === drag.key) {
        return { width: `${position.width}px`, transform: `translate(${drag.x}px, ${drag.y}px)` }
    }
    return { width: `${position.width}px`, transform: `translate(${position.x}px, ${position.y}px)` }
}

const placeholderStyle = computed(() => {
    if (drag.key === null) return null
    const position = placement.value.positions[drag.key]
    if (!position) return null
    return {
        width: `${position.width}px`,
        height: `${heights[drag.key] ?? 0}px`,
        transform: `translate(${position.x}px, ${position.y}px)`,
    }
})

function gridPoint(point) {
    const rect = gridRef.value.getBoundingClientRect()
    return { x: point.x - rect.left, y: point.y - rect.top }
}

function updateDrag(point) {
    const local = gridPoint(point)
    drag.x = local.x - drag.grabX
    drag.y = local.y - drag.grabY
    const position = placement.value.positions[drag.key]
    const center = { x: drag.x + (position?.width ?? 0) / 2, y: drag.y + (heights[drag.key] ?? 0) / 2 }
    drag.target = pickDropIndex(
        props.modules.map(layoutItem),
        drag.key,
        center,
        grid.value,
        drag.target,
    )
}

function onModulePointerDown(event, module, index) {
    if (!props.editing || drag.key !== null) return
    // The toolbar's own controls (size, remove) keep their click.
    if (event.target.closest('[data-home-no-drag]')) return
    const element = elements.get(module.key)
    if (!element) return
    cancelGesture()
    cancelGesture = startDragGesture(event, element, {
        onPending: (pending) => { pressingKey.value = pending ? module.key : null },
        onStart: (point) => {
            const local = gridPoint(point)
            const position = placement.value.positions[module.key]
            drag.grabX = local.x - (position?.x ?? 0)
            drag.grabY = local.y - (position?.y ?? 0)
            drag.from = index
            drag.target = index
            drag.key = module.key
            updateDrag(point)
        },
        onMove: updateDrag,
        pageInsetTop: props.pageInsetTop,
        onEnd: (commit) => {
            const { from, target } = drag
            drag.key = null
            drag.from = -1
            drag.target = -1
            cancelGesture = () => {}
            if (commit && from !== target && from >= 0 && target >= 0) {
                emit('move', from, target)
                announce(target)
            }
        },
    })
}

// --- Keyboard reorder (on the handle) ---------------------------------------
const announcement = ref('')
function announce(index) {
    announcement.value = t('common.reorder.moved', { position: index + 1, count: props.modules.length })
}

function onHandleKeydown(event, index) {
    const targets = {
        ArrowUp: index - 1,
        ArrowLeft: index - 1,
        ArrowDown: index + 1,
        ArrowRight: index + 1,
        Home: 0,
        End: props.modules.length - 1,
    }
    const target = targets[event.key]
    if (target === undefined) return
    event.preventDefault()
    event.stopPropagation()
    if (target < 0 || target >= props.modules.length || target === index) return
    const key = props.modules[index].key
    emit('move', index, target)
    announce(target)
    nextTick(() => elements.get(key)?.querySelector('.home-module-handle')?.focus())
}

// --- Size ---------------------------------------------------------------------
function spanLabel(span) {
    return span === FULL_SPAN ? t('home.edit.spanFull') : t('home.edit.spanColumns', { count: span }, span)
}

function onSpanSelect(event, module) {
    const value = event.detail?.item?.value
    if (value === undefined) return
    emit('span', module.key, value === FULL_SPAN ? FULL_SPAN : Number(value))
}

watch(() => props.editing, (editing) => {
    if (!editing) cancelGesture()
})
</script>

<template>
    <div
        ref="gridRef"
        class="home-module-grid"
        :class="{ 'is-editing': editing, 'is-animated': animate, 'is-dragging': drag.key !== null }"
        :style="{ height: `${placement.height}px` }"
    >
        <div v-if="placeholderStyle" class="home-module-placeholder" :style="placeholderStyle" aria-hidden="true"></div>
        <section
            v-for="(module, index) in modules"
            :key="module.key"
            :ref="(element) => setModuleElement(module.key, element)"
            class="home-module"
            :class="{
                'is-placed': placedKeys.has(module.key),
                'is-dragged': module.key === drag.key,
                'is-pressing': module.key === pressingKey,
            }"
            :data-module-key="module.key"
            :data-module-type="module.type"
            :style="moduleStyle(module)"
            :aria-label="$t(homeModuleLabelKey(module.type))"
            @pointerdown="onModulePointerDown($event, module, index)"
        >
            <div v-if="editing" class="home-module-toolbar">
                <button
                    type="button"
                    class="home-module-handle"
                    :aria-label="$t('home.edit.moveModule', { name: $t(homeModuleLabelKey(module.type)), position: index + 1, count: modules.length })"
                    :title="$t('common.reorder.drag')"
                    @keydown="onHandleKeydown($event, index)"
                    @click.prevent
                ><wa-icon name="grip-vertical" family="classic" variant="solid"></wa-icon></button>
                <wa-icon class="home-module-icon" :name="getHomeModuleType(module.type)?.icon"></wa-icon>
                <span class="home-module-name">{{ $t(homeModuleLabelKey(module.type)) }}</span>
                <wa-dropdown data-home-no-drag class="home-module-span" @wa-select="onSpanSelect($event, module)">
                    <wa-button slot="trigger" size="small" appearance="plain" variant="neutral" with-caret>
                        <wa-icon slot="start" name="arrows-left-right"></wa-icon>
                        {{ spanLabel(module.span) }}
                    </wa-button>
                    <wa-dropdown-item
                        v-for="span in getHomeModuleType(module.type)?.spans || []"
                        :key="span"
                        type="checkbox"
                        :checked="module.span === span"
                        :value="span"
                    >{{ spanLabel(span) }}</wa-dropdown-item>
                </wa-dropdown>
                <wa-button
                    data-home-no-drag
                    size="small"
                    appearance="plain"
                    variant="neutral"
                    class="home-module-remove"
                    :aria-label="$t('home.edit.removeModule', { name: $t(homeModuleLabelKey(module.type)) })"
                    :title="$t('home.edit.removeModule', { name: $t(homeModuleLabelKey(module.type)) })"
                    @click="emit('remove', module.key)"
                ><wa-icon name="xmark"></wa-icon></wa-button>
            </div>
            <div class="home-module-body" :inert="editing || undefined">
                <HomeModuleHost
                    v-if="getHomeModuleType(module.type)"
                    :type="module.type"
                    :placeholder-rem="placeholderRem(module)"
                    @ready="onModuleReady(module.key)"
                />
            </div>
        </section>
        <span class="home-module-announcement" aria-live="polite">{{ announcement }}</span>
        <div ref="gapSizerRef" class="home-module-sizer home-module-sizer--gap" aria-hidden="true"></div>
        <div ref="columnSizerRef" class="home-module-sizer home-module-sizer--column" aria-hidden="true"></div>
    </div>
</template>

<style scoped>
.home-module-grid {
    position: relative;
    width: 100%;
}

/* Every card of the home's modules (project and workspace tiles, statistics cards) takes the colours of the block
   cards (styles/surfaces.css: the Orchestration cards, the Timeline's session blocks), in light and dark. A rule on
   the host beats wa-card's own :host colours; :where keeps it weak, so a card's own border (a hover glow, an
   accent) still wins. */
.home-module-grid :deep(:where(wa-card)) {
    background-color: var(--block-card-bg);
    border-color: var(--block-card-border);
}

.home-module,
.home-module-placeholder {
    position: absolute;
    top: 0;
    left: 0;
    box-sizing: border-box;
}

.is-animated .home-module.is-placed:not(.is-dragged),
.is-animated .home-module-placeholder {
    transition: transform 200ms ease;
}

:root.reduce-motion .home-module,
:root.reduce-motion .home-module-placeholder {
    transition: none !important;
}


/* --- Edit mode --- */
.is-editing .home-module {
    border: 1px dashed var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-l);
    background: var(--wa-color-surface-default);
    padding: var(--wa-space-xs) var(--wa-space-s) var(--wa-space-s);
    cursor: grab;
    -webkit-user-select: none;
    user-select: none;
    -webkit-touch-callout: none;
}

.is-editing .home-module-body {
    /* Arranging long modules is easier when they are short: the content is
       clipped and fades out. It is inert, so nothing inside takes a click. */
    max-height: 220px;
    overflow: hidden;
    mask-image: linear-gradient(to bottom, black 60%, transparent);
    pointer-events: none;
}

/* A module that renders nothing keeps a little room while edited: something to grab. */
.is-editing :deep(.home-module-host.is-ready > .home-module-content:empty) {
    min-height: var(--wa-space-xl);
}

.home-module.is-pressing {
    transform-origin: center;
    outline: 2px solid var(--wa-color-brand-border-normal, var(--wa-color-brand));
    outline-offset: 2px;
}

.home-module.is-dragged {
    z-index: 2;
    cursor: grabbing;
    box-shadow: var(--wa-shadow-l);
    border-style: solid;
    border-color: var(--wa-color-brand);
}

.home-module-placeholder {
    border: 2px dashed var(--wa-color-brand);
    border-radius: var(--wa-border-radius-l);
    background: color-mix(in srgb, var(--wa-color-brand) 8%, transparent);
}

.home-module-toolbar {
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    margin-bottom: var(--wa-space-xs);
    min-height: 36px;
    font-size: var(--wa-font-size-s);
    font-weight: 600;
    color: var(--wa-color-text-quiet);
}

.home-module-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.home-module-icon {
    flex: none;
}

.home-module-handle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 32px;
    min-height: 36px;
    padding: 0;
    border: none;
    border-radius: var(--wa-border-radius-s);
    background: transparent;
    color: var(--wa-color-text-quiet);
    font-size: var(--wa-font-size-m);
    cursor: grab;
}

.home-module-handle:hover {
    color: var(--wa-color-text-normal);
    background: var(--wa-color-surface-alt, var(--wa-color-neutral-fill-quiet));
}

.home-module-handle:focus-visible {
    outline: var(--wa-focus-ring);
    outline-offset: var(--wa-focus-ring-offset);
}

.home-module-span,
.home-module-remove {
    flex: none;
    cursor: default;
}

/* As wide as the gap between two modules, or as a column at least (see the script): no height, nothing shown. */
.home-module-sizer {
    position: absolute;
    inset-block-start: 0;
    inset-inline-start: 0;
    height: 0;
    visibility: hidden;
    pointer-events: none;
}
.home-module-sizer--gap {
    width: var(--wa-space-xl);
}
.home-module-sizer--column {
    width: 18.75rem;
}

.home-module-announcement {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
}

@media (pointer: coarse) {
    .home-module-handle {
        width: 44px;
        min-height: 44px;
    }
}
</style>
