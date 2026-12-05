// Pure logic of the JSON Lines list preview (components/table/JsonLinesList.vue):
// one-line previews of arbitrary records.

const TEXT_LIMIT = 80
const PART_LIMIT = 30

/** The shape of a parsed line, with its number of entries for containers. */
export function shapeOf(value) {
    if (value === null) return { kind: 'null' }
    if (Array.isArray(value)) return { kind: 'array', count: value.length }
    if (typeof value === 'object') return { kind: 'object', count: Object.keys(value).length }
    return { kind: typeof value === 'string' ? 'text' : typeof value }
}

function shorten(text) {
    return text.length > TEXT_LIMIT ? `${text.slice(0, TEXT_LIMIT)}…` : text
}

/** A value inside a preview: nested containers are not opened. */
function briefValue(value) {
    if (Array.isArray(value)) return value.length ? '[…]' : '[]'
    if (value !== null && typeof value === 'object') return Object.keys(value).length ? '{…}' : '{}'
    return shorten(String(value))
}

/**
 * The first level of a record, in file order.
 * @param {*} value - a parsed line
 * @param {string|null} skippedKey - shown elsewhere (the line label)
 * @returns {Array<{key: string|null, text: string}>}
 */
export function previewParts(value, skippedKey = null) {
    if (value === null || typeof value !== 'object') return [{ key: null, text: shorten(String(value)) }]
    const entries = Array.isArray(value)
        ? value.slice(0, PART_LIMIT + 1).map(item => [null, item])
        : Object.entries(value).filter(([key]) => key !== skippedKey)
    const parts = entries.slice(0, PART_LIMIT).map(([key, item]) => ({ key, text: briefValue(item) }))
    if (entries.length > PART_LIMIT) parts.push({ key: null, text: '…' })
    return parts
}

/**
 * The lines to show.
 * @param {string[]} entries
 * @param {object} options
 * @param {string} [options.search] - matched against the line as written
 * @param {Array<string|null>} [options.labels]
 * @param {string|null|undefined} [options.label] - undefined: all lines,
 *   null: the lines without a label
 * @returns {number[]} indices into `entries`
 */
export function selectLines(entries, { search = '', labels = [], label = undefined } = {}) {
    const needle = search.trim().toLowerCase()
    const ids = []
    for (let id = 0; id < entries.length; id++) {
        if (label !== undefined && (labels[id] ?? null) !== label) continue
        if (needle && !entries[id].toLowerCase().includes(needle)) continue
        ids.push(id)
    }
    return ids
}

/** Label values with their number of lines, most frequent first. */
export function countLabels(labels) {
    const counts = new Map()
    for (const label of labels) counts.set(label, (counts.get(label) ?? 0) + 1)
    // The lines without a label go last.
    return [...counts].sort(([a, x], [b, y]) => (a === null) - (b === null) || y - x)
}
