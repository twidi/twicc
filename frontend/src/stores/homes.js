// Homes store (design: docs/plans/2026-12-06-home-modules-design.md).
//
// The home page shows one "home": modules on an adaptive grid. Official homes
// are in code (`homes/officialHomes.js`); the user's custom homes, the default
// home, the hidden homes and the switcher order are synced settings stored in
// homes.json. The backend pushes the configuration on connect and after every
// change (`homes_updated`); the store sends the whole configuration back on
// each local change (`update_homes`), like the layouts catalog.
//
// The last configuration received is also cached in localStorage, so the home
// page shows the right home at once on the next load, before the websocket
// delivers the fresh one.
//
// The home shown right now (`currentHomeId`) is per page load: a new load
// opens the default home.

import { defineStore } from 'pinia'
import { i18n } from '../i18n/index.js'
import { cleanColumn, MAX_COLUMNS, moveEntry } from '../homes/masonry.js'
import {
    cleanSpan,
    cleanWidget,
    cloneModules,
    copyName,
    dropDanglingWidgets,
    emptyHomesConfig,
    generateCustomHomeId,
    cleanMaxColumns,
    listHomes,
    MAX_HOME_NAME_LENGTH,
    MAX_MODULES_PER_HOME,
    newModuleKey,
    normalizeHomesConfig,
    resolveDefaultHomeId,
    visibleHomes,
    WIDGET_MODULE_TYPE,
    widgetIdentity,
} from '../homes/homeConfig.js'
import { cleanHeight } from '../homes/heightLevels.js'
import { getHomeModuleType } from '../homes/moduleRegistry.js'
import { ARTIFACTS_BOARD_HOME_ID } from '../homes/officialHomes.js'

const CACHE_KEY = 'twicc-homes'

function readCache() {
    try {
        const raw = localStorage.getItem(CACHE_KEY)
        return raw ? normalizeHomesConfig(JSON.parse(raw)) : emptyHomesConfig()
    } catch {
        return emptyHomesConfig()
    }
}

function writeCache(config) {
    try {
        localStorage.setItem(CACHE_KEY, JSON.stringify(config))
    } catch {
        // Storage full or unavailable: the websocket push still works.
    }
}

function translate(key) {
    return i18n.global.t(key)
}

/** The stored name of the artifacts board (never shown: the page has its own title). */
const ARTIFACTS_BOARD_NAME = 'Artifacts'

/** A new, empty artifacts board. */
function newBoard() {
    return { id: ARTIFACTS_BOARD_HOME_ID, name: ARTIFACTS_BOARD_NAME, maxColumns: MAX_COLUMNS, modules: [] }
}

// The ids (as strings) of the existing artifact bookmarks, or null while the full
// list is not loaded successfully. Set by `main.js` from the data store: this store
// does not import it (it pulls most of the app, and the tests run under plain Node).
let knownBookmarkIdsProvider = () => null

/**
 * Set how the store learns the existing bookmark ids. A write to a home drops its
 * widget modules whose bookmark is gone, only when the provider returns a Set.
 *
 * @param {() => Set<string>|null} provider
 */
export function setKnownBookmarkIdsProvider(provider) {
    knownBookmarkIdsProvider = provider
}

/** `modules` without the widgets of deleted bookmarks (the bookmark ids are read only when needed). */
function withoutDanglingWidgets(modules) {
    if (!modules.some((module) => module.type === WIDGET_MODULE_TYPE)) return modules
    return dropDanglingWidgets(modules, knownBookmarkIdsProvider())
}

/** How a configuration reaches the backend. Replaced by the tests. */
/** A copy of `module` placed in `column` (a well-formed column), or left as is. */
function placed(module, column) {
    const clean = cleanColumn(column)
    return clean ? { ...module, column: clean } : module
}

/**
 * The modules, each one without a column placed in `columns[key]`. The grid gives
 * the columns every module shows in right now: the first change to a home placed
 * automatically keeps it as the user sees it (nothing moves when it is saved).
 */
function withColumns(modules, columns) {
    if (!columns) return modules
    return modules.map((module) => (module.column ? module : placed(module, columns[module.key])))
}

export const homesTransport = {
    async send(config) {
        const { sendHomes } = await import('../composables/useWebSocket')
        sendHomes(config)
    },
}

