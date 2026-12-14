import { readFile, rm } from 'node:fs/promises'
import { resolve } from 'node:path'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// The asset-failure panel must work even when every application module fails.
// Embed only its catalog messages into the inline guard, in dev and production.
export const injectRecoveryMessages = {
    name: 'twicc-inject-recovery-messages',
    async transformIndexHtml(html) {
        const keys = ['startup.assetsUnavailable.description', 'common.actions.retry']
        const locales = await Promise.all(['en', 'de', 'es', 'fr', 'pt-BR', 'ko', 'zh-CN'].map(async locale => {
            const catalog = JSON.parse(await readFile(new URL(`./src/i18n/locales/${locale}.json`, import.meta.url), 'utf8'))
            const messages = Object.fromEntries(keys.map(key => {
                if (typeof catalog[key] !== 'string') throw new Error(`Missing recovery message: ${locale}:${key}`)
                return [key, catalog[key]]
            }))
            return [locale, messages]
        }))
        // A catalog message must never terminate its containing script element.
        const serialized = JSON.stringify(Object.fromEntries(locales)).replace(/</g, '\\u003c')
        return html.replace('"__TWICC_RECOVERY_MESSAGES__"', () => serialized)
    },
}

// Backend port for proxy (passed by devctl.py via environment)
const backendPort = process.env.BACKEND_PORT || '3500'

// Optional: allow a custom host for dev tunnels (e.g. ngrok, Cloudflare Tunnel)
const devAllowedHost = process.env.DEV_HOSTNAME

// Dev-only: embed the browser-companion script in TwiCC's own pages, so a dev
// instance loaded inside another instance's Browser tab (TwiCC-in-TwiCC)
// reports real in-page navigation. Relative src: it resolves against whatever
// origin THIS instance is reached at (localhost or a dev-tunnel hostname) and
// rides the /_twicc proxy below — no mixed-content, no per-env URL. The script
// is inert outside an iframe, so it costs nothing in normal top-level use.
// Production pages are untouched: users opt in on their own apps instead.
const injectBrowserCompanion = {
    name: 'twicc-inject-browser-companion',
    apply: 'serve',
    transformIndexHtml() {
        return [{
            tag: 'script',
            attrs: { src: '/_twicc/browser-companion.js', defer: true },
            injectTo: 'head',
        }]
    },
}

// README-only media: Vite copies every public/ file into the build, but
// public/screenshots/ is only used by the README (through GitHub URLs, which
// also keep old PyPI pages working). Drop it from the build output so it does
// not ship in the wheel.
let buildOutDir
const dropReadmeOnlyAssets = {
    name: 'twicc-drop-readme-only-assets',
    apply: 'build',
    configResolved(config) {
        buildOutDir = resolve(config.root, config.build.outDir)
    },
    async closeBundle() {
        await rm(resolve(buildOutDir, 'screenshots'), { recursive: true, force: true })
    },
}

export default defineConfig(({ command }) => ({
    plugins: [
        vue({
            template: {
                compilerOptions: {
                    isCustomElement: (tag) => tag.startsWith('wa-')
                }
            }
        }),
        injectBrowserCompanion,
        injectRecoveryMessages,
        dropReadmeOnlyAssets,
    ],
    // Use /static/ base only for production build (Django serves static files)
    // In dev mode, use root path
    base: command === 'build' ? '/static/' : '/',
    // Cache-buster for `public/` files referenced from JS (see
    // utils/publicAsset.js). Build-only: the dev server does not cache them.
    define: {
        __PUBLIC_ASSETS_VERSION__: JSON.stringify(command === 'build' ? String(Date.now()) : ''),
    },
    build: {
        outDir: '../src/twicc/static/frontend',
        emptyOutDir: true
    },
    // Ensure all CodeMirror packages and their shared dependency (style-mod)
    // are pre-bundled together. Without this, Vite's dep optimizer may fail
    // to resolve style-mod, preventing CM6 from injecting its CSS.
    optimizeDeps: {
        include: [
            'codemirror',
            '@codemirror/state',
            '@codemirror/view',
            '@codemirror/language',
            '@codemirror/merge',
            '@codemirror/autocomplete',
            'style-mod',
        ],
    },
    server: {
        allowedHosts: devAllowedHost ? [devAllowedHost] : [],
        proxy: {
            '/api': `http://localhost:${backendPort}`,
            '/rpc': `http://localhost:${backendPort}`,
            '/artifacts': `http://localhost:${backendPort}`,
            '/project-icons': `http://localhost:${backendPort}`,
            // Peer-instance endpoints (Bearer-auth API): a dev hostname can
            // then serve as `peerBaseUrl`, so two dev instances can pair. The
            // origin gate routes on the raw Host header, so it must NOT be
            // rewritten to the proxy target (the string shorthand implies
            // `changeOrigin: true`).
            '/peer': { target: `http://localhost:${backendPort}`, changeOrigin: false },
            // Preserve the dedicated MCP host for OAuth and origin routing.
            '^/mcp(?:/|$|\\?)': { target: `http://localhost:${backendPort}`, changeOrigin: false },
            '^/\\.well-known/oauth-(?:protected-resource/mcp|authorization-server/mcp/oauth)(?:$|\\?)': {
                target: `http://localhost:${backendPort}`,
                changeOrigin: false,
            },
            // The broker shim, injected into backend-served artifact iframes.
            '/_twicc': `http://localhost:${backendPort}`,
            '/ws': { target: `ws://localhost:${backendPort}`, ws: true }
        }
    }
}))
