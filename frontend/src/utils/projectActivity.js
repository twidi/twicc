import { i18n } from '../i18n/index.js'
import { isProjectlessProjectId } from './projectless.js'

/**
 * Index effective activity without changing project objects or raw mtimes.
 * Only top-level projects inherit activity from their direct worktrees.
 * Cached worktrees contribute regardless of visibility or archived state.
 */
export function buildProjectActivityIndex(projects) {
    const projectsById = new Map(projects.map(project => [project.id, project]))
    const activityById = new Map(projects.map(project => [
        project.id,
        Number.isFinite(project.mtime) ? project.mtime : 0,
    ]))
    for (const project of projects) {
        const parent = projectsById.get(project.worktree_of)
        if (!parent || parent.worktree_of) continue
        activityById.set(parent.id, Math.max(activityById.get(parent.id), activityById.get(project.id)))
    }
    return activityById
}

/**
 * The activity order compares whole minutes. Two projects active in the same minute
 * keep a fixed order instead of swapping at each new line of one of them: each swap
 * gave a new sorted list and re-rendered every consumer, closed dialogs included
 * (45-90 ms per swap, about 10 per minute with two working projects).
 */
export const PROJECT_ACTIVITY_ORDER_SECONDS = 60

const activityMinute = (activityById, id) => Math.floor((activityById.get(id) ?? 0) / PROJECT_ACTIVITY_ORDER_SECONDS)

/** Recent activity first, by the minute; the same minute uses project IDs for stable ordering. */
export function createProjectActivityComparator(activityById) {
    return (a, b) => {
        const difference = activityMinute(activityById, b.id) - activityMinute(activityById, a.id)
        if (difference) return difference
        return a.id < b.id ? -1 : a.id > b.id ? 1 : 0
    }
}

/**
 * Display name of a project, the single rule shared by the UI and the
 * alphabetical order: user-defined name, else last directory segment, else
 * the last dash-separated part of the id. The projectless project always
 * takes its localized group name ("Projectless sessions").
 */
export function computeProjectDisplayName(project) {
    if (isProjectlessProjectId(project.id)) return i18n.global.t('project.projectless.sessions')
    if (project.name) return project.name
    if (project.directory) {
        const parts = project.directory.split('/')
        return parts[parts.length - 1] || project.directory
    }
    const parts = project.id.split('-')
    return parts[parts.length - 1] || project.id
}

// Case- and accent-insensitive, numeric-aware ("Seer2" before "Seer10").
const nameCollator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' })

/** Display name A→Z (natural order); equal names use project IDs for stable ordering. */
export function createProjectNameComparator() {
    const names = new Map()
    const nameOf = project => {
        // Localized: never kept across a locale change.
        if (isProjectlessProjectId(project.id)) return computeProjectDisplayName(project)
        let name = names.get(project)
        if (name === undefined) {
            name = computeProjectDisplayName(project)
            names.set(project, name)
        }
        return name
    }
    return (a, b) => {
        const difference = nameCollator.compare(nameOf(a), nameOf(b))
        if (difference) return difference
        return a.id < b.id ? -1 : a.id > b.id ? 1 : 0
    }
}

/** The comparator for the project lists: by name when `alphabetical`, else by activity. */
export function createProjectListComparator(alphabetical, activityById) {
    return alphabetical
        ? createProjectNameComparator()
        : createProjectActivityComparator(activityById)
}
