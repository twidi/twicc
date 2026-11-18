/**
 * useMediaPreview - Centralized "open a media item in a preview dialog" flow.
 *
 * Single entry point for any UI that needs to show one or more media items
 * (images, SVGs) fullscreen with prev/next navigation. A single
 * <GlobalMediaPreview> instance is mounted in App.vue and reads this state.
 *
 * Item shape: { type: 'image', src: <url|data url>, name?: string, link?: string }
 * - `link` is optional. When set, the dialog shows an "Open link" button.
 * - `id` is optional. It identifies the item for the `onRemove` callback.
 *
 * Removable previews: pass `{ onRemove }` to `openMediaPreview`. The dialog then
 * shows a Remove button. `onRemove(item)` runs with the removed item, and the
 * dialog drops that item from its list (and closes when the list is empty).
 */
import { ref } from 'vue'

// Module-scoped: shared across every consumer of the composable.
export const items = ref([])
export const currentIndex = ref(0)
export const isOpen = ref(false)
// Set only for a removable preview (e.g. the composer's attachments).
export const onRemove = ref(null)

/**
 * Open the preview dialog with a list of items, starting at the given index.
 */
export function openMediaPreview(newItems, index = 0, options = {}) {
    if (!Array.isArray(newItems) || newItems.length === 0) return
    const clamped = Math.max(0, Math.min(index, newItems.length - 1))
    items.value = newItems
    onRemove.value = typeof options.onRemove === 'function' ? options.onRemove : null
    currentIndex.value = clamped
    isOpen.value = true
}

/**
 * Close the preview dialog.
 */
export function closeMediaPreview() {
    isOpen.value = false
}
