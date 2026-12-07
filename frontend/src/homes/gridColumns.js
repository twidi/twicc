// The home grid's column count, given to its modules (HomeModuleGrid provides it, a module injects it): a
// module can change its content when the home shows one column (a phone). A ref of a number; null while the
// grid has not measured its width yet (before it is mounted).

/** Injection key of the column count. */
export const HOME_GRID_COLUMNS = Symbol('homeGridColumns')
