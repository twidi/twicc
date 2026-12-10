// Which clicks in an artifact frame become a link-opening request to the host
// (design docs/plans/2026-12-10-artifact-link-opening-design.md §3). Pure, so
// it is unit-tested without a browser. The shim calls it from its window-level
// click/auxclick listeners.
//
// This filter is DX, not security: the artifact is same-origin with its frame
// and can call the host directly. The host re-checks the scheme, the user
// activation and the per-host consent.

const XLINK_NS = 'http://www.w3.org/1999/xlink'
const LINK_SCHEMES = new Set(['http:', 'https:'])

/** The first `<a>` / `<area>` in the event path (shadow DOM included). */
function linkElementOf(event) {
    const path = typeof event.composedPath === 'function' ? event.composedPath() : []
    for (const node of path) {
        const name = typeof node?.localName === 'string' ? node.localName : ''
        if (name === 'a' || name === 'area') return node
    }
    return null
}

function hrefOf(element) {
    return element.getAttribute('href') ?? element.getAttributeNS?.(XLINK_NS, 'href') ?? null
}

function effectiveTarget(element, doc) {
    const own = element.getAttribute('target')
    if (own != null) return own
    return doc.querySelector('base[target]')?.getAttribute('target') ?? ''
}

/** True when `target` names an iframe of the document: the link stays there. */
function namesInnerFrame(target, doc) {
    if (!target || target.startsWith('_')) return false
    for (const frame of doc.querySelectorAll('iframe[name]')) {
        if (frame.getAttribute('name') === target) return true
    }
    return false
}

/**
 * The URL to hand to the host for this click, or null to leave the click alone.
 *
 * Forwarded only for a real (trusted) primary or middle click, not already
 * handled by the artifact, on a link without `download`, to an http(s) URL of
 * ANOTHER origin, not aimed at an inner iframe. Same-origin links (fragments,
 * the artifact's own pages, TwiCC URLs) keep their default behavior.
 *
 * @param {MouseEvent} event
 * @param {Document} doc  The artifact document (`URL`, `baseURI`, `<base target>`, iframes).
 * @returns {string|null}
 */
export function linkToForward(event, doc) {
    if (!event?.isTrusted || event.defaultPrevented) return null
    const button = event.type === 'auxclick' ? 1 : 0
    if (event.button !== button) return null
    const element = linkElementOf(event)
    if (!element || element.hasAttribute('download')) return null
    const href = hrefOf(element)
    if (href == null) return null
    let url
    try {
        url = new URL(href, doc.baseURI)
    } catch {
        return null
    }
    if (!LINK_SCHEMES.has(url.protocol)) return null
    if (url.origin === new URL(doc.URL).origin) return null
    if (namesInnerFrame(effectiveTarget(element, doc), doc)) return null
    return url.href
}
