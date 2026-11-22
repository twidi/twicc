// useAttachFile.js - The one function that attaches a browser File to a
// session's composer. The Attach button, the paste path and the Android share
// dialog all go through it, so a shared file follows exactly the same code as
// a picked one (spec 2026-11-21-android-share-to-session, G4).
import { useI18n } from 'vue-i18n'
import { useDataStore } from '../stores/data'
import { notifyUserDraftUpdated } from './useWebSocket'
import { toast } from './useToast'

/**
 * Call it in a component setup (it reads `useI18n()`).
 *
 * @returns {{ attachFile: (sessionId: string, file: File) => Promise<{ record: Object } | { error: Error }> }}
 */
export function useAttachFile() {
    const { t } = useI18n()

    /**
     * Add a file as an attachment: no type nor size check; the file uploads to
     * the staging store and its chip shows the upload. Only a local failure (the
     * draft storage write) is reported here, with a toast.
     *
     * @param {string} sessionId - The session whose composer receives the file
     * @param {File} file - The file to attach
     * @returns {Promise<{ record: Object } | { error: Error }>}
     */
    async function attachFile(sessionId, file) {
        try {
            const record = await useDataStore().addAttachment(sessionId, file)
            // Notify server that user is actively preparing a message
            notifyUserDraftUpdated(sessionId)
            return { record }
        } catch (error) {
            toast.error(error.message || t('composer.errors.addFile'), {
                title: t('composer.errors.attachFileTitle')
            })
            return { error }
        }
    }

    return { attachFile }
}
