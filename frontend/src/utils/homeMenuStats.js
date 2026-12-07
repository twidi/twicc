// Pure helpers of the stats block of the home project and workspace menus
// (HomeMenuStats): figures read from the weekly activity already in the store.

/**
 * Message turns of one week in a weekly series.
 * @param {Array<{date: string, user_message_count: number}>} series
 * @param {string|null} weekDate - ISO Monday of the week (the current one)
 * @returns {number}
 */
export function weekTurns(series, weekDate) {
    if (!weekDate) return 0
    return series.find(entry => entry.date === weekDate)?.user_message_count || 0
}

/**
 * The most active project of a week, with its share of the week's turns.
 * @param {Array<{id: string, series: Array}>} projects - Each project with its weekly series
 * @param {string|null} weekDate - ISO Monday of the week
 * @returns {{id: string, turns: number, share: number}|null} null when nothing happened that week
 */
export function topProjectOfWeek(projects, weekDate) {
    let top = null
    let total = 0
    for (const { id, series } of projects) {
        const turns = weekTurns(series, weekDate)
        total += turns
        if (turns > 0 && (!top || turns > top.turns)) top = { id, turns }
    }
    return top ? { ...top, share: top.turns / total } : null
}

/**
 * A path with the home directory shown as "~".
 * @param {string} path
 * @param {string|null} homeDir
 * @returns {string}
 */
export function withHomeTilde(path, homeDir) {
    const home = homeDir?.replace(/\/+$/, '')
    if (!path || !home) return path
    if (path === home) return '~'
    return path.startsWith(`${home}/`) ? `~${path.slice(home.length)}` : path
}
