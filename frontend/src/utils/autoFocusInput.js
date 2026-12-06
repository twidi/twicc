// Focus an input when a dialog opens, except on touch devices.
//
// On a touch device, focusing an input opens the on-screen keyboard. The keyboard
// takes most of the screen and shrinks the dialog. So a dialog does not grab the
// focus on its own there. The user taps the field to start typing.
//
// Pass `force: true` for a dialog whose only purpose is to type (a rename dialog):
// the keyboard is then what the user wants.

// Same query as the settings store `isTouchDevice` (primary input has no hover).
// Read here, not from the store, to keep this helper free of store imports.
const touchQuery = () => globalThis.matchMedia?.('(hover: none)').matches ?? false

/**
 * @param {HTMLElement|null|undefined} el - The input to focus (a `wa-input`, a native input or a textarea)
 * @param {object} [options]
 * @param {boolean} [options.force=false] - Focus even on a touch device
 * @param {boolean} [options.cursorAtEnd=false] - Put the cursor at the end of the current text
 * @param {boolean} [options.isTouchDevice] - Override the detection (tests)
 * @returns {boolean} Whether the element was focused
 */
export function autoFocusInput(el, { force = false, cursorAtEnd = false, isTouchDevice } = {}) {
    if (!el) return false
    const touch = isTouchDevice ?? touchQuery()
    if (touch && !force) return false
    el.focus()
    if (cursorAtEnd) {
        const len = el.value?.length || 0
        el.setSelectionRange?.(len, len)
    }
    return true
}
