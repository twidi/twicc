<script setup>
import { useI18n } from 'vue-i18n'
const { t, locale } = useI18n()
import { ref, computed, inject, watch, onScopeDispose, nextTick, getCurrentInstance, unref } from 'vue'
import { useRouter } from 'vue-router'
import {
    splitMarkdownBlocks,
    renderBlockToHtml,
    extractHeadings,
    extractBlockquoteSources,
} from '../../utils/markdown.js'
import { createMarkdownRenderCoordinator, MARKDOWN_RENDER_CANCELLED } from '../../utils/markdownRenderCoordinator.js'
import { markdownReferenceContextKey, markdownBlockCacheKey } from '../../utils/markdownRenderCache.js'
import { STREAMING_ROW_CONTEXT } from '../../composables/streamPublicationKeys.js'
import { useMarkdownRenderEligibility } from '../../composables/useMarkdownRenderEligibility.js'
import { INLINE_ARTIFACT_CONTEXT, INLINE_ARTIFACT_NAVIGATION } from '../../inline-artifacts/context.js'
import { inlineArtifactPlacement } from '../../inline-artifacts/rendering.js'
import InlineArtifactBlock from '../../inline-artifacts/InlineArtifactBlock.vue'
import TextToSpeechButton from './TextToSpeechButton.vue'
import ContextMenu from './ContextMenu.vue'
import { useDisclosureToolbar } from '../../composables/useDisclosureToolbar.js'
import { hashString } from '../../utils/hash.js'
import { sessionLinkLocation } from '../../utils/sessionRoute.js'
import { isSpaRoute, parseLineSuffix } from '../../utils/fileLinks.js'
import { isAndroidApp } from '../../utils/androidEnvironment.js'
import { getAndroidAppClient } from '../../utils/androidAppClient.js'
import { detailsScope, applyRememberedDetailsIn, rememberDetailsToggle } from '../../utils/markdownDetailsState.js'
import { useSettingsStore } from '../../stores/settings'
import { SUMMARY_MIN_CHARS } from '../../constants'
import { SUMMARY_ICON_SRC } from '../../utils/summaryIcon'
import { vHighlight } from '../../directives/vHighlight.js'
import { toast } from '../../composables/useToast'
import { openMediaPreview } from '../../composables/useMediaPreview'
import { getMermaid, applyMermaidTheme, mermaidThemeFor } from '../../utils/mermaid'
// Uses the combined version that includes both light and dark
// Then override with our theme file that uses [data-color-scheme] without media queries
import 'github-markdown-css/github-markdown.css'
import '../../styles/github-markdown-themes.css'

const props = defineProps({
    inlineContext: { type: Object, default: null },
    summaryContext: { type: Object, default: null },
    // This instance renders the summary itself: it stays visible and its summary button leaves the summary view.
    summaryActive: { type: Boolean, default: false },
    source: {
        type: String,
        required: true
    },
    showToolbar: {
        type: Boolean,
        default: true
    },
    // Render a leading `/command` in the source as a styled tag (user messages
    // only — set by TextContent when the message starts with a slash command).
    tagSlashCommand: {
        type: Boolean,
        default: false
    },
    // Opt-in collapsible table of contents at the very top (closed by default).
    // Enabled by the file-preview panes (Files / Plan / Git .md diffs) where the
    // rendered document can be long; left off for chat, tips, changelog, etc.
    showToc: {
        type: Boolean,
        default: false
    },
    // Opt-in read-aloud button in the toolbar (it shows only while text-to-speech
    // is available). Set by the chat text messages and the compact summaries only.
    speakable: {
        type: Boolean,
        default: false
    }
})

const emit = defineEmits(['rendered'])

const router = useRouter()
const settingsStore = useSettingsStore()

// Search highlight terms injected from SessionItemsList (empty when no search active)
const highlightTerms = inject('searchHighlightTerms', ref([]))

// File-link resolution context, provided by SessionItemsList. Absent (null)
// when this component is mounted outside a session (e.g., whats-new, tips):
// in that case the post-processing step is skipped and links keep their
// default SPA behavior.
const fileLinks = inject('markdownFileLinks', null)

// Share-mode hook: rewrite in-content media URLs (e.g. /artifacts/<sid>/x.png →
// /share/<t>/media/x.png). Absent in the SPA (behaviour unchanged); when present,
// a null return marks the media as not-shared (rendered as a broken placeholder).
const rewriteContentMediaUrl = inject('rewriteContentMediaUrl', null)

// The "replaced" notice of a superseded inline artifact links to the latest placement.
const navigateToInlinePublication = inject(INLINE_ARTIFACT_NAVIGATION, null)
const blocks = ref([])
const providedInlineContext = inject(INLINE_ARTIFACT_CONTEXT, null)
const inlineRenderingContext = computed(() => {
    const context = props.inlineContext
    const provided = unref(providedInlineContext)
    return context?.finalized && context.publicationAllowed && provided?.runtime
        && provided.sourceSessionId === context.sessionId ? context : null
})
const inlineContextKey = computed(() => inlineRenderingContext.value ? JSON.stringify(inlineRenderingContext.value) : undefined)
function artifactPlacement(block) {
    const runtime = unref(providedInlineContext)?.runtime
    return inlineArtifactPlacement(block.inlineContext, block.span, runtime)
}
// An unpublished offscreen document must not collapse a row whose geometry is retained.
const rowContext = inject(STREAMING_ROW_CONTEXT, null)
const releaseInitialHeight = rowContext?.reserveInitialHeight?.() ?? (() => {})
const componentInstance = getCurrentInstance()
const container = ref(null)
const rendering = ref(true)
const { eligible } = useMarkdownRenderEligibility()
let toolRevision = 0
let disposed = false

function toolOwnership(wrapper) {
    const revision = toolRevision
    const root = container.value
    return () => !disposed && eligible.value && revision === toolRevision
        && root === container.value && Boolean(root?.contains(wrapper))
}

// --- Table of contents (opt-in via showToc) --------------------------------
// The heading outline, recomputed on source change (only when the TOC is on, so
// there is zero parse cost for the many consumers that leave it off). Entries
// are matched to the rendered <h*> elements positionally, so no ids are needed.
const headings = ref([])
watch(
    [() => props.source, () => props.showToc],
    ([src, on]) => {
        headings.value = on ? extractHeadings(src) : []
    },
    { immediate: true },
)
// Shallowest heading level present, used as the indentation baseline so a doc
// starting at h2 doesn't render its whole outline pushed one level in.
const tocMinLevel = computed(() =>
    headings.value.reduce((min, h) => Math.min(min, h.level), 6),
)
// The TOC only earns its place once there are at least two headings to jump
// between.
const showTocDetails = computed(() => props.showToc && headings.value.length >= 2)

