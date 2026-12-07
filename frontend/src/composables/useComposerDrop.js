// useComposerDrop — files or text dragged from outside the app onto an area that
// feeds a composer: the chat (SessionItemsList) and the home's composer module.
//
// Files are attached to the composer's session (`store.addAttachment` stages
// their upload, the composer shows their chips); text is inserted at the
// composer's cursor. Only file and text drags are handled: an internal browser
// drag (a link, a bookmark) is left alone. `dragOverType` drives the drop
// overlay (ComposerDropOverlay).

import { onBeforeUnmount, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDataStore } from '../stores/data'
import { toast } from './useToast'

/**
 * @param {Object} options
 * @param {() => string|null} options.sessionId - The session the files are attached to.
 * @param {(text: string) => void} options.insertText - Insert dropped text in the composer.
 * @param {() => boolean} [options.enabled] - The area takes drops only while true.
 */
export function useComposerDrop({ sessionId, insertText, enabled = () => true }) {
    const { t } = useI18n()
    const store = useDataStore()

    /** null | 'files' | 'text' */
    const dragOverType = ref(null)
    // Enter/leave events also fire on nested elements: count them.
    let dragCounter = 0

    const carriesDrop = types => types?.includes('Files') || types?.includes('text/plain')

    function reset() {
        dragCounter = 0
        dragOverType.value = null
        document.removeEventListener('dragend', onDragEnd, true)
    }

    function onDragEnter(event) {
        if (!enabled()) return
        const types = event.dataTransfer?.types
        if (!carriesDrop(types)) return
        event.preventDefault()
        dragCounter++
        if (dragCounter === 1) {
            // Files take precedence (a file drop may also carry text/plain)
            dragOverType.value = types.includes('Files') ? 'files' : 'text'
            // dragend fires on the source element when the drag ends without a
            // drop (Escape, a drop outside the window): the only reliable way to
            // see a cancelled drag, the browser eats that first Escape keypress.
            document.addEventListener('dragend', onDragEnd, true)
        }
    }

    function onDragEnd() {
        reset()
    }

    function onDragLeave(event) {
        if (!dragCounter) return
        if (!carriesDrop(event.dataTransfer?.types)) return
        event.preventDefault()
        dragCounter--
        if (dragCounter === 0) reset()
    }

    /** Required to allow the drop. */
    function onDragOver(event) {
        if (!enabled()) return
        if (!carriesDrop(event.dataTransfer?.types)) return
        event.preventDefault()
    }

    async function onDrop(event) {
        if (!enabled()) return
        event.preventDefault()
        reset()
        const dataTransfer = event.dataTransfer
        if (dataTransfer?.types?.includes('Files')) {
            await attachFiles(dataTransfer.files)
        } else {
            const text = dataTransfer?.getData('text/plain')
            if (text) insertText(text)
        }
    }

    /**
     * Attach files, whatever their type or size (spec 2026-10-03 §9.1). Only a
     * local failure (the draft storage write) surfaces here, as a toast.
     * @param {Iterable<File>|null} files
     */
    async function attachFiles(files) {
        for (const file of files || []) {
            try {
                await store.addAttachment(sessionId(), file)
            } catch (error) {
                toast.error(error.message || t('session.drop.processFailed'), {
                    title: t('session.drop.attachFailed')
                })
            }
        }
    }

    onBeforeUnmount(reset)

    return { dragOverType, onDragEnter, onDragLeave, onDragOver, onDrop, attachFiles }
}
