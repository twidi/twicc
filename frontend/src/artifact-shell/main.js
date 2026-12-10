// Entry for the dedicated artifact page's trusted shell (design §5/§9). It
// mounts a deliberately MINIMAL Vue app — only Vue, Vue I18n, the shared broker
// composable/prompt + the few Web Awesome components the prompt renders — so the
// bundle stays small and pulls in none of the main SPA. The backend serves this
// at /_twicc/artifact-shell/shell.js and injects the per-bookmark data the app
// reads below.

import { createApp, watchEffect } from 'vue'
import { DEFAULT_LOCALE, i18n, readInitialLocale, setLocale } from '../i18n'
import { artifactPageTitle } from '../i18n/pageTitles.js'

// Web Awesome: design tokens + ONLY the components the consent prompt uses.
import '@awesome.me/webawesome/dist/styles/webawesome.css'
import '@awesome.me/webawesome/dist/styles/themes/default.css'
// Depth, glass and motion tokens: the consent prompt dialog looks the same here as in the SPA preview.
import '../styles/depth.css'
import '../styles/glass.css'
import '../styles/motion.css'
// Accent glow: the consent prompt's buttons and focus look the same as in the SPA.
import '../styles/glow.css'
import '@awesome.me/webawesome/dist/components/dialog/dialog.js'
import '@awesome.me/webawesome/dist/components/button/button.js'
import '@awesome.me/webawesome/dist/components/callout/callout.js'
import '@awesome.me/webawesome/dist/components/icon/icon.js'

import ArtifactShellApp from './ArtifactShellApp.vue'
import { recordShareView } from '../share-recent/recordView'
import { initArtifactShellColorScheme } from '../share-session/theme'
import { installWaMotionStyles } from '../utils/waMotionStyles'
import { initReducedMotion } from '../utils/reducedMotion'

// No settings here: the system preference alone cuts the movement.
initReducedMotion()

// The consent prompt dialog opens and closes like the SPA's (see utils/waMotionStyles.js).
installWaMotionStyles()

// The shell's chrome (footer + banners) follows the browser's color scheme.
// No switcher here: the only chrome is the footer strip, and the iframed
// artifact keeps its own internal theme the shell can't read (sandboxed), so a
// toggle recoloring just the footer would mislead. Follow the OS, nothing else.
initArtifactShellColorScheme()

async function initializeArtifactShell() {
    const dataEl = document.getElementById('twicc-shell-data')
    const shellData = dataEl ? JSON.parse(dataEl.textContent) : {}
    // Public artifacts stay English; only private artifacts read the saved locale.
    // setLocale does not change the saved browser preference.
    await setLocale(shellData.mode === 'share' ? DEFAULT_LOCALE : readInitialLocale())
    watchEffect(() => { document.title = artifactPageTitle(shellData) })

    if (shellData.mode === 'share') {
        // Record this artifact share in the browser's recent list (share host homepage).
        recordShareView({ tokenPath: shellData.tokenPath, kind: 'artifact', title: shellData.title || '' })
    }
    const app = createApp(ArtifactShellApp, {
        innerDocUrl: shellData.innerDocUrl,
        bookmarkId: shellData.bookmarkId ?? null,
        allowedHosts: shellData.allowedHosts ?? {},
        deniedHosts: shellData.deniedHosts ?? {},
        linkAllowedHosts: shellData.linkAllowedHosts ?? {},
        linkDeniedHosts: shellData.linkDeniedHosts ?? {},
        // Share mode: no bookmark id, no persistence, proxy through the share token.
        mode: shellData.mode === 'share' ? 'share' : 'owner',
        proxyUrl: shellData.mode === 'share' ? `${shellData.tokenPath}/api/proxy/` : undefined,
        snapshotAt: shellData.snapshotAt ?? null,
        tokenPath: shellData.tokenPath ?? null,
    })
    app.use(i18n)
    app.mount('#app')
}

void initializeArtifactShell()
