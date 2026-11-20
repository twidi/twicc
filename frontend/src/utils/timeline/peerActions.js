// frontend/src/utils/timeline/peerActions.js
//
// What a click on the wording of a peer row opens (timeline peer events spec, section 8.3). The view model's `action`
// (peerEvents.js) becomes the window event App.vue already listens to: the peers manager, focused on a peer, or the
// review of one peer message. A missing peer (a refused or removed request) opens the manager with no focus.

function windowDispatch(name, detail) {
    window.dispatchEvent(new CustomEvent(name, { detail }))
}

/**
 * @param {{type: 'peers-manager', peerId: string|null}|{type: 'peer-message', messageId: number|null}|null} action
 * @param {(name: string, detail: Object) => void} [dispatch] - Tests record the calls.
 */
export function openTimelineAction(action, dispatch = windowDispatch) {
    if (action?.type === 'peers-manager') dispatch('twicc:open-peers-manager', { peerId: action.peerId ?? null })
    else if (action?.type === 'peer-message') dispatch('twicc:open-peer-inbox', { messageId: action.messageId ?? null })
}
