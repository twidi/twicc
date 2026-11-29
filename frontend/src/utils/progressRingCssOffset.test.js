// Run with: node --test src/utils/progressRingCssOffset.test.js (from the frontend dir)
import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

import WaProgressRing from '@awesome.me/webawesome/dist/components/progress-ring/progress-ring.js'
import progressRingStyles from '@awesome.me/webawesome/dist/components/progress-ring/progress-ring.styles.js'
import { installProgressRingCssOffset } from './progressRingCssOffset.js'

function fakeClasses() {
    const calls = []
    class Base {}
    Base.prototype.updated = function (changed) { calls.push(['base', changed]); return 'base' }
    class Ring extends Base {}
    Ring.prototype.updated = function (changed) {
        calls.push(['ring', changed])
        this.indicatorOffset = '1px'
        return 'ring'
    }
    return { Base, Ring, calls }
}

test('a value change runs the parent hook only: no style read, no inline offset', () => {
    const { Ring, calls } = fakeClasses()
    installProgressRingCssOffset([Ring])
    const ring = new Ring()
    const changed = new Map([['value', 0]])
    assert.equal(ring.updated(changed), 'base')
    assert.deepEqual(calls, [['base', changed]])
    assert.equal(ring.indicatorOffset, undefined)
})

test('installing twice replaces once; a missing hook fails loudly', () => {
    const { Ring } = fakeClasses()
    installProgressRingCssOffset([Ring])
    const replaced = Ring.prototype.updated
    installProgressRingCssOffset([Ring])
    assert.equal(Ring.prototype.updated, replaced)
    class Orphan {}
    assert.throws(() => installProgressRingCssOffset([Orphan]), /updated/)
})

// The replacement is only safe while Web Awesome's stylesheet sets the same offset from `--percentage`.
test('Web Awesome contract guard: the CSS sets the offset that updated() overrides', () => {
    const source = String(WaProgressRing.prototype.updated)
    assert.match(source, /getComputedStyle\(this\.indicator\)/)
    assert.match(source, /indicatorOffset/)
    const css = progressRingStyles.cssText.replace(/\s+/g, ' ')
    assert.match(css, /--radius: calc\(var\(--size\) \/ 2 - max\(var\(--track-width\), var\(--indicator-width\)\) \* 0\.5\);/)
    assert.match(css, /--circumference: calc\(var\(--radius\) \* 2 \* 3\.141592654\);/)
    assert.match(css, /r: var\(--radius\);/)
    assert.match(css, /stroke-dashoffset: calc\(var\(--circumference\) - var\(--percentage\) \* var\(--circumference\)\);/)
    assert.match(css, /transition-property: stroke-dashoffset;/)
    assert.match(String(WaProgressRing.prototype.render), /"--percentage": this\.value \/ 100/)
})

test('the SPA entry installs it right after installDetachedAnchorGuard()', () => {
    const lines = readFileSync(new URL('../main.js', import.meta.url), 'utf8').split('\n').map((l) => l.trim())
    assert.ok(lines.includes("import { installProgressRingCssOffset } from './utils/progressRingCssOffset'"))
    const at = lines.indexOf('installDetachedAnchorGuard()')
    assert.ok(at >= 0)
    assert.equal(lines.slice(at + 1).find((l) => l && !l.startsWith('import ') && !l.startsWith('//')), 'installProgressRingCssOffset()')
})
