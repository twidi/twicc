// frontend/src/utils/timeline/answerRecords.js
//
// The one validity rule of the answer records a timeline row carries (`awaiting_input.ended` and the async
// `user_message.sent` rows, `data.answers`). The view model of the answers block, the wording of a question row and
// the message text of a row all go through it: a row never hides its text without showing a block.
// Pure, no i18n: the data is untrusted (an old, a future or a malformed row), so any shape is read without throwing.

/** A JSON object: not null, not an array. */
export function isPlainObject(value) {
    return value !== null && typeof value === 'object' && !Array.isArray(value)
}

/**
 * The records of `raw` that are plain objects with a `questions` array, in order.
 *
 * @param {*} raw - `data.answers` of a row.
 * @returns {Array<Object>|null} Null when there is none.
 */
export function validAnswerRecords(raw) {
    if (!Array.isArray(raw)) return null
    const records = raw.filter(record => isPlainObject(record) && Array.isArray(record.questions))
    return records.length ? records : null
}
