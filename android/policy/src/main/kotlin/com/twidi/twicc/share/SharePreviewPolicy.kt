package com.twidi.twicc.share

import kotlin.math.roundToInt

/** Long edge of a shared image preview, in pixels (spec 6.11). */
const val PREVIEW_MAX_EDGE = 2048

/** JPEG quality of a preview without transparent pixels. A preview with one is a PNG. */
const val PREVIEW_JPEG_QUALITY = 85

/**
 * Largest encoded preview, in bytes. Above it, the preview is halved and encoded again: the bridge
 * reply that carries it runs on the activity thread.
 */
const val PREVIEW_MAX_BYTES = 2 * 1024 * 1024

data class PreviewSize(val width: Int, val height: Int)

/**
 * The preview size of a [width] x [height] image: the long edge at most [maxEdge], the aspect ratio
 * kept, never upscaled. The short edge is rounded and never below one pixel.
 */
fun previewTargetSize(width: Int, height: Int, maxEdge: Int = PREVIEW_MAX_EDGE): PreviewSize {
    require(width > 0 && height > 0) { "Image size must be positive" }
    require(maxEdge > 0) { "Preview edge must be positive" }
    val longEdge = maxOf(width, height)
    if (longEdge <= maxEdge) return PreviewSize(width, height)
    val scale = maxEdge.toDouble() / longEdge
    fun scaled(edge: Int) = if (edge == longEdge) maxEdge else maxOf(1, (edge * scale).roundToInt())
    return PreviewSize(scaled(width), scaled(height))
}

/** Only a file whose MIME type (`ContentResolver.getType` at intake) is `image/…` gets a preview. */
fun isPreviewableMimeType(mimeType: String?): Boolean =
    mimeType?.trim()?.lowercase()?.startsWith("image/") == true

/** [size] with both edges halved (at least one pixel), or `null` when it is already 1 x 1. */
fun halvedPreviewSize(size: PreviewSize): PreviewSize? {
    if (size.width <= 1 && size.height <= 1) return null
    return PreviewSize(maxOf(1, size.width / 2), maxOf(1, size.height / 2))
}

/**
 * True when one of the first [count] ARGB [pixels] is not fully opaque. `Bitmap.hasAlpha()` is true
 * for any RGBA image, opaque screenshots included: only a real transparent pixel needs a PNG.
 */
fun hasTransparentPixel(pixels: IntArray, count: Int = pixels.size): Boolean {
    for (index in 0 until count) if (pixels[index] ushr 24 != 0xFF) return true
    return false
}
