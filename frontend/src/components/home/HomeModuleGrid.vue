<script setup>
// HomeModuleGrid.vue - The adaptive masonry grid of a home (design:
// docs/plans/2026-12-06-home-modules-design.md).
//
// The grid measures its width and each module's height, and places the modules
// with `layoutMasonry` (absolute positions, moved with transforms). Each module
// sits in the column the user chose (`column`, a position across the width that
// serves every column count); a home never arranged is placed automatically from
// each type's nominal height (`placeholderHeight`), never from the content of the
// moment. A module never changes column on its own: one that grows, empties or
// fills moves only the modules below it, in its columns. In edit
// mode each module keeps its real size (the layout does not change), gets a
// toolbar over its top (drag handle, size, remove), its content turns inert,
// and the modules move by drag and drop:
// immediate with a mouse, after a long press on touch screens. The handle also
// moves its module with the keyboard.
//
// Loading: each module is a HomeModuleHost. Until the module is ready, a
// placeholder holds its place, as high as the module was last time on this
// device (homes/moduleHeightCache.js) or as its type's estimate: the home is laid
// out at once. A module moves with a transition only once it has been placed with
// a height: nothing glides from the grid's corner.
//
// Widgets (artifact widgets design): a widget module's iframe is a pooled frame
// (PersistentFrame), painted by the page's FrameHost over the module's placeholder.
// It follows its placeholder on resize and scroll only, and a module moved by a
// `transform` is neither: the grid announces each move to the frame pool
// (`bumpGeometry`), only while it shows a widget.
import { computed, nextTick, onBeforeUnmount, onMounted, provide, reactive, ref, toRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { columnCount, columnWidth, effectiveSpan, FULL_SPAN, layoutMasonry, MAX_COLUMNS, pickDrop } from '../../homes/masonry.js'
import { getHomeModuleType, homeModuleLabelKey, takesModuleProp } from '../../homes/moduleRegistry.js'
import { cleanHeight, DEFAULT_HEIGHT_LEVEL, heightCapRem, HEIGHT_LEVELS, heightLevelLabelKey, nominalHeightRem } from '../../homes/heightLevels.js'
import { moduleHeightKey, readModuleHeight, writeModuleHeight } from '../../homes/moduleHeightCache.js'
import { createEnterCounter, HOME_MODULE_ENTER } from '../../homes/moduleEnter.js'
import HomeModuleHost from './HomeModuleHost.vue'
import { startDragGesture } from '../../homes/dragGesture.js'
import { HOME_GRID_COLUMNS, HOME_GRID_EDITING } from '../../homes/gridColumns.js'
import { WIDGET_MODULE_TYPE, widgetFallbackName } from '../../homes/homeConfig.js'
import { isModuleEntranceEnd, isModuleMoveEnd } from '../../homes/widgetModule.js'
import { useArtifactWidgetsStore } from '../../stores/artifactWidgets.js'
import { useDataStore } from '../../stores/data.js'
import { useFramePoolStore } from '../../stores/framePool.js'

const props = defineProps({
    /** The home shown: the key of its modules' remembered heights. */
    homeId: { type: String, required: true },
    /** Modules to show, in order: `{ key, type, span }`, known types only. */
    modules: { type: Array, required: true },
    editing: { type: Boolean, default: false },
    /** The most columns the grid shows, whatever the screen width (the home's `maxColumns`). */
    maxColumns: { type: Number, default: MAX_COLUMNS },
    /** Viewport pixels hidden at the top (the sticky edit bar): the drag's auto-scroll zone starts below them. */
    pageInsetTop: { type: Function, default: () => 0 },
})
// `arrange`: the modules in their new order, each `{ key, column }`. `remove` and `span`
// also give the columns shown (`shownColumns()`), for a home placed automatically.
const emit = defineEmits(['arrange', 'remove', 'span', 'height'])
const { t } = useI18n()
const widgetsStore = useArtifactWidgetsStore()
const dataStore = useDataStore()
const framePool = useFramePoolStore()

// The widget modules' names (`key -> name`), from the widgets store, else their file names: computed
// once per change of the modules, the discovery or the bookmarks, not at each render.
const widgetLabels = computed(() => {
    const labels = {}
    for (const module of props.modules) {
        if (module.type !== WIDGET_MODULE_TYPE || !module.widget) continue
        const { bookmarkId, path } = module.widget
        labels[module.key] = widgetsStore.widget(bookmarkId, path)?.name
            || widgetFallbackName(path, dataStore.artifactBookmarks[bookmarkId]?.name)
    }
    return labels
})

/** A module's name, in edit mode and for accessibility: a widget's own name, else its type's label. */
function moduleLabel(module) {
    return widgetLabels.value[module.key] ?? t(homeModuleLabelKey(module.type))
}

// The gap between two modules and the minimum width of a column, in CSS pixels:
// `--wa-space-xl` (2rem) and 18.75rem (300px at 16px), measured on sizer elements
// as wide as them (they follow the user's font size).
const COLUMN_MIN_REM = 18.75 // the width of `.home-module-sizer--column`
const gap = ref(0)
const columnMinWidth = ref(0)
const gapSizerRef = ref(null)
const columnSizerRef = ref(null)
// As wide as the grid, never higher than 0: the grid's width without observing the
// grid itself. The grid's height follows its modules: observed, each module resize
// would change it inside the same resize pass ("ResizeObserver loop completed with
// undelivered notifications"), and wake the observer for nothing.
const widthSizerRef = ref(null)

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
    gridWidth.value = widthSizerRef.value?.getBoundingClientRect().width || 0
    gap.value = gapSizerRef.value?.getBoundingClientRect().width || 0
    columnMinWidth.value = columnSizerRef.value?.getBoundingClientRect().width || 0
}