// Scroll the rendered heading at `index` to the top of the scroll viewport.
// The NodeList is re-queried on each click (robust to theme/mermaid re-renders),
// and scrollIntoView resolves the nearest scrollable ancestor on its own (the
// preview container, fullscreen wrapper included).
function scrollToHeading(index) {
    const root = container.value
    if (!root) return
    const els = root.querySelectorAll('h1, h2, h3, h4, h5, h6')
    els[index]?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

// Completed block HTML keyed by exact source and rendering context.
// Operation-local staging prevents cancelled work from entering this cache.
// Component-level and non-reactive: it lives for the component's lifetime and is
// rebuilt on remount — matching the "streaming only" scope (no cross-mount cache).
const renderCache = new Map()

// Render mermaid diagrams found inside a (possibly detached) root node. Replaces
// each <pre><code class="language-mermaid"> with a <div class="mermaid-diagram">
// holding the SVG string returned by mermaid.render. Works on a detached node:
// mermaid renders into its own offscreen sandbox and returns a string, so the SVG
// is inlined into the block HTML before it ever reaches the live DOM (no flash).
// Returns true if every mermaid diagram rendered (or there were none), false if
// any failed — the caller uses this to avoid caching a failed render.
async function renderMermaidIn(root, theme, isCurrent) {
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    const mermaidBlocks = root.querySelectorAll('code.language-mermaid')
    if (mermaidBlocks.length === 0) return true

    const mermaid = await getMermaid()
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    let ok = true

    for (const block of mermaidBlocks) {
        if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
        const pre = block.closest('pre')
        if (!pre) continue

        const source = applyMermaidTheme(block.textContent, theme)
        const id = `twicc-mermaid-${Math.random().toString(36).slice(2, 11)}`

        try {
            const { svg } = await mermaid.render(id, source)
            if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
            const wrapper = document.createElement('div')
            wrapper.className = 'mermaid-diagram'
            wrapper.innerHTML = svg
            pre.replaceWith(wrapper)
        } catch {
            if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
            // If mermaid fails (e.g. an incomplete block mid-stream), leave the
            // code block as-is (it will show as plain code).
            pre.classList.add('mermaid-error')
            ok = false
        }
    }
    return ok
}

// Add data-language attribute to code blocks (inside the given root) for the label.
function addLanguageLabelsIn(root) {
    for (const pre of root.querySelectorAll('pre.shiki')) {
        const code = pre.querySelector('code[class*="language-"]')
        if (!code) continue
        const lang = code.className.match(/language-(\S+)/)?.[1]
        if (lang) pre.dataset.language = lang
    }
}

// Annotate file-path links (inside the given root) so handleLinkClick can route
// them to the Files tab. Skips external (http/mailto/...), anchor-only, and Vue
// Router routes.
function annotateFileLinksIn(root) {
    if (!fileLinks) return

    for (const a of root.querySelectorAll('a')) {
        if (a.getAttribute('target') === '_blank') continue
        const href = a.getAttribute('href')
        if (!href) continue
        if (/^[a-z][a-z0-9+.-]*:/i.test(href)) continue
        if (href.startsWith('#')) continue

        const result = fileLinks.classifyHref(href)
        if (result.kind === 'file' || result.kind === 'artifact') {
            a.setAttribute('data-file-candidates', JSON.stringify(result.candidates))
            if (result.kind === 'artifact') a.setAttribute('data-artifact-file', 'true')
            if (result.lineNum != null) a.setAttribute('data-file-line', String(result.lineNum))
        } else if (result.kind === 'file-broken') {
            a.setAttribute('data-file-broken', 'true')
            a.removeAttribute('href')
        }
    }
}

// Rewrite <img src> through the injected share-mode hook. A null return means
// "not shared" → drop the src so the browser shows the alt text rather than a
// broken cross-origin request.
function rewriteContentMediaUrlsIn(root) {
    if (!rewriteContentMediaUrl) return
    for (const img of root.querySelectorAll('img')) {
        const src = img.getAttribute('src')
        if (!src) continue
        const next = rewriteContentMediaUrl(src)
        if (next == null) { img.removeAttribute('src'); img.setAttribute('data-media-unavailable', 'true') }
        else if (next !== src) img.setAttribute('src', next)
    }
}

// --- Per-block tools --------------------------------------------------------
//
// Some rendered blocks (code blocks, blockquotes) get a small hover toolbar,
// injected into the block's HTML during post-processing (same mechanism as the
// mermaid replacement above, so it lands in the cached string and survives Vue's
// v-html diffing). The buttons carry no listener of their own: clicks are caught
// by the container's existing delegation, next to the link/media handling, and
// routed by handleBlockToolsAction to the tools that own the button.
//
// One toolbar for every kind of block: same markup (`.block-tools-bar` holding
// `.block-tools-btn` buttons), same styles, same delegation — only the buttons
// and their actions differ.
//
// Part of the rendering engine, not an opt-in: wherever markdown is rendered —
// conversation, Plan tab, file preview, changelog, share pages — a code block
// is worth copying, and a markdown block is worth reading rendered.

// .floating-over-text (styles/transcript-tokens.css) is unconditional: the bar
// usually sits on the language-label row, which is empty on its right, but a
// fence with no language has no such row — and neither does the rendered view of
// a markdown block, nor a blockquote. In all of them, the buttons land on the
// first line of the content.
function blockToolsButton(action, icon, label) {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'block-tools-btn floating-over-text'
    button.dataset.blockAction = action
    button.title = label
    button.setAttribute('aria-label', label)
    const glyph = document.createElement('wa-icon')
    glyph.setAttribute('name', icon)
    button.append(glyph)
    return button.outerHTML
}

// The toolbar element for one block, ready to be placed by the caller. Falsy
// entries are dropped, so a conditional button can be passed inline.
function blockToolsBar(...buttons) {
    const bar = document.createElement('div')
    bar.className = 'block-tools-bar'
    bar.innerHTML = buttons.filter(Boolean).join('')
    return bar
}

// Route a toolbar click to the tools that own the button: its nearest ancestor
// is either a code block's wrapper or the blockquote itself (a code block inside
// a quote resolves to the wrapper, which is the closer of the two).
function handleBlockToolsAction(button) {
    const owner = button.closest('.code-tools, blockquote')
    if (!owner) return
    if (owner.classList.contains('code-tools')) handleCodeToolsAction(button)
    else handleQuoteToolsAction(button, owner)
}

// --- Per-code-block tools ---------------------------------------------------

// Fence languages whose blocks also get the "show rendered" toggle.
const MARKDOWN_LANGS = new Set(['markdown', 'md'])

// UI state per code block: `{ wrap?: boolean, rendered?: boolean }`, keyed by a
// hash of the block's code. Content-keyed rather than positional, because the
// block a user toggled keeps its identity as the message grows around it — and
// the whole toolbar is recreated whenever v-html replaces the block (the
// streaming one does, every frame). Two identical code blocks in one message
// share an entry: they are indistinguishable by content, and the only cost is a
// toggle applying to both. Non-reactive: the DOM it drives lives outside Vue.
const codeToolsState = new Map()

// Wrap every code block (inside the given root) in a `.code-tools` container
// holding its toolbar. Runs after addLanguageLabelsIn, so `data-language` is
// already set and the markdown-only button can be decided here.
function addCodeToolsIn(root) {
    for (const pre of root.querySelectorAll('pre')) {
        // Already wrapped — happens when a nested render re-processes a subtree.
        if (pre.parentElement?.classList.contains('code-tools')) continue
        const code = pre.textContent ?? ''
        if (!code.trim()) continue

        const wrapper = document.createElement('div')
        wrapper.className = 'code-tools'
        wrapper.dataset.codeKey = hashString(code)

        const bar = blockToolsBar(
            MARKDOWN_LANGS.has(pre.dataset.language ?? '')
                ? blockToolsButton('view', 'eye', t('markdown.tools.showRendered'))
                : '',
            blockToolsButton('wrap', 'text-width', t('markdown.tools.wrap')),
            blockToolsButton('copy', 'copy', t('markdown.tools.copyCode')),
        )

        pre.replaceWith(wrapper)
        wrapper.append(bar, pre)
        // Wrapped by default; a remembered toggle re-applies over this later.
        applyCodeWrap(wrapper, true)
    }
}

function codeToolsParts(wrapper) {
    return {
        pre: wrapper.querySelector(':scope > pre'),
        wrapBtn: wrapper.querySelector(':scope > .block-tools-bar > [data-block-action="wrap"]'),
        viewBtn: wrapper.querySelector(':scope > .block-tools-bar > [data-block-action="view"]'),
        view: wrapper.querySelector(':scope > .code-tools-rendered'),
    }
}

// Force line wrapping on or off for one block. Written as an inline style rather
// than a class because the ambient rules differ per consumer (user messages wrap
// their code blocks by default — see TextContent.vue), and an explicit toggle
// must win over any of them in both directions. `code` is set alongside `pre`
// for the same reason: an ambient rule targeting it would otherwise beat
// inheritance when we switch wrapping off.
function applyCodeWrap(wrapper, wrapped) {
    const { pre, wrapBtn } = codeToolsParts(wrapper)
    if (!pre) return
    for (const el of [pre, ...pre.querySelectorAll('code')]) {
        el.style.whiteSpace = wrapped ? 'pre-wrap' : 'pre'
        el.style.overflowWrap = wrapped ? 'break-word' : ''
    }
    wrapBtn?.classList.toggle('is-active', wrapped)
}

// Render a nested markdown document (the content of a ```markdown block) with
// the exact pipeline used for the outer content, tools included: a markdown
// block inside a markdown block stays explorable all the way down.
async function renderNestedMarkdown(source, theme, isCurrent) {
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    const renderedHtml = await renderBlockToHtml(source, {})
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    const tmp = document.createElement('div')
    tmp.innerHTML = renderedHtml
    if (await postProcessIn(tmp, theme, source, isCurrent) === MARKDOWN_RENDER_CANCELLED) return MARKDOWN_RENDER_CANCELLED
    return tmp.innerHTML
}

// Show or hide the rendered view of a ```markdown block. The rendered HTML is
// built once per wrapper and then kept in the DOM, so flipping back and forth
// costs nothing. Returns false when the state could not be applied — the caller
// then leaves (or drops) the remembered toggle rather than lying about it.
async function applyCodeRendered(wrapper, rendered, isCurrent) {
    if (!isCurrent()) return false
    const { pre, viewBtn } = codeToolsParts(wrapper)
    if (!pre || !viewBtn) return false

    if (rendered && !codeToolsParts(wrapper).view) {
        let html
        try {
            html = await renderNestedMarkdown(pre.textContent ?? '', mermaidTheme(), isCurrent)
        } catch {
            if (!isCurrent()) return false
            // Keep the raw block shown rather than swapping in an empty frame.
            toast.error(t('markdown.tools.renderFailed'), { duration: 3000 })
            return false
        }
        // The block may have been replaced (streaming) while the nested render
        // was in flight, or another call may have won the race to build the view.
        if (!isCurrent() || html === MARKDOWN_RENDER_CANCELLED) return false
        if (!codeToolsParts(wrapper).view) {
            const view = document.createElement('div')
            view.className = 'code-tools-rendered'
            view.innerHTML = html
            refreshGeneratedSummariesIn(view)
            wrapper.append(view)
        }
    }

    if (!isCurrent()) return false
    wrapper.classList.toggle('is-rendered', rendered)
    viewBtn.querySelector('wa-icon')?.setAttribute('name', rendered ? 'code' : 'eye')
    const label = t(rendered ? 'markdown.tools.showRaw' : 'markdown.tools.showRendered')
    viewBtn.setAttribute('title', label)
    viewBtn.setAttribute('aria-label', label)
    return true
}

async function handleCodeToolsAction(button) {
    const wrapper = button.closest('.code-tools')
    if (!wrapper) return
    const { pre } = codeToolsParts(wrapper)
    if (!pre) return

    const isCurrent = toolOwnership(wrapper)
    if (!isCurrent()) return
    const key = wrapper.dataset.codeKey
    const state = codeToolsState.get(key) ?? {}

    switch (button.dataset.blockAction) {
        case 'copy':
            await copyText(pre.textContent ?? '', 'code')
            break
        case 'wrap': {
            // Read the effective value rather than our own state: with no
            // explicit toggle yet, the ambient stylesheet decides, and the first
            // click must flip what the user actually sees.
            const wrapped = getComputedStyle(pre).whiteSpace !== 'pre'
            codeToolsState.set(key, { ...state, wrap: !wrapped })
            applyCodeWrap(wrapper, !wrapped)
            break
        }
        case 'view': {
            const next = !wrapper.classList.contains('is-rendered')
            if (await applyCodeRendered(wrapper, next, isCurrent) && isCurrent()) {
                codeToolsState.set(key, { ...state, rendered: next })
            }
            break
        }
    }
}

// Re-apply the remembered toggles to the freshly rendered DOM. Only the block
// that changed was replaced, so this is a no-op for every other wrapper.
async function restoreCodeToolsState(isCurrent) {
    if (!isCurrent()) return
    const root = container.value
    if (!root) return
    for (const wrapper of root.querySelectorAll('.code-tools[data-code-key]')) {
        const ownsWrapper = toolOwnership(wrapper)
        const ownsRestoration = () => isCurrent() && ownsWrapper()
        if (!ownsRestoration()) return
        const state = codeToolsState.get(wrapper.dataset.codeKey)
        if (!state) continue
        if (state.wrap !== undefined) applyCodeWrap(wrapper, state.wrap)
        // A block whose nested render fails forgets the toggle, so the failure
        // is reported once instead of on every subsequent render.
        if (state.rendered && !await applyCodeRendered(wrapper, true, ownsRestoration) && ownsRestoration()) {
            codeToolsState.delete(wrapper.dataset.codeKey)
        }
    }
}

// --- Per-blockquote tools ---------------------------------------------------
//
// The same toolbar, with a single Copy button. What it copies is the quote's own
// markdown source with the `>` markers removed — the analogue of copying a code
// block without its fence, so emphasis, links and lists survive the round trip.
//
// The sources come from the block's raw markdown (extractBlockquoteSources) and
// are paired with the rendered <blockquote> elements positionally; the pairing is
// resolved at render time and the result carried by the quote itself, since the
// raw markdown is out of reach by the time a button is clicked.
//
// No wrapper element, unlike the code blocks: a quote never scrolls, so the bar
// anchors on the quote itself and the surrounding DOM stays untouched.
function addQuoteToolsIn(root, src) {
    const quotes = root.querySelectorAll('blockquote')
    if (!quotes.length) return

    // Both lists are in document order, so they align one to one — unless
    // something upstream (sanitizing, a future plugin) dropped a quote. Then no
    // source can be trusted, and every quote falls back to its rendered text.
    const sources = extractBlockquoteSources(src ?? '')
    const aligned = sources.length === quotes.length

    quotes.forEach((quote, index) => {
        // Already equipped — happens when a nested render re-processes a subtree.
        if (quote.querySelector(':scope > .block-tools-bar')) return
        const source = aligned ? sources[index] : ''
        if (!source.trim() && !(quote.textContent ?? '').trim()) return
        if (source) quote.dataset.quoteSource = source
        // The bar takes the first-child slot: its new next sibling gets the margin
        // reset of a quote's first child (`.quote-first-block`, styles below).
        quote.firstElementChild?.classList.add('quote-first-block')
        quote.prepend(blockToolsBar(blockToolsButton('copy', 'copy', t('markdown.tools.copyQuote'))))
    })
}

function handleQuoteToolsAction(button, quote) {
    if (button.dataset.blockAction !== 'copy') return
    copyText(quote.dataset.quoteSource ?? (quote.textContent ?? '').trim(), 'quote')
}

// Change only generated summaries. User summaries and embedded frames keep their nodes.
function refreshGeneratedSummariesIn(root) {
    let changed = false
    for (const summary of root?.querySelectorAll('[data-default-summary]') ?? []) {
        const label = t('session.markdown.details')
        if (summary.textContent === label) continue
        summary.textContent = label
        changed = true
    }
    return changed
}

// Everything that turns freshly parsed markdown HTML into its final shape. Runs
// on a DETACHED node, so the result is complete before it reaches the DOM — no
// flash, even on first paint. `src` is the raw markdown `root` was rendered
// from, which the quote tools need to recover each quote's own source. Returns
// false if a mermaid diagram failed, which makes the result unfit for caching.
async function postProcessIn(root, theme, src, isCurrent) {
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    const mermaidOk = await renderMermaidIn(root, theme, isCurrent)
    if (!isCurrent() || mermaidOk === MARKDOWN_RENDER_CANCELLED) return MARKDOWN_RENDER_CANCELLED
    addLanguageLabelsIn(root)
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    annotateFileLinksIn(root)
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    if (rewriteContentMediaUrl) rewriteContentMediaUrlsIn(root)
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    addCodeToolsIn(root)
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    addQuoteToolsIn(root, src)
    refreshGeneratedSummariesIn(root)
    return mermaidOk
}

// Render one block to its final HTML, memoized by source (plus the active theme
// for mermaid blocks).
async function renderOneBlock(src, env, theme, slashTag, referenceContext, cacheEntries, isCurrent) {
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    const key = markdownBlockCacheKey({ source: src, referenceContext, theme, slashTag })
    const cached = cacheEntries.get(key) ?? renderCache.get(key)
    if (cached !== undefined) {
        cacheEntries.set(key, cached)
        return cached
    }
    const renderedHtml = await renderBlockToHtml(src, slashTag ? { ...env, tagLeadingSlashCommand: true } : env)
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    const tmp = document.createElement('div')
    tmp.innerHTML = renderedHtml
    const mermaidOk = await postProcessIn(tmp, theme, src, isCurrent)
    if (!isCurrent() || mermaidOk === MARKDOWN_RENDER_CANCELLED) return MARKDOWN_RENDER_CANCELLED
    const html = tmp.innerHTML
    if (mermaidOk) cacheEntries.set(key, html)
    return html
}

// Mermaid's native theme matching the app's current color scheme (see
// mermaidThemeFor). Captured once per render() so the theme used to render and the theme folded into the cache key
// can never diverge mid-render.
function mermaidTheme() {
    return mermaidThemeFor(settingsStore._effectiveColorScheme)
}

// The cached HTML holds each `<details>` as its source wrote it. What the user
// toggled is imposed on the way out, on a detached node, so a re-render (every
// streaming frame, or the streaming block turning into the final message)
// comes back with the same blocks open and closed, and without a replayed
// open/close animation. Kept out of the cache: the state changes, the source does not.
function withRememberedDetails(html, scope) {
    const tmp = document.createElement('div')
    tmp.innerHTML = html
    const detailsChanged = applyRememberedDetailsIn(tmp, scope)
    const summariesChanged = refreshGeneratedSummariesIn(tmp)
    return detailsChanged || summariesChanged ? tmp.innerHTML : html
}

// wa-show / wa-hide bubble up from every wa-details below, including those of
// nested content: only the toggle of a markdown `<details>` itself counts.
function handleDetailsToggle(event) {
    const details = event.target
    if (!details.matches?.('wa-details.md-details')) return
    const block = details.closest('.markdown-block')
    if (!block) return
    rememberDetailsToggle(block, details, event.type === 'wa-show')
}

async function renderDocument(input, { isCurrent }) {
    if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
    const { blocks: raw, env } = splitMarkdownBlocks(input.source, { inlineArtifacts: !!input.inlineContext, ...input.inlineContext })
    const referenceContext = markdownReferenceContextKey(env.references)
    const cacheEntries = new Map()
    const occurrences = new Map()
    const result = []
    for (const [i, block] of raw.entries()) {
        if (!isCurrent()) return MARKDOWN_RENDER_CANCELLED
        if (block.type === 'inline-artifact') {
            const span = block.span
            const context = input.inlineContext
            const key = JSON.stringify([context.sessionId, context.lineNum, span.textBlockIndex, span.tag_offset])
            result.push({ type: 'inline-artifact', key, span, inlineContext: context })
            continue
        }
        const html = await renderOneBlock(block.src, env, input.theme, input.slashTag && i === 0,
            referenceContext, cacheEntries, isCurrent)
        if (!isCurrent() || html === MARKDOWN_RENDER_CANCELLED) return MARKDOWN_RENDER_CANCELLED
        const n = occurrences.get(block.hash) ?? 0
        occurrences.set(block.hash, n + 1)
        // Nothing below runs for a block without a `<details>`.
        if (html.includes('md-details')) {
            const scope = detailsScope(raw, i)
            result.push({ key: `${block.hash}:${n}`, html: withRememberedDetails(html, scope), scope })
        } else {
            result.push({ key: `${block.hash}:${n}`, html })
        }
    }
    return { blocks: result, cacheEntries }
}

const coordinator = createMarkdownRenderCoordinator({
    render: renderDocument,
    commit(result, input, { isCurrent }) {
        if (!isCurrent()) return
        renderCache.clear()
        for (const [key, html] of result.cacheEntries) renderCache.set(key, html)
        blocks.value = result.blocks
        if (codeToolsState.size > 0) {
            nextTick(() => {
                if (isCurrent()) void restoreCodeToolsState(isCurrent)
            })
        }
        if (isCurrent()) emit('rendered')
        if (result.blocks.length > 0) releaseInitialHeight()
    },
    onState: state => { rendering.value = state.rendering },
    onError: error => {
        const handler = componentInstance?.appContext.config.errorHandler
        if (typeof handler === 'function') handler(error, componentInstance.proxy, 'Markdown document render')
        else console.error(error)
    },
})
watch([() => props.source, mermaidTheme, () => props.tagSlashCommand, inlineContextKey], ([source, theme, slashTag, inlineContextKey]) => {
    toolRevision++
    coordinator.request({ source, theme, slashTag, inlineContext: inlineRenderingContext.value, inlineContextKey })
}, { immediate: true, flush: 'sync' })
watch(eligible, value => {
    if (!value) toolRevision++
    coordinator.setEligible(value)
}, { immediate: true, flush: 'sync' })
onScopeDispose(() => {
    releaseInitialHeight()
    disposed = true
    toolRevision++
    coordinator.dispose()
})

// Update generated controls without replacing rendered content or iframe nodes.
watch([locale, blocks], async () => {
    await nextTick()
    refreshGeneratedSummariesIn(container.value)
    for (const button of container.value?.querySelectorAll('[data-block-action]') ?? []) {
        const action = button.dataset.blockAction
        const wrapper = button.closest('.code-tools, blockquote')
        const key = action === 'view'
            ? (wrapper?.classList.contains('is-rendered') ? 'showRaw' : 'showRendered')
            : action === 'wrap' ? 'wrap'
                : wrapper?.matches('blockquote') ? 'copyQuote' : 'copyCode'
        const label = t(`markdown.tools.${key}`)
        button.title = label
        button.setAttribute('aria-label', label)
    }
}, { flush: 'post' })

const showRaw = ref(false)

// The original text hides while its message shows the summary, except in the instance rendering the summary.
const summaryHidden = computed(() => !!props.summaryContext?.hidden && !props.summaryActive)
const summaryButtonTitle = computed(() => props.summaryContext?.toggleTitle ?? '')
const showSummaryButton = computed(() => !!props.summaryContext?.available
    && (props.summaryContext.hasSummary || props.source.length >= SUMMARY_MIN_CHARS))

const toolbar = ref(null)
const toolbarToggle = ref(null)
const { opened: toolbarOpen, toggle: toggleToolbar, close: closeToolbar } = useDisclosureToolbar(toolbar, toolbarToggle)
// Provided by SessionItem: false when the toolbar is hidden (debug display mode).
const toolbarEnabled = inject('markdownToolbarEnabled', ref(true))
watch([() => props.showToolbar, toolbarEnabled], ([shown, enabled]) => {
    if (!shown || !enabled) closeToolbar()
})

function toggleRaw() {
    showRaw.value = !showRaw.value
}

// Copy `text`, then report the outcome. `navigator.clipboard` only exists in a
// secure context, and TwiCC is regularly reached over plain HTTP on a LAN, so a
// hidden textarea + execCommand carries the fallback (same recipe as the
// access-blocked screen in main.js).
async function copyText(text, label) {
    let ok = false
    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text)
            ok = true
        } else {
            const textarea = document.createElement('textarea')
            textarea.value = text
            textarea.style.position = 'fixed'
            textarea.style.opacity = '0'
            document.body.appendChild(textarea)
            textarea.select()
            ok = document.execCommand('copy')
            textarea.remove()
        }
    } catch {
        ok = false
    }
    if (ok) toast.success(t(label === 'path' ? 'files.clipboard.pathCopied' : `markdown.tools.copy.${label}.success`), { duration: 2000 })
    else toast.error(t(label === 'path' ? 'files.clipboard.pathFailed' : `markdown.tools.copy.${label}.failed`), { duration: 3000 })
}

