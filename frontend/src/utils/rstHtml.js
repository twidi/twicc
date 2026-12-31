/**
 * Turn the HTML that docutils builds from a reStructuredText source (see
 * `rst_worker.py`) into HTML that is safe to show: sanitized, with the links of
 * a preview and the code highlighting of the Markdown views.
 */
import DOMPurify from 'dompurify'
import { renderBlockToHtml } from './markdown.js'

/** Prefix DOMPurify puts on the ids of the document (`SANITIZE_NAMED_PROPS`). */
export const RST_ID_PREFIX = 'user-content-'

/** Selector of the headings. The preview matches them to the table of contents by position. */
export const HEADINGS = 'h1, h2, h3, h4, h5, h6'

export function rstLinkKind(href) {
    if (href.startsWith('#')) return 'anchor'
    return /^(?:https?:|mailto:|\/\/)/i.test(href) ? 'external' : 'none'
}

/** The language of a literal block, '' when it names none, null when it is not code. */
export function codeLanguage(classes) {
    if (!classes.includes('code')) return null
    return classes.find(name => name !== 'code' && name !== 'literal-block') ?? ''
}

export function codeFence(code, language) {
    const runs = code.match(/`{3,}/g) ?? []
    const fence = '`'.repeat(Math.max(3, ...runs.map(run => run.length + 1)))
    return `${fence}${language}\n${code.replace(/\n$/, '')}\n${fence}`
}

/** The table of contents of a document: one entry per heading element, in order. */
export function tocEntries(headings) {
    return headings.map(heading => ({
        level: Number(heading.tagName.slice(1)),
        text: heading.textContent.replace(/\s+/g, ' ').trim(),
    }))
}

/** @returns {Promise<{html: string, headings: {level: number, text: string}[]}>} */
export async function prepareRstHtml(html) {
    const fragment = DOMPurify.sanitize(html, {
        RETURN_DOM_FRAGMENT: true,
        // A section named "Links" must not take the id of `document.links`.
        SANITIZE_NAMED_PROPS: true,
        FORBID_TAGS: ['style', 'form'],
    })

    for (const link of fragment.querySelectorAll('a[href]')) {
        const kind = rstLinkKind(link.getAttribute('href'))
        if (kind === 'none') {
            link.removeAttribute('href')
        } else if (kind === 'external') {
            link.setAttribute('target', '_blank')
            link.setAttribute('rel', 'noopener noreferrer')
        }
    }

    const holder = document.createElement('div')
    holder.append(fragment)

    // docutils writes inline code as a span: the Markdown styles target <code>.
    for (const literal of holder.querySelectorAll('span.literal')) {
        const code = document.createElement('code')
        code.append(...literal.childNodes)
        literal.replaceWith(code)
    }

    for (const block of holder.querySelectorAll('pre.code')) {
        const language = codeLanguage([...block.classList])
        if (!language) continue
        const rendered = document.createElement('template')
        rendered.innerHTML = await renderBlockToHtml(codeFence(block.textContent, language), {})
        const pre = rendered.content.querySelector('pre')
        if (!pre) continue
        pre.dataset.language = language
        block.replaceWith(pre)
    }

    return { html: holder.innerHTML, headings: tocEntries([...holder.querySelectorAll(HEADINGS)]) }
}