onMounted(() => {
    measureGrid()
    if (typeof ResizeObserver !== 'undefined') {
        // The sizers only: the grid's width, and the font size (it changes the gap and
        // the column, not always the grid's width).
        gridObserver = new ResizeObserver(measureGrid)
        for (const sizer of [widthSizerRef.value, gapSizerRef.value, columnSizerRef.value]) if (sizer) gridObserver.observe(sizer)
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
const columns = computed(() => columnCount(gridWidth.value, gap.value, columnMinWidth.value, props.maxColumns))

// --- Loading (placeholders, remembered heights, entrances) -------------------
const readyKeys = reactive(new Set())
provide(HOME_MODULE_ENTER, createEnterCounter())

function heightKey(module) {
    return moduleHeightKey(props.homeId, module.key, effectiveSpan(module.span, columns.value), columns.value, cleanHeight(module.height))
}

/** The type's estimate of a module's height (rem): its placeholder by default, and its weight for the columns. */
function nominalRem(module) {
    const entry = getHomeModuleType(module.type)
    const rem = entry?.placeholderHeight ?? 15
    return entry?.height ? nominalHeightRem(rem, module.height, entry.heightScale) : rem
}

/** The placeholder's height (rem): the module's last measured height here, else its type's estimate. */
function placeholderRem(module) {
    const remembered = gridWidth.value > 0 ? readModuleHeight(heightKey(module)) : null
    return remembered ?? nominalRem(module)
}

function rootFontSize() {
    return parseFloat(getComputedStyle(document.documentElement).fontSize) || 16
}

/** Remember a ready module's height for its next placeholder (not while edited: an empty module grows to its toolbar). */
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
provide(HOME_GRID_EDITING, toRef(props, 'editing'))

// --- Drag state ---------------------------------------------------------------
const drag = reactive({
    key: null,        // the dragged module
    index: -1,        // its index among the other modules, in the preview
    column: null,     // its column in the preview
    shown: null,      // the columns shown when it started (see `shownColumns`)
    x: 0,             // its top-left corner, grid coordinates
    y: 0,
    grabX: 0,         // pointer offset inside the module
    grabY: 0,
})
const pressingKey = ref(null)
let cancelGesture = () => {}

/** The modules shown: as stored, or the drag preview. */
const displayed = computed(() => {
    if (drag.key === null) return props.modules
    return withModuleAt(withShownColumns(props.modules, drag.shown), drag.key, drag.index, drag.column)
})

/**
 * The modules, each one without a column placed in the column it shows in (`shown`). While
 * a module moves, the others keep their place: a home placed automatically is not placed
 * again without the moved module.
 */
function withShownColumns(modules, shown) {
    if (!shown) return modules
    return modules.map((module) => (module.column || !shown[module.key] ? module : { ...module, column: shown[module.key] }))
}

/** The modules with `key` moved to `index` among the others, in `column`. */
function withModuleAt(modules, key, index, column) {
    const moved = modules.find((module) => module.key === key)
    const others = modules.filter((module) => module.key !== key)
    return [...others.slice(0, index), { ...moved, column }, ...others.slice(index)]
}

// CSS pixels per rem, from the column sizer (it follows the user's font size).
const remPx = computed(() => columnMinWidth.value / COLUMN_MIN_REM)

/** A module as `layoutMasonry` takes it: its measured height, and its nominal height as weight. */
function layoutItem(module) {
    return {
        key: module.key,
        span: module.span,
        height: heights[module.key] ?? 0,
        weight: nominalRem(module) * remPx.value,
        column: module.column,
    }
}

const items = computed(() => displayed.value.map(layoutItem))

const placement = computed(() => layoutMasonry(items.value, grid.value))

// --- Pooled frames (widgets) ----------------------------------------------------
// A pooled frame re-measures its placeholder on resize and scroll only. Every other
// move of a module is announced: a new placement (it moves the modules at once with
// reduced motion), the end of a module's move transition or of its entrance, the edit
// mode switch and the end of a drag. Nothing while the grid shows no widget.
const hasWidgets = computed(() => props.modules.some((module) => module.type === WIDGET_MODULE_TYPE))

function bumpFrames() {
    if (hasWidgets.value) framePool.bumpGeometry()
}

watch(() => (hasWidgets.value ? placement.value : null), (value) => {
    if (value) framePool.bumpGeometry()
}, { flush: 'post' })
watch(() => props.editing, bumpFrames, { flush: 'post' })

function onModuleTransitionEnd(event) {
    // The event bubbles from every transition inside the module (a hover): its own move only.
    if (isModuleMoveEnd(event)) bumpFrames()
}

function onModuleAnimationEnd(event) {
    // The module's entrance (on its host's content) moves it after it was placed; a card
    // cascade inside the module is not a move.
    if (isModuleEntranceEnd(event)) bumpFrames()
}

/**
 * The column every module shows in right now (`{ key: { index, of } }`): its own, else
 * the one the automatic placement gave it. A change saves them, so the first change to
 * a home placed automatically moves nothing else. Null before the grid is measured.
 */
function shownColumns() {
    if (gridWidth.value <= 0) return null
    const result = {}
    for (const module of props.modules) {
        const position = placement.value.positions[module.key]
        result[module.key] = module.column ?? { index: position?.start ?? 0, of: columns.value }
    }
    return result
}

/**
 * The column of a new module of `type`: the lowest run of columns its span needs. `span`: the new
 * module's own span (a widget's declared size), else the type's default. Null before the grid is measured.
 */
function newModuleColumn(type, span = null) {
    if (gridWidth.value <= 0) return null
    const columnSpan = effectiveSpan(span ?? getHomeModuleType(type)?.defaultSpan ?? 1, columns.value)
    const bottoms = new Array(columns.value).fill(0)
    for (const module of props.modules) {
        const position = placement.value.positions[module.key]
        if (!position) continue
        for (let c = position.start; c < position.start + position.span; c++) {
            bottoms[c] = Math.max(bottoms[c], position.y + (heights[module.key] ?? 0))
        }
    }
    let best = 0
    let bestBottom = Infinity
    for (let start = 0; start + columnSpan <= columns.value; start++) {
        const bottom = Math.max(...bottoms.slice(start, start + columnSpan))
        if (bottom < bestBottom) {
            bestBottom = bottom
            best = start
        }
    }
    return { index: best, of: columns.value }
}

defineExpose({ shownColumns, newModuleColumn })

/** Where a module is for a screen reader: its column, and its rank among the modules of that column. */
function columnSlot(key) {
    const position = placement.value.positions[key]
    if (!position) return { column: 1, position: 1, count: 1 }
    const inColumn = props.modules
        .map((module) => placement.value.positions[module.key])
        .filter((other) => other && other.start <= position.start && position.start < other.start + other.span)
        .sort((a, b) => a.y - b.y)
    return { column: position.start + 1, position: inColumn.indexOf(position) + 1, count: inColumn.length }
}

/** Save a new arrangement: every shown module, in order, with its column. */
function emitArrangement(modules, shown) {
    emit('arrange', modules.map((module) => ({ key: module.key, column: module.column ?? shown?.[module.key] ?? null })))
}

function moduleStyle(module) {
    const position = placement.value.positions[module.key]
    if (!position) return { visibility: 'hidden' }
    // The module's maximum height, for the CSS of the modules that take one.
    const entry = getHomeModuleType(module.type)
    const cap = entry?.height ? { '--home-module-max-height': `${heightCapRem(module.height, entry.heightScale)}rem` } : null
    if (module.key === drag.key) {
        return { ...cap, width: `${position.width}px`, transform: `translate(${drag.x}px, ${drag.y}px)` }
    }
    return { ...cap, width: `${position.width}px`, transform: `translate(${position.x}px, ${position.y}px)` }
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
    const drop = pickDrop(
        withShownColumns(props.modules, drag.shown).map(layoutItem),
        drag.key,
        { left: drag.x, middle: drag.y + (heights[drag.key] ?? 0) / 2 },
        grid.value,
    )
    if (drop) {
        drag.index = drop.index
        drag.column = drop.column
    }
}

function onModulePointerDown(event, module, index) {
    if (!props.editing || drag.key !== null) return
    // The toolbar's own controls (size, remove) keep their click.
    if (event.target.closest('[data-home-no-drag]')) return
    const element = elements.get(module.key)
    if (!element) return
    cancelGesture()
    // Set when the drag starts: the columns shown before the move, and the module's own.
    let shown = null
    let startColumn = null
    cancelGesture = startDragGesture(event, element, {
        onPending: (pending) => { pressingKey.value = pending ? module.key : null },
        onStart: (point) => {
            const local = gridPoint(point)
            const position = placement.value.positions[module.key]
            drag.grabX = local.x - (position?.x ?? 0)
            drag.grabY = local.y - (position?.y ?? 0)
            // The columns shown before the move: saved with the new arrangement.
            shown = shownColumns()
            startColumn = shown?.[module.key] ?? null
            drag.shown = shown
            drag.index = index
            drag.column = startColumn
            drag.key = module.key
            updateDrag(point)
        },
        onMove: updateDrag,
        pageInsetTop: props.pageInsetTop,
        onEnd: (commit) => {
            const key = drag.key
            const modules = displayed.value
            const moved = modules.findIndex((entry) => entry.key === key) !== index
                || !sameColumn(drag.column, startColumn)
            drag.key = null
            drag.index = -1
            drag.column = null
            drag.shown = null
            cancelGesture = () => {}
            if (commit && key !== null && moved) {
                emitArrangement(modules, shown)
                announce(key)
            }
            bumpFrames()
        },
    })
}

function sameColumn(a, b) {
    return a?.index === b?.index && a?.of === b?.of
}

// --- Keyboard moves (on the handle) ------------------------------------------
// Up and Down: one place up or down in its columns. Left and Right: to the next
// column, at the same height (the drop rules of `pickDrop`). Home and End: the top
// or the bottom of its columns.
const announcement = ref('')
function announce(key) {
    // After the store's update: the new place.
    nextTick(() => {
        announcement.value = t('home.edit.moved', columnSlot(key))
    })
}

function onHandleKeydown(event, index) {
    if (!['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return
    event.preventDefault()
    event.stopPropagation()
    const modules = props.modules
    const module = modules[index]
    const positions = placement.value.positions
    const position = positions[module.key]
    if (!position) return
    const shown = shownColumns()
    const own = shown?.[module.key] ?? module.column
    // The other modules in its columns, top to bottom.
    const column = modules
        .filter((other) => other.key !== module.key)
        .filter((other) => {
            const p = positions[other.key]
            return p && p.start < position.start + position.span && position.start < p.start + p.span
        })
        .sort((a, b) => positions[a.key].y - positions[b.key].y)
    const above = column.filter((other) => positions[other.key].y < position.y)
    const below = column.filter((other) => positions[other.key].y > position.y)
    const others = modules.filter((other) => other.key !== module.key)
    let target = null
    if (event.key === 'ArrowUp' && above.length) target = { index: others.indexOf(above.at(-1)), column: own }
    if (event.key === 'ArrowDown' && below.length) target = { index: others.indexOf(below[0]) + 1, column: own }
    if (event.key === 'Home' && above.length) target = { index: others.indexOf(above[0]), column: own }
    if (event.key === 'End' && below.length) target = { index: others.indexOf(below.at(-1)) + 1, column: own }
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        const next = position.start + (event.key === 'ArrowLeft' ? -1 : 1)
        if (next >= 0 && next + position.span <= columns.value) {
            target = pickDrop(
                withShownColumns(modules, shown).map(layoutItem),
                module.key,
                { left: next * (grid.value.columnWidth + grid.value.gap), middle: position.y + (heights[module.key] ?? 0) / 2 },
                grid.value,
            )
        }
    }
    if (!target) return
    emitArrangement(withModuleAt(withShownColumns(modules, shown), module.key, target.index, target.column), shown)
    announce(module.key)
    nextTick(() => elements.get(module.key)?.querySelector('.home-module-handle')?.focus())
}

// --- Size ---------------------------------------------------------------------
function spanLabel(span) {
    return span === FULL_SPAN ? t('home.edit.spanFull') : t('home.edit.spanColumns', { count: span }, span)
}

// The height menu's label: a fixed-height module (a widget) is exactly that tall, the others at most.
function heightMenuLabel(module) {
    return t(getHomeModuleType(module.type)?.fixedHeight ? 'home.edit.fixedHeightLabel' : 'home.edit.heightLabel')
}

function onSpanSelect(event, module) {
    const value = event.detail?.item?.value
    if (value === undefined) return
    emit('span', module.key, value === FULL_SPAN ? FULL_SPAN : Number(value), shownColumns())
}

function onHeightSelect(event, module) {
    const value = event.detail?.item?.value
    if (value === undefined) return
    emit('height', module.key, value, shownColumns())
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
            :aria-label="moduleLabel(module)"
            @pointerdown="onModulePointerDown($event, module, index)"
            @transitionend="onModuleTransitionEnd"
            @animationend="onModuleAnimationEnd"
        >
            <div v-if="editing" class="home-module-toolbar">
                <button
                    type="button"
                    class="home-module-handle"
                    :aria-label="$t('home.edit.moveModule', { name: moduleLabel(module), ...columnSlot(module.key) })"
                    :title="$t('common.reorder.drag')"
                    @keydown="onHandleKeydown($event, index)"
                    @click.prevent
                ><wa-icon name="grip-vertical" family="classic" variant="solid"></wa-icon></button>
                <wa-icon class="home-module-icon" :name="getHomeModuleType(module.type)?.icon"></wa-icon>
                <span class="home-module-name">{{ moduleLabel(module) }}</span>
                <div class="home-module-sizes">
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
                <wa-dropdown v-if="getHomeModuleType(module.type)?.height" data-home-no-drag class="home-module-height" @wa-select="onHeightSelect($event, module)">
                    <wa-button slot="trigger" size="small" appearance="plain" variant="neutral" with-caret :aria-label="heightMenuLabel(module)" :title="heightMenuLabel(module)">
                        <wa-icon slot="start" name="arrows-up-down"></wa-icon>
                        {{ $t(heightLevelLabelKey(cleanHeight(module.height) ?? DEFAULT_HEIGHT_LEVEL)) }}
                    </wa-button>
                    <wa-dropdown-item
                        v-for="level in HEIGHT_LEVELS"
                        :key="level.name"
                        type="checkbox"
                        :checked="(cleanHeight(module.height) ?? DEFAULT_HEIGHT_LEVEL) === level.name"
                        :value="level.name"
                    >{{ $t(heightLevelLabelKey(level.name)) }}</wa-dropdown-item>
                </wa-dropdown>
                </div>
                <wa-button
                    data-home-no-drag
                    size="small"
                    appearance="plain"
                    variant="neutral"
                    class="home-module-remove"
                    :aria-label="$t('home.edit.removeModule', { name: moduleLabel(module) })"
                    :title="$t('home.edit.removeModule', { name: moduleLabel(module) })"
                    @click="emit('remove', module.key, shownColumns())"
                ><wa-icon name="xmark"></wa-icon></wa-button>
            </div>
            <div class="home-module-body" :inert="editing || undefined">
                <HomeModuleHost
                    v-if="getHomeModuleType(module.type)"
                    :type="module.type"
                    :placeholder-rem="placeholderRem(module)"
                    :module="takesModuleProp(module.type) ? module : null"
                    @ready="onModuleReady(module.key)"
                />
            </div>
        </section>
        <span class="home-module-announcement" aria-live="polite">{{ announcement }}</span>
        <div ref="widthSizerRef" class="home-module-sizer home-module-sizer--width" aria-hidden="true"></div>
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


/* --- Edit mode ---
   A module keeps its real size while edited: the home keeps the layout it has out of
   edit mode, so a gap seen before entering it is still there to fill. Nothing in edit
   mode takes room: the frame is drawn over the module, the toolbar lies over its top.
   Only a module that renders nothing grows, to the toolbar's height: something to grab. */
.is-editing .home-module {
    container: home-module / inline-size;
    min-height: 36px;
    cursor: grab;
    -webkit-user-select: none;
    user-select: none;
    -webkit-touch-callout: none;
}

.is-editing .home-module::after {
    content: '';
    position: absolute;
    inset: 0;
    border: 1px dashed var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-l);
    pointer-events: none;
}

.is-editing .home-module-body {
    /* Inert: nothing inside takes a click. */
    pointer-events: none;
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
    border-radius: var(--wa-border-radius-l);
}

.home-module.is-dragged::after {
    border-style: solid;
    border-color: var(--wa-color-brand);
}

.home-module-placeholder {
    border: 2px dashed var(--wa-color-brand);
    border-radius: var(--wa-border-radius-l);
    background: color-mix(in srgb, var(--wa-color-brand) 8%, transparent);
}

.home-module-toolbar {
    position: absolute;
    inset-block-start: 0;
    inset-inline: 0;
    z-index: 1;
    display: flex;
    align-items: center;
    gap: var(--wa-space-2xs);
    min-height: 36px;
    padding-inline: 0 var(--wa-space-2xs);
    border: 1px solid var(--wa-color-surface-border);
    border-radius: var(--wa-border-radius-l);
    background: var(--wa-color-surface-raised);
    box-shadow: var(--wa-shadow-s);
    font-size: var(--wa-font-size-s);
    font-weight: 600;
    color: var(--wa-color-text-quiet);
}

/* The size dropdowns (columns, height): part of the toolbar's row; on a narrow module, a row of their own
   (see the container query below). */
.home-module-sizes {
    display: contents;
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
.home-module-height,
.home-module-remove {
    flex: none;
    cursor: default;
}

/* A narrow module (a phone, a narrow column): the toolbar has two rows, so the module's name stays readable.
   Row 1: handle, icon, name, remove button. Row 2: the size dropdowns, under the name. A module that renders
   nothing grows to the two rows. */
@container home-module (width < 32rem) {
    .home-module-toolbar {
        flex-wrap: wrap;
    }

    /* Compact rows: the buttons take a smaller height (a form control's own is a touch target's, and on a
       phone it is larger still), so the two rows are not far apart. */
    .home-module-toolbar {
        --wa-form-control-height: 1.75rem;
        row-gap: 0;
    }

    .home-module-handle {
        min-height: 32px;
        height: 32px;
    }

    .home-module-remove {
        order: 2;
    }

    .home-module-sizes {
        order: 3;
        display: flex;
        flex: 1 0 100%;
        flex-wrap: wrap;
        gap: 0;
        padding-inline: 0;
        padding-block-end: var(--wa-space-2xs);
    }

    .is-editing .home-module-body {
        min-height: 68px;
    }
}

/* As wide as the grid, as the gap between two modules, or as a column at least (see the script): no height, nothing shown. */
.home-module-sizer {
    position: absolute;
    inset-block-start: 0;
    inset-inline-start: 0;
    height: 0;
    visibility: hidden;
    pointer-events: none;
}
.home-module-sizer--width {
    inset-inline-end: 0;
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

    .is-editing .home-module {
        min-height: 44px;
    }
}
</style>
