import { i18n } from '../../i18n/index.js'

// frontend/src/utils/timeline/questionAnswers.js
//
// The view model of the answers block of a timeline row (TimelineQuestionAnswers.vue): one view per answer record,
// with its outcome, who answered and one item per question. Pure: the component only shows what this returns.
//
// The records are untrusted (an old, a future or a malformed row): every field is coerced, an unknown value reads
// nothing, and nothing here throws. Every string from data stays a plain string; the component renders it as TEXT.

import { isPlainObject, validAnswerRecords } from './answerRecords.js'
import { messageParts, textPart } from './parts.js'
import { sessionMention } from './sessions.js'

/** The label of each known outcome of a record. */
const OUTCOME_LABELS = {
    get answered() { return i18n.global.t('session.timeline.answers.outcome.answered') },
    get partial() { return i18n.global.t('session.timeline.answers.outcome.partial') },
    get skipped() { return i18n.global.t('session.timeline.answers.outcome.skipped') },
    get declined() { return i18n.global.t('session.timeline.answers.outcome.declined') },
    get interrupted() { return i18n.global.t('session.timeline.answers.outcome.interrupted') },
}

/** The statuses a question entry can have. */
const STATUSES = { answered: true, skipped: true, secret: true }

/** The mark of a question without a shown answer; null for an answered question. */
function statusLabel(status) {
    if (status === 'skipped') return i18n.global.t('session.timeline.answers.skipped')
    if (status === 'secret') return i18n.global.t('session.timeline.answers.secret')
    return null
}

/** The outcomes a record can have (the keys of the label table). */
function isKnownOutcome(outcome) {
    return typeof outcome === 'string' && Object.hasOwn(OUTCOME_LABELS, outcome)
}

function nonEmptyString(value) {
    return typeof value === 'string' && value !== '' ? value : null
}

function describeAnswerer(answerer, sessions, isSubagent) {
    if (!isPlainObject(answerer) || answerer.source !== 'cli') return null
    const sessionId = nonEmptyString(answerer.session_id)
    if (!sessionId) return { parts: messageParts('session.timeline.answers.viaCli') }
    const mention = sessionMention(sessionId, sessions, { isSubagent })
    return { parts: messageParts('session.timeline.answers.viaCliFrom', { session: { type: 'session', mention } }) }
}

function describeValue(value) {
    if (typeof value === 'boolean') return i18n.global.t(value ? 'session.timeline.answers.yes' : 'session.timeline.answers.no')
    if (typeof value === 'number' && Number.isFinite(value)) return String(value)
    return null
}

function describeItem(entry, index) {
    // An unknown status reads as skipped: nothing of its answer is shown.
    const status = typeof entry.status === 'string' && Object.hasOwn(STATUSES, entry.status) ? entry.status : 'skipped'
    const answered = status === 'answered'
    // A skipped or secret question never shows a value, whatever the row holds.
    const options = answered && Array.isArray(entry.options) ? entry.options.filter(option => typeof option === 'string') : []
    const text = answered ? nonEmptyString(entry.text) : null
    return {
        key: String(index),
        header: nonEmptyString(entry.header),
        question: typeof entry.question === 'string' ? entry.question : '',
        description: nonEmptyString(entry.description),
        status,
        statusLabel: statusLabel(status),
        options,
        text,
        // The quote marks belong to the locale; the user's text is one text part, never message syntax.
        quotedParts: text === null ? null : messageParts('session.timeline.answers.quoted', { text: textPart(text) }),
        freeTextLabel: text === null ? null : i18n.global.t('session.timeline.answers.freeText'),
        valueText: answered ? describeValue(entry.value) : null,
    }
}

/**
 * @typedef {Object} RecordView
 * @property {string} key
 * @property {string|null} outcome - A known outcome, else null.
 * @property {string|null} outcomeLabel - Only when asked (`showOutcome`) and the outcome is known.
 * @property {{parts: Array<Object>}|null} answerer - "via the CLI, from <session>" (parts.js); null for the widget.
 * @property {string|null} message - The elicitation form message.
 * @property {Array<Object>} items - One per question, in the order the agent asked them.
 */

/**
 * @param {*} records - `data.answers` of a row (read through `validAnswerRecords`).
 * @param {Object} [options]
 * @param {boolean} [options.showOutcome] - Show the outcome of each record (false when the row wording says it).
 * @param {Object<string, Object>} [options.sessions] - The side table, for the session of a CLI answer.
 * @param {(id: string) => boolean} [options.isSubagent] - A subagent is not a link (sessions.js).
 * @returns {Array<RecordView>|null} Null when no valid record has something to show (a head or an item).
 */
export function describeQuestionAnswers(records, { showOutcome = false, sessions = {}, isSubagent } = {}) {
    const valid = validAnswerRecords(records)
    if (!valid) return null
    const views = valid.map((record, index) => {
        const outcome = isKnownOutcome(record.outcome) ? record.outcome : null
        return {
            key: String(index),
            outcome,
            outcomeLabel: showOutcome && outcome ? OUTCOME_LABELS[outcome] : null,
            answerer: describeAnswerer(record.answerer, sessions, isSubagent),
            message: nonEmptyString(record.message),
            items: record.questions.filter(isPlainObject).map(describeItem),
        }
    }).filter(hasContent)
    return views.length ? views : null
}

/** Whether a record view shows something: a head (outcome, answerer or message) or one item. */
function hasContent(view) {
    return Boolean(view.outcomeLabel || view.answerer || view.message || view.items.length)
}
