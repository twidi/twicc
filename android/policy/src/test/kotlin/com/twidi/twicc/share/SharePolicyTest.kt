package com.twidi.twicc.share

import com.twidi.twicc.i18n.UiMessage
import org.junit.Assert.*
import org.junit.Test

class SharePolicyTest {
    private val id = "0f3c2a4e-9b1d-4c6e-8a2f-7d5b3e1c9a04"
    private val own = "com.twidi.twicc"

    @Test fun `token round trip`() {
        assertEquals(".twicc-share-$id", shareToken(id))
        assertEquals(id, shareIdFromAccept(listOf(shareToken(id))))
        assertEquals(id, shareIdFromAccept(listOf("image/*", "  ${shareToken(id)} ", ".pdf")))
    }

    @Test fun `token ignores other accept values`() {
        assertNull(shareIdFromAccept(listOf("")))
        assertNull(shareIdFromAccept(emptyList()))
        assertNull(shareIdFromAccept(listOf("image/*", ".pdf")))
    }

    @Test fun `token rejects a malformed id`() {
        assertNull(shareIdFromAccept(listOf(".twicc-share-../x")))
        assertNull(shareIdFromAccept(listOf(SHARE_TOKEN_PREFIX)))
        assertNull(shareIdFromAccept(listOf(SHARE_TOKEN_PREFIX + "A".repeat(4))))
        assertNull(shareIdFromAccept(listOf(SHARE_TOKEN_PREFIX + "a".repeat(65))))
        assertEquals("a".repeat(64), shareIdFromAccept(listOf(SHARE_TOKEN_PREFIX + "a".repeat(64))))
    }

    @Test fun `rejects non content uris`() {
        listOf("file", "http", "android.resource", null).forEach {
            assertFalse(acceptsSharedUri(it, "com.example.docs", own, true))
        }
    }

    @Test fun `rejects own provider`() {
        assertFalse(acceptsSharedUri("content", own, own, true))
    }

    @Test fun `rejects uris outside granted clip data`() {
        assertFalse(acceptsSharedUri("content", "com.example.docs", own, false))
    }

    @Test fun `accepts a foreign granted content uri`() {
        assertTrue(acceptsSharedUri("content", "com.example.docs", own, true))
        assertTrue(acceptsSharedUri("content", null, own, true))
    }

    @Test fun `forwards only accepted uris`() {
        val collected = collectShareUris(
            listOf("ok", "refused", "broken"),
            accepts = { it != "refused" },
            describe = { if (it == "broken") throw SecurityException("no access") else ShareFile("ok.pdf", 12L) },
        )
        assertEquals(listOf("ok" to ShareFile("ok.pdf", 12L)), collected.accepted)
        assertEquals(2, collected.rejected)
        val message = shareIntakeMessage(1, 2, textKept = false, textFileFailed = false)
        assertEquals("android.share.filesRejected", message?.key)
        assertEquals(2.0, message?.count)
        assertEquals(2, message?.params?.get("count"))
    }

    @Test fun `duplicates are collected once`() {
        var described = 0
        val collected = collectShareUris(
            listOf("a", "b", "a", "b", "c", "c"),
            accepts = { it != "c" },
            describe = { described++; ShareFile(null, null) },
        )
        assertEquals(listOf("a", "b"), collected.accepted.map { it.first })
        assertEquals(1, collected.rejected)
        assertEquals(2, described)
    }

    @Test fun `inline threshold counts utf-8 bytes`() {
        val atLimit = "é".repeat(25_600)
        assertEquals(INLINE_TEXT_MAX_BYTES, atLimit.toByteArray(Charsets.UTF_8).size)
        assertTrue(planSharedText(listOf(atLimit), null)!!.inline)
        assertFalse(planSharedText(listOf(atLimit + "a"), null)!!.inline)
        // The subject line counts.
        assertFalse(planSharedText(listOf("é".repeat(25_599)), "ab")!!.inline)
    }

    @Test fun `subject becomes the first line unless already in the text`() {
        assertEquals("Title\nhttps://example.com/a", planSharedText(listOf("https://example.com/a"), "Title")!!.content)
        assertEquals("Read Title now", planSharedText(listOf("Read Title now"), "Title")!!.content)
        assertEquals("body", planSharedText(listOf("body"), "  ")!!.content)
        assertEquals("body", planSharedText(listOf("body"), null)!!.content)
    }

    @Test fun `subject alone counts as text`() {
        val plan = planSharedText(emptyList(), "Title")!!
        assertEquals("Title", plan.content)
        assertTrue(plan.inline)
        assertEquals("Title", planSharedText(listOf("", "  "), "Title")!!.content)
        assertNull(planSharedText(listOf("", " \n "), null))
        assertNull(planSharedText(emptyList(), " "))
    }

    @Test fun `multiple texts are joined with blank lines`() {
        assertEquals("one\n\ntwo\n\nthree", planSharedText(listOf("one", " ", "two", "", "three"), null)!!.content)
        assertEquals("S\none\n\ntwo", planSharedText(listOf("one", "two"), "S")!!.content)
    }

    @Test fun `file name falls back to shared-text`() {
        assertEquals("shared-text.txt", planSharedText(listOf("body"), null)!!.fileName)
        assertEquals("shared-text.txt", planSharedText(listOf("body"), " ")!!.fileName)
        assertEquals("shared-text.txt", planSharedText(listOf("body"), "..")!!.fileName)
        assertEquals("My page_ part 2.txt", planSharedText(listOf("body"), " My page/ part 2 ")!!.fileName)
    }

    @Test fun `intake message priority`() {
        val nothing = UiMessage("android.share.nothingToShare")
        val rejected = UiMessage("android.share.filesRejected", mapOf("count" to 3), 3.0)
        val textFailed = UiMessage("android.share.textFailed")
        assertEquals(nothing, shareIntakeMessage(0, 3, textKept = false, textFileFailed = true))
        assertEquals(nothing, shareIntakeMessage(0, 0, textKept = false, textFileFailed = false))
        assertEquals(rejected, shareIntakeMessage(0, 3, textKept = true, textFileFailed = true))
        assertEquals(rejected, shareIntakeMessage(1, 3, textKept = false, textFileFailed = true))
        assertEquals(textFailed, shareIntakeMessage(1, 0, textKept = false, textFileFailed = true))
        assertNull(shareIntakeMessage(1, 0, textKept = false, textFileFailed = false))
        assertNull(shareIntakeMessage(0, 0, textKept = true, textFileFailed = false))
    }
}
