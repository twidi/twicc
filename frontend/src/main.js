// frontend/src/main.js

// Theme management - must be initialized before CSS imports to prevent flash
import { initTheme } from './utils/theme'
initTheme()
import { initReducedMotion } from './utils/reducedMotion'
initReducedMotion()
import { initStaticBrowserToolbar } from './utils/staticBrowserToolbar'
initStaticBrowserToolbar()

// Web Awesome base styles and its default theme (the only one used)
// webawesome.css without its layout utilities (see the file's comment).
import './styles/webawesome-without-layout.css'
import '@awesome.me/webawesome/dist/styles/themes/default.css'
// Light neutral steps tinted with the accent hue (SPA only; the canvas does not follow, see surfaces.css).
import './styles/neutral-tint.css'
// Shared transcript CSS tokens (also imported by the share bundle — design §8.8).
import './styles/transcript-tokens.css'
// Depth tokens (also imported by the share bundle and the artifact shell).
import './styles/depth.css'
// Glass overlay tokens and rules (also imported by the share bundle and the artifact shell).
import './styles/glass.css'
// Motion tokens and micro-interactions (also imported by the share bundle and the artifact shell).
import './styles/motion.css'
// Accent glow tokens and rules (also imported by the share bundle and the artifact shell).
import './styles/glow.css'
import './styles/group-reveal.css'
// Canvas + floating-panel tokens (SPA only — the share bundle does not import it).
import './styles/surfaces.css'
// Sidebar list rows, shared by the session and artifact lists (SPA only).
import './styles/sidebar-rows.css'
// Question option cards, shared by the Claude and Codex question bodies (SPA only).
import './styles/option-cards.css'
// Session state icons (archived, draft), shared by the sidebar, the switcher, the search and the header.
import './styles/session-state-icons.css'
// Callouts: the lit gradient look, for every wa-callout (SPA only).
import './styles/callouts.css'
// Tags: the lit pill look, for every wa-tag (SPA only).
import './styles/tags.css'
// Quote cards: blockquotes, container blocks, and the quote boxes of the Peer inbox and the
// text-selection comment (the renderer also inlines it, for its own cascade order).
import './styles/quote-card.css'
// Tool cards: the collapsible rows of the chat wear the same card, in the neutral colour (SPA only).
import './styles/tool-cards.css'
// Native icon buttons shared by the navigation rail and floating sidebar toggle.
import './styles/rail-button.css'
// Scrollbars: thin, in the app's colours, visible track (SPA only).
import './styles/scrollbars.css'
// Scroll-edge shadows: a zone that can still scroll shows a shadow at that edge (SPA only).
import './styles/scroll-shadow.css'
import '@awesome.me/webawesome/dist/components/badge/badge.js'
import '@awesome.me/webawesome/dist/components/button/button.js'
import '@awesome.me/webawesome/dist/components/button-group/button-group.js'
import '@awesome.me/webawesome/dist/components/callout/callout.js'
import '@awesome.me/webawesome/dist/components/card/card.js'
import '@awesome.me/webawesome/dist/components/comparison/comparison.js'
import '@awesome.me/webawesome/dist/components/divider/divider.js'
import '@awesome.me/webawesome/dist/components/icon/icon.js'
import './utils/brandRobotIcon'
// Glass popovers: cut the body border under the arrow (see glass.css).
import { installGlassArrowGap } from './utils/glassArrowGap'
installGlassArrowGap()
// wa-details open/close: TwiCC owns the motion (see utils/detailsMotion.js).
import { installDetailsMotion } from './utils/detailsMotion'
installDetailsMotion()
// Overlay entrances and exits: TwiCC's keyframes inside Web Awesome's shadow roots
// (see utils/waMotionStyles.js). Every wa-* import above and below is evaluated first.
import { installWaMotionStyles } from './utils/waMotionStyles'
installWaMotionStyles()
// wa-tooltip / wa-popover: no anchor lookup while detached (see utils/detachedAnchorGuard.js).
import { installDetachedAnchorGuard } from './utils/detachedAnchorGuard'
installDetachedAnchorGuard()
// wa-progress-ring: offset from its own CSS, no forced style read per update (see utils/progressRingCssOffset.js).
import { installProgressRingCssOffset } from './utils/progressRingCssOffset'
installProgressRingCssOffset()
import '@awesome.me/webawesome/dist/components/progress-bar/progress-bar.js'
import '@awesome.me/webawesome/dist/components/progress-ring/progress-ring.js'
import '@awesome.me/webawesome/dist/components/option/option.js'
import '@awesome.me/webawesome/dist/components/select/select.js'
import '@awesome.me/webawesome/dist/components/radio-group/radio-group.js'
import '@awesome.me/webawesome/dist/components/radio/radio.js'
import '@awesome.me/webawesome/dist/components/skeleton/skeleton.js'
import '@awesome.me/webawesome/dist/components/spinner/spinner.js'
import '@awesome.me/webawesome/dist/components/split-panel/split-panel.js'
import '@awesome.me/webawesome/dist/components/switch/switch.js'
import '@awesome.me/webawesome/dist/components/tag/tag.js'
import '@awesome.me/webawesome/dist/components/details/details.js'
import '@awesome.me/webawesome/dist/components/tab/tab.js'
import '@awesome.me/webawesome/dist/components/tab-group/tab-group.js'
import '@awesome.me/webawesome/dist/components/tab-panel/tab-panel.js'
import '@awesome.me/webawesome/dist/components/popover/popover.js'
import '@awesome.me/webawesome/dist/components/tooltip/tooltip.js'
import '@awesome.me/webawesome/dist/components/slider/slider.js'
import '@awesome.me/webawesome/dist/components/dialog/dialog.js'
import '@awesome.me/webawesome/dist/components/dropdown/dropdown.js'
import '@awesome.me/webawesome/dist/components/dropdown-item/dropdown-item.js'
import '@awesome.me/webawesome/dist/components/input/input.js'
import '@awesome.me/webawesome/dist/components/color-picker/color-picker.js'
import '@awesome.me/webawesome/dist/components/textarea/textarea.js'
import '@awesome.me/webawesome/dist/components/checkbox/checkbox.js'
import '@awesome.me/webawesome/dist/components/relative-time/relative-time.js'
import '@awesome.me/webawesome/dist/components/popup/popup.js'

