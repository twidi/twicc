/**
 * Structured selections for the Claude AskUserQuestion widget.
 *
 * The agent receives its answers as a map of question text to one joined
 * string (``"X, Y, Z"``), so an option label that contains ``", "`` cannot be
 * told apart from two labels. The timeline record needs each label on its own:
 * this helper sends them next to ``answers``, under the 1-based question index
 * (the ids of ``normalize_pending_request`` on the backend).
 *
 * ``getQuestionAnswer`` in ``PendingRequestBody.vue`` derives the answer string
 * from the same selection, so ``answers`` and ``selections`` cannot drift.
 */

/**
 * Get the selection of one question, or null when it is unanswered.
 *
 * - "Other" active with a non-blank text -> ``{options: [], text}`` (trimmed);
 *   "Other" active and blank -> null. "Other" wins over any selection.
 * - Multi-select -> ``{options: [...set], text: null}`` when the set is not empty.
 * - Single-select -> ``{options: [value], text: null}`` when a value is set.
 * - Otherwise -> null.
 *
 * @param {{question: string, multiSelect?: boolean}} question - The question
 * @param {number} index - The 0-based question index
 * @param {Object} state - The widget state, keyed by 0-based question index
 * @param {Object<number, boolean>} state.otherActive - Whether "Other" is active
 * @param {Object<number, string>} state.otherTexts - The "Other" free texts
 * @param {Object<number, Set<string>|string|null>} state.questionSelections - A Set (multi-select) or a label (single-select)
 * @returns {{options: string[], text: string|null}|null} The selection or null
 */
export function questionSelection(question, index, { otherActive, otherTexts, questionSelections }) {
    if (otherActive[index]) {
        const text = (otherTexts[index] || '').trim()
        return text ? { options: [], text } : null
    }
    const selection = questionSelections[index]
    if (question?.multiSelect) {
        if (!(selection instanceof Set) || selection.size === 0) return null
        return { options: Array.from(selection), text: null }
    }
    return selection ? { options: [selection], text: null } : null
}

/**
 * Get the answer string the agent receives for one selection: the "Other"
 * text, else the labels joined with ``", "``.
 *
 * @param {{options: string[], text: string|null}|null} selection - The selection or null
 * @returns {string|null} The answer string or null when unanswered
 */
export function answerFromSelection(selection) {
    if (!selection) return null
    return selection.text ?? selection.options.join(', ')
}

/**
 * Build the selections map for every answered question (see
 * ``questionSelection`` for the rules).
 *
 * @param {Array<{question: string, multiSelect?: boolean}>} questions - The questions, in the order the agent asked them
 * @param {Object} state - The widget state, keyed by 0-based question index (see ``questionSelection``)
 * @returns {Object<string, {options: string[], text: string|null}>} Map of 1-based index (as a string) to the selection
 */
export function buildQuestionSelections(questions, state) {
    const selections = {}
    questions.forEach((question, index) => {
        const selection = questionSelection(question, index, state)
        if (selection) selections[String(index + 1)] = selection
    })
    return selections
}
