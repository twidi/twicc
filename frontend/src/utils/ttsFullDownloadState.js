/**
 * The state of the "Wait for the whole audio before playing" switch in the speech settings.
 *
 * The option is device-local. In the Android app with native speech, the app keeps it
 * (`tts.preferences` / `tts.set_preferences`); elsewhere, the browser keeps it in the local
 * settings (`speechFullDownload`). iOS and iPadOS always download the whole audio, so the
 * switch shows on and cannot change there.
 *
 * `source` says where a change goes: 'native' (the app), 'web' (the local settings), or null
 * (no change possible). `hints` are i18n keys, shown under the switch in this order.
 */

const HINT_BROWSER = 'settings.textToSpeech.fullDownloadBrowser'
const HINT_APP = 'settings.textToSpeech.fullDownloadApp'
const HINT_IOS = 'settings.textToSpeech.fullDownloadIos'
const HINT_SAFARI = 'settings.textToSpeech.fullDownloadSafari'
const HINT_UPDATE_APP = 'settings.textToSpeech.fullDownloadUpdateApp'

/**
 * @param {object} state
 * @param {boolean} state.nativeNegotiating - the app's native speech is not settled yet
 * @param {boolean} state.nativeMode - the app reads the messages aloud
 * @param {'idle'|'loading'|'ready'|'failed'|'unsupported'} state.nativePreferencesStatus
 * @param {boolean|null} state.nativeFullDownload - the app value, null when not known
 * @param {boolean} state.webFullDownload - the local settings value
 * @param {'ios'|'android'|'safari'|'desktop'} state.platform - from `currentPlatform()`
 * @returns {{ checked: boolean, disabled: boolean, source: 'native'|'web'|null, hints: string[] }}
 */
export function fullDownloadControl({
    nativeNegotiating,
    nativeMode,
    nativePreferencesStatus,
    nativeFullDownload,
    webFullDownload,
    platform,
}) {
    if (nativeNegotiating) return { checked: false, disabled: true, source: null, hints: [] }
    if (nativeMode) {
        if (nativePreferencesStatus === 'unsupported') {
            return { checked: false, disabled: true, source: null, hints: [HINT_UPDATE_APP] }
        }
        // No write while the read runs: the control waits for the app value.
        if (nativePreferencesStatus === 'idle' || nativePreferencesStatus === 'loading') {
            return { checked: false, disabled: true, source: 'native', hints: [HINT_APP] }
        }
        // 'ready', or 'failed': a failed read leaves the switch usable, so a write can retry.
        return { checked: nativeFullDownload ?? false, disabled: false, source: 'native', hints: [HINT_APP] }
    }
    if (platform === 'ios') return { checked: true, disabled: true, source: null, hints: [HINT_IOS] }
    const hints = platform === 'safari' ? [HINT_BROWSER, HINT_SAFARI] : [HINT_BROWSER]
    return { checked: webFullDownload === true, disabled: false, source: 'web', hints }
}
