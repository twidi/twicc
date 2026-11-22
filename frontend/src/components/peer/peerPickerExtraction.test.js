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
