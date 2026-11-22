// frontend/src/utils/sharedTextBlock.js
// Format text shared to TwiCC (Android share sheet) for a message composer.

import { makeContainerMarker } from './containerMarker.js'

/**
 * Wrap shared text in a `:::` container block (utils/markdownColonBlocks.js).
 *
 * The label is `shared text`, in English for every UI locale: the block is
 * content for the agent, like the `comment on selected text` labels. The body
 * is the text itself as plain markdown, not a blockquote: the block has one
 * part only. The marker is longer than any colon run that opens a line of the
 * text, so text containing `:::` stays inside. The renderer gives the block
 * the `md-container-shared` class.
 *
 * @param {string} text - The shared text, subject line already merged.
 * @returns {string} The container block, with no leading or trailing newline.
 */
export function formatSharedTextBlock(text) {
    const marker = makeContainerMarker(text)
    return `${marker} shared text\n${text}\n${marker}`
}
