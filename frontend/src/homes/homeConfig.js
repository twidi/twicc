// Pure helpers over the homes configuration (design: docs/plans/2026-12-06-home-modules-design.md).
//
// Stored shape (homes.json, mirrored by `src/twicc/homes.py`):
//   {
//     homes: [{ id, name, maxColumns, modules: [{ key, type, span, column?, height? }] }],  // custom homes only
//       maxColumns: 1..MAX_COLUMNS, the most columns the grid shows (the home's width follows it)
//       column: { index, of }, the position the user chose (masonry.js); absent = placed automatically
//       height: a maximum-height level name (heightLevels.js); absent = the default level
//     defaultHomeId: string|null,   // null = DEFAULT_HOME_ID
//     hiddenHomeIds: string[],      // left out of the home switcher
//     order: string[],              // switcher order; missing ids are appended
//   }
// Official homes come from `officialHomes.js` and are merged in here.

import { cleanHeight } from './heightLevels.js'
import { cleanColumn, FULL_SPAN, MAX_COLUMNS } from './masonry.js'
import { CUSTOM_HOME_ID_PREFIX, DEFAULT_HOME_ID, OFFICIAL_HOMES } from './officialHomes.js'

export const MAX_HOME_NAME_LENGTH = 100

export function emptyHomesConfig() {
    return { homes: [], defaultHomeId: null, hiddenHomeIds: [], order: [] }
}

function cleanId(value) {
    return typeof value === 'string' && value.trim() ? value.trim() : null
}

function cleanSpan(span) {
    if (span === FULL_SPAN) return FULL_SPAN
    return Number.isInteger(span) && span >= 1 && span <= 6 ? span : 1
}

/** A home's column limit: an integer from 1 to MAX_COLUMNS, else no limit (MAX_COLUMNS). */
export function cleanMaxColumns(value) {
    return Number.isInteger(value) && value >= 1 && value <= MAX_COLUMNS ? value : MAX_COLUMNS
}

function cleanIdList(value) {
    const ids = []
    for (const raw of Array.isArray(value) ? value : []) {
        const id = cleanId(raw)
        if (id && !ids.includes(id)) ids.push(id)
    }
    return ids
}

/** Copy a module list, dropping malformed entries and duplicate keys. */
export function cloneModules(modules) {
    const seen = new Set()
    const result = []
    for (const raw of Array.isArray(modules) ? modules : []) {
        if (!raw || typeof raw !== 'object') continue
        const key = cleanId(raw.key)
        const type = cleanId(raw.type)
        if (!key || !type || seen.has(key)) continue
        seen.add(key)
        const module = { key, type, span: cleanSpan(raw.span) }
        const column = cleanColumn(raw.column)
        if (column) module.column = column
        const height = cleanHeight(raw.height)
        if (height) module.height = height
        result.push(module)
    }
    return result
}

/** Well-formed copy of a configuration (same rules as the backend's sanitizer). */
export function normalizeHomesConfig(config) {
    const data = config && typeof config === 'object' && !Array.isArray(config) ? config : {}
    const homes = []
    const seen = new Set()
    for (const raw of Array.isArray(data.homes) ? data.homes : []) {
        if (!raw || typeof raw !== 'object') continue
        const id = cleanId(raw.id)
        const name = typeof raw.name === 'string' ? raw.name.trim() : ''
        if (!id || !name || seen.has(id)) continue
        seen.add(id)
        homes.push({
            id,
            name: name.slice(0, MAX_HOME_NAME_LENGTH),
            maxColumns: cleanMaxColumns(raw.maxColumns),
            modules: cloneModules(raw.modules),
        })
    }
    return {
        homes,
        defaultHomeId: cleanId(data.defaultHomeId),
        hiddenHomeIds: cleanIdList(data.hiddenHomeIds),
        order: cleanIdList(data.order),
    }
}

/**
 * Every home, official and custom, in display order.
 *
 * @param {object} config - A normalized configuration.
 * @param {(key: string) => string} translate - Resolves an official home's name key.
 * @returns {Array<{id, name, official, maxColumns, modules, hidden}>}
 */
export function listHomes(config, translate) {
    const hidden = new Set(config.hiddenHomeIds)
    const all = [
        ...OFFICIAL_HOMES.map((home) => ({
            id: home.id,
            name: translate(home.nameKey),
            official: true,
            maxColumns: home.maxColumns,
            modules: home.modules,
        })),
        ...config.homes.map((home) => ({ ...home, official: false })),
    ]
    const byId = new Map(all.map((home) => [home.id, home]))
    const ordered = []
    for (const id of config.order) {
        const home = byId.get(id)
        if (home) {
            ordered.push(home)
            byId.delete(id)
        }
    }
    for (const home of all) if (byId.has(home.id)) ordered.push(home)
    return ordered.map((home) => ({ ...home, hidden: hidden.has(home.id) }))
}

/**
 * The homes offered in the switcher. Never empty: when every home is hidden,
 * the default home stays available.
 */
export function visibleHomes(homes, defaultHomeId) {
    const visible = homes.filter((home) => !home.hidden)
    if (visible.length) return visible
    const fallback = homes.find((home) => home.id === defaultHomeId) || homes.find((home) => home.id === DEFAULT_HOME_ID)
    return fallback ? [fallback] : []
}

/** The default home id: the chosen one when it exists and is visible, else the first visible home. */
export function resolveDefaultHomeId(config, homes) {
    const wanted = config.defaultHomeId || DEFAULT_HOME_ID
    const home = homes.find((entry) => entry.id === wanted)
    if (home && !home.hidden) return home.id
    const first = homes.find((entry) => !entry.hidden)
    return first ? first.id : DEFAULT_HOME_ID
}

/** A new custom home id, derived from its name, unique among `existingIds`. */
export function generateCustomHomeId(name, existingIds) {
    let slug = String(name || '')
        .toLowerCase()
        .normalize('NFKD')
        .replace(/[̀-ͯ]/g, '')
        .replace(/[^a-z0-9_-]/g, '-')
        .replace(/-{2,}/g, '-')
        .replace(/^-|-$/g, '')
        .slice(0, 60)
    if (!slug) slug = 'home'
    const base = `${CUSTOM_HOME_ID_PREFIX}${slug}`
    const taken = new Set(existingIds)
    if (!taken.has(base)) return base
    let suffix = 2
    while (taken.has(`${base}-${suffix}`)) suffix++
    return `${base}-${suffix}`
}

/** A module key for a new module of `type`, unique among `existingKeys`. */
export function newModuleKey(type, existingKeys) {
    const taken = new Set(existingKeys)
    if (!taken.has(type)) return type
    let suffix = 2
    while (taken.has(`${type}-${suffix}`)) suffix++
    return `${type}-${suffix}`
}

/** The name proposed for a copy: unique among the existing names. */
export function copyName(sourceName, existingNames, formatCopy) {
    const taken = new Set(existingNames.map((name) => name.toLowerCase()))
    let candidate = formatCopy(sourceName, 1)
    let index = 2
    while (taken.has(candidate.toLowerCase())) {
        candidate = formatCopy(sourceName, index)
        index++
    }
    return candidate
}