function copySource() {
    copyText(props.source, 'markdown')
}

const linkMenu = ref(null)
let linkPress = null
let pressedLink = null

function cancelLinkPress(event) {
    if (!linkPress || (event && event.pointerId !== linkPress.id)) return
    clearTimeout(linkPress.timer)
    linkPress = null
}

onScopeDispose(cancelLinkPress)

function markdownAnchor(target) {
    const anchor = target.closest?.('a[href]')
    return anchor instanceof HTMLAnchorElement
        && anchor.closest('.markdown-body') === container.value && anchor.closest('.markdown-block') ? anchor : null
}

function linkMenuTarget(anchor) {
    const href = anchor.getAttribute('href')
    if (!href) return null
    const destination = anchor.dataset.markdownDestination ?? href
    if (anchor.hasAttribute('data-file-candidates')) {
        const kind = anchor.hasAttribute('data-artifact-file') ? 'artifact' : 'file'
        return { kind, destination, anchor, canDownload: Boolean(fileLinks?.downloadFile) }
    }

    if (anchor.protocol !== 'https:' && anchor.protocol !== 'http:') return null
    const url = new URL(anchor.href)
    const route = url.pathname + url.search + url.hash
    const relative = !/^(?:[a-z][a-z0-9+.-]*:|\/\/)/i.test(href)
    const internal = router && url.origin === window.location.origin && (relative || isSpaRoute(route, router))
    return { kind: internal ? 'internal' : 'web', destination, href, url: url.href, route }
}

