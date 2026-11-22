/**
 * Which provider a delivery can use (peer-message review dialog, Android share
 * dialog). Dependencies are injected so `node --test` imports this file
 * directly: callers pass `getProviderOptions()` and the data store's
 * `isProviderAvailable`.
 */
import { resolveDraftProvider } from './projectAgentDefaults.js'

/** The active providers, `preferred` first when it is active, then the
 *  others in their registered order. */
export function activeProviderTargets(preferred, { providerOptions, isProviderAvailable }) {
    return [
        preferred,
        ...providerOptions.map(option => option.value).filter(provider => provider !== preferred),
    ]
        .filter(provider => provider && isProviderAvailable(provider))
}

/** The provider of a new draft in this project: its default when active,
 *  else the first active one. Null without a project or an active provider. */
export function activeProviderForProject(projectId, { projects, defaultProvider, providerOptions, isProviderAvailable }) {
    if (!projectId) return null
    const preferred = resolveDraftProvider(projectId, projects, defaultProvider)
    return activeProviderTargets(preferred, { providerOptions, isProviderAvailable })[0] ?? null
}
