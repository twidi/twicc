// The home grid's column count, given to its modules (HomeModuleGrid provides it, a module injects it): a
// module can change its content when the home shows one column (a phone). A ref of a number; null while the
// grid has not measured its width yet (before it is mounted).

/** Injection key of the column count. */
export const HOME_GRID_COLUMNS = Symbol('homeGridColumns')

/**
 * Injection key of the grid's edit mode (HomeModuleGrid provides it): a ref of a boolean, its `editing`
 * prop. A module that holds a pooled frame (a widget) hides the frame while the home is edited: the pooled
 * frame paints above every module, so it would cover the module's edit toolbar.
 */
export const HOME_GRID_EDITING = Symbol('homeGridEditing')

/**
 * Injection key of the scroll container of the page that shows the grid (the page provides it): an
 * element, a ref of one, or null when the page scrolls the window. A pooled frame clips to it, so a
 * scrolled-out widget never paints over the page's chrome.
 */
export const HOME_FRAME_CLIP = Symbol('homeFrameClip')
