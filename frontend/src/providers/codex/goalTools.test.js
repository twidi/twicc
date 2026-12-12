import assert from 'node:assert/strict'
import test from 'node:test'

import { goalToolName } from './goalTools.js'

test('a goal tool reads the same with or without its goals namespace', () => {
    for (const name of ['create_goal', 'update_goal', 'get_goal']) {
        assert.equal(goalToolName(name), name)
        assert.equal(goalToolName(`goals__${name}`), name)
    }
})

test('any other tool is not a goal tool', () => {
    for (const name of ['exec_command', 'goals__other', 'mcp__custom__create_goal', 'collaboration__create_goal', '', null]) {
        assert.equal(goalToolName(name), null)
    }
})