function showLinkMenu(target, x, y) {
    linkMenu.value = {
        ...target, x, y,
        canShare: target.kind === 'web' && (getAndroidAppClient().supports('shareLink') || typeof navigator.share === 'function'),
    }
}

function startLinkPress(event) {
    if (!isAndroidApp.value) return
    if (!event.isPrimary) {
        cancelLinkPress()
        return
    }
    pressedLink = null
    if (event.pointerType !== 'touch' || event.button !== 0) return

    const anchor = markdownAnchor(event.target)
    const target = anchor && linkMenuTarget(anchor)
    if (!target) return
    cancelLinkPress()
    const { pointerId: id, clientX: x, clientY: y } = event
    function open() {
        cancelLinkPress()
        if (!container.value?.contains(anchor)) return
        pressedLink = anchor
        showLinkMenu(target, x, y)
    }
    linkPress = { id, x, y, timer: setTimeout(open, 500), anchor, open }
}

function moveLinkPress(event) {
    if (!linkPress || event.pointerId !== linkPress.id) return
    if (Math.hypot(event.clientX - linkPress.x, event.clientY - linkPress.y) > 10) cancelLinkPress()
}

function handleLinkContextMenu(event) {
    if (!isAndroidApp.value) return
    const anchor = markdownAnchor(event.target)
    if (!anchor) return
    if (anchor === linkPress?.anchor) {
        event.preventDefault()
        linkPress.open()
    } else if (anchor === pressedLink) {
        event.preventDefault()
    } else if (event.button === 2) {
        const target = linkMenuTarget(anchor)
        if (!target) return
        event.preventDefault()
        showLinkMenu(target, event.clientX, event.clientY)
    }
}

