// Whether a terminal runs in tmux. useTerminal.js imports Vue, Pinia and xterm, so the test
// extracts the function it checks.
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'

const source = readFileSync(new URL('./useTerminal.js', import.meta.url), 'utf8')

function extractShouldUseTmux(context) {
    const start = source.indexOf('    function shouldUseTmux() {')
    assert.notEqual(start, -1, 'shouldUseTmux is found')
    const end = source.indexOf('\n    }\n', start)
    assert.notEqual(end, -1, 'shouldUseTmux ends')
    const declaration = source.slice(start, end + '\n    }\n'.length)
    return runInNewContext(`${declaration}; shouldUseTmux`, context)
}

function context({ contextKey, useTmux, sessionId = null, session = null }) {
    return {
        contextKey,
        sessionId,
        settingsStore: { isTerminalUseTmux: useTmux },
        dataStore: { getSession: () => session },
    }
}

test('a session terminal keeps the draft and archived guard', () => {
    const shouldUseTmux = (session) => extractShouldUseTmux(context({ contextKey: 's:abc', useTmux: true, sessionId: 'abc', session }))()
    assert.equal(shouldUseTmux({}), true)
    assert.equal(shouldUseTmux({ draft: true }), false)
    assert.equal(shouldUseTmux({ archived: true }), false)
})
