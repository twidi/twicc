// Pure helpers over the homes configuration (design: docs/plans/2026-12-06-home-modules-design.md).
//
// Stored shape (homes.json, mirrored by `src/twicc/homes.py`):
//   {
//     homes: [{ id, name, maxColumns, modules: [{ key, type, span, column?, height?, widget? }] }],  // custom homes only
//       maxColumns: 1..MAX_COLUMNS, the most columns the grid shows (the home's width follows it)
//       column: { index, of }, the position the user chose (masonry.js); absent = placed automatically
//       height: a maximum-height level name (heightLevels.js); absent = the default level
//         (for a widget module, the level is a fixed height, not a maximum)
//       widget: { bookmarkId, path }, on `widget` modules only: the bookmarked artifact and the
//         widget file in its directory; a widget module without a valid target is dropped,
//         and each widget appears at most once per home
//     The reserved home ARTIFACTS_BOARD_HOME_ID (the Artifacts page's board) is stored
//     here too, but it is never listed as a home.
//     defaultHomeId: string|null,   // null = DEFAULT_HOME_ID
//     hiddenHomeIds: string[],      // left out of the home switcher
//     order: string[],              // switcher order; missing ids are appended
//   }
// Official homes come from `officialHomes.js` and are merged in here.

import { cleanHeight } from './heightLevels.js'
import { cleanColumn, FULL_SPAN, MAX_COLUMNS } from './masonry.js'
import { ARTIFACTS_BOARD_HOME_ID, CUSTOM_HOME_ID_PREFIX, DEFAULT_HOME_ID, OFFICIAL_HOMES } from './officialHomes.js'

export const MAX_HOME_NAME_LENGTH = 100

/** The most modules a home (or the board) keeps (mirrors `MAX_MODULES_PER_HOME` in `src/twicc/homes.py`). */
export const MAX_MODULES_PER_HOME = 100

export function emptyHomesConfig() {
    return { homes: [], defaultHomeId: null, hiddenHomeIds: [], order: [] }
}

function cleanId(value) {
    return typeof value === 'string' && value.trim() ? value.trim() : null
}

