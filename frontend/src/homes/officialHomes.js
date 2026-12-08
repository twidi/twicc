// Official homes: defined in code, never stored, read-only for the user.
// A user who likes one copies it into a custom home and rearranges the copy.
// (Design: docs/plans/2026-12-06-home-modules-design.md.)
//
// Official ids must never start with CUSTOM_HOME_ID_PREFIX: that prefix is the
// namespace of the custom homes, so a future official home cannot collide with
// a home a user already created.

import { FULL_SPAN } from './masonry.js'

export const CUSTOM_HOME_ID_PREFIX = 'custom-'

/** The home shown when nothing else is chosen. It reproduces the historical home page. */
export const DEFAULT_HOME_ID = 'classic'

/**
 * @typedef {Object} OfficialHome
 * @property {string} id
 * @property {string} nameKey - i18n key of the display name.
 * @property {'narrow'|'wide'} width - Narrow: a centered reading column. Wide: the whole screen.
 * @property {Array<{key: string, type: string, span: number|'full'}>} modules
 */

/** @type {OfficialHome[]} */
export const OFFICIAL_HOMES = [
    {
        id: DEFAULT_HOME_ID,
        nameKey: 'home.official.classic',
        width: 'narrow',
        modules: [
            { key: 'projectless', type: 'projectless', span: FULL_SPAN },
            { key: 'workspaces', type: 'workspaces', span: FULL_SPAN },
            { key: 'projects', type: 'projects', span: FULL_SPAN },
        ],
    },
    {
        id: 'overview',
        nameKey: 'home.official.overview',
        width: 'wide',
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
