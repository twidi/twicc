import { computed, toValue } from 'vue'
import { useResizeObserver } from '@vueuse/core'
import { WIDGET_MODULE_TYPE } from '../homes/homeConfig.js'
import { shownWidgetBookmarkIds } from '../homes/widgetBoard.js'

/**
 * The widget wiring shared by the pages that show home modules with artifact
 * widgets: the custom home (HomeView) and the Artifacts mode's widget board
 * (ArtifactWidgetBoard). Design: docs/plans/2026-12-09-artifact-widgets-design.md.
 *
 * The page gives what differs: its modules, its predicate, its home id, its grid
 * and the block above the grid. It also gives the stores it already holds.
 *
 * @param {Object} options
 * @param {() => Array<Object>} options.modules - the stored modules of the page's home
 * @param {(module: Object) => boolean} options.isShown - the page's predicate (also given to `arrangeModules`)
 * @param {() => (string|null)} options.homeId - the home a widget is added to; null refuses the add
 * @param {import('vue').Ref} options.gridRef - the page's HomeModuleGrid
 * @param {import('vue').Ref} options.topRef - the block above the grid: the pooled frames follow its height changes
 * @param {Object} options.homesStore
 * @param {Object} options.framePool
 * @param {Object} options.widgetsStore
 */
export function useHomeWidgetPage({ modules, isShown, homeId, gridRef, topRef, homesStore, framePool, widgetsStore }) {
    // The previous list while the same modules are shown: a bookmark update (a host
    // allowed "Forever", a rename) re-runs the filter, and must not re-place the grid.
    const shownModules = computed((previous) => {
        const list = (modules() || []).filter(isShown)
        const same = previous && previous.length === list.length && list.every((module, index) => module === previous[index])
        return same ? previous : list
    })

    const hasShownWidgets = computed(() => shownModules.value.some((module) => module.type === WIDGET_MODULE_TYPE))

    /**
     * One forced discovery of the bookmarks of the shown widgets: a widget file deleted
     * or created since is seen without a tab reload. Call it before the modules mount
     * (`pre` flush): their own (unforced) request joins this one. Returns whether it asked.
     */
    function discoverShownWidgets() {
        const ids = shownWidgetBookmarkIds(shownModules.value)
        if (!ids.length) return false
        widgetsStore.request(ids, { force: true }).catch(() => {})
        return true
    }

    // The modules move when the block above them changes height: the pooled frames follow.
    useResizeObserver(topRef, () => {
        if (hasShownWidgets.value) framePool.bumpGeometry()
    })

    /**
     * The picker's `add`: the widget's declared size, else the type's default (span 1,
     * default height level). `done` tells the picker, synchronously, whether the home
     * took the widget (the store refuses it for a full home, a widget already placed,
     * or a bookmark deleted meanwhile).
     */
    function onWidgetAdd({ bookmarkId, path, span, height, done }) {
        const id = toValue(homeId)
        if (!id) {
            done?.(false)
            return
        }
        const grid = gridRef.value
        const widgetSpan = span ?? 1
        // The picker waits for this answer before it takes another add: a failure is a refusal.
        let key = null
        try {
            key = homesStore.addWidgetModule(id, { bookmarkId, path }, {
                span: widgetSpan,
                height: height ?? null,
                column: grid?.newModuleColumn(WIDGET_MODULE_TYPE, widgetSpan) ?? null,
                columns: grid?.shownColumns() ?? null,
            })
        } catch (error) {
            console.error('[home widgets] the widget could not be added', error)
        }
        done?.(key !== null)
    }

    return { shownModules, hasShownWidgets, discoverShownWidgets, onWidgetAdd }
}
