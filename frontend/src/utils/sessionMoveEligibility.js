/**
 * Whether a saved session can offer a move entry. Former hybrid rows (legacy of the removed hybrid CLI
 * mode, D1) show a disabled entry.
 */
export function canOfferSessionMove(session, store) {
    return session?.type === 'session' && !session.parent_session_id && !session.draft
        && !session.stale && !session.unavailable_reason && ['claude_code', 'codex'].includes(session.provider)
        && store.isProviderAvailable(session.provider)
}
