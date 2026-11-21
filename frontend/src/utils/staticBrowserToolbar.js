// Web Awesome sets `body { min-height: 100vh }`, and 100vh is the large viewport (browser toolbar
// hidden). The document is then taller than the visible area by the toolbar height. Firefox Android
// spends a drag on that extra height to hide its toolbar: the visible area grows, nothing scrolls.
// Chrome Android keeps its toolbar on screen in TwiCC (measured on phone and tablet UIs, even with a
// taller document): the same drag on a part of the app that does not scroll (a header) scrolls the
// whole document and uncovers an empty band below it.
//
// The Android app's GeckoView has no toolbar, but its 100vh keeps the height without the on-screen
// keyboard while 100dvh follows the visible area. With the keyboard open, the document is taller by
// the keyboard height: focusing the composer, or a drag, scrolls the whole document, hides the top of
// the app and uncovers an empty band of the same height above the keyboard.
//
// So Chromium browsers and the Android app get a class on <html> that sizes the body to the visible
// area (App.vue): the document never has anything to scroll. The rule stays for the others (Firefox).
// Desktop Chromium is unaffected: without a collapsing toolbar, 100dvh equals 100vh.

import { isAndroidApp } from './androidEnvironment.js'

export const STATIC_TOOLBAR_CLASS = 'static-browser-toolbar'

/** Whether the browser runs on Chromium. Read from the user agent: `userAgentData` and
 *  `virtualKeyboard` exist only in secure contexts, and TwiCC can be served over plain http. */
export function isChromium(userAgent) {
    return /\bChrome\//.test(userAgent)
}

/** Apply the class. To call before the first render, so the document never gets to scroll.
 *  Chromium is known at once. The Android app is known only when its bridge answers
 *  (`twicc:android-ready`): before that, the keyboard is not open yet. */
export function initStaticBrowserToolbar({
    userAgent = navigator.userAgent,
    root = document.documentElement,
    target = window,
} = {}) {
    const apply = () => root.classList.add(STATIC_TOOLBAR_CLASS)
    if (isChromium(userAgent) || isAndroidApp.value) apply()
    else target.addEventListener('twicc:android-ready', apply, { once: true })
}
