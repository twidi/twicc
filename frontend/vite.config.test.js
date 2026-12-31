import assert from 'node:assert/strict'
import test from 'node:test'
import config from './vite.config.js'

test('all dev proxies preserve the browser Host for backend access checks', () => {
    const { server } = config({ command: 'serve' })
    for (const [route, options] of Object.entries(server.proxy)) {
        // Vite's string shorthand silently enables changeOrigin.
        assert.equal(typeof options, 'object', route)
        assert.equal(options.changeOrigin, false, route)
    }
    assert.equal(server.proxy['/ws'].ws, true)
})