import { createApp } from 'vue'
import { i18n } from './i18n'
import { initializeInterfaceLocale } from './i18n/androidLocale.js'
import { createPinia } from 'pinia'
import { createNotivue } from 'notivue'
import { router } from './router'
import App from './App.vue'
import { installScrollEdges, vScrollShadow } from './utils/scrollEdges'
import { installSessionSwitchTransition } from './utils/sessionSwitchTransition'
import { setUpdateInstructions } from './utils/updateInstructions.js'
import { applyDefaultSettings, initSettings } from './stores/settings'
import { setTwiccLaunchPrefix } from './utils/twiccLaunch'
import { setProjectlessRoot } from './providers/utils/path'
import { setHomeDirectory } from './composables/useHomeDirectory'
import { useAuthStore } from './stores/auth'
import { initDataStore, useDataStore } from './stores/data'
import { useCodeCommentsStore } from './stores/codeComments'
import { useWorkspacesStore } from './stores/workspaces'
import { useTerminalConfigStore } from './stores/terminalConfig'
import { useMessageSnippetsStore } from './stores/messageSnippets'
import { useTextToSpeechStore } from './stores/textToSpeech'
import { useTipsStore } from './stores/tips'
import { useHelpStore } from './stores/help'
import { useAgentSettingsPresetsStore } from './stores/agentSettingsPresets'
import { getProviderStore } from './providers'
import { computeUsageData } from './utils/usage'
import { subscribeDraftStorageBlocked } from './utils/draftStorage'
import { installDraftStorageBlockedNotice } from './utils/draftStorageBlockedNotice'

// Notivue CSS
import 'notivue/notification.css'
// Toast entrances and exits (replaces notivue/animations.css; classes set in createNotivue).
import './styles/toast-motion.css'

// CodeMirror search panel overrides (Web Awesome themed)
import './styles/codemirror-search.css'
import './styles/robot-working.css'

const app = createApp(App)
app.use(i18n)
app.use(createPinia())
app.directive('scroll-shadow', vScrollShadow)
installScrollEdges()

