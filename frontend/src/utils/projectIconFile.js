// Image files that can become a project icon, and the limit the icon API enforces.
// The server decides SVG by MIME type and decodes every raster format with Pillow,
// so the MIME only has to tell SVG from "a raster image".

/** Max size of an icon image (bytes). Mirrors `_ICON_UPLOAD_MAX_BYTES` in views.py. */
export const PROJECT_ICON_MAX_BYTES = 5 * 1024 * 1024

const MIME_BY_EXTENSION = {
    svg: 'image/svg+xml',
    png: 'image/png',
    ico: 'image/x-icon',
    jpg: 'image/jpeg',
    jpeg: 'image/jpeg',
    webp: 'image/webp',
    gif: 'image/gif',
}

/**
 * MIME type to send for a file name that can be a project icon, or null when
 * the extension is not a supported image format.
 * @param {string} name
 * @returns {string|null}
 */
export function projectIconMimeFromName(name) {
    const dot = typeof name === 'string' ? name.lastIndexOf('.') : -1
    if (dot < 0) return null
    return MIME_BY_EXTENSION[name.slice(dot + 1).toLowerCase()] || null
}
