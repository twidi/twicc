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
    cloneModules,
    copyName,
    emptyHomesConfig,
    generateCustomHomeId,
    cleanMaxColumns,
    listHomes,
    MAX_HOME_NAME_LENGTH,
    newModuleKey,
    normalizeHomesConfig,
    resolveDefaultHomeId,
    visibleHomes,
} from '../homes/homeConfig.js'
import { cleanHeight } from '../homes/heightLevels.js'
import { getHomeModuleType } from '../homes/moduleRegistry.js'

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
    },

    actions: {
        /** Apply the configuration pushed by the backend. */
        applyConfig(config) {
            this.config = normalizeHomesConfig(config)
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

        _updateCustom(id, change) {
            const index = this._customIndex(id)
            if (index < 0) return false
            const homes = this.config.homes.map((home, i) => (i === index ? { ...home, ...change(home) } : home))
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
         * the page shows (known types only), in their new order, each with its column
         * (`{ key, column }`). A module of an unknown type keeps its stored index.
         */
        arrangeModules(id, entries) {
            this._updateCustom(id, (home) => {
                const byKey = new Map(entries.map((entry) => [entry.key, entry]))
                const indexes = home.modules.flatMap((module, index) => (getHomeModuleType(module.type) ? [index] : []))
                const shown = indexes.map((index) => home.modules[index])
                if (shown.length !== entries.length || shown.some((module) => !byKey.has(module.key))) return {}
                const ordered = entries.map((entry) => placed(shown.find((module) => module.key === entry.key), entry.column))
                const modules = [...home.modules]
                indexes.forEach((index, i) => { modules[index] = ordered[i] })
                return { modules }
            })
        },

        /**
         * Add a module at the end of a custom home. Returns its key.
         * `column`: where it goes (else placed automatically). `columns`: see `withColumns`.
         */
        addModule(id, type, { column = null, columns = null } = {}) {
            const entry = getHomeModuleType(type)
            if (!entry) return null
            let key = null
            this._updateCustom(id, (home) => {
                key = newModuleKey(type, home.modules.map((module) => module.key))
                return { modules: [...withColumns(home.modules, columns), placed({ key, type, span: entry.defaultSpan }, column)] }
            })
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
