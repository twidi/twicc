import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

// "Implement in a new session" from a projectless session joins the source's folder: the plan
// names files of that folder (projectless design, child sessions).
const source = readFileSync(new URL('./PlanImplementationBody.vue', import.meta.url), 'utf8')
const script = source.slice(source.indexOf('<script setup>'), source.indexOf('</script>'))

function implementInNewSessionBody() {
    const start = script.indexOf('function implementInNewSession()')
    assert.notEqual(start, -1, 'implementInNewSession is missing')
    return script.slice(start, script.indexOf('\n}\n', start))
}

test('the new draft joins the folder of the source session', () => {
    const body = implementInNewSessionBody()
    const created = body.indexOf('dataStore.createDraftSession(projectId)')
    const joined = body.indexOf('dataStore.setDraftProjectlessFolder(draftId, current.projectless_folder)')
    assert.notEqual(created, -1)
    assert.notEqual(joined, -1)
    assert.ok(joined > created, 'the folder is set on the draft after its creation')
})

test('the creation frame carries the folder, null when the source has none', () => {
    const body = implementInNewSessionBody()
    const frame = body.slice(body.indexOf("type: 'send_message'"), body.indexOf('request_id: requestId'))
    assert.match(frame, /projectless_folder: current\.projectless_folder \?\? null,/)
})
