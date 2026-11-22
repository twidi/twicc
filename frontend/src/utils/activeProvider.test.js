import test from 'node:test'
import assert from 'node:assert/strict'

import { activeProviderForProject, activeProviderTargets } from './activeProvider.js'

const providerOptions = [{ value: 'claude_code' }, { value: 'codex' }]
const available = (...providers) => provider => providers.includes(provider)

test('preferred provider first when available', () => {
    assert.deepEqual(
        activeProviderTargets('codex', { providerOptions, isProviderAvailable: available('claude_code', 'codex') }),
        ['codex', 'claude_code'],
    )
    // No preference: the registered order.
    assert.deepEqual(
        activeProviderTargets(null, { providerOptions, isProviderAvailable: available('claude_code', 'codex') }),
        ['claude_code', 'codex'],
    )
    // An unavailable preference falls back to the next active one.
    assert.deepEqual(
        activeProviderTargets('codex', { providerOptions, isProviderAvailable: available('claude_code') }),
        ['claude_code'],
    )

    const projects = {
        repo: { id: 'repo', default_provider: 'codex' },
        plain: { id: 'plain' },
    }
    const deps = { projects, defaultProvider: 'claude_code', providerOptions }
    assert.equal(activeProviderForProject('repo', { ...deps, isProviderAvailable: available('claude_code', 'codex') }), 'codex')
    assert.equal(activeProviderForProject('plain', { ...deps, isProviderAvailable: available('claude_code', 'codex') }), 'claude_code')
    assert.equal(activeProviderForProject('repo', { ...deps, isProviderAvailable: available('claude_code') }), 'claude_code')
})

test('null without an active provider', () => {
    const deps = { projects: { repo: { id: 'repo' } }, defaultProvider: 'claude_code', providerOptions, isProviderAvailable: available() }
    assert.deepEqual(activeProviderTargets('claude_code', deps), [])
    assert.equal(activeProviderForProject('repo', deps), null)
    // No project picked: no provider either.
    assert.equal(activeProviderForProject('', { ...deps, isProviderAvailable: available('claude_code') }), null)
})
