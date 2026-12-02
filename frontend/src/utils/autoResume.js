// Auto-resume after a provider error: the session's `auto_resume` series.
// Design: docs/plans/2026-12-02-provider-error-auto-resume-design.md (§4.10, §4.11).
// Shape: { phase: 'scheduled' | 'in_flight', due_at, attempt, ... } or null.

export const AUTO_RESUME_PHASE = Object.freeze({
    SCHEDULED: 'scheduled',
    IN_FLIGHT: 'in_flight',
})

/**
 * Whether the series silences the session's turn-end notifications. Same rule
 * as the backend `mutes_user_turn` (`twicc/agent/auto_resume.py`): the first
 * failure notifies, the failures of resumed turns do not.
 * @param {?Object} value - The session's `auto_resume`.
 * @returns {boolean}
 */
export function autoResumeMutesNotifications(value) {
    if (!value || typeof value !== 'object') return false
    return value.phase === AUTO_RESUME_PHASE.IN_FLIGHT || Number(value.attempt || 0) >= 2
}

/**
 * Format the due time of a series in the browser's locale and time zone: hour
 * and minute, plus the weekday and the date when it is not on the day of `now`.
 * @param {string} dueAt - ISO-8601 instant.
 * @param {string} locale - Interface locale.
 * @param {Object} [options]
 * @param {string} [options.timeZone] - Defaults to the browser's time zone.
 * @param {number} [options.now] - Reference instant (ms), defaults to now.
 * @returns {?string} Null when `dueAt` is not a valid instant.
 */
export function formatAutoResumeTime(dueAt, locale, { timeZone, now = Date.now() } = {}) {
    const at = typeof dueAt === 'string' ? Date.parse(dueAt) : NaN
    if (Number.isNaN(at)) return null
    // A numeric, fixed-locale day key: compares the calendar days in `timeZone`.
    const dayKey = new Intl.DateTimeFormat('en-CA', { year: 'numeric', month: '2-digit', day: '2-digit', timeZone })
    const sameDay = dayKey.format(at) === dayKey.format(now)
    const options = sameDay
        ? { hour: '2-digit', minute: '2-digit', timeZone }
        : { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone }
    return new Intl.DateTimeFormat(locale, options).format(at)
}

/**
 * The notice to show for a series: a catalog key and its parameters, or null
 * when there is no series (or an unknown phase).
 * @param {?Object} value - The session's `auto_resume`.
 * @param {string} locale - Interface locale.
 * @param {Object} [options] - Passed to `formatAutoResumeTime`.
 * @returns {?{key: string, params: Object}}
 */
export function autoResumeNotice(value, locale, options = {}) {
    if (!value || typeof value !== 'object') return null
    if (value.phase === AUTO_RESUME_PHASE.IN_FLIGHT) return { key: 'session.autoResume.inFlight', params: {} }
    if (value.phase !== AUTO_RESUME_PHASE.SCHEDULED) return null
    const time = formatAutoResumeTime(value.due_at, locale, options)
    if (time == null) return null
    return { key: 'session.autoResume.scheduled', params: { time, attempt: value.attempt } }
}
