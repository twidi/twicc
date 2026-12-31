// frontend/src/utils/autoDeny.js
// Countdown of an auto-deniable pending request (design
// docs/plans/2026-10-08-bypass-approval-auto-deny-spec.md §5; Codex `yolo`:
// docs/plans/2026-11-23-codex-yolo-approval-auto-deny-spec.md).
//
// The backend sends `auto_deny_in_seconds`, the time left when it serialized
// the payload, not a deadline: the browser may run on another machine whose
// clock differs. The store turns it into a local deadline at reception and
// drops the wire key, so an unchanged request keeps comparing equal.

// The form refuses answers when less than this is left (the display then
// reads 0:00): the local deadline lags the backend one by the delivery delay,
// and the answer needs its own trip back.
export const AUTO_DENY_LOCK_MARGIN_MS = 1000

// A new stamp closer than this to the previous one keeps the previous one, so
// `jsonValuesEqual` sees no change and the store does not replace the whole
// `pending_requests` array on every process_state. Kept below the lock margin.
export const AUTO_DENY_KEEP_TOLERANCE_MS = 500

// The approval timeout setting (spec docs/plans/2026-11-23-approval-timeout-setting-spec.md
// §3.1; the zero delay came after that spec). Mirror of src/twicc/approval_timeout.py
// (the source of truth).
export const APPROVAL_TIMEOUT_ACTIONS = ['deny', 'approve', 'wait']
export const DEFAULT_APPROVAL_TIMEOUT_ACTION = 'deny'
// `0`: no delay. The backend answers at once and never shows the request.
export const APPROVAL_TIMEOUT_SECONDS = [0, 30, 60, 120, 180, 300, 600, 900, 1800, 3600]
export const DEFAULT_APPROVAL_TIMEOUT_SECONDS = 120

/**
 * @param {*} value
 * @returns {boolean} True for one of APPROVAL_TIMEOUT_ACTIONS
 */
export function isApprovalTimeoutAction(value) {
    return APPROVAL_TIMEOUT_ACTIONS.includes(value)
}

/**
 * @param {*} value
 * @returns {boolean} True for one of APPROVAL_TIMEOUT_SECONDS (a number: strings are refused)
 */
export function isApprovalTimeoutSeconds(value) {
    return typeof value === 'number' && APPROVAL_TIMEOUT_SECONDS.includes(value)
}

/**
 * The delay that a select value stands for, or null. A select value is a
 * string, and an empty select gives `''` or `null`: `Number()` turns both
 * into 0, the zero delay. So only the exact text of a delay of the list counts.
 * @param {*} value - The `value` of the delay select
 * @returns {number|null}
 */
export function approvalTimeoutSecondsFromSelect(value) {
    return APPROVAL_TIMEOUT_SECONDS.find(seconds => String(seconds) === value) ?? null
}

/**
 * What the settings row shows for a rule. With the zero delay the backend
 * answers at once and never shows the request (`ApprovalTimeout.immediate`,
 * src/twicc/approval_timeout.py): the prefix of the delay ("If no answer
 * after") would read wrong before "Immediately", and a hint explains it. `wait`
 * has no delay at all; its stored delay is kept for a return to deny or approve.
 * @param {string} action - One of APPROVAL_TIMEOUT_ACTIONS
 * @param {number} seconds - One of APPROVAL_TIMEOUT_SECONDS
 * @returns {{delay: boolean, after: boolean, immediateHint: boolean}}
 */
export function approvalTimeoutRow(action, seconds) {
    const delay = action !== 'wait'
    const immediate = delay && seconds === 0
    return { delay, after: delay && !immediate, immediateHint: immediate }
}

/**
 * Localized label of an approval delay: "immediately" for zero, seconds under
 * a minute, hours for a whole number of hours, else minutes.
 * @param {number} seconds - One of APPROVAL_TIMEOUT_SECONDS
 * @param {Function} t - vue-i18n `t`
 * @returns {string}
 */
export function approvalDelayLabel(seconds, t) {
    if (seconds === 0) {
        return t('settings.providers.approvalTimeout.delayImmediately')
    }
    if (seconds < 60) {
        return t('settings.providers.approvalTimeout.delaySeconds', { count: seconds }, seconds)
    }
    if (seconds % 3600 === 0) {
        const count = seconds / 3600
        return t('settings.providers.approvalTimeout.delayHours', { count }, count)
    }
    const count = seconds / 60
    return t('settings.providers.approvalTimeout.delayMinutes', { count }, count)
}

