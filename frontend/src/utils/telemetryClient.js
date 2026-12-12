import { generateUUID } from './crypto.js'

// No stores/router imports: playback stores and the WebSocket both use this module.
let send = null, enabled = () => false, epoch = null, android = null, memoryId = null
let metadataChanged = () => {}
let present = () => false
// The home shown on the home page (null when none, or before the backend configuration
// is known), and the last home report sent on the current WebSocket connection.
let shownHome = null, lastHomeReport = null
const PROFILE_KEY = 'twicc-telemetry-profile'
const WEB_METRICS = new Set(['manual_tts_messages', 'timeline_tts_messages', 'timeline_tts_activations'])

export function configureTelemetry(options) {
    send = options.send ?? null
    enabled = options.enabled ?? (() => false)
    metadataChanged = options.metadataChanged ?? (() => {})
    present = options.present ?? (() => false)
}
export function setTelemetryEpoch(value) { epoch = typeof value === 'string' ? value : null }
export function captureTelemetry() { return send && enabled() && epoch ? epoch : null }
export function reportActivity(metric, token = captureTelemetry()) {
    if (!WEB_METRICS.has(metric) || !token || captureTelemetry() !== token) return
    send({ type: 'telemetry_activity', epoch: token, metric })
}

export function profileId(storage) {
    try {
        if (storage === undefined) storage = globalThis.localStorage
        const saved = storage?.getItem(PROFILE_KEY)
        if (typeof saved === 'string' && /^[0-9a-f-]{36}$/.test(saved)) return saved
        const id = memoryId ??= generateUUID()
        storage?.setItem(PROFILE_KEY, id)
        return id
    } catch { return memoryId ??= generateUUID() }
}

export function browserDescription(nav = globalThis.navigator) {
    const ua = nav?.userAgent ?? ''
    // Order matters: Chromium derivatives and iOS variants also advertise Safari/Chrome.
    let browser = 'other'
    if (nav?.brave) browser = 'brave'
    else if (/Edg(?:e|A|iOS)?\//i.test(ua)) browser = 'edge'
    else if (/(?:OPR|Opera|OPiOS)\//i.test(ua)) browser = 'opera'
    else if (/SamsungBrowser\//i.test(ua)) browser = 'samsung_internet'
    else if (/Vivaldi\//i.test(ua)) browser = 'vivaldi'
    else if (/(?:Firefox|FxiOS)\//i.test(ua)) browser = 'firefox'
    else if (/(?:Chrome|Chromium|CriOS)\//i.test(ua)) browser = 'chrome'
    else if (/Safari\//i.test(ua)) browser = 'safari'
    const mobile = nav?.userAgentData?.mobile === true || /Android|iPhone|iPad|iPod|Mobile/i.test(ua)
        || /Macintosh/i.test(ua) && nav?.maxTouchPoints > 1
    return { browser, device_type: mobile ? 'mobile' : 'desktop' }
}

export function setAndroidTelemetry(state) {
    const engine = typeof state?.engine === 'string' && (/^Gecko/i.test(state.engine) ? 'gecko'
        : /WebView/i.test(state.engine) ? 'webview' : null)
    android = engine && typeof state.version === 'string'
        ? { browser: 'android_app', device_type: 'mobile', app_version: state.version, engine } : null
    metadataChanged()
}

export async function reportClient({ locale, navigator = globalThis.navigator, storage } = {}) {
    const token = captureTelemetry()
    if (!token || !['en', 'de', 'es', 'fr', 'pt-BR'].includes(locale)) return
    try {
        // Serialize first creation across tabs. Re-read storage while holding
        // the origin-wide lock; each tab must send the same winning key.
        const clientId = navigator?.locks?.request
            ? await navigator.locks.request(PROFILE_KEY, () => profileId(storage))
            : profileId(storage)
        if (captureTelemetry() !== token) return
        send({ type: 'telemetry_activity', epoch: token, client_id: clientId,
            client: { ...(android ?? browserDescription(navigator)), locale } })
    } catch { /* Telemetry must never affect presence or the Android bridge. */ }
}

// Shown homes (docs/plans/2026-12-12-telemetry-homes-widgets-design.md, §5.2). The backend
// counts the distinct homes shown each day and is the only deduplication point: this
// module keeps no history. It only skips a report identical to the last one sent on the
// same connection, because `reportShownHome` runs at every presence ping.

/** Set the home shown on the home page (null: none), and report it. */
export function setShownHome(id) {
    shownHome = typeof id === 'string' && id ? id : null
    reportShownHome()
}

/** Forget the last report: call at each WebSocket (re)connect, so a report lost while down is sent again. */
export function resetShownHomeReport() { lastHomeReport = null }

/** Report the shown home if collection is active and a human is present on this tab. */
export function reportShownHome(now = new Date()) {
    const token = captureTelemetry()
    if (!shownHome || !token || !present()) return
    // The UTC day makes a home kept open across midnight count for the new day.
    const report = `${token}|${now.toISOString().slice(0, 10)}|${shownHome}`
    if (report === lastHomeReport) return
    lastHomeReport = report
    send({ type: 'telemetry_activity', epoch: token, home: shownHome })
}
