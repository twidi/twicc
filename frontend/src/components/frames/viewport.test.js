import { describe, it } from 'node:test'
import assert from 'node:assert/strict'
import {
    VIEWPORT_ZOOM_MAX,
    VIEWPORT_ZOOM_MIN,
    fitViewportZoom,
    nextViewportZoom,
    previousViewportZoom,
    scaledFrameStyle,
} from './viewport.js'

describe('viewport zoom steps', () => {
    it('steps to the neighbouring preset', () => {
        assert.equal(nextViewportZoom(1), 1.1)
        assert.equal(previousViewportZoom(1), 0.9)
    })

    it('steps from a free fit zoom to the nearest preset in that direction', () => {
        assert.equal(nextViewportZoom(0.42), 0.5)
        assert.equal(previousViewportZoom(0.42), 0.33)
    })

    it('does not jump over a preset the zoom almost equals', () => {
        assert.equal(nextViewportZoom(0.749), 0.9)
        assert.equal(nextViewportZoom(0.74), 0.75)
        assert.equal(previousViewportZoom(0.751), 0.67)
    })

    it('goes to the bounds past the last presets', () => {
        assert.equal(nextViewportZoom(2), VIEWPORT_ZOOM_MAX)
        assert.equal(previousViewportZoom(0.25), VIEWPORT_ZOOM_MIN)
        assert.equal(previousViewportZoom(0.2), VIEWPORT_ZOOM_MIN)
    })
})

describe('fitViewportZoom', () => {
    it('shrinks a device larger than the room, on its most constrained axis', () => {
        // 1920x1080 in 800x600: width ratio 0.4166, height ratio 0.5555.
        assert.equal(fitViewportZoom(1920, 1080, 800, 600), 0.41)
    })

    it('never zooms above 100%', () => {
        assert.equal(fitViewportZoom(375, 667, 2000, 2000), 1)
    })

    it('never goes below the minimum zoom', () => {
        assert.equal(fitViewportZoom(8000, 8000, 100, 100), VIEWPORT_ZOOM_MIN)
    })

    it('returns null while the room is not measured', () => {
        assert.equal(fitViewportZoom(375, 667, 0, 500), null)
        assert.equal(fitViewportZoom(375, 667, 500, -10), null)
    })
})

describe('scaledFrameStyle', () => {
    it('adds no style at 100%', () => {
        assert.equal(scaledFrameStyle(1), null)
    })

    it('gives the iframe the unzoomed size under a top-left scale', () => {
        assert.deepEqual(scaledFrameStyle(0.5), {
            width: '200%',
            height: '200%',
            maxWidth: 'none',
            maxHeight: 'none',
            transform: 'scale(0.5)',
            transformOrigin: '0 0',
        })
    })
})
