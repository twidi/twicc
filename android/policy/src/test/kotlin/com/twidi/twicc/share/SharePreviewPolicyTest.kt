package com.twidi.twicc.share

import org.junit.Assert.*
import org.junit.Test

class SharePreviewPolicyTest {
    @Test fun `a large landscape image fits the long edge`() {
        assertEquals(PreviewSize(2048, 819), previewTargetSize(3000, 1200))
        assertEquals(PreviewSize(2048, 1536), previewTargetSize(4000, 3000))
    }

    @Test fun `a large portrait image fits the long edge`() {
        assertEquals(PreviewSize(819, 2048), previewTargetSize(1200, 3000))
        assertEquals(PreviewSize(1536, 2048), previewTargetSize(3000, 4000))
    }

    @Test fun `a large square image fits on both edges`() {
        assertEquals(PreviewSize(2048, 2048), previewTargetSize(5000, 5000))
    }

    @Test fun `an image within the limit is never upscaled`() {
        assertEquals(PreviewSize(2048, 1000), previewTargetSize(2048, 1000))
        assertEquals(PreviewSize(640, 480), previewTargetSize(640, 480))
        assertEquals(PreviewSize(1, 1), previewTargetSize(1, 1))
    }

    @Test fun `a very thin image keeps at least one pixel`() {
        assertEquals(PreviewSize(2048, 1), previewTargetSize(100_000, 1))
        assertEquals(PreviewSize(1, 2048), previewTargetSize(1, 100_000))
    }

    @Test fun `the aspect ratio is kept`() {
        for ((width, height) in listOf(4032 to 3024, 6000 to 4000, 2049 to 1537, 12_000 to 900, 3001 to 2999)) {
            val target = previewTargetSize(width, height)
            assertEquals(PREVIEW_MAX_EDGE, maxOf(target.width, target.height))
            val expected = width.toDouble() / height
            val actual = target.width.toDouble() / target.height
            // Rounding the short edge moves the ratio by less than one pixel of it.
            assertEquals(expected, actual, expected / minOf(target.width, target.height))
        }
    }

    @Test fun `a custom limit applies`() {
        assertEquals(PreviewSize(100, 50), previewTargetSize(400, 200, maxEdge = 100))
    }

    @Test fun `an empty size is rejected`() {
        assertThrows(IllegalArgumentException::class.java) { previewTargetSize(0, 10) }
        assertThrows(IllegalArgumentException::class.java) { previewTargetSize(10, -1) }
        assertThrows(IllegalArgumentException::class.java) { previewTargetSize(10, 10, maxEdge = 0) }
    }

    @Test fun `only image mime types get a preview`() {
        for (type in listOf("image/jpeg", "image/png", "image/heic", "IMAGE/WEBP", " image/gif")) {
            assertTrue(type, isPreviewableMimeType(type))
        }
        for (type in listOf(null, "", "text/plain", "application/pdf", "video/mp4", "application/image", "image")) {
            assertFalse(type.toString(), isPreviewableMimeType(type))
        }
    }

    @Test fun `share file mime type defaults to unknown`() {
        assertNull(ShareFile("a.pdf", 1L).mimeType)
        val photo = ShareFile("photo.jpg", 12L, "image/jpeg")
        assertEquals("image/jpeg", photo.mimeType)
        assertEquals(photo, photo.copy())
        assertNotEquals(photo, photo.copy(mimeType = null))
    }

    @Test fun `the encoded preview budget is 2 MiB`() {
        assertEquals(2 * 1024 * 1024, PREVIEW_MAX_BYTES)
    }

    @Test fun `halving keeps at least one pixel and ends at one by one`() {
        assertEquals(PreviewSize(1024, 409), halvedPreviewSize(PreviewSize(2048, 819)))
        assertEquals(PreviewSize(1, 1), halvedPreviewSize(PreviewSize(3, 1)))
        assertEquals(PreviewSize(1, 1), halvedPreviewSize(PreviewSize(1, 2)))
        assertNull(halvedPreviewSize(PreviewSize(1, 1)))
    }

    @Test fun `only a pixel below full alpha is transparent`() {
        val opaque = intArrayOf(0xFF000000.toInt(), 0xFFFFFFFF.toInt(), 0xFF123456.toInt())
        assertFalse(hasTransparentPixel(opaque))
        assertFalse(hasTransparentPixel(IntArray(0)))
        assertTrue(hasTransparentPixel(opaque + 0x00000000))
        assertTrue(hasTransparentPixel(intArrayOf(0xFEFFFFFF.toInt())))
        // Only the first [count] pixels count: a reused row buffer can hold stale pixels after them.
        assertFalse(hasTransparentPixel(opaque + 0x00000000, count = 3))
        assertTrue(hasTransparentPixel(intArrayOf(0x7F000000, 0xFF000000.toInt()), count = 1))
    }
}
