// Gate for user-disableable keyboard shortcuts.
import { useSettingsStore } from '../stores/settings'
import { isShortcutIdDisabled } from './shortcutRegistry.js'

/**
 * Whether a shortcut is enabled. Reads reactive store state, so a `computed`
 * that calls it tracks the setting.
 * @param {string} id - Shortcut id
 * @returns {boolean}
 */
export function isShortcutEnabled(id) {
    return !isShortcutIdDisabled(useSettingsStore().disabledShortcuts, id)
}
