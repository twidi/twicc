// Shared constants/helpers of the responsive-viewport mode (ViewportStage +
// ViewportToolbar), extracted from BrowserPane so the artifact HTML preview
// reuses the exact same presets and bounds.

export const VIEWPORT_PRESETS = [
    { label: 'iPhone SE', width: 375, height: 667 },
    { label: 'iPhone 15', width: 393, height: 852 },
    { label: 'iPhone 15 Pro Max', width: 430, height: 932 },
    { label: 'Pixel 8', width: 412, height: 915 },
    { label: 'Galaxy S24', width: 360, height: 780 },
    { label: 'iPad Mini', width: 768, height: 1024 },
    { label: 'iPad Pro 11"', width: 834, height: 1194 },
    { label: 'iPad Pro 12.9"', width: 1024, height: 1366 },
    { labelKey: 'preview.viewport.presets.laptop', width: 1280, height: 800 },
    { labelKey: 'preview.viewport.presets.largeLaptop', width: 1440, height: 900 },
    { labelKey: 'preview.viewport.presets.desktop', width: 1920, height: 1080 },
]

export const VIEWPORT_MIN = 100
export const VIEWPORT_MAX = 8000

export function clampViewportSize(value) {
    return Math.min(VIEWPORT_MAX, Math.max(VIEWPORT_MIN, Math.round(value)))
}

// Zoom of the responsive-viewport mode. The stage box takes the zoomed size;
// the iframe keeps the device size and gets a CSS scale (scaledFrameStyle), so
// the page lays out at the real device width whatever the zoom.
export const VIEWPORT_ZOOM_MIN = 0.1
export const VIEWPORT_ZOOM_MAX = 2
export const VIEWPORT_ZOOM_STEPS = [0.25, 0.33, 0.5, 0.67, 0.75, 0.9, 1, 1.1, 1.25, 1.5, 2]

// Tolerance on step comparisons: a fit zoom of 0.749 must step to 0.75 on
// "zoom in", not jump over it to 0.9.
const ZOOM_EPSILON = 0.005

export function clampViewportZoom(value) {
    return Math.min(VIEWPORT_ZOOM_MAX, Math.max(VIEWPORT_ZOOM_MIN, value))
}

export function nextViewportZoom(zoom) {
    return VIEWPORT_ZOOM_STEPS.find((step) => step > zoom + ZOOM_EPSILON) ?? VIEWPORT_ZOOM_MAX
}

export function previousViewportZoom(zoom) {
    return VIEWPORT_ZOOM_STEPS.findLast((step) => step < zoom - ZOOM_EPSILON) ?? VIEWPORT_ZOOM_MIN
}

// Largest zoom (never above 100%) that shows the whole device in the available
// room; null when the room is not measured yet.
export function fitViewportZoom(deviceWidth, deviceHeight, availableWidth, availableHeight) {
    if (!(availableWidth > 0 && availableHeight > 0)) return null
    const zoom = Math.min(1, availableWidth / deviceWidth, availableHeight / deviceHeight)
    // Floor to the percent so the rounded stage never overflows by a pixel.
    return clampViewportZoom(Math.floor(zoom * 100) / 100)
}

// Inline style of an iframe filling a cell drawn at `scale`: the unzoomed size
// (100% / scale of the cell) shrunk or grown back by the transform. Null at 1.
// The browser maps pointer events through the transform, so in-page tools (the
// element picker) keep working in page coordinates. max-width/max-height:
// Web Awesome's native styles cap every iframe at `max-width: 100%`, which
// would lay the page out at the zoomed width.
export function scaledFrameStyle(scale) {
    if (!scale || scale === 1) return null
    return {
        width: `${100 / scale}%`,
        height: `${100 / scale}%`,
        maxWidth: 'none',
        maxHeight: 'none',
        transform: `scale(${scale})`,
        transformOrigin: '0 0',
    }
}
