// frontend/src/utils/timeline/stopSpeech.js
//
// Which `turn.ended` rows timeline speech reads, and with which sentence (timeline speech error stops spec,
// sections 6, 9.2 and 11). Pure: it reads a timeline event alone. Whether the stop is already handled (a later
// `turn.started` of the same session, spec section 7) and whether its session is visible (spec section 8) are the
// caller's checks.
//
// The native reader holds a copy in src/twicc/tts/stop_speech.py; tests/test_timeline_stop_speech_sync.py runs both
// on one case table. The sentences are the catalog keys `session.timelineSpeech.stop.<key>`; they travel to the native
// reader in the `wait_texts` map of the `listen` frame, under their wire keys.

/** The only kind read: `process.ended` would announce the same stop twice (spec section 6). */
const STOP_SPEECH_KIND = 'turn.ended'

/** Sentence key -> wire key, in catalog order (the stop categories). A Map: `constructor` matches nothing. */
const WIRE_KEYS = new Map([
    ['auth', 'stopAuth'],
    ['limit', 'stopLimit'],
    ['unavailable', 'stopUnavailable'],
    ['context', 'stopContext'],
    ['refused', 'stopRefused'],
    ['provider', 'stopProvider'],
    ['crash', 'stopCrash'],
])

/** The 7 keys, in catalog order. No slot in any sentence. */
export const STOP_SPEECH_KEYS = [...WIRE_KEYS.keys()]

/** The key of a non-empty value that is not a known category, a future value (spec section 6). */
const FALLBACK_KEY = 'provider'

function dataOf(event) {
    const data = event.data
    return data !== null && typeof data === 'object' && !Array.isArray(data) ? data : {}
}

/** The `stop_error` of a stop row, or `null` when the row is not a stop row. */
function stopErrorOf(event) {
    if (event.kind !== STOP_SPEECH_KIND) return null
    const value = dataOf(event).stop_error
    return typeof value === 'string' && value !== '' ? value : null
}

/**
 * The wire key of a sentence key (`context` -> `stopContext`), in the `wait_texts` map (spec section 9.2).
 *
 * @param {string} key
 * @returns {string | undefined}
 */
export function stopWireKey(key) {
    return WIRE_KEYS.get(key)
}

/**
 * Whether the row is read, from the row alone (spec section 6): a `turn.ended` row whose `data.stop_error` is a
 * non-empty string.
 *
 * @param {object} event
 * @returns {boolean}
 */
export function isStopSpeechRow(event) {
    return stopErrorOf(event) !== null
}

/**
 * The sentence key of a stop row (spec sections 6 and 9.2), or `null` when the row is not read. A known category
 * reads its own sentence; any other non-empty string reads the `provider` sentence.
 *
 * @param {object} event
 * @returns {string | null}
 */
export function stopSpeechKey(event) {
    const value = stopErrorOf(event)
    if (value === null) return null
    return WIRE_KEYS.has(value) ? value : FALLBACK_KEY
}
