// Keep complete placeholder messages in the catalog. Lists contain independent
// shortcut labels; the locale controls their conjunctions and message order.
export function getComposerPlaceholder(t, locale, {
    state, provider, workingMessageKey, commandChars = [],
    isDraft = false, isTouchDevice = false, isMac = false,
    sendEnabled = true, atEnabled = true, historyHintEnabled = true,
}) {
    if (state === 'starting') return t('composer.status.startingProvider', { provider })
    if (state === 'assistant_turn') {
        return t(workingMessageKey ?? 'composer.shortcuts.sendWhileWorking', { provider })
    }

    const alternatives = new Intl.ListFormat(locale, { type: 'disjunction' })
    const startHints = []
    if (commandChars.length) {
        startHints.push(t('composer.shortcuts.commands', { chars: alternatives.format(commandChars) }))
    }
    if (!isDraft && historyHintEnabled) {
        startHints.push(t(isTouchDevice ? 'composer.shortcuts.historyTouch' : 'composer.shortcuts.historyKeyboard'))
    }
    const hints = new Intl.ListFormat(locale, { type: 'unit' }).format(startHints)
    const hasStart = startHints.length > 0
    // Touch devices have no send keys, so a disabled send shortcut changes nothing there.
    const showKeys = !isTouchDevice && sendEnabled
    const keys = showKeys ? alternatives.format(isMac ? ['⌘↵', 'Ctrl↵'] : ['Ctrl↵', 'Meta↵']) : ''
    const params = { startHints: hints, keys }
    if (atEnabled) {
        if (showKeys) return t(hasStart ? 'composer.shortcuts.keyboardWithStart' : 'composer.shortcuts.keyboard', params)
        return t(hasStart ? 'composer.shortcuts.touchWithStart' : 'composer.shortcuts.touch', params)
    }
    if (showKeys) return t(hasStart ? 'composer.shortcuts.keyboardStartOnlyWithSend' : 'composer.shortcuts.keyboardSendOnly', params)
    return hasStart ? t('composer.shortcuts.touchStartOnly', params) : ''
}