function suppressLinkPressClick(event) {
    if (!pressedLink || event.detail === 0 || markdownAnchor(event.target) !== pressedLink) return
    pressedLink = null
    event.preventDefault()
    event.stopPropagation()
}

async function selectLinkMenuAction(action) {
    const menu = linkMenu.value
    if (!menu) return
    switch (action) {
        case 'open-web':
            window.open(menu.url, '_blank', 'noopener,noreferrer')
            break
        case 'open-internal':
            if (menu.href.startsWith('#')) window.location.hash = menu.href
            else navigateMarkdownLink(menu.route)
            break
        case 'open-file':
            openMarkdownFile(menu.anchor, { preferPlanTab: false })
            break
        case 'download-file':
            fileLinks?.downloadFile?.(markdownFileCandidates(menu.anchor))
            break
        case 'copy-link':
            copyText(menu.url, 'link')
            break
        case 'copy-path':
            copyText(parseLineSuffix(menu.destination).path, 'path')
            break
        case 'share-link':
            try {
                const client = getAndroidAppClient()
                if (client.supports('shareLink')) await client.request('link.share', { url: menu.url })
                else await navigator.share({ url: menu.url })
            } catch (error) {
                if (error?.name !== 'AbortError') toast.error(t('markdown.linkMenu.shareFailed'))
            }
            break
    }
}

// Selector for media that should open in MediaPreviewDialog when clicked:
// any <img> rendered from markdown, plus the SVG produced by Mermaid (which
// lives inside .mermaid-diagram). Restricting SVGs to .mermaid-diagram avoids
// hijacking unrelated inline SVGs (e.g. shiki / icon SVGs) that might be
// injected by future plugins.
const MEDIA_SELECTOR = 'img, .mermaid-diagram svg'

