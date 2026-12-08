// Official homes: defined in code, never stored, read-only for the user.
// A user who likes one copies it into a custom home and rearranges the copy.
// (Design: docs/plans/2026-12-06-home-modules-design.md.)
//
// Official ids must never start with CUSTOM_HOME_ID_PREFIX: that prefix is the
// namespace of the custom homes, so a future official home cannot collide with
// a home a user already created.

import { FULL_SPAN, MAX_COLUMNS } from './masonry.js'

export const CUSTOM_HOME_ID_PREFIX = 'custom-'

/** The home shown when nothing else is chosen. */
export const DEFAULT_HOME_ID = 'classic'

/**
 * @typedef {Object} OfficialHome
 * @property {string} id
 * @property {string} nameKey - i18n key of the display name.
 * @property {number} maxColumns - The most columns the grid shows (1 to MAX_COLUMNS); the home's width follows it.
 * @property {Array<{key: string, type: string, span: number|'full', column?: {index: number, of: number}}>} modules
 *   An official home gives every module its column (masonry.js), like a home the user
 *   arranged: a copy keeps them. The list order is the order on one column (a phone),
 *   so the modules are listed column by column.
 */

// Column `index` of the home's reference grid of `of` columns.
const column = (index, of) => ({ index, of })

/** @type {OfficialHome[]} */
export const OFFICIAL_HOMES = [
    {
        id: DEFAULT_HOME_ID,
        nameKey: 'home.official.classic',
        maxColumns: 3,
        modules: [
            { key: 'composer', type: 'composer', span: FULL_SPAN, column: column(0, 3) },
            // Column 1: what needs the user now, then the recent work.
            { key: 'attention', type: 'attention', span: 1, column: column(0, 3) },
            { key: 'recent', type: 'recent', span: 1, column: column(0, 3) },
            { key: 'projectless', type: 'projectless', span: 1, column: column(0, 3) },
            // Column 2: the workspaces and the projects.
            { key: 'workspaces', type: 'workspaces', span: 1, column: column(1, 3) },
            { key: 'projects', type: 'projects', span: 1, column: column(1, 3) },
            // Column 3: the quotas, the activity, the messages from peers.
            { key: 'quotas', type: 'quotas', span: 1, column: column(2, 3) },
            { key: 'timeline', type: 'timeline', span: 1, column: column(2, 3) },
            { key: 'peerInbox', type: 'peerInbox', span: 1, column: column(2, 3) },
            { key: 'statistics', type: 'statistics', span: FULL_SPAN, column: column(0, 3) },
        ],
    },
    {
        id: 'overview',
        nameKey: 'home.official.overview',
        maxColumns: MAX_COLUMNS,
        modules: [
            { key: 'composer', type: 'composer', span: FULL_SPAN },
            { key: 'attention', type: 'attention', span: 1 },
            { key: 'drafts', type: 'drafts', span: 1 },
            { key: 'recent', type: 'recent', span: 1 },
            { key: 'active', type: 'active', span: 1 },
            { key: 'pinned', type: 'pinned', span: 1 },
            { key: 'bookmarks', type: 'bookmarks', span: 1 },
            { key: 'peerInbox', type: 'peerInbox', span: 1 },
            { key: 'shares', type: 'shares', span: 1 },
            { key: 'projectless', type: 'projectless', span: 1 },
            { key: 'projects', type: 'projects', span: 2 },
            { key: 'timeline', type: 'timeline', span: 1 },
            { key: 'workspaces', type: 'workspaces', span: 2 },
            { key: 'quotas', type: 'quotas', span: 1 },
            { key: 'quotaDetails', type: 'quotaDetails', span: FULL_SPAN },
            { key: 'statistics', type: 'statistics', span: FULL_SPAN },
        ],
    },
]
