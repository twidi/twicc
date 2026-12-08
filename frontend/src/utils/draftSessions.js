/** Browser-owned draft records: the whole-record writer of the draft IndexedDB store. */

export function ephemeralFields(session) {
    const fields = { draft: session.draft !== false && !session.ephemeralPhase }
    for (const key of ['ephemeral', 'ephemeralPhase', 'ephemeralStartedAt', 'ephemeralDraftId', 'ephemeralBound', 'ephemeralPrompt', 'ephemeralResult']) {
        if (session[key] !== undefined) fields[key] = JSON.parse(JSON.stringify(session[key]))
    }
    return fields
}

/** Shared whole-record writer for both normal drafts and launched ephemeral entries. */
export function serializeDraftSession(session) {
    const record = {
        ...ephemeralFields(session), projectId: session.project_id, title: session.title,
        provider: session.provider, hybrid: session.hybrid, layout: session.layout,
        peerMessageIds: session.peerMessageIds,
    }
    for (const key of ['selected_model', 'permission_mode', 'effort', 'thinking_enabled', 'claude_in_chrome', 'fast_mode', 'context_max']) record[key] = session[key] ?? null
    return JSON.parse(JSON.stringify(record))
}
