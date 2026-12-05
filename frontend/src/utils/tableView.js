// Pure logic of the CSV/TSV table preview (components/table/): column typing,
// widths, filtering, sorting and cell content detection.

export const MIN_COLUMN_WIDTH = 110
const MAX_NATURAL_WIDTH = 360
const CHAR_WIDTH = 8
const CELL_PADDING = 28
const SAMPLE_ROWS = 200

// Integer or decimal ("." or ","), optional space-grouped thousands and "%".
const NUMBER_RE = /^[+-]?(?:\d{1,3}(?:[   ]\d{3})+|\d+)(?:[.,]\d+)?(?:[eE][+-]?\d+)?\s?%?$/
const URL_RE = /^https?:\/\/[^\s<>"]+$/i

export function toNumber(value) {
    const text = value.trim()
    if (!NUMBER_RE.test(text)) return null
    return Number.parseFloat(text.replace(/[   %]/g, '').replace(',', '.'))
}

export function isUrl(value) {
    return URL_RE.test(value.trim())
}

/** The parsed object or array held by a cell, or null. Scalars stay text. */
export function parseCellJson(value) {
    const text = value.trim()
    if (text[0] !== '{' && text[0] !== '[') return null
    try {
        const parsed = JSON.parse(text)
        return parsed !== null && typeof parsed === 'object' ? parsed : null
    } catch {
        return null
    }
}

/**
 * Describe the columns of a table. There are as many as the widest record, so
 * extra cells of a ragged row stay visible.
 * @returns {Array<{index: number, name: string|null, numeric: boolean}>}
 */
export function describeColumns(header, rows) {
    let count = header.length
    for (const row of rows) if (row.length > count) count = row.length
    return Array.from({ length: count }, (_, index) => {
        let seen = false
        let numeric = true
        for (const row of rows) {
            const value = row[index]
            // "null" is how JSON Lines and database exports write an empty value.
            if (!value || !value.trim() || value === 'null') continue
            seen = true
            if (toNumber(value) === null) {
                numeric = false
                break
            }
        }
        return { index, name: header[index]?.trim() ? header[index] : null, numeric: seen && numeric }
    })
}

/** Width each column would like, from its header and a sample of its cells. */
export function naturalColumnWidths(columns, rows) {
    return columns.map(({ index, name }) => {
        // The header also holds the sort icon.
        let chars = (name?.length ?? 0) + 3
        for (let i = 0; i < rows.length && i < SAMPLE_ROWS; i++) {
            const length = rows[i][index]?.length ?? 0
            if (length > chars) chars = length
        }
        return Math.min(MAX_NATURAL_WIDTH, Math.max(MIN_COLUMN_WIDTH, chars * CHAR_WIDTH + CELL_PADDING))
    })
}

/**
 * Fit the columns into the available width, never under MIN_COLUMN_WIDTH. When
 * even the minimums do not fit, the table overflows and scrolls horizontally.
 */
export function fitColumnWidths(natural, available) {
    if (!natural.length) return []
    const wanted = natural.reduce((sum, width) => sum + width, 0)
    if (wanted <= available) return natural.map(width => Math.floor(width * available / wanted))
    const minimum = natural.length * MIN_COLUMN_WIDTH
    if (minimum >= available) return natural.map(() => MIN_COLUMN_WIDTH)
    const factor = (available - minimum) / (wanted - minimum)
    return natural.map(width => Math.floor(MIN_COLUMN_WIDTH + (width - MIN_COLUMN_WIDTH) * factor))
}

/**
 * Filter then sort row ids.
 * @param {Array<Array<string|null>>} rows - null is an absent cell
 * @param {object} options
 * @param {string} [options.search] - matched against the cells of `searchColumns`
 * @param {number[]} [options.searchColumns] - the visible columns
 * @param {Object<number, string>} [options.filters] - column index → text
 * @param {{column: number, direction: 'asc'|'desc', numeric: boolean}|null} [options.sort]
 * @returns {number[]} indices into `rows`
 */
export function selectRows(rows, { search = '', searchColumns = [], filters = {}, sort = null } = {}) {
    const needle = search.trim().toLowerCase()
    const active = Object.entries(filters)
        .map(([column, text]) => [Number(column), text.trim().toLowerCase()])
        .filter(([, text]) => text)
    const ids = []
    for (let id = 0; id < rows.length; id++) {
        const row = rows[id]
        if (!active.every(([column, text]) => (row[column] ?? '').toLowerCase().includes(text))) continue
        if (needle && !searchColumns.some(column => (row[column] ?? '').toLowerCase().includes(needle))) continue
        ids.push(id)
    }
    if (!sort) return ids

    const { column, direction, numeric } = sort
    const sign = direction === 'desc' ? -1 : 1
    const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })
    const keys = new Map(ids.map(id => {
        const value = (rows[id][column] ?? '').trim()
        return [id, value === '' ? null : numeric ? toNumber(value) : value]
    }))
    return ids.sort((a, b) => {
        const x = keys.get(a)
        const y = keys.get(b)
        // Empty cells stay last in both directions.
        if (x === null || y === null) return (x === null) - (y === null) || a - b
        return sign * (numeric ? x - y : collator.compare(x, y)) || a - b
    })
}