// Configure Notivue toast system
const notivue = createNotivue({
    position: 'top-center',
    limit: 3,
    enqueue: true,
    pauseOnHover: true,
    pauseOnTabChange: false,
    // A dedicated, always-present container (index.html). Teleported to <body>, the list was
    // inserted at the teleport anchor, between later body children (Web Awesome popups, other
    // teleports): the first toast and the last one's removal made Chrome re-check the style of
    // the following siblings' subtrees (~20 ms each). Alone in its container, the list has no sibling.
    teleportTo: '#twicc-toasts',
    // Toast motion: styles/toast-motion.css.
    animations: {
        enter: 'twicc-toast-enter',
        leave: 'twicc-toast-leave',
        clearAll: 'twicc-toast-clear-all',
    },
    // NOTE: Do NOT set duration in 'global' — Notivue merges configs as
    // { ...typeConfig, ...globalConfig, ...pushOptions }, so a global duration
    // would override all type-specific durations.
    notifications: {
        success: {
            duration: 5000
        },
        info: {
            duration: 5000
        },
        warning: {
            duration: 15000
        },
        error: {
            duration: 20000
        },
        promise: {
            duration: Infinity
        }
    }
})
app.use(notivue)

// All static JS imports and their CSS dependencies have loaded at this point.
window.dispatchEvent(new Event('twicc:assets-ready'))

