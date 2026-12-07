/**
 * Aggregate weekly activity data from multiple projects into a single array.
 * Sums user_message_count, session_count and cost per date across all projects.
 *
 * @param {string[]} projectIds - Project IDs to aggregate
 * @param {Object} weeklyActivity - Store's weeklyActivity map (projectId → array of entries)
 * @returns {Array<{date: string, user_message_count: number, session_count: number, cost: string}>}
 */
export function aggregateWeeklyActivity(projectIds, weeklyActivity) {
    const merged = {}
    for (const pid of projectIds) {
        const data = weeklyActivity[pid]
        if (!data) continue
        for (const entry of data) {
            if (!merged[entry.date]) {
                merged[entry.date] = {
                    date: entry.date,
                    user_message_count: 0,
                    session_count: 0,
                    cost: 0,
                }
            }
            const m = merged[entry.date]
            m.user_message_count += entry.user_message_count || 0
            m.session_count += entry.session_count || 0
            m.cost += parseFloat(entry.cost) || 0
        }
    }
    return Object.values(merged).sort((a, b) => a.date.localeCompare(b.date))
}

/**
 * Pad a weekly activity series with leading zero weeks so it covers `weeks` weeks.
 * Every series ends on the current week: once padded to the same length, several
 * sparklines drawn at the same width share one time scale.
 *
 * @param {Array<{date: string}>} data - Weekly entries, oldest first (ISO Monday dates)
 * @param {number} weeks - Number of weeks to cover
 * @returns {Array} The series itself when empty or already long enough, else a padded copy
 */
export function padWeeklyActivity(data, weeks) {
    if (!data.length || data.length >= weeks) return data
    const first = new Date(`${data[0].date}T00:00:00Z`)
    const padding = []
    for (let i = weeks - data.length; i > 0; i--) {
        const monday = new Date(first.getTime() - i * 7 * 24 * 3600 * 1000)
        padding.push({ date: monday.toISOString().slice(0, 10), user_message_count: 0, session_count: 0, cost: '0' })
    }
    return [...padding, ...data]
}
