import MarkdownIt from 'markdown-it'
import { isPlainObject, validAnswerRecords } from './answerRecords.js'

// Parse only. The collapsed excerpt never renders HTML or loads the Markdown renderer's store dependencies.
const markdown = new MarkdownIt({ html: false })

function plainText(tokens) {
    return tokens.map(token => {
        if (token.children) return plainText(token.children)
        if (['text', 'code_inline', 'code_block', 'fence'].includes(token.type)) return token.content
        if (token.type === 'softbreak' || token.type === 'hardbreak' || (token.block && token.nesting === -1)) return '\n'
        return ''
    }).join('')
}

/** The events whose `data.text` is shown like a message, with the role of that text. */
const TEXT_ROLES = {
    'user_message.sent': 'user',
    'assistant_message.sent': 'assistant',
    // The instructions of a /compact, and the summary a compaction wrote.
    'compaction.requested': 'user',
    'compaction.completed': 'assistant',
    // The prompt of a turn that no user message started (a cron, a background task end, ...).
    'turn_trigger.received': 'user',
}

/** Whether the events of this kind show their `data.text` like a message. */
export function showsMessageText(kind) {
    return Object.hasOwn(TEXT_ROLES, kind)
}

/**
 * The text a message row shows, without parsing it ('' for a kind that shows no text). With answers (an async Codex
 * send), `data.text` holds the formatted answers too: the answers block shows them, so the row shows only what the
 * user typed.
 */
export function shownMessageText(kind, data) {
    if (!showsMessageText(kind) || !isPlainObject(data)) return ''
    if (validAnswerRecords(data.answers) !== null) return typeof data.answers_typed_text === 'string' ? data.answers_typed_text : ''
    return typeof data.text === 'string' ? data.text : ''
}

/**
 * Whether the text is shown as typed, not as Markdown: the summary of a background task, written by the CLI (a
 * sentence with the task description, or the bare shell command), where Markdown would eat `*`, `_` and quotes.
 */
function isPlainText(kind, data) {
    return kind === 'turn_trigger.received' && isPlainObject(data) && data.source === 'background_task'
}

/** Describe only saved message events. The kind identifies the role; the event origin does not. */
export function describeMessageSnapshot(kind, data) {
    const role = Object.hasOwn(TEXT_ROLES, kind) ? TEXT_ROLES[kind] : null
    const text = shownMessageText(kind, data)
    const plain = isPlainText(kind, data)
    const expandable = text.trim().length > 0
    const source = !expandable ? '' : plain ? text : plainText(markdown.parse(text, {}))
    const lines = source.split(/\n+/).map(line => line.replace(/\s+/g, ' ').trim()).filter(Boolean)
    const hasMoreLines = lines.length > 1
    const excerpt = (lines[0] ?? '') + (hasMoreLines ? '…' : '')
    return { role, text, plain, excerpt, expandable, hasMoreLines }
}
