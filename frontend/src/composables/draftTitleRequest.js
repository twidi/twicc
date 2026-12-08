// The title of a draft sent without one (the composer's `needs-title`): with
// automatic titles on, the backend titles the new session; else open the
// rename dialog. Shared by the session page and the home composer module,
// which leaves for the session right after the send: it asks the session page
// to open the dialog once shown.

import { useSettingsStore } from '../stores/settings'

/**
 * Handle `needs-title`: open the rename dialog unless automatic titles are on.
 * @param {() => void} openRenameDialog - Opens the rename dialog (manual titles).
 */
export function handleDraftNeedsTitle(openRenameDialog) {
    const settingsStore = useSettingsStore()
    if (settingsStore.isTitleAutoApply && settingsStore.isTitleGenerationEnabled) return
    openRenameDialog()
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
