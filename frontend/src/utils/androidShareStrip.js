/**
 * The files of an Android share as read-only `AttachmentStrip` items (spec
 * 2026-11-21-android-share-to-session, section 6.11), like `peerEntryToStripItem`.
 * A ready native preview is the tile's `src`: the strip shows it as a thumbnail
 * and opens it in the global media preview.
 */
import { getDisplayKind } from './composerAttachments.js'

/**
 * @param {Array<{ name: (string|null), size: (number|null), mimeType: (string|null) }>} files
 * @param {Object<number, string>|null} previews - ready preview data URLs, by file index.
 * @param {string} unnamedName - the name shown for a file without one.
 */
export function shareFileStripItems(files, previews, unnamedName) {
    if (!Array.isArray(files)) return []
    return files.map((file, index) => {
        const name = typeof file?.name === 'string' && file.name ? file.name : unnamedName
        const type = typeof file?.mimeType === 'string' ? file.mimeType : ''
        const item = {
            id: `share-file-${index}`,
            name,
            kind: getDisplayKind({ name: typeof file?.name === 'string' ? file.name : '', type }),
            mode: null,
            canOpenArtifact: false,
        }
        const src = previews?.[index]
        if (typeof src === 'string' && src) item.src = src
        return item
    })
}