export const useHomesStore = defineStore('homes', {
    state: () => ({
        config: readCache(),
        currentHomeId: null,
        // True once the backend configuration arrived in this page load: until then
        // `config` is the localStorage cache (or the empty configuration of a new profile).
        configReceived: false,
    }),

    getters: {
        /** Every home (official and custom), in switcher order, with its `hidden` flag. */
        allHomes: (state) => listHomes(state.config, translate),

        /** The id of the default home (always an existing, visible home). */
        defaultHomeId() {
            return resolveDefaultHomeId(this.config, this.allHomes)
        },

        /** The homes offered in the home switcher. */
        switcherHomes() {
            return visibleHomes(this.allHomes, this.defaultHomeId)
        },

        /** The home shown on the home page. */
        currentHome() {
            const homes = this.switcherHomes
            return homes.find((home) => home.id === this.currentHomeId)
                || homes.find((home) => home.id === this.defaultHomeId)
                || homes[0]
                || null
        },

        getHome() {
            return (id) => this.allHomes.find((home) => home.id === id) || null
        },

        /** The stored artifacts board (a reserved home, never listed), or null before its first widget. */
        board: (state) => state.config.homes.find((home) => home.id === ARTIFACTS_BOARD_HOME_ID) || null,
    },

    actions: {
        /** Apply the configuration pushed by the backend. */
        applyConfig(config) {
            this.config = normalizeHomesConfig(config)
            this.configReceived = true
            writeCache(this.config)
        },

        /** Persist the configuration (the backend broadcasts it back to every client). */
        async _commit(config) {
            this.config = normalizeHomesConfig(config)
            writeCache(this.config)
            await homesTransport.send(this.config)
        },

        _customIndex(id) {
            return this.config.homes.findIndex((home) => home.id === id)
        },

        /** Apply `change` to a custom home (or the board), dropping its widgets of deleted bookmarks. */
        _updateCustom(id, change) {
            const index = this._customIndex(id)
            if (index < 0) return false
            const homes = this.config.homes.map((home, i) => {
                if (i !== index) return home
                const next = { ...home, ...change(home) }
                return { ...next, modules: withoutDanglingWidgets(next.modules) }
            })
            this._commit({ ...this.config, homes })
            return true
        },

        /** Show a home on the home page (this page load only). */
        showHome(id) {
            this.currentHomeId = id
        },

        /** Create an empty custom home. Returns its id, or null for an empty name. */
        createHome(name) {
            const trimmed = (name || '').trim().slice(0, MAX_HOME_NAME_LENGTH)
            if (!trimmed) return null
            const id = generateCustomHomeId(trimmed, this.allHomes.map((home) => home.id))
            this._commit({ ...this.config, homes: [...this.config.homes, { id, name: trimmed, maxColumns: MAX_COLUMNS, modules: [] }] })
            return id
        },

        /** Copy any home (official or custom) into a new custom home. Returns its id. */
        copyHome(sourceId, name) {
            const source = this.getHome(sourceId)
            const trimmed = (name || '').trim().slice(0, MAX_HOME_NAME_LENGTH)
            if (!source || !trimmed) return null
            const id = generateCustomHomeId(trimmed, this.allHomes.map((home) => home.id))
            const home = { id, name: trimmed, maxColumns: cleanMaxColumns(source.maxColumns), modules: cloneModules(source.modules) }
            // The copy comes right after its source in the switcher.
            const order = this.allHomes.map((entry) => entry.id)
            order.splice(order.indexOf(sourceId) + 1, 0, id)
            this._commit({ ...this.config, homes: [...this.config.homes, home], order })
            return id
        },

        /** The name proposed for a copy of `sourceId`. */
        proposedCopyName(sourceId) {
            const source = this.getHome(sourceId)
            if (!source) return ''
            return copyName(source.name, this.allHomes.map((home) => home.name), (name, number) => (
                number === 1
                    ? i18n.global.t('home.manage.copyName', { name })
                    : i18n.global.t('home.manage.copyNameNumbered', { name, number })
            ))
        },

        renameHome(id, name) {
            const trimmed = (name || '').trim().slice(0, MAX_HOME_NAME_LENGTH)
            if (!trimmed) return false
            return this._updateCustom(id, () => ({ name: trimmed }))
        },

        /** Delete a custom home. The page falls back to the default home. */
        deleteHome(id) {
            if (this._customIndex(id) < 0) return
            this._commit({
                ...this.config,
                homes: this.config.homes.filter((home) => home.id !== id),
                defaultHomeId: this.config.defaultHomeId === id ? null : this.config.defaultHomeId,
                hiddenHomeIds: this.config.hiddenHomeIds.filter((entry) => entry !== id),
                order: this.config.order.filter((entry) => entry !== id),
            })
            if (this.currentHomeId === id) this.currentHomeId = null
        },

        /** Make a home the default one. A hidden home becomes visible. */
        setDefaultHome(id) {
            if (!this.getHome(id)) return
            this._commit({
                ...this.config,
                defaultHomeId: id,
                hiddenHomeIds: this.config.hiddenHomeIds.filter((entry) => entry !== id),
            })
        },

        /** Show or hide a home in the switcher. The default home cannot be hidden. */
        setHomeHidden(id, hidden) {
            if (!this.getHome(id)) return
            if (hidden && id === this.defaultHomeId) return
            const others = this.config.hiddenHomeIds.filter((entry) => entry !== id)
            this._commit({ ...this.config, hiddenHomeIds: hidden ? [...others, id] : others })
        },

        /** Move a home in the switcher order. */
        moveHome(from, to) {
            const order = moveEntry(this.allHomes.map((home) => home.id), from, to)
            this._commit({ ...this.config, order })
        },

        /** Set the most columns a custom home shows (1 to MAX_COLUMNS). */
        setHomeMaxColumns(id, maxColumns) {
            if (cleanMaxColumns(maxColumns) !== maxColumns) return
            this._updateCustom(id, () => ({ maxColumns }))
        },

        /**
         * Arrange the modules of a custom home after a move: `entries` are the modules
         * the page shows, in their new order, each with its column (`{ key, column }`).
         * `isShown` tells which modules the page shows (by default, the known types). A
         * module the page does not show (an unknown type, a widget hidden by the board
         * filter) keeps its stored index.
         */
        arrangeModules(id, entries, isShown = (module) => !!getHomeModuleType(module.type)) {
            this._updateCustom(id, (home) => {
                const byKey = new Map(entries.map((entry) => [entry.key, entry]))
                const indexes = home.modules.flatMap((module, index) => (isShown(module) ? [index] : []))
                const shown = indexes.map((index) => home.modules[index])
                if (shown.length !== entries.length || shown.some((module) => !byKey.has(module.key))) return {}
                const ordered = entries.map((entry) => placed(shown.find((module) => module.key === entry.key), entry.column))
                const modules = [...home.modules]
                indexes.forEach((index, i) => { modules[index] = ordered[i] })
                return { modules }
            })
        },

        /**
         * Add a module at the end of a custom home. Returns its key, or null, with no write,
         * for an unknown type or home, or a home that holds MAX_MODULES_PER_HOME modules.
         * `column`: where it goes (else placed automatically). `columns`: see `withColumns`.
         */
        addModule(id, type, { column = null, columns = null } = {}) {
            const entry = getHomeModuleType(type)
            const home = this.config.homes[this._customIndex(id)]
            if (!entry || !home || home.modules.length >= MAX_MODULES_PER_HOME) return null
            let key = null
            this._updateCustom(id, (home) => {
                key = newModuleKey(type, home.modules.map((module) => module.key))
                return { modules: [...withColumns(home.modules, columns), placed({ key, type, span: entry.defaultSpan }, column)] }
            })
            return key
        },

        /**
         * Add a widget module at the end of a custom home or the board. An absent board is
         * created with its first widget, in the same write. Returns the module's key, or null,
         * with no write and no board created, when the module would not be kept: an invalid
         * target, a bookmark absent from the loaded bookmark list, a widget already in the
         * home, or a home that holds MAX_MODULES_PER_HOME modules.
         * `span` and `height`: the size the widget declares. `column`, `columns`: see `addModule`.
         */
        addWidgetModule(id, target, { span = 1, height = null, column = null, columns = null } = {}) {
            const widget = cleanWidget(target)
            // The board is created with its first widget, in the same write (a refused add writes nothing).
            const createBoard = id === ARTIFACTS_BOARD_HOME_ID && !this.board
            const home = createBoard ? newBoard() : this.config.homes[this._customIndex(id)]
            if (!widget || !home || home.modules.length >= MAX_MODULES_PER_HOME) return null
            const knownBookmarkIds = knownBookmarkIdsProvider()
            if (knownBookmarkIds && !knownBookmarkIds.has(String(widget.bookmarkId))) return null
            const identity = widgetIdentity({ type: WIDGET_MODULE_TYPE, widget })
            if (home.modules.some((module) => widgetIdentity(module) === identity)) return null
            const key = newModuleKey(WIDGET_MODULE_TYPE, home.modules.map((module) => module.key))
            const module = { key, type: WIDGET_MODULE_TYPE, span: cleanSpan(span), widget }
            const level = cleanHeight(height)
            if (level) module.height = level
            if (createBoard) {
                this._commit({ ...this.config, homes: [...this.config.homes, { ...home, modules: withoutDanglingWidgets([placed(module, column)]) }] })
            } else {
                this._updateCustom(id, (current) => ({ modules: [...withColumns(current.modules, columns), placed(module, column)] }))
            }
            return key
        },

        /** `columns`: see `withColumns`. */
        removeModule(id, key, columns = null) {
            this._updateCustom(id, (home) => ({
                modules: withColumns(home.modules, columns).filter((module) => module.key !== key),
            }))
        },

        /** `columns`: see `withColumns`. */
        setModuleSpan(id, key, span, columns = null) {
            this._updateCustom(id, (home) => ({
                modules: withColumns(home.modules, columns).map((module) => (module.key === key ? { ...module, span } : module)),
            }))
        },

        /** `height`: a level name; the default level (or an unknown name) removes the stored value. `columns`: see `withColumns`. */
        setModuleHeight(id, key, height, columns = null) {
            const level = cleanHeight(height)
            this._updateCustom(id, (home) => ({
                modules: withColumns(home.modules, columns).map((module) => {
                    if (module.key !== key) return module
                    const { height: _previous, ...rest } = module
                    return level ? { ...rest, height: level } : rest
                }),
            }))
        },
    },
})
