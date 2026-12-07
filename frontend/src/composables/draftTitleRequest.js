// The title of a draft sent without one (the composer's `needs-title`): with
// automatic titles on, ask the server for one (applied by the global watcher,
// useAutoApplyTitle); else open the rename dialog. Shared by the session page
// and the home composer module, which leaves for the session right after the
// send: it asks the session page to open the dialog once shown.

import { useDataStore } from '../stores/data'
import { useSettingsStore } from '../stores/settings'
import { shouldRequestAutomaticTitle } from '../utils/sessionTitle.js'
import { requestTitleSuggestion } from './useWebSocket'

/**
 * Handle `needs-title`. Call it in the same tick as the event: the prompt is
 * read from the draft message, which the composer clears right after.
 * @param {string} sessionId
 * @param {string} projectId
 * @param {() => void} openRenameDialog - Opens the rename dialog (manual titles).
 */
export function handleDraftNeedsTitle(sessionId, projectId, openRenameDialog) {
    const store = useDataStore()
    const settingsStore = useSettingsStore()
    if (!(settingsStore.isTitleAutoApply && settingsStore.isTitleGenerationEnabled)) {
        openRenameDialog()
        return
    }
    if (!shouldRequestAutomaticTitle(store.getSession(sessionId), {
        titleAutoApply: settingsStore.isTitleAutoApply,
        titleGenerationEnabled: settingsStore.isTitleGenerationEnabled,
    })) return

    const prompt = store.getDraftMessage(sessionId)?.message?.trim()
    if (!prompt) return

    // Register before the WS request so the global watcher observes a reply
    // that arrives in the same tick. The title remains local.
    store.registerPendingTitleAutoApply(sessionId, projectId)
    // A request that never left the browser (WS down, unknown provider) gets
    // no reply, so the intent would wait forever: drop it right away.
    if (!requestTitleSuggestion(sessionId, prompt, settingsStore.getTitleSystemPrompt)) {
        store.clearPendingTitleAutoApply(sessionId)
    }
}

// Sessions whose page opens the rename dialog when it shows them: the home
// composer module sent them, then navigated. One-shot, in memory only.
const renameDialogRequests = new Set()

/** Ask the session page to open the rename dialog when it shows `sessionId`. */
export function requestRenameDialog(sessionId) {
    renameDialogRequests.add(sessionId)
}

/** Consume the request for `sessionId`: true once if there was one. */
export function takeRenameDialogRequest(sessionId) {
    return renameDialogRequests.delete(sessionId)
}
