// Official homes: defined in code, never stored, read-only for the user.
// A user who likes one copies it into a custom home and rearranges the copy.
// (Design: docs/plans/2026-12-06-home-modules-design.md.)
//
// Official ids must never start with CUSTOM_HOME_ID_PREFIX: that prefix is the
// namespace of the custom homes, so a future official home cannot collide with
// a home a user already created.

import { FULL_SPAN } from './masonry.js'

export const CUSTOM_HOME_ID_PREFIX = 'custom-'

/** The home shown when nothing else is chosen. */
export const DEFAULT_HOME_ID = 'classic'

/** The home with every module type (but `widget`, which needs a target the code cannot know). */
export const COMPLETE_HOME_ID = 'complete'

/**
 * The board of the Artifacts page: a reserved home, stored with the custom homes
 * (mirrors `ARTIFACTS_BOARD_HOME_ID` in `src/twicc/homes.py`). It is never listed as a
 * home and never the default home. Like an official id, it does not start with
 * CUSTOM_HOME_ID_PREFIX.
 */
export const ARTIFACTS_BOARD_HOME_ID = 'twicc-artifacts-board'

/**
 * @typedef {Object} OfficialHome
 * @property {string} id
 * @property {string} nameKey - i18n key of the display name.
 * @property {number} maxColumns - The most columns the grid shows (1 to MAX_COLUMNS); the home's width follows it.
 * @property {Array<{key: string, type: string, span: number|'full', column?: {index: number, of: number}}>} modules
 *   An official home gives every module its column (masonry.js), like a home the user
 *   arranged: a copy keeps them. The list order is the order on one column (a phone),
 *   and the order inside each column on the others.
 */

// Column `index` of the home's reference grid of `of` columns.
const column = (index, of) => ({ index, of })

/** @type {OfficialHome[]} */
export const OFFICIAL_HOMES = [
    {
        id: DEFAULT_HOME_ID,
        nameKey: 'home.official.classic',
        maxColumns: 3,
        // Listed column by column: on a phone, column 1, then 2, then 3.
        modules: [
            { key: 'composer', type: 'composer', span: FULL_SPAN, column: column(0, 3) },
            // Column 1: what needs the user now, then the recent work.
            { key: 'attention', type: 'attention', span: 1, column: column(0, 3) },
            { key: 'recent', type: 'recent', span: 1, column: column(0, 3) },
            { key: 'projectless', type: 'projectless', span: 1, column: column(0, 3) },
            // Column 2: the workspaces and the projects.
            { key: 'workspaces', type: 'workspaces', span: 1, column: column(1, 3) },
            { key: 'projects', type: 'projects', span: 1, column: column(1, 3) },
            // Column 3: the quotas and the activity.
            { key: 'quotas', type: 'quotas', span: 1, column: column(2, 3) },
            { key: 'timeline', type: 'timeline', span: 1, column: column(2, 3) },
            { key: 'statistics', type: 'statistics', span: FULL_SPAN, column: column(0, 3) },
        ],
    },
    {
        // Every module type, so the user sees all a home can show. Each new type is added here.
        // On 4 columns: the quotas and the sessions (projectless included) | the card modules on
        // 2 columns (workspaces, projects, quota details), then bookmarks below them in the
        // first of the two, the peer inbox in the second | the timeline and the shared links.
        // On 3: the quotas and the sessions | the card modules on the 2 right columns, then
        // bookmarks and the peer inbox below them in the first, the timeline and the shared
        // links in the second. On 2: the card modules on the whole width, then the quotas, the
        // sessions and bookmarks | the rest.
        // The columns come from an exhaustive search (every module on a reference grid of 2, 3
        // or 4 columns), scored on the gap between the longest and the shortest column, on 4,
        // 3 and 2 columns, for a new user, a usual one and two advanced ones (short and full
        // lists), with no hole, the quota details on 2 columns, the sessions at the top left with
        // projectless, and the simple quotas away from the quota details.
        // The card modules come first in the list: on 2 columns they cover the whole width,
        // and a module listed before them would stay above them, leaving a hole beside it.
        id: COMPLETE_HOME_ID,
        nameKey: 'home.official.complete',
        maxColumns: 4,
        modules: [
            { key: 'composer', type: 'composer', span: FULL_SPAN, column: column(0, 4) },
            { key: 'workspaces', type: 'workspaces', span: 2, column: column(1, 3) },
            { key: 'projects', type: 'projects', span: 2, column: column(1, 3) },
            { key: 'quotaDetails', type: 'quotaDetails', span: 2, column: column(1, 3) },
            { key: 'quotas', type: 'quotas', span: 1, column: column(0, 4) },
            { key: 'attention', type: 'attention', span: 1, column: column(0, 4) },
            { key: 'active', type: 'active', span: 1, column: column(0, 4) },
            { key: 'pinned', type: 'pinned', span: 1, column: column(0, 4) },
            { key: 'drafts', type: 'drafts', span: 1, column: column(0, 4) },
            { key: 'recent', type: 'recent', span: 1, column: column(0, 4) },
            { key: 'projectless', type: 'projectless', span: 1, column: column(0, 4) },
            { key: 'bookmarks', type: 'bookmarks', span: 1, column: column(1, 3) },
            { key: 'peerInbox', type: 'peerInbox', span: 1, column: column(2, 4) },
            { key: 'timeline', type: 'timeline', span: 1, column: column(3, 4) },
            { key: 'shares', type: 'shares', span: 1, column: column(3, 4) },
            { key: 'statistics', type: 'statistics', span: FULL_SPAN, column: column(0, 4) },
        ],
    },
]
