// frontend/src/utils/projectless.js
//
// Pure helpers for projectless sessions. A projectless session belongs to the
// special project `PROJECTLESS_PROJECT_ID` and runs in its own session folder,
// a direct child of the projectless root (`<data_dir>/projectless/`). The root
// comes from `/api/bootstrap/` (`projectless_root`) and never changes during a
// page life. Design: docs/plans/2026-12-05-projectless-sessions-design.md.

import { PROJECTLESS_PROJECT_ID } from '../constants.js'

/** The path prefix shown instead of the root. Never translated. */
const PROJECTLESS_PATH_PREFIX = 'projectless/'

/** Whether `id` is the id of the projectless project. */
export function isProjectlessProjectId(id) {
    return id === PROJECTLESS_PROJECT_ID
}

/** Whether `session` belongs to the projectless project (draft or not). */
export function isProjectlessSession(session) {
    return session?.project_id === PROJECTLESS_PROJECT_ID
}

/**
 * Split an absolute path that lies strictly inside the projectless root.
 *
 * String operations only: `root` is the server's realpath of the root, and
 * the paths TwiCC shows come from the same server. The root itself and a
 * lookalike sibling (`<root>-old/x`) do not match.
 *
 * @param {string|null|undefined} path - an absolute path
 * @param {string|null|undefined} root - the projectless root, or null when unknown
 * @returns {{prefix: string, rest: string}|null} `rest` starts with the folder name
 */
export function splitProjectlessPath(path, root) {
    if (!path || !root) return null
    const base = root.endsWith('/') ? root.slice(0, -1) : root
    if (!base || !path.startsWith(base + '/')) return null
    const rest = path.slice(base.length + 1)
    if (!rest || rest === '/') return null
    return { prefix: PROJECTLESS_PATH_PREFIX, rest }
}

/**
 * Display form of a path inside the projectless root: `projectless/<folder>/…`.
 * @returns {string|null} null when the path is not inside the root
 */
export function projectlessDisplayPath(path, root) {
    const parts = splitProjectlessPath(path, root)
    return parts ? parts.prefix + parts.rest : null
}