// Serialize an inline SVG (e.g. a Mermaid diagram) into a self-contained
// data URL the dialog's <img> can render. We use percent-encoded utf-8
// (data:image/svg+xml;charset=utf-8,...) rather than base64 because it is
// simpler, avoids encoding pitfalls with Unicode, and is universally supported.
//
// Width/height are forced from the viewBox: when an SVG is embedded in
// <img src="data:...">, percentage dimensions (Mermaid emits width="100%")
// have no containing block to resolve against and collapse to 0, making the
// image render as a 0×0 sliver. Explicit pixel dimensions give the <img>
// an intrinsic size the dialog can measure for its fit-content panel.
function svgToDataUrl(svg) {
    const clone = svg.cloneNode(true)
    if (!clone.getAttribute('xmlns')) {
        clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
    }
    const vb = clone.getAttribute('viewBox')
    if (vb) {
        const parts = vb.trim().split(/[\s,]+/).map(Number)
        if (parts.length === 4 && parts.every(Number.isFinite)) {
            const [, , w, h] = parts
            if (w > 0) clone.setAttribute('width', String(w))
            if (h > 0) clone.setAttribute('height', String(h))
        }
    }
    const xml = new XMLSerializer().serializeToString(clone)
    return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(xml)}`
}

// Build a MediaItem for an <img>. Walks up to a wrapping <a> (if any) to
// preserve the link as an item-level attribute so the dialog can offer
// "Open link". Skips file-link annotations (data-file-candidates /
// data-file-broken) since those aren't real URLs the user can open.
function buildImgItem(img) {
    if (!img.src) return null
    const anchor = img.closest('a')
    let link = null
    if (anchor
        && !anchor.hasAttribute('data-file-candidates')
        && !anchor.hasAttribute('data-file-broken')) {
        link = anchor.getAttribute('href') || null
    }
    return {
        type: 'image',
        src: img.src,
        name: img.getAttribute('alt') || '',
        nameKey: img.getAttribute('alt') ? null : 'markdown.media.image',
        link,
    }
}

function buildSvgItem(svg) {
    const src = svgToDataUrl(svg)
    if (!src) return null
    return {
        type: 'image',
        src,
        nameKey: 'markdown.media.mermaid',
        link: null,
    }
}

// Scan the rendered markdown for every media element (in DOM order) and
// build the items list passed to the preview dialog. Also locates the index
// of the clicked element within the filtered list so navigation lands on it.
function buildMediaItems(root, clickedEl) {
    const nodes = Array.from(root.querySelectorAll(MEDIA_SELECTOR))
    const items = []
    let clickedIndex = 0
    for (const node of nodes) {
        const item = node.tagName === 'IMG' ? buildImgItem(node) : buildSvgItem(node)
        if (!item) continue
        if (node === clickedEl) clickedIndex = items.length
        items.push(item)
    }
    return { items, clickedIndex }
}

function markdownFileCandidates(anchor) {
    try {
        return JSON.parse(anchor.getAttribute('data-file-candidates'))
    } catch {
        return null
    }
}

function openMarkdownFile(anchor, options) {
    const lineAttr = anchor.getAttribute('data-file-line')
    const lineNum = lineAttr ? parseInt(lineAttr, 10) : null
    const candidates = markdownFileCandidates(anchor)
    if (candidates?.length) fileLinks?.openFile?.(candidates, { lineNum, ...options })
}

function navigateMarkdownLink(href) {
    if (router) {
        // Keep the user's frame when the destination is a session route.
        const sessionLocation = href.startsWith('/')
            ? sessionLinkLocation(router.resolve(href), router.currentRoute.value)
            : null
        router.push(sessionLocation || href)
    } else if (/^https?:/i.test(href)) {
        // A relative SPA route has no meaning in the router-less share bundle.
        window.open(href, '_blank', 'noopener,noreferrer')
    }
}

// Route clicks on the rendered content:
//   - data-block-action   → per-block toolbar (code: copy / wrap / render,
//                            blockquote: copy)
//   - <img> or Mermaid SVG → open MediaPreviewDialog (wins over link nav,
//                            but the wrapping <a href>'s URL is preserved
//                            as an "Open link" affordance inside the dialog)
//   - data-file-candidates → open in Files tab via injected openFile
//   - data-file-broken     → swallow the click (link is rendered as plain text)
//   - external / mailto    → leave the browser to handle (target=_blank or default)
//   - anchor-only (#…)     → leave the browser to scroll
//   - a session route      → SPA navigation that keeps the current frame
//   - everything else      → SPA navigation via router.push
function handleLinkClick(event) {
    // Per-block toolbar (code block, blockquote): checked first, since its
    // buttons sit inside the rendered content and must never reach the link or
    // media handling below.
    const toolsButton = event.target.closest('[data-block-action]')
    if (toolsButton && container.value?.contains(toolsButton)) {
        event.preventDefault()
        event.stopPropagation()
        handleBlockToolsAction(toolsButton)
        return
    }

    // Image / Mermaid SVG: open the preview dialog and short-circuit. The
    // check runs first so an image wrapped in <a> still opens the dialog
    // (the link remains reachable via the dialog's "Open link" button).
    const media = event.target.closest(MEDIA_SELECTOR)
    if (media && container.value && container.value.contains(media)) {
        event.preventDefault()
        event.stopPropagation()
        const { items, clickedIndex } = buildMediaItems(container.value, media)
        if (items.length > 0) {
            openMediaPreview(items, clickedIndex)
        }
        return
    }

    const anchor = event.target.closest('a')
    if (!anchor) return

    if (anchor.getAttribute('data-file-broken') === 'true') {
        event.preventDefault()
        return
    }

    if (anchor.hasAttribute('data-file-candidates')) {
        event.preventDefault()
        openMarkdownFile(anchor)
        return
    }

    if (anchor.getAttribute('target') === '_blank') return

    const href = anchor.getAttribute('href')
    if (!href) return

    // Skip non-http(s) protocols (mailto:, tel:, etc.)
    if (/^[a-z][a-z0-9+.-]*:/i.test(href) && !/^https?:/i.test(href)) return

    // Let the browser scroll for in-page anchors
    if (href.startsWith('#')) return

    // Let the browser handle modifier clicks (open in new tab)
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || event.button !== 0) return

    event.preventDefault()
    navigateMarkdownLink(href)
}
</script>

<template>
    <div class="markdown-content-wrapper" :class="{ 'message-summary-hidden': summaryHidden }">
        <wa-details v-if="showTocDetails" class="markdown-toc" :summary="$t('markdown.toc.title')">
            <ul class="markdown-toc-list">
                <li
                    v-for="(h, i) in headings"
                    :key="i"
                    :style="{ paddingInlineStart: `${(h.level - tocMinLevel) * 1}rem` }"
                >
                    <button type="button" class="markdown-toc-link" @click="scrollToHeading(i)">
                        {{ h.text || $t('markdown.toc.untitled') }}
                    </button>
                </li>
            </ul>
        </wa-details>
        <div v-if="showToolbar" ref="toolbar" class="markdown-toolbar" :data-open="toolbarOpen">
            <wa-button-group orientation="vertical" :label="$t('markdown.tools.label')">
                <wa-button
                    ref="toolbarToggle"
                    class="markdown-toolbar-toggle"
                    size="small"
                    :variant="toolbarOpen ? 'brand' : 'neutral'"
                    appearance="filled"
                    :title="$t(toolbarOpen ? 'markdown.tools.hideActions' : 'markdown.tools.showActions')"
                    :aria-label="$t(toolbarOpen ? 'markdown.tools.hideActions' : 'markdown.tools.showActions')"
                    :aria-expanded="toolbarOpen"
                    @click="toggleToolbar"
                >
                    <wa-icon name="screwdriver-wrench"></wa-icon>
                </wa-button>
                <wa-button
                    size="small"
                    :variant="showRaw ? 'neutral' : 'brand'"
                    appearance="filled"
                    :title="$t(showRaw ? 'markdown.tools.showRendered' : 'markdown.tools.showRaw')"
                    @click="toggleRaw"
                >
                    <wa-icon :name="showRaw ? 'code' : 'eye'"></wa-icon>
                </wa-button>
                <wa-button
                    size="small"
                    variant="neutral"
                    appearance="filled"
                    :title="$t('markdown.tools.copyRaw')"
                    @click="copySource"
                >
                    <wa-icon name="copy"></wa-icon>
                </wa-button>
                <TextToSpeechButton
                    v-if="speakable"
                    :text="source"
                    :native-speech-request="summaryActive ? summaryContext.nativeSpeechRequest : null"
                    :summary-ref="summaryActive ? summaryContext.playbackReference : null"
                    :summary-identity="summaryActive ? summaryContext.identity : null"
                    @summary-changed="summaryActive && summaryContext.refreshSaved($event)"
                />
                <wa-button
                    v-if="showSummaryButton"
                    size="small"
                    :variant="summaryActive ? 'brand' : 'neutral'"
                    appearance="filled"
                    :disabled="!summaryActive && !summaryContext.canSummarize"
                    :title="summaryButtonTitle"
                    :aria-label="summaryButtonTitle"
                    :aria-pressed="summaryActive"
                    @click="summaryActive ? summaryContext.showOriginal() : summaryContext.summarize()"
                >
                    <wa-icon :src="SUMMARY_ICON_SRC"></wa-icon>
                </wa-button>
            </wa-button-group>
        </div>
        <pre v-if="showRaw && !summaryHidden" class="markdown-raw">{{ source }}</pre>
        <div
            v-show="!showRaw || summaryHidden"
            ref="container"
            class="markdown-body"
            :class="{ 'android-link-menu': isAndroidApp }"
            v-highlight="highlightTerms"
            @pointerdown.passive="startLinkPress"
            @pointermove.passive="moveLinkPress"
            @pointercancel="cancelLinkPress"
            @pointerup="cancelLinkPress"
            @contextmenu="handleLinkContextMenu"
            @click.capture="suppressLinkPressClick"
            @click="handleLinkClick"
            @wa-show="handleDetailsToggle"
            @wa-hide="handleDetailsToggle"
        >
            <template v-for="block in blocks" :key="block.key">
                <template v-if="block.type === 'inline-artifact'">
                    <div v-if="artifactPlacement(block).status === 'invalid'" class="inline-artifact-error" role="status">
                        {{ $t('artifacts.inline.invalid', { error: block.span.error }) }}
                    </div>
                    <blockquote v-else-if="artifactPlacement(block).status === 'superseded'" class="inline-artifact-replaced" role="status">
                        <p>
                            <em>{{ $t('artifacts.inline.replaced') }}</em>
                            <button
                                v-if="navigateToInlinePublication"
                                type="button"
                                class="inline-artifact-replaced-link"
                                @click="navigateToInlinePublication(artifactPlacement(block).latestLineNum, artifactPlacement(block).latestPublicationKey)"
                            >{{ $t('artifacts.inline.goToLatest') }}</button>
                        </p>
                    </blockquote>
                    <InlineArtifactBlock
                        v-else-if="artifactPlacement(block).status !== 'absent'"
                        v-bind="artifactPlacement(block)"
                    />
                </template>
                <div v-else v-show="!summaryHidden" class="markdown-block" :data-details-scope="block.scope" v-html="block.html"></div>
            </template>
        </div>
        <ContextMenu
            v-if="linkMenu"
            visible
            :x="linkMenu.x"
            :y="linkMenu.y"
            :header="linkMenu.destination"
            wrap-header
            @select="selectLinkMenuAction"
            @close="linkMenu = null"
        >
            <wa-dropdown-item v-if="linkMenu.kind === 'web'" value="open-web">
                <wa-icon slot="icon" name="arrow-up-right-from-square"></wa-icon>
                {{ $t('navigation.android.browser') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-else-if="linkMenu.kind === 'internal'" value="open-internal">
                <wa-icon slot="icon" name="arrow-up-right-from-square"></wa-icon>
                {{ $t('markdown.linkMenu.openInTwicc') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-else value="open-file">
                <wa-icon slot="icon" name="folder-open"></wa-icon>
                {{ linkMenu.kind === 'artifact' ? $t('markdown.linkMenu.openInArtifacts') : $t('markdown.linkMenu.openInFiles') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="linkMenu.canDownload" value="download-file">
                <wa-icon slot="icon" name="download"></wa-icon>
                {{ $t('files.actions.download') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="linkMenu.kind === 'file' || linkMenu.kind === 'artifact'" value="copy-path">
                <wa-icon slot="icon" name="copy"></wa-icon>
                {{ $t('files.actions.copyPath') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-else value="copy-link">
                <wa-icon slot="icon" name="copy"></wa-icon>
                {{ $t('sharing.edit.copyLink') }}
            </wa-dropdown-item>
            <wa-dropdown-item v-if="linkMenu.canShare" value="share-link">
                <wa-icon slot="icon" name="share-nodes"></wa-icon>
                {{ $t('markdown.linkMenu.share') }}
            </wa-dropdown-item>
        </ContextMenu>
    </div>
</template>

<style>

/* The tinted blocks (blockquotes, `:::` containers, `::` lines) and the quote boxes of the Peer
   inbox and the text-selection comment share styles/quote-card.css. Inlined at the top of this
   block so it keeps its place after github-markdown-css (same specificity). */
@import '../../styles/quote-card.css';

.markdown-body.android-link-menu .markdown-block a[href] {
    -webkit-touch-callout: none;
    user-select: none;
}

/* The "replaced" notice of a superseded inline artifact: a link-like button to the latest one. */
.markdown-body .inline-artifact-replaced-link {
    margin-inline-start: 0.35em;
    padding: 0;
    border: none;
    background: none;
    color: var(--wa-color-text-link);
    font: inherit;
    font-style: normal;
    text-decoration: underline;
    cursor: pointer;
}

/* -------------------------------------------------------------------
   Styles NOT covered by github-markdown-css:
   Shiki syntax highlighting extras + Mermaid diagrams.
   Dark mode handled via class data-color-scheme="dark" on <html> (set by main.js).
   NOT scoped — must penetrate v-html content.
   ------------------------------------------------------------------- */
.markdown-content-wrapper {
    position: relative;
}

/* Keep inline artifacts and an active original reading available in Summary view. */
.message-summary-hidden > .markdown-toolbar { visibility: hidden; }
.message-summary-hidden > .markdown-toolbar:has(.markdown-toolbar-speech--busy) { visibility: visible; }
.message-summary-hidden > .markdown-toolbar wa-button:not(.markdown-toolbar-speech--busy) { display: none; }

/* -- Table of contents (opt-in, preview panes) ----------------------- */
.markdown-toc {
    margin-bottom: 1rem;
    font-size: var(--wa-font-size-s);
}
.markdown-toc-list {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    /* Small gap for breathing room between entries (the row height itself stays
       tight — see the line-height note below). */
    gap: 0.45rem;
    /* Tight line-height inherited by the <li>: since each entry is a
       block-level button, the <li>'s own line-box strut (which uses this
       inherited value, not the button's) is what sets the row height. */
    line-height: 1.25;
}
.markdown-toc-link {
    display: block;
    width: 100%;
    /* A global `button` rule forces a form-control height (~43px); reset it so
       the row height follows the (tight) line-height instead. */
    height: auto;
    padding: 0;
    margin: 0;
    border: none;
    background: none;
    font: inherit;
    line-height: 1.25;
    text-align: start;
    color: var(--wa-color-brand-fill-loud);
    cursor: pointer;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.markdown-toc-link:hover {
    text-decoration: underline;
}

.markdown-body {
    background: transparent;
    /* Override github-markdown-css fixed 16px to inherit from :root */
    font-size: 1rem;
    /* Prose keeps proportional digits (the app sets tabular-nums on body). */
    font-variant-numeric: normal;
}

/* No lonely last word at the end of a paragraph. */
.markdown-body :is(p, li) {
    text-wrap: pretty;
}

/* Each top-level markdown block renders in its own keyed wrapper so Vue diffs
   blocks independently (no full re-render / Mermaid flash while streaming).
   `display: contents` removes the wrapper from the box tree, so github-markdown-css's
   direct-child rules and inter-block margin-collapsing behave as if unwrapped. */
.markdown-body > .markdown-block {
    display: contents;
}
.markdown-body > .inline-artifact-block {
    margin-block: 1lh;
}
/* Re-apply github-markdown-css's first/last-child margin reset one level deeper:
   `.markdown-body > *:first-child` now matches the (box-less) wrapper, not the
   block element inside it. */
.markdown-body > .markdown-block:first-child > :first-child {
    margin-top: 0 !important;
}
.markdown-body > .markdown-block:last-child > :last-child {
    margin-bottom: 0 !important;
}

/* -- Floating toolbar (click to reveal raw toggle + copy) ------------ */
.markdown-toolbar {
    position: absolute;
    top: 0;
    right: 0;
    padding: 0;
    background: transparent;
    border: none;
    opacity: 0;
    transform: scale(0.8);
    transform-origin: top right;
    transition: opacity 0.15s ease;
    z-index: 2;
}
.markdown-toolbar[data-open="false"] wa-button:not(.markdown-toolbar-toggle):not(.markdown-toolbar-speech--busy) {
    display: none;
}
.markdown-content-wrapper:hover .markdown-toolbar {
    opacity: 0.3;
}
/* A loading or playing speech button stays visible and opaque, toolbar closed or not.
   Same specificity as the hover rule above: it must come after it. */
.markdown-content-wrapper .markdown-toolbar:has(.markdown-toolbar-speech--busy) {
    opacity: 1;
}
.markdown-content-wrapper .markdown-toolbar[data-open="true"] {
    opacity: 1;
    z-index: 3;
}
.markdown-toolbar:hover {
    opacity: 1 !important;
}
.markdown-content-wrapper .markdown-toolbar:focus-within {
    opacity: 1;
}
.markdown-toolbar wa-button wa-icon {
    width: .6rem;
}
.markdown-toolbar wa-button wa-spinner {
    font-size: .6rem;
}

.markdown-raw {
    margin: 0;
    padding: 0;
    background: transparent;
    overflow-x: auto;
    white-space: pre-wrap;
    word-break: break-word;
    font-family: var(--wa-font-family-body);
    font-size: 1rem;
    color: var(--wa-color-text-normal);
}

/* -- Tinted blocks: blockquotes and colon blocks --------------------- */
/* One recipe for all three (`:::` containers, `::` lines, plain markdown blockquotes) and for the
   quote boxes of the Peer inbox and the text-selection comment: styles/quote-card.css, inlined
   here so it keeps its place after github-markdown-css. */
/* No box inside the box: an id or a path keeps its monospace, drops its chip
   and inherits the header's text colour (the default would be unreadable on a
   loud fill). */
.markdown-body .md-line code {
    padding: 0;
    background: none;
    color: inherit;
    font-size: 1em;
}

/* Collapsible `<details>` block (utils/markdownDetails.js): a wa-details, so the arrow and the
   motion are the app's own. Only the spacing around it is set here. */
.markdown-body .md-details {
    margin: 1em 0;
}
.markdown-body .md-details > :last-child {
    margin-bottom: 0;
}

/* Leading /command of a user message, rendered as a tag (the slash_command_tag
   rule in utils/markdown.js). A chip, because it is always one short token. */
.markdown-body .slash-command-tag {
    display: inline-block;
    padding: 0.05em 0.45em;
    border-radius: var(--wa-border-radius-s);
    background: var(--wa-color-brand-fill-quiet);
    border: 1px solid var(--wa-color-brand-border-quiet);
    color: var(--wa-color-brand-on-quiet);
    font-family: var(--wa-font-family-code);
    font-size: 0.875em;
}

/* Links and tables in the app's colours: github-markdown-css paints links GitHub blue and
   zebra-stripes the tables in two greys. The link is the theme's own link colour (the accent, a
   shade darker in light and lighter in dark); the rows are a faint accent tint over whatever
   surface the table sits on, the header a little stronger, the rules the app's divider colour.
   Same specificity as github-markdown-css, later: the user's filled bubble (SessionItem.vue)
   still wins with its own, more specific rules. */
.markdown-body a {
    color: var(--wa-color-text-link);
}
.markdown-body table th,
.markdown-body table td {
    border-color: var(--divider-color, var(--wa-color-surface-border));
    /* github-markdown-css caps the table at 100% of its container, so the browser squeezes the
       columns to fit. A minimum width per cell lets the table overflow instead, and its own
       overflow: auto scrolls it horizontally rather than leaving unreadable narrow columns. */
    min-width: 6rem;
}
.markdown-body table tr {
    background-color: transparent;
    border-top-color: var(--divider-color, var(--wa-color-surface-border));
}
.markdown-body table tr:nth-child(2n) {
    background-color: color-mix(in oklab, var(--wa-color-brand-60) 6%, transparent);
}
.markdown-body table th {
    background-color: color-mix(in oklab, var(--wa-color-brand-60) 12%, transparent);
}
.wa-dark .markdown-body table tr:nth-child(2n) {
    background-color: color-mix(in oklab, var(--wa-color-brand-60) 10%, transparent);
}
.wa-dark .markdown-body table th {
    background-color: color-mix(in oklab, var(--wa-color-brand-60) 18%, transparent);
}

/* The source stays lowercase so the raw text reads as a plain English phrase. */
.markdown-body .md-container-label::first-letter,
.markdown-body .md-line::first-letter {
    text-transform: uppercase;
}

/* -- Shiki-generated code blocks ------------------------------------- */
.markdown-body pre {
    padding: 16px;
    overflow-x: auto;
    /* Tall blocks scroll instead of pushing the message away: half the
       viewport, but never so short that a block becomes unreadable. */
    max-height: max(12rem, 50dvh);
    overflow-y: auto;
    margin-top: 1em;
}
.markdown-body .highlight pre, .markdown-body pre, .markdown-body code, .markdown-body tt {
    font-size: inherit !important;
}
.markdown-body pre.shiki[data-language]:not([data-language="text"]) {
    padding-top: 36px;
    position: relative;
}
.markdown-body pre.shiki[data-language]:not([data-language="text"])::before {
    content: attr(data-language);
    position: absolute;
    top: 8px;
    left: 16px;
    font-size: var(--wa-font-size-s);
    color: #656d76;
    text-transform: uppercase;
    font-family: var(--wa-font-sans);
}

/* -- Per-block toolbar (code blocks, blockquotes) --------------------- */
/* One look for every block that carries a toolbar: `.block-tools-bar` and
   `.block-tools-btn` are shared, only the host and its buttons differ. */
.markdown-body .block-tools-bar {
    position: absolute;
    top: 6px;
    right: 6px;
    display: flex;
    gap: 2px;
    opacity: 0;
    transition: opacity 0.15s ease;
    z-index: 2;
}
.markdown-body .code-tools:hover > .block-tools-bar,
.markdown-body blockquote:hover > .block-tools-bar,
.markdown-body .block-tools-bar:focus-within {
    opacity: 1;
}
/* No hover on touch: keep the bar visible but discreet. */
@media (pointer: coarse) {
    .markdown-body .block-tools-bar {
        opacity: 0.55;
    }
}
.markdown-body .block-tools-btn {
    /* A global `button` rule forces a form-control height (~43px); an explicit
       box is what keeps these compact. */
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 1.5rem;
    height: 1.5rem;
    padding: 0;
    border: 1px solid var(--wa-color-neutral-border-quiet);
    border-radius: var(--wa-border-radius-s);
    color: var(--wa-color-text-quiet);
    font-size: 0.7rem;
    line-height: 1;
    cursor: pointer;
}
.markdown-body .block-tools-btn:hover {
    border-color: var(--wa-color-neutral-border-normal);
    color: var(--wa-color-text-normal);
}
/* No fill of its own: the background belongs to .floating-over-text, so the
   active state is carried by the border and the icon colour. */
.markdown-body .block-tools-btn.is-active {
    border-color: var(--wa-color-brand-border-quiet);
    color: var(--wa-color-brand-on-quiet);
}

/* -- Per-code-block toolbar ------------------------------------------ */
/* The bar sits on the wrapper, never inside the <pre>: the block scrolls
   horizontally, and buttons placed in it would scroll away with the code. */
.markdown-body .code-tools {
    position: relative;
}
/* The wrapper adds no box of its own, so the <pre>'s margins collapse through
   it and keep the block's usual spacing. That also puts the <pre> one level
   below the first/last-child resets above, hence these two: without them, a
   message opening or closing on a code block gains a stray margin. */
.markdown-body > .markdown-block:first-child > .code-tools:first-child > pre {
    margin-top: 0 !important;
}
.markdown-body > .markdown-block:last-child > .code-tools:last-child > pre {
    margin-bottom: 0 !important;
}
/* The raw block stays in the DOM while its rendered view shows, so toggling
   back is instant and the code remains the source for copy. */
.markdown-body .code-tools.is-rendered > pre {
    display: none;
}
/* A frame, so nested content never reads as part of the message around it. */
.markdown-body .code-tools-rendered {
    margin: 1em 0;
    padding: 12px 16px;
    border: 1px solid var(--wa-color-neutral-border-quiet);
    border-radius: 6px;
    background: var(--wa-color-surface-default);
}
.markdown-body .code-tools-rendered > :first-child {
    margin-top: 0;
}
.markdown-body .code-tools-rendered > :last-child {
    margin-bottom: 0;
}

/* -- Per-blockquote toolbar ------------------------------------------ */
/* The bar lives inside the quote — no wrapper: a quote never scrolls, so it
   anchors on the quote itself and the surrounding DOM stays untouched. */
.markdown-body blockquote {
    position: relative;
}
/* github-markdown-css resets the top margin of a quote's first child; the bar
   now holds that slot, so the reset moves to the element after it. Without it, a
   quote opening on a heading gains a stray margin. addQuoteToolsIn marks that
   element. Never write this as `.block-tools-bar + *`: a class-less compound after
   a `+` or `~` widens Chrome's sibling invalidation on DOM insertions (see
   styles/nonSubjectHasGuard.test.js). Same specificity (0,2,1) as that selector. */
.markdown-body blockquote > .quote-first-block {
    margin-top: 0;
}
/* Only the innermost hovered block shows its bar: a quote inside a quote, or a
   code block opening a quote, would otherwise stack two bars in one corner. */
.markdown-body blockquote:has(blockquote:hover, .code-tools:hover) > .block-tools-bar {
    opacity: 0;
}

/* -- Mermaid diagrams ------------------------------------------------ */
.markdown-body .mermaid-diagram {
    margin: 16px 0;
    text-align: center;
    overflow-x: auto;
}
.markdown-body .mermaid-diagram svg {
    max-width: 100%;
    height: auto;
}
.markdown-body pre.mermaid-error {
    border-left: 3px solid #d29922;
}
/* Defensive: hide any orphan mermaid temp div that escapes into <body>.
   suppressErrorRendering should prevent this, but a regression in mermaid
   or an unrelated failure path would otherwise stack "Syntax error" bombs
   below the app. */
body > div[id^="dmermaid-"] {
    display: none !important;
}

/* Dark tweak to handle dark mode https://shiki.style/guide/dual-themes */
.shiki, .shiki span {
    --shiki-bg-color: var(--wa-color-surface-default);
    background-color: var(--shiki-bg-color) !important;
}
html.wa-dark .shiki,
html.wa-dark .shiki span {
  color: var(--shiki-dark) !important;
  /* Optional, if you also want font styles */
  font-style: var(--shiki-dark-font-style) !important;
  font-weight: var(--shiki-dark-font-weight) !important;
  text-decoration: var(--shiki-dark-text-decoration) !important;
}

/* -- Search highlight marks (injected by v-highlight directive) ---------- */
mark.search-highlight {
    background-color: oklch(0.85 0.15 90);  /* Warm yellow */
    color: oklch(0.25 0 0);                 /* Dark text for contrast */
    border-radius: 2px;
    padding: 0 1px;
}
html.wa-dark mark.search-highlight {
    background-color: oklch(0.65 0.15 90);  /* Dimmer yellow for dark mode */
    color: oklch(0.95 0 0);                 /* Light text for contrast */
}

/* -- File-path links that don't match any session root render as plain text */
.markdown-body a[data-file-broken] {
    color: inherit;
    text-decoration: none;
    cursor: text;
}

</style>
