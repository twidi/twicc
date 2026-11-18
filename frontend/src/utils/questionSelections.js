/**
 * Structured selections for the Claude AskUserQuestion widget.
 *
 * The agent receives its answers as a map of question text to one joined
 * string (``"X, Y, Z"``), so an option label that contains ``", "`` cannot be
 * told apart from two labels. The timeline record needs each label on its own:
 * this helper sends them next to ``answers``, under the 1-based question index
 * (the ids of ``normalize_pending_request`` on the backend).
 *
 * It applies the same rules as ``getQuestionAnswer`` in
 * ``PendingRequestBody.vue``: an active "Other" wins over any selection.
 */

/**
 * Build the selections map for every answered question.
 *
 * - "Other" active with a non-blank text -> ``{options: [], text}`` (trimmed);
 *   "Other" active and blank -> omitted.
 * - Multi-select -> ``{options: [...set], text: null}`` when the set is not empty.
 * - Single-select -> ``{options: [value], text: null}`` when a value is set.
 * - Unanswered -> omitted.
 *
 * @param {Array<{question: string, multiSelect?: boolean}>} questions - The questions, in the order the agent asked them
 * @param {Object} state - The widget state, keyed by 0-based question index
 * @param {Object<number, boolean>} state.otherActive - Whether "Other" is active
 * @param {Object<number, string>} state.otherTexts - The "Other" free texts
 * @param {Object<number, Set<string>|string|null>} state.questionSelections - A Set (multi-select) or a label (single-select)
 * @returns {Object<string, {options: string[], text: string|null}>} Map of 1-based index (as a string) to the selection
 */
export function buildQuestionSelections(questions, { otherActive, otherTexts, questionSelections }) {
    const selections = {}
    questions.forEach((question, index) => {
        const id = String(index + 1)
        if (otherActive[index]) {
            const text = (otherTexts[index] || '').trim()
            if (text) selections[id] = { options: [], text }
            return
        }
        const selection = questionSelections[index]
        if (question?.multiSelect) {
            if (selection instanceof Set && selection.size > 0) {
                selections[id] = { options: Array.from(selection), text: null }
            }
            return
        }
        if (selection) selections[id] = { options: [selection], text: null }
    })
    return selections
}
