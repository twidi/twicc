/** Browser-owned draft records: the whole-record writer of the draft IndexedDB store. */

/** Whole-record writer of a draft. A field the record held before and does not list here is dropped. */
export function serializeDraftSession(session) {
    const record = {
        draft: true, projectId: session.project_id, title: session.title,
        provider: session.provider, hybrid: session.hybrid, layout: session.layout,
        peerMessageIds: session.peerMessageIds,
    }
    for (const key of ['selected_model', 'permission_mode', 'effort', 'thinking_enabled', 'claude_in_chrome', 'fast_mode', 'context_max']) record[key] = session[key] ?? null
    return JSON.parse(JSON.stringify(record))
}
