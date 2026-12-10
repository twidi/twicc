// Registry of the home modules (design: docs/plans/2026-12-06-home-modules-design.md).
//
// A module type is a block of the home page. A home stores only references:
// `{ key, type, span }`. This registry gives each type its label, icon, allowed
// spans and component. A type missing here (a module from a newer TwiCC, or a
// removed one) is not shown, but it stays in the stored home.
//
// To add a module: write its component in `components/home/modules/`, add an
// entry here, and add its `home.modules.<type>.label` message to every catalog.

import { WIDGET_HEIGHT_SCALE } from './heightLevels.js'
import { FULL_SPAN } from './masonry.js'

const ALL_SPANS = [1, 2, 3, FULL_SPAN]

/**
 * @typedef {Object} HomeModuleType
 * @property {string} type - Stable identifier, stored in homes.json.
 * @property {string} icon - Font Awesome icon name.
 * @property {Array<number|'full'>} spans - Spans the user can choose.
 * @property {number|'full'} defaultSpan - Span of a newly added module.
 * @property {boolean} [height] - True when the user can choose the module's maximum height
 *   (homes/heightLevels.js). The module's CSS then caps its body at `--home-module-max-height`.
 * @property {boolean} [fixedHeight] - With `height`: the level is the module's fixed height,
 *   not a maximum.
 * @property {Object<string, number>} [heightScale] - With `height`: the type's own rem per
 *   level name (homes/heightLevels.js `WIDGET_HEIGHT_SCALE`), instead of the shared levels.
 * @property {boolean} [multiple] - True when a home can hold this type more than once
 *   (every other type appears at most once per home).
 * @property {boolean} [moduleProp] - True when the component receives the stored module
 *   as its `module` prop.
 * @property {number} placeholderHeight - Nominal height (rem, title included) of the
 *   module. The grid chooses the columns with it (homes/masonry.js weights), so a
 *   module's column never depends on its content. It is also the height of the
 *   module's placeholder while it loads, when the device has no measured height for
 *   it yet (homes/moduleHeightCache.js). A guess: the real height depends on the
 *   content.
 * @property {() => Promise} load - Lazy import of the component.
 */

/** @type {HomeModuleType[]} */
export const HOME_MODULE_TYPES = [
    {
        type: 'composer',
        icon: 'pen-to-square',
        spans: ALL_SPANS,
        defaultSpan: FULL_SPAN,
        placeholderHeight: 11,
        load: () => import('../components/home/modules/ComposerModule.vue'),
    },
    {
        type: 'projectless',
        height: true,
        icon: 'comment-dots',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 20,
        load: () => import('../components/home/modules/ProjectlessModule.vue'),
    },
    {
        type: 'workspaces',
        height: true,
        icon: 'layer-group',
        spans: ALL_SPANS,
        defaultSpan: FULL_SPAN,
        placeholderHeight: 12,
        load: () => import('../components/home/modules/WorkspacesModule.vue'),
    },
    {
        type: 'projects',
        height: true,
        icon: 'folder',
        spans: ALL_SPANS,
        defaultSpan: FULL_SPAN,
        placeholderHeight: 24,
        load: () => import('../components/home/modules/ProjectsModule.vue'),
    },
    {
        type: 'attention',
        height: true,
        icon: 'bell',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 12,
        load: () => import('../components/home/modules/AttentionModule.vue'),
    },
    {
        type: 'drafts',
        height: true,
        icon: 'pencil',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 10,
        load: () => import('../components/home/modules/DraftsModule.vue'),
    },
    {
        type: 'recent',
        height: true,
        icon: 'clock',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 30,
        load: () => import('../components/home/modules/RecentSessionsModule.vue'),
    },
    {
        type: 'active',
        height: true,
        icon: 'bolt',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 10,
        load: () => import('../components/home/modules/ActiveSessionsModule.vue'),
    },
    {
        type: 'pinned',
        height: true,
        icon: 'thumbtack',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 10,
        load: () => import('../components/home/modules/PinnedSessionsModule.vue'),
    },
    {
        type: 'bookmarks',
        height: true,
        icon: 'bookmark',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 20,
        load: () => import('../components/home/modules/BookmarksModule.vue'),
    },
    {
        type: 'peerInbox',
        height: true,
        icon: 'inbox',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 30,
        load: () => import('../components/home/modules/PeerInboxModule.vue'),
    },
    {
        type: 'shares',
        height: true,
        icon: 'share-nodes',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 30,
        load: () => import('../components/home/modules/SharesModule.vue'),
    },
    {
        type: 'timeline',
        height: true,
        icon: 'clock-rotate-left',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 31.5,
        load: () => import('../components/home/modules/TimelineModule.vue'),
    },
    {
        type: 'quotas',
        icon: 'gauge',
        spans: ALL_SPANS,
        defaultSpan: 1,
        placeholderHeight: 12,
        load: () => import('../components/home/modules/QuotasModule.vue'),
    },
    {
        type: 'quotaDetails',
        icon: 'gauge-high',
        spans: ALL_SPANS,
        defaultSpan: FULL_SPAN,
        placeholderHeight: 24,
        load: () => import('../components/home/modules/QuotaDetailsModule.vue'),
    },
    {
        type: 'statistics',
        icon: 'chart-simple',
        spans: ALL_SPANS,
        defaultSpan: FULL_SPAN,
        placeholderHeight: 40,
        load: () => import('../components/home/modules/StatisticsModule.vue'),
    },
    {
        // A widget of a bookmarked artifact (docs/plans/2026-12-09-artifact-widgets-design.md).
        // Its heights are its own, smaller scale. Its nominal height is the largest of them
        // (30) plus the title allowance: the grid weight then follows the fixed height,
        // `level + 1.5`.
        type: 'widget',
        icon: 'puzzle-piece',
        spans: ALL_SPANS,
        defaultSpan: 1,
        height: true,
        fixedHeight: true,
        heightScale: WIDGET_HEIGHT_SCALE,
        multiple: true,
        moduleProp: true,
        placeholderHeight: 31.5,
        load: () => import('../components/home/modules/ArtifactWidgetModule.vue'),
    },
]

const BY_TYPE = new Map(HOME_MODULE_TYPES.map((entry) => [entry.type, entry]))

/** The registry entry of a module type, or null for an unknown type. */
export function getHomeModuleType(type) {
    return BY_TYPE.get(type) || null
}

/** True when the component of a module type receives the stored module as its `module` prop (`moduleProp`). */
export function takesModuleProp(type) {
    return !!getHomeModuleType(type)?.moduleProp
}

/** i18n key of a module type's label. */
export function homeModuleLabelKey(type) {
    return `home.modules.${type}.label`
}
