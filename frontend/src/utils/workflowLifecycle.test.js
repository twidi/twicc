import assert from 'node:assert/strict'
import test from 'node:test'

import { workflowLifecycleKey, workflowLifecycleMoved } from './workflowLifecycle.js'

const at = (started, stopped) => workflowLifecycleKey('s1', { last_started_at: started, last_stopped_at: stopped })

test('a stop of the owner session reads the runs again', () => {
    assert.equal(workflowLifecycleMoved(at('2026-12-02T10:00:00Z', null), at('2026-12-02T10:00:00Z', '2026-12-02T10:05:00Z')), true)
})

test('a resume of the owner session reads the runs again', () => {
    assert.equal(workflowLifecycleMoved(at('2026-12-02T10:00:00Z', '2026-12-02T10:05:00Z'),
        at('2026-12-02T10:09:00Z', '2026-12-02T10:05:00Z')), true)
})

test('an unchanged lifecycle reads nothing', () => {
    assert.equal(workflowLifecycleMoved(at('2026-12-02T10:00:00Z', null), at('2026-12-02T10:00:00Z', null)), false)
})

test('a session switch or a row entering the store reads nothing', () => {
    const other = workflowLifecycleKey('s2', { last_started_at: '2026-12-02T11:00:00Z', last_stopped_at: null })
    assert.equal(workflowLifecycleMoved(at('2026-12-02T10:00:00Z', null), other), false)
    assert.equal(workflowLifecycleMoved(null, at('2026-12-02T10:00:00Z', null)), false)
    assert.equal(workflowLifecycleMoved(at('2026-12-02T10:00:00Z', null), null), false)
})

test('the key keeps only the cutoff fields', () => {
    assert.deepEqual(workflowLifecycleKey('s1', { last_started_at: 'a', last_stopped_at: undefined, title: 't' }),
        { sessionId: 's1', startedAt: 'a', stoppedAt: null })
    assert.equal(workflowLifecycleKey('s1', undefined), null)
})
