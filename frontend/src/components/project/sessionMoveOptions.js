import { resolveProjectTrust } from '../../utils/trust.js'

/** Group the server's target IDs using the ordinary project picker's rows. */
export function moveProjectOptions(projectsById, targetIds, compareProjects, hostIds = []) {
    const selectableParentIds = new Set()
    const groupingParentIds = new Set()
    const onlyWorktreeIds = new Set()
    for (const id of targetIds) {
        const project = projectsById[id]
        if (!project || project.archived || project.stale) continue
        if (!project.worktree_of) {
            selectableParentIds.add(id)
            continue
        }
        const parent = projectsById[project.worktree_of]
        if (!parent || parent.archived || parent.worktree_of) continue
        groupingParentIds.add(parent.id)
        onlyWorktreeIds.add(id)
    }

    const worktreeParentIds = new Set()
    for (const id of hostIds) {
        const project = projectsById[id]
        if (project && !project.archived && !project.stale && !project.worktree_of) {
            worktreeParentIds.add(id)
            groupingParentIds.add(id)
        }
    }

    const projects = Object.values(projectsById).filter(({ id }) =>
        selectableParentIds.has(id) || groupingParentIds.has(id)
    )
    if (compareProjects) projects.sort(compareProjects)
    const disabledProjectIds = new Set([...groupingParentIds].filter(id => !selectableParentIds.has(id)))
    return { projects, disabledProjectIds, onlyWorktreeIds, worktreeParentIds }
}

/** Resolve the draft locally. The server checks its preview again on submit. */
export function resolveMoveTrust(projectsById, destinationId, choice, propagation) {
    const project = projectsById[destinationId]
    if (!project) return resolveProjectTrust(destinationId, projectsById)

    const trust = choice === 'inherit' ? null : choice === 'trusted'
    return resolveProjectTrust(destinationId, {
        ...projectsById,
        [destinationId]: { ...project, trust, trust_propagation: trust !== null && propagation },
    })
}
