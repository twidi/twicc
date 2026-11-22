// Source contract: the peer review dialog renders the shared session picker
// and project select, and its rows come from `useSessionPickerRows` instead
// of a local copy (design 6.7).
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const dialog = read('./PeerMessageReviewDialog.vue')

function between(source, start, end) {
    const from = source.indexOf(start)
    assert.notEqual(from, -1, `missing ${start}`)
    const to = source.indexOf(end, from + start.length)
    assert.notEqual(to, -1, `missing end of ${start}`)
    return source.slice(from, to)
}

test('the dialog renders the shared picker pieces', () => {
    assert.match(dialog, /<SessionPicker\b/)
    assert.match(dialog, /<ProjectTargetSelect\b/)
    assert.match(dialog, /import SessionPicker from '\.\.\/session\/picker\/SessionPicker\.vue'/)
    assert.match(dialog, /import ProjectTargetSelect from '\.\.\/project\/ProjectTargetSelect\.vue'/)
    assert.match(dialog, /useSessionPickerRows\(/)
    assert.match(dialog, /usePickerScope\(\)/)
})

test('the dialog keeps no local copy of the row logic', () => {
    for (const name of ['buildSessionRows', 'loadScopeSessions', 'sessionBelongsToScope', 'onPickerScroll']) {
        assert.doesNotMatch(dialog, new RegExp(`function ${name}\\b`), name)
    }
    assert.doesNotMatch(dialog, /computeSidebarSessionBlocks/)
    assert.doesNotMatch(dialog, /function activeProviderTargets\b|function activeProviderForProject\b/)
    // The row DOM query moved into the picker's exposed scrollToSession.
    assert.doesNotMatch(dialog, /querySelector\('\.pr-picker'\)/)
})

test('reply-target seeding builds its rows through the composable', () => {
    const init = between(dialog, 'async function initializeReplyTarget(', '\n}\n')
    assert.equal(init.match(/\bbuildRows\(/g)?.length, 2)
    assert.match(between(dialog, 'async function scrollSeededTarget(', '\n}\n'), /\.scrollToSession\(targetId\)/)
})

test('the dialog keeps its own state around the picker', () => {
    // The wrapper scrolled into view by revealActionPanel, and the deferred mount.
    assert.match(dialog, /v-if="deliveryActionVisibility\.delivery && existingPickerMounted"[\s\S]*?ref="existingPanelRef"/)
    assert.match(dialog, /enabled: existingPickerMounted/)
    assert.match(dialog, /selectedRowSession\(sessionRows\.value, selectedSessionId\.value\)/)
    // The "attach to a project" select stays as it is.
    assert.match(dialog, /class="pr-attach-project"/)
})

test('the picker and the project select keep the moved texts', () => {
    const picker = read('../session/picker/SessionPicker.vue')
    for (const key of ['allProjects', 'workspaceProjects', 'filterSessions', 'loadingSessions', 'sessionsFailed', 'tryAgain', 'noMatchingSession', 'loadMoreSessions']) {
        assert.match(picker, new RegExp(`'session\\.picker\\.${key}'`), key)
    }
    assert.match(picker, /defineExpose\(\{ scrollToSession \}\)/)
    const select = read('../project/ProjectTargetSelect.vue')
    assert.match(select, /'session\.picker\.pickProject'/)
    assert.match(select, /'session\.picker\.workspaceProjects'/)
    assert.doesNotMatch(select, /glass-listbox-direct/)
})

test('a picked draft receives the message through the new-session path (design 6.7b)', () => {
    const deliver = between(dialog, 'async function deliverToSession(', '\n}\n')
    // No server row: the delivery has no target, then the draft holds the link.
    assert.match(deliver, /session\.draft/)
    assert.match(deliver, /markDelivered\(null\)/)
    assert.match(deliver, /dataStore\.setDraftPeerMessage\(session\.id, props\.messageId\)/)
    assert.match(deliver, /dataStore\.appendDraftMessage\(session\.id, envelope\)/)
    assert.match(deliver, /navigateToComposer\(session\.id, session\.project_id\)/)
    // The new-session order: no target first, then the link, then the text.
    const delivered = deliver.indexOf('markDelivered(null)')
    const linked = deliver.indexOf('setDraftPeerMessage(')
    const appended = deliver.indexOf('appendDraftMessage(')
    assert.ok(delivered < linked, 'markDelivered(null) before setDraftPeerMessage')
    assert.ok(linked < appended, 'setDraftPeerMessage before appendDraftMessage')
    // The draft carries its trust state, and the rollback never drops it.
    assert.doesNotMatch(deliver, /ensureProjectTrust/)
    assert.doesNotMatch(deliver, /dropDraft: true/)
    assert.match(deliver, /dropDraft: false/)
})

test('both pickers list drafts by default', () => {
    const composable = read('../../composables/useSessionPickerRows.js')
    assert.match(composable, /import \{ isSessionPickerRowEligible \} from '\.\.\/utils\/peerReplyTarget'/)
    assert.match(composable, /isRowEligible = isSessionPickerRowEligible,/)
    assert.doesNotMatch(composable, /isReplyTargetPickerEligible/)
})

test('a delivery to an existing session drops the other drafts\' links', () => {
    const deliver = between(dialog, 'async function deliverToSession(', '\n}\n')
    assert.match(deliver, /dataStore\.releasePeerMessageLinks\(props\.messageId\)/)
    assert.ok(
        deliver.indexOf('markDelivered(session.id)') < deliver.indexOf('releasePeerMessageLinks('),
        'released only once the delivery is recorded',
    )
})

test('reply-target seeding keeps the strict reply-target rule (drafts excluded)', () => {
    const init = between(dialog, 'async function initializeReplyTarget(', '\n}\n')
    // The rows now list drafts: the candidate lookup filters them out, so a
    // target still held as a draft goes to the by-id load, as before.
    assert.match(init, /chooseReplyTargetSource\(\s*targetId,\s*normalRows\s*\.map\(row => row\.session\)\s*\.filter\(session => isReplyTargetPickerEligible\(session, archivedProjectIds\.value\)\),?\s*\)/)
})

test('the picker comment no longer says drafts are excluded', () => {
    assert.doesNotMatch(dialog, /minus archived and\s+drafts/)
    assert.match(dialog, /minus archived sessions/)
})
