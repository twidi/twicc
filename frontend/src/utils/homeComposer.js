// Pure helpers of the home composer module (ComposerModule).

/** The localStorage key of the draft the home composer shows (per browser, as the drafts). */
export const HOME_COMPOSER_DRAFT_KEY = 'twicc.home.composerDraftId'

/** The injection key of the home page's drop target (the composer module registers itself). */
export const HOME_COMPOSER_DROP_TARGET = Symbol('homeComposerDropTarget')

/**
 * The drafts the user has: real drafts, not the home composer's virtual one.
 * @param {Object[]} sessions - root sessions
 * @returns {Object[]}
 */
export function userDrafts(sessions) {
    return sessions.filter(session => session.draft && !session.virtual)
}

/**
 * The drafts in the home composer's menu: most recent first.
 * @param {Object[]} drafts - from `userDrafts`
 * @returns {Object[]}
 */
export function sortDraftsByRecency(drafts) {
    return [...drafts].sort((a, b) => (b.mtime || 0) - (a.mtime || 0))
}

/**
 * The first non-blank line of a draft message, for its menu entry.
 * @param {string|null|undefined} message
 * @returns {string}
 */
export function draftPreview(message) {
    return (message || '').split('\n').map(line => line.trim()).find(Boolean) || ''
}
