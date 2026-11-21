import { describe, it } from 'node:test'
import assert from 'node:assert/strict'

import { STOP_SPEECH_KEYS, isStopSpeechRow, stopSpeechKey, stopWireKey } from './stopSpeech.js'

const stop = (value, kind = 'turn.ended') => ({ kind, data: { stop_error: value } })

describe('stopSpeechKey', () => {
    it('reads the sentence of a known category', () => {
        assert.equal(stopSpeechKey(stop('limit')), 'limit')
        assert.equal(stopSpeechKey(stop('crash')), 'crash')
        assert.equal(isStopSpeechRow(stop('limit')), true)
    })

    it('reads the provider sentence for an unknown value', () => {
        assert.equal(stopSpeechKey(stop('future')), 'provider')
        assert.equal(stopSpeechKey(stop('constructor')), 'provider')
    })

    it('does not read an empty value, a missing field or another kind', () => {
        assert.equal(stopSpeechKey(stop('')), null)
        assert.equal(stopSpeechKey({ kind: 'turn.ended', data: {} }), null)
        assert.equal(stopSpeechKey(stop('limit', 'turn.started')), null)
        assert.equal(isStopSpeechRow(stop('')), false)
    })
})

describe('stopWireKey', () => {
    it('gives the wire key of a sentence key', () => {
        assert.equal(stopWireKey('context'), 'stopContext')
        assert.deepEqual(STOP_SPEECH_KEYS.map(stopWireKey), [
            'stopAuth', 'stopLimit', 'stopUnavailable', 'stopContext', 'stopRefused', 'stopProvider', 'stopCrash',
        ])
    })
})
