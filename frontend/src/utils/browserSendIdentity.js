import { generateUUID } from './crypto.js'

const storageKey = 'twicc:departing-browser-sender'

/** Transfer the sender to a reload. A live page keeps its proof out of copyable sessionStorage. */
export function claimBrowserSender(page) {
    let sender = generateUUID().replaceAll('-', '')
    try {
        const storage = page.sessionStorage
        const departing = storage.getItem(storageKey)
        if (page.performance.getEntriesByType('navigation')[0]?.type === 'reload' && /^[a-f0-9]{32}$/.test(departing)) {
            sender = departing
        }
        storage.removeItem(storageKey)
        page.addEventListener('pagehide', () => {
            try { storage.setItem(storageKey, sender) } catch { /* Storage can become unavailable. */ }
        })
        page.addEventListener('pageshow', () => {
            try { storage.removeItem(storageKey) } catch { /* Keep the live proof in memory. */ }
        })
    } catch { /* A page without sessionStorage can still reconnect its socket. */ }
    return sender
}
