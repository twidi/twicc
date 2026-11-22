// frontend/src/utils/containerMarker.js
// Marker for the `:::` container blocks of utils/markdownColonBlocks.js.

/**
 * Return a colon fence long enough to wrap `texts` without being closed early.
 * Same principle as a backtick fence: scan every line that opens with a colon
 * run and use one colon more, so content containing `:::` stays inside the
 * block. Lines behind 4+ spaces of indent are an indented code block, not a
 * marker, so they are not counted.
 *
 * @param {...?string} texts - Every text the container will wrap. Empty values are skipped.
 * @returns {string} At least three colons.
 */
export function makeContainerMarker(...texts) {
    let max = 2
    const re = /^ {0,3}(:{3,})/gm
    for (const text of texts) {
        if (!text) continue
        re.lastIndex = 0
        let m
        while ((m = re.exec(text)) !== null) {
            if (m[1].length > max) max = m[1].length
        }
    }
    return ':'.repeat(max + 1)
}