/**
 * The i18n keys of the countdown texts of an armed request (spec
 * docs/plans/2026-11-23-approval-timeout-setting-spec.md §5.4): the label
 * "… in {remaining}", the `0:00` label and the tooltip. The tooltip names the
 * session provider's mode: Claude `bypassPermissions`, Codex `yolo`.
 * @param {boolean} isCodex - True for a Codex session
 * @param {string} [action] - The request's effective `auto_action`; anything but `approve` reads as deny
 * @returns {{countdown: string, pending: string, hint: string}}
 */
export function autoDenyTextKeys(isCodex, action) {
    if (action === 'approve') {
        return {
            countdown: 'session.pending.autoApproveIn',
            pending: 'session.pending.autoApproving',
            hint: isCodex ? 'session.pending.autoApproveHintCodex' : 'session.pending.autoApproveHint',
        }
    }
    return {
        countdown: 'session.pending.autoDenyIn',
        pending: 'session.pending.autoDenying',
        hint: isCodex ? 'session.pending.autoDenyHintCodex' : 'session.pending.autoDenyHint',
    }
}

const WIRE_KEY = 'auto_deny_in_seconds'
const DEADLINE_KEY = 'autoDenyDeadlineMs'
// The effective action changes at most once (approve -> deny, after an
// interrupt): a draft saved before must still restore after it.
const ACTION_KEY = 'auto_action'

/**
 * Turn the wire's relative auto-deny time into a local deadline.
 *
 * @param {Array<Object>} pendingRequests - Wire pending requests
 * @param {number} receivedAtMs - Local reception instant (Date.now())
 * @param {Array<Object>} [previousRequests] - The session's current store entries
 * @returns {Array<Object>} Entries with the wire key replaced by `autoDenyDeadlineMs`
 */
export function withAutoDenyDeadlines(pendingRequests, receivedAtMs, previousRequests = []) {
    const previousDeadlines = new Map()
    for (const request of previousRequests || []) {
        if (request?.[DEADLINE_KEY] != null) previousDeadlines.set(request.request_id, request[DEADLINE_KEY])
    }
    return pendingRequests.map(request => {
        if (!Object.hasOwn(request, WIRE_KEY)) return request
        const { [WIRE_KEY]: remainingSeconds, ...rest } = request
        let deadlineMs = receivedAtMs + remainingSeconds * 1000
        const previous = previousDeadlines.get(request.request_id)
        if (previous !== undefined && Math.abs(previous - deadlineMs) < AUTO_DENY_KEEP_TOLERANCE_MS) {
            deadlineMs = previous
        }
        return { ...rest, [DEADLINE_KEY]: deadlineMs }
    })
}

/**
 * True when the form must refuse answers: less than the lock margin is left.
 * @param {number} deadlineMs
 * @param {number} nowMs
 * @returns {boolean}
 */
export function isAutoDenyLocked(deadlineMs, nowMs) {
    return deadlineMs - nowMs < AUTO_DENY_LOCK_MARGIN_MS
}

/**
 * Remaining time as `m:ss`, rounded down, floored at `0:00` — so `0:00` is
 * shown exactly while `isAutoDenyLocked` is true.
 * @param {number} deadlineMs
 * @param {number} nowMs
 * @returns {string}
 */
export function formatAutoDenyRemaining(deadlineMs, nowMs) {
    const totalSeconds = Math.max(0, Math.floor((deadlineMs - nowMs) / 1000))
    const minutes = Math.floor(totalSeconds / 60)
    const seconds = totalSeconds % 60
    return `${minutes}:${String(seconds).padStart(2, '0')}`
}

/**
 * The request without its deadline keys and its effective action, for a hash
 * that must not change between two page loads (the local deadline differs on
 * each load) nor when an interrupt turns the action to deny. The delay
 * (`auto_deny_delay_seconds`) stays: it is fixed for the request's life.
 * @param {Object} pendingRequest
 * @returns {Object}
 */
export function withoutAutoDenyKeys(pendingRequest) {
    if (!pendingRequest || ![WIRE_KEY, DEADLINE_KEY, ACTION_KEY].some(key => Object.hasOwn(pendingRequest, key))) {
        return pendingRequest
    }
    const { [WIRE_KEY]: _wire, [DEADLINE_KEY]: _deadline, [ACTION_KEY]: _action, ...rest } = pendingRequest
    return rest
}
