// frontend/src/utils/timeline/waitSpeech.js
//
// Which `awaiting_input.started` rows timeline speech reads, and with which sentence (timeline speech waits spec,
// sections 4 and 5.2). Pure: it reads a timeline event alone. Whether the wait is still open and whether its session
// is visible are the caller's checks.
//
// The native reader holds a copy in src/twicc/tts/wait_speech.py; tests/test_timeline_wait_speech_sync.py runs both
// on one case table. The sentences are the catalog keys `session.timelineSpeech.wait.<key>`.

/** The only kind read: the end of a wait is never read (spec section 4). */
const WAIT_SPEECH_KIND = 'awaiting_input.started'

/** The 13 keys, in catalog order. No slot in any sentence. */
export const WAIT_SPEECH_KEYS = [
    'question', 'form', 'link', 'planReady', 'planApproval', 'autoReview', 'command',
    'files', 'web', 'permissions', 'mcpTool', 'approval', 'request',
]

/** The request type that is never read: legacy of the removed hybrid CLI mode (a request whose GUI channel expired,
 * answered in the terminal; spec section 4). Only historical rows carry it; nothing writes it any more. */
const UNREAD_REQUEST_TYPE = 'hybrid_terminal'

/** The key of a request type without its own lines, or of a row without a request type (spec section 5.2, line 14). */
const FALLBACK_KEY = 'request'

const toolKeys = (entries) => new Map(entries.flatMap(([names, key]) => names.map(name => [name, key])))

/**
 * The case table of spec section 5.2, by request type. The first matching line wins. `tools`: exact, case-sensitive
 * tool names; `prefixes`: `[prefix, key]` pairs, tried after the exact names; `default`: the key of any other name.
 * Maps, never plain objects: `constructor` or `toString` matches nothing.
 */
const CASES = new Map([
    ['ask_user_question', {
        tools: toolKeys([
            [['planImplementation'], 'planReady'], [['elicitationForm'], 'form'], [['elicitationUrl'], 'link'],
        ]),
        prefixes: [],
        default: 'question',
    }],
    ['tool_approval', {
        tools: toolKeys([
            [['ExitPlanMode'], 'planApproval'],
            [['autoReviewDenial'], 'autoReview'],
            [['Bash', 'PowerShell', 'Monitor', 'commandExecution'], 'command'],
            [['Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'fileChange'], 'files'],
            [['WebFetch', 'WebSearch'], 'web'],
            [['permissions'], 'permissions'],
            [['mcpToolCall'], 'mcpTool'],
        ]),
        prefixes: [['mcp__', 'mcpTool']],
        default: 'approval',
    }],
])

function dataOf(event) {
    const data = event.data
    return data !== null && typeof data === 'object' && !Array.isArray(data) ? data : {}
}

/**
 * Whether the row is read, from the row alone (spec section 4): a started wait, unless TwiCC will deny it by itself
 * (`auto_deny_armed` true) or it is a historical hybrid terminal wait.
 *
 * @param {object} event
 * @returns {boolean}
 */
export function isWaitSpeechRow(event) {
    if (event.kind !== WAIT_SPEECH_KIND) return false
    const data = dataOf(event)
    return data.auto_deny_armed !== true && data.request_type !== UNREAD_REQUEST_TYPE
}

/**
 * The sentence key of a wait row (spec section 5.2), or `null` when the row is not read. A `request_type` or
 * `tool_name` that is not a string matches no named line.
 *
 * @param {object} event
 * @returns {string | null}
 */
export function waitSpeechKey(event) {
    if (!isWaitSpeechRow(event)) return null
    const data = dataOf(event)
    const requestType = data.request_type
    const cases = typeof requestType === 'string' ? CASES.get(requestType) : undefined
    if (cases === undefined) return FALLBACK_KEY
    const toolName = data.tool_name
    if (typeof toolName !== 'string') return cases.default
    const key = cases.tools.get(toolName)
    if (key !== undefined) return key
    for (const [prefix, prefixKey] of cases.prefixes) {
        if (toolName.startsWith(prefix)) return prefixKey
    }
    return cases.default
}