// Let the entry module finish evaluating before startup awaits dynamic imports.
// Production chunks can import this entry again while restoring drafts.
// A top-level await would make both operations wait for each other.
async function initializeApp() {
    // Load the installation or browser language before login and bootstrap messages render.
    await initializeInterfaceLocale()
    // Installing the router starts its authentication guard. Language comes first.
    app.use(router)
    // Moving from one session to another crossfades; binding a draft does not.
    installSessionSwitchTransition(router, { isDraft: (id) => !!useDataStore().sessions[id]?.draft })
    // Resolve authentication before fetching any protected data. /api/bootstrap/
    // is behind the password-auth middleware, so on a locked instance we must
    // send the user to /login first (the router guard handles that). Once the
    // user logs in, LoginView triggers a full page reload so this whole init
    // cycle re-runs with an authenticated session.
    const authStore = useAuthStore()
    await authStore.checkAuth()

    // An unprotected instance (no password) refuses non-local access: there's
    // nothing to authenticate against, so it must not be reachable over the
    // network. The backend tells us via /api/auth/check/. Render a terminal screen
    // here — before mounting Vue or fetching any protected data — explaining how to
    // enable access by setting a password.
    if (authStore.accessDenied) {
        const cmd = authStore.setPasswordCommand || 'twicc password set'
        document.getElementById('app').innerHTML = `
            <div style="display:flex;align-items:center;justify-content:center;min-height:100vh;padding:2rem;font-family:system-ui,sans-serif">
                <div style="max-width:520px;padding:2rem;border-radius:12px;background:#422006;border:1px solid #854d0e;color:#fcd34d">
                    <h2 id="twicc-blocked-title" style="margin:0 0 .75rem;font-size:1.25rem;color:#fde68a"></h2>
                    <p id="twicc-blocked-description" style="margin:0 0 1rem;line-height:1.5"></p>
                    <pre id="twicc-blocked-cmd" style="margin:0;padding:.75rem 1rem;border-radius:8px;background:#1c1207;color:#fde68a;overflow:auto;text-wrap:wrap;font-size:.9rem;cursor:pointer"><code></code></pre>
                    <p id="twicc-blocked-hint" style="margin:.5rem 0 0;font-size:.8rem;opacity:.7"></p>
                </div>
            </div>`
        // Translate into text nodes: commands and catalog messages never become HTML.
        document.getElementById('twicc-blocked-title').textContent = i18n.global.t('startup.accessBlocked.title')
        document.getElementById('twicc-blocked-description').textContent = i18n.global.t('startup.accessBlocked.description')
        const commandElement = document.getElementById('twicc-blocked-cmd')
        commandElement.title = i18n.global.t('startup.accessBlocked.commandTooltip')
        commandElement.querySelector('code').textContent = cmd
        document.getElementById('twicc-blocked-hint').textContent = i18n.global.t('startup.accessBlocked.copyHint')
        const copyCmd = async () => {
            let ok = false
            try {
                // navigator.clipboard only exists in secure contexts; remote access
                // is often plain HTTP, so fall back to execCommand on a temp textarea.
                if (navigator.clipboard && window.isSecureContext) {
                    await navigator.clipboard.writeText(cmd)
                    ok = true
                } else {
                    const ta = document.createElement('textarea')
                    ta.value = cmd
                    ta.style.position = 'fixed'
                    ta.style.opacity = '0'
                    document.body.appendChild(ta)
                    ta.select()
                    ok = document.execCommand('copy')
                    document.body.removeChild(ta)
                }
            } catch {
                ok = false
            }
            const hint = document.getElementById('twicc-blocked-hint')
            if (hint) {
                hint.textContent = i18n.global.t(ok ? 'startup.accessBlocked.copied' : 'startup.accessBlocked.manualCopy')
                if (ok) setTimeout(() => { hint.textContent = i18n.global.t('startup.accessBlocked.copyHint') }, 1500)
            }
        }
        document.getElementById('twicc-blocked-cmd')?.addEventListener('click', copyCmd)
        throw new Error('Access blocked — TwiCC is not password protected on a non-local URL')
    }

    if (!authStore.needsLogin) {
        // Fetch bootstrap data from backend before initializing stores.
        // This single call returns settings, workspaces, terminal config, and message snippets
        // so the UI has everything it needs before mount (without waiting for the WebSocket).
        let bootstrapData
        let bootstrapFailed = false
        try {
            const resp = await fetch('/api/bootstrap/')
            if (resp.ok) {
                bootstrapData = await resp.json()
                const { settings, settings_version, default_settings, dev_mode, uvx_mode, twicc_launch_prefix, providers, disabledProvidersPresent, disabledProviders, providerStates, claudeHybridEnabled } = bootstrapData
                // Seed the launch prefix into its neutral module *before* any
                // store / provider helper is instantiated — providers read it
                // synchronously via ``getTwiccLaunchPrefix()`` (see
                // ``frontend/src/utils/twiccLaunch.js``).
                setTwiccLaunchPrefix(twicc_launch_prefix)
                // The projectless root, fixed for the page life: tool summaries
                // show `projectless/<folder>/…` for the paths inside it.
                setProjectlessRoot(bootstrapData.projectless_root)
                // The home directory, shown as "~" in project paths (project trees, pickers).
                setHomeDirectory(bootstrapData.home_directory)
                setUpdateInstructions(bootstrapData.update_instructions)
                applyDefaultSettings(default_settings, settings, dev_mode, uvx_mode, settings_version, disabledProvidersPresent, disabledProviders, claudeHybridEnabled)
                // Seed the data store's provider lifecycle map.
                useDataStore().applyProviderStates(providerStates ?? {})
                useDataStore().setProjectlessRoot(bootstrapData.projectless_root)
                // Seed each provider's bootstrap-driven state (agent-setting categories
                // for ``classifyAgentSettingsChanges``, model registry for capability
                // and retired-model lookups, agent-setting presets). Optional chaining:
                // providers without one of those concerns simply won't expose the
                // corresponding setter.
                const presetsStore = useAgentSettingsPresetsStore()
                for (const [provider, providerData] of Object.entries(providers ?? {})) {
                    // Cross-provider: presets land in the shared keyed store, not on
                    // each provider's own store (the on-disk format is identical).
                    if (providerData?.agent_settings_presets !== undefined) {
                        presetsStore.applyConfig(provider, providerData.agent_settings_presets)
                    }
                    const providerStore = getProviderStore(provider)
                    if (!providerStore) continue
                    if (providerData?.agent_settings_categories) {
                        providerStore.setAgentSettingsCategories?.(providerData.agent_settings_categories)
                    }
                    if (providerData?.model_registry) {
                        providerStore.setModelRegistry?.(providerData.model_registry)
                    }
                }
            } else {
                bootstrapFailed = true
            }
        } catch {
            bootstrapFailed = true
        }
        if (bootstrapFailed) {
            document.getElementById('app').innerHTML = `
                <div style="display:flex;align-items:center;justify-content:center;min-height:100vh;padding:2rem;font-family:system-ui,sans-serif">
                    <div style="max-width:480px;padding:2rem;border-radius:12px;background:#451a1a;border:1px solid #7f1d1d;color:#fca5a5">
                        <h2 id="twicc-bootstrap-title" style="margin:0 0 .75rem;font-size:1.25rem;color:#fecaca"></h2>
                        <p id="twicc-bootstrap-description" style="margin:0;line-height:1.5"></p>
                    </div>
                </div>`
            document.getElementById('twicc-bootstrap-title').textContent = i18n.global.t('startup.backendUnavailable.title')
            document.getElementById('twicc-bootstrap-description').textContent = i18n.global.t('startup.backendUnavailable.description')
            throw new Error('Backend unreachable — cannot fetch bootstrap data')
        }

        // Initialize settings (localStorage persistence, theme, font size, display mode watchers)
        initSettings()
        // Start the data store's eager trackers (tree root order) before any process state arrives.
        initDataStore()

        // Apply bootstrap data to stores so the UI has workspaces, snippets, and terminal config
        // immediately available. The WebSocket will re-push these on (re)connect for live updates.
        useWorkspacesStore().applyWorkspaces(bootstrapData.workspaces)
        useTerminalConfigStore().applyConfig(bootstrapData.terminal_config)
        useMessageSnippetsStore().applyConfig(bootstrapData.message_snippets)
        useTextToSpeechStore().applyConfig(bootstrapData.tts)
        useTipsStore().applyManifest(bootstrapData.tips_manifest)
        useTipsStore().applyDefaultEnabled(bootstrapData.tips_default_enabled)
        useTipsStore().applySeenTips(bootstrapData.seen_tips)
        useHelpStore().applyManifest(bootstrapData.help_manifest)
        useHelpStore().applySeenHelp(bootstrapData.seen_help)

        // Hydrate drafts from IndexedDB before mounting the WebSocket consumer
        // Order matters: sessions first so draft messages have their session available
        const dataStore = useDataStore()
        // Hydration can match a chat line before the socket restores this tab's move-held sends.
        dataStore.localState.awaitingSendResume = true

        // Seed per-provider usage from the bootstrap so the UI can render immediately
        // without waiting for the WS connect-time ``usage_updated`` push. The WS will
        // still send fresh data on (re)connect and at every periodic sync — those
        // updates flow through the same setUsage path.
        {
            for (const [provider, providerData] of Object.entries(bootstrapData.providers ?? {})) {
                if (providerData?.tracks_usage && providerData.usage) {
                    const computed = computeUsageData(providerData.usage)
                    getProviderStore(provider)?.setUsage(true, 'bootstrap', providerData.usage, computed)
                }
            }
        }

        // The draft hydration waits for the IndexedDB upgrade, which an older
        // TwiCC tab can block: show a notice (plain DOM, Vue is not mounted yet)
        // for as long as it is blocked. Subscribed before any awaited hydration.
        const removeDraftStorageBlockedNotice = installDraftStorageBlockedNotice(subscribeDraftStorageBlocked)

        // Restore local runs and control intentions before the first WS snapshot.
        await dataStore.hydrateDraftSessions()
        await Promise.all([
            dataStore.hydrateDraftMessages(),
            dataStore.hydrateAttachments(),
            dataStore.hydrateInflightSends(),
        ])
        removeDraftStorageBlockedNotice()
        await dataStore.hydrateAsyncQuestionDrafts()
        dataStore.refreshActiveAsyncQuestions().catch(error => console.warn('Failed to recover question sends:', error))
        // First heartbeat of the staged composer attachments, once the draft
        // records AND the send snapshots are loaded (not awaited).
        dataStore.touchHeldAttachments().catch(err => console.warn('Attachment heartbeat failed:', err))

        // Wire the global auto-apply title watcher. Module-level watchEffect that
        // survives router.replace (which would otherwise tear down a watcher held
        // inside SessionView when a draft binds to its canonical id).
        const { startAutoApplyTitleWatcher } = await import('./composables/useAutoApplyTitle')
        startAutoApplyTitleWatcher()

        // Periodically clean up orphan draft sessions (every 2 hours).
        // A draft becomes orphan when its session was created on the backend but the
        // IndexedDB entry was never removed (e.g. tab closed mid-send, crash).
        const DRAFT_CLEANUP_INTERVAL_MS = 2 * 60 * 60 * 1000
        setInterval(() => dataStore.cleanupOrphanDraftSessions(), DRAFT_CLEANUP_INTERVAL_MS)
        // Same interval, independent of that cleanup: the heartbeat of the staged
        // composer attachments that drafts and send snapshots still hold.
        setInterval(() => dataStore.touchHeldAttachments(), DRAFT_CLEANUP_INTERVAL_MS)

        // Hydrate code comments from IndexedDB (async, non-blocking)
        const codeCommentsStore = useCodeCommentsStore()
        const hydrationStartedAt = performance.now()
        codeCommentsStore.hydrateComments({ readRows: ids => dataStore.readCommentSessionProjects(ids, hydrationStartedAt) })
    }

    app.mount('#app')
}

// Keep draft hydration before mount, without blocking module evaluation.
void initializeApp()
