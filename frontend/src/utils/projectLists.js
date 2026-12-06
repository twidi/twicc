import { computed } from 'vue'
import { retainList } from './retain.js'
import { isProjectlessProjectId } from './projectless.js'

// Identity-stable ordered project lists behind the data store getters
// `getProjects`, `getListableProjects` and `getWorktreesOf`.
//
// The project-list comparator changes on every project activity update, so a
// plain `Object.values(projects).sort(comparator)` getter returned a new array
// each time, and every consumer re-rendered, closed dialogs included. Each list
// here is a computed that keeps its previous array while the same project
// objects stay in the same order. A new array comes only when the order or the
// membership changes.
//
// A change of a project field (name, color, archived, stale, sessions_count...)
// keeps the array when the order does not move: consumers read those fields
// themselves, inside their own computed or render, and Vue tracks these reads.
// A watcher on the list itself (non-deep) fires on order or membership changes
// only. The arrays are shared: never mutate them.

const listsByStore = new WeakMap()
const EMPTY = Object.freeze([])

/** Keep `previous` when every parent maps to the same array; else keep each unchanged array. */
function retainListsByKey(previous, next) {
    let same = previous?.size === next.size
    for (const [key, list] of next) {
        const kept = retainList(previous?.get(key), list)
        if (kept === list) same = false
        else next.set(key, kept)
    }
    return same ? previous : next
}

/**
 * Build the retained lists over a projects map and a comparator.
 *
 * @param {() => Object<string, Object>} getProjects - returns the reactive `projects` map (id -> project)
 * @param {() => (a: Object, b: Object) => number} getComparator - returns the current list comparator
 * @returns {{ all: () => Object[], listable: () => Object[], worktreesOf: (projectId: string) => Object[] }}
 */
export function createProjectLists(getProjects, getComparator) {
    const all = computed(previous => retainList(previous, Object.values(getProjects()).sort(getComparator())))
    // Top-level projects: every project that is not a git worktree. The projectless
    // project is not listed: the views that show it add an explicit entry.
    const listable = computed(previous => retainList(previous, all.value.filter(
        project => !project.worktree_of && !isProjectlessProjectId(project.id),
    )))
    // Parent project id -> its worktrees, in the order of `all` (the comparator is a
    // total order, so a subset of the sorted list is sorted). One computed for every
    // parent: no per-id cache to clean, and a parent whose worktrees keep their order
    // keeps its array even when another parent's list changes.
    const worktreesByParent = computed(previous => {
        const next = new Map()
        for (const project of all.value) {
            const parentId = project.worktree_of
            if (!parentId) continue
            const list = next.get(parentId)
            if (list) list.push(project)
            else next.set(parentId, [project])
        }
        return retainListsByKey(previous, next)
    })
    return {
        all: () => all.value,
        listable: () => listable.value,
        worktreesOf: (projectId) => worktreesByParent.value.get(projectId) ?? EMPTY,
    }
}

/**
 * The projects a command palette list offers: every given project except the
 * projectless one. The palette lists that need it add an explicit entry. The
 * order is kept and the input is never mutated.
 *
 * @param {Object[]} projects
 * @returns {Object[]}
 */
export function paletteProjects(projects) {
    return projects.filter(project => !isProjectlessProjectId(project.id))
}

/**
 * The projects that can receive a new session: `paletteProjects`, minus the
 * project whose directory is the projectless root (read-only, flagged
 * `projectless_root` by the server). The same rule as the data store getter
 * `isSessionTargetProject`.
 *
 * @param {Object[]} projects
 * @returns {Object[]}
 */
export function sessionTargetProjects(projects) {
    return paletteProjects(projects).filter(project => project.projectless_root !== true)
}

/**
 * The retained lists of a data store, created on first use: its `projects`
 * map, ordered by its `projectListComparator` getter.
 *
 * @param {{ projects: Object, projectListComparator: Function }} store
 */
export function getProjectLists(store) {
    let lists = listsByStore.get(store)
    if (!lists) {
        lists = createProjectLists(() => store.projects, () => store.projectListComparator)
        listsByStore.set(store, lists)
    }
    return lists
}