/** A module span: an integer from 1 to 6 or FULL_SPAN, else 1. */
export function cleanSpan(span) {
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

export const WIDGET_MODULE_TYPE = 'widget'
const SINGLE_WIDGET_PATH = 'twicc_widget.html'
const WIDGETS_DIR_PREFIX = 'twicc_widgets/'
const WIDGET_SUFFIX = '.html'

/** True for `twicc_widget.html` or `twicc_widgets/<name>.html` (a direct child, non-empty name). */
function isWidgetPath(value) {
    if (typeof value !== 'string') return false
    if (value === SINGLE_WIDGET_PATH) return true
    if (!value.startsWith(WIDGETS_DIR_PREFIX)) return false
    const name = value.slice(WIDGETS_DIR_PREFIX.length)
    return (
        !name.includes('/') &&
        !name.includes('\\') &&
        !name.includes('..') &&
        name.endsWith(WIDGET_SUFFIX) &&
        name.length > WIDGET_SUFFIX.length
    )
}

/** The `{ bookmarkId, path }` target of a widget module, or null when invalid. */
export function cleanWidget(value) {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return null
    const { bookmarkId, path } = value
    // Number.isInteger rejects booleans, unlike Python's int check.
    if (!Number.isInteger(bookmarkId) || bookmarkId <= 0 || !isWidgetPath(path)) return null
    return { bookmarkId, path }
}

/**
 * The name of a widget not discovered (yet): its file name without `.html`. For
 * `twicc_widget.html`, the bookmark's name when known (the backend's own rule for a
 * widget without a usable `<title>`).
 */
export function widgetFallbackName(path, bookmarkName = null) {
    if (path === SINGLE_WIDGET_PATH && bookmarkName) return bookmarkName
    const file = String(path ?? '')
    const name = file.slice(file.lastIndexOf('/') + 1)
    return name.endsWith(WIDGET_SUFFIX) ? name.slice(0, -WIDGET_SUFFIX.length) : name
}

/**
 * The `data/` folder of the page at `filePath` (its directory + `data/`), shown in
 * the broker's data-write prompt. A widget in `twicc_widgets/` shares the `data/`
 * of its artifact's folder (the server's own rule).
 */
export function artifactDataDirLabel(filePath) {
    const file = String(filePath ?? '')
    let dir = file.slice(0, file.lastIndexOf('/') + 1)
    if (dir === WIDGETS_DIR_PREFIX || dir.endsWith(`/${WIDGETS_DIR_PREFIX}`)) {
        dir = dir.slice(0, -WIDGETS_DIR_PREFIX.length)
    }
    return `${dir}data/`
}

/** The identity of a widget module (`"<bookmarkId>:<path>"`), or null for any other module. */
export function widgetIdentity(module) {
    const widget = module && module.type === WIDGET_MODULE_TYPE ? module.widget : null
    return widget ? `${widget.bookmarkId}:${widget.path}` : null
}

/**
 * Copy a module list, dropping malformed entries, duplicate keys and repeated widgets,
 * and keeping the first MAX_MODULES_PER_HOME valid modules.
 * Same order as the backend: a widget dropped as a repeat does not reserve its key.
 */
export function cloneModules(modules) {
    const seenKeys = new Set()
    const seenWidgets = new Set()
    const result = []
    for (const raw of Array.isArray(modules) ? modules : []) {
        if (!raw || typeof raw !== 'object') continue
        const key = cleanId(raw.key)
        const type = cleanId(raw.type)
        if (!key || !type || seenKeys.has(key)) continue
        let widget = null
        if (type === WIDGET_MODULE_TYPE) {
            widget = cleanWidget(raw.widget)
            if (!widget) continue
            // Checked before any other cleaning: no work on a module that is dropped.
            const identity = widgetIdentity({ type, widget })
            if (seenWidgets.has(identity)) continue
            seenWidgets.add(identity)
        }
        const module = { key, type, span: cleanSpan(raw.span) }
        const column = cleanColumn(raw.column)
        if (column) module.column = column
        const height = cleanHeight(raw.height)
        if (height) module.height = height
        if (widget) module.widget = widget
        seenKeys.add(key)
        result.push(module)
        if (result.length >= MAX_MODULES_PER_HOME) break
    }
    return result
}

/**
 * Drop the widget modules whose bookmark no longer exists.
 *
 * @param {Array} modules - A clean module list.
 * @param {Set<string>|null|undefined} knownBookmarkIds - The ids (as strings) of the existing
 *   bookmarks; null or undefined while they are not known yet: `modules` is then returned unchanged.
 */
export function dropDanglingWidgets(modules, knownBookmarkIds) {
    if (knownBookmarkIds == null) return modules
    return modules.filter((module) => module.type !== WIDGET_MODULE_TYPE || knownBookmarkIds.has(String(module.widget?.bookmarkId)))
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
        ...config.homes.filter((home) => home.id !== ARTIFACTS_BOARD_HOME_ID).map((home) => ({ ...home, official: false })),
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
 * the default home stays available. Never the artifacts board.
 */
export function visibleHomes(allHomes, defaultHomeId) {
    const homes = allHomes.filter((home) => home.id !== ARTIFACTS_BOARD_HOME_ID)
    const visible = homes.filter((home) => !home.hidden)
    if (visible.length) return visible
    const fallback = homes.find((home) => home.id === defaultHomeId) || homes.find((home) => home.id === DEFAULT_HOME_ID)
    return fallback ? [fallback] : []
}

/**
 * The default home id: the chosen one when it exists and is visible, else the first visible home.
 * Never the artifacts board.
 */
export function resolveDefaultHomeId(config, homes) {
    const wanted = config.defaultHomeId || DEFAULT_HOME_ID
    const isCandidate = (entry) => !entry.hidden && entry.id !== ARTIFACTS_BOARD_HOME_ID
    const home = homes.find((entry) => entry.id === wanted)
    if (home && isCandidate(home)) return home.id
    const first = homes.find(isCandidate)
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
