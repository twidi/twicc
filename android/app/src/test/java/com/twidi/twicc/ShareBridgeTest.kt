package com.twidi.twicc

import com.twidi.twicc.share.EndedShareIds
import com.twidi.twicc.share.PendingShare
import com.twidi.twicc.share.ShareBridge
import com.twidi.twicc.share.ShareEnd
import com.twidi.twicc.share.ShareFile
import com.twidi.twicc.share.SharePreview
import com.twidi.twicc.share.ShareReply
import com.twidi.twicc.share.ShareSession
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class ShareBridgeTest {
    private val session = ShareSession<String>(EndedShareIds())
    private val ends = mutableListOf<Pair<String, ShareEnd>>()
    private val previews = mutableMapOf<Pair<String, Int>, SharePreview>()
    private val previewLookups = mutableListOf<Pair<String, Int>>()
    private val shareBridge = ShareBridge(session, { id, reason ->
        ends += id to reason
        session.end(id, reason)
    }) { id, index ->
        previewLookups += id to index
        previews[id to index] ?: SharePreview.Pending
    }

    private fun pending(id: String = "share-a", text: String = "Hello\nWorld", files: List<ShareFile> = emptyList()) =
        session.receive(PendingShare(id, files.map { "content://$id/${it.name}" }, files, text, hasTextFile = false))

    private fun request(shareId: Any?) = JSONObject().apply { if (shareId != null) put("shareId", shareId) }

    private fun appBridge(heartbeats: MutableList<Boolean> = mutableListOf(), withShare: Boolean = true) = AndroidAppBridge(
        { JSONObject().apply { shareBridge.state()?.let { put("share", it) } } },
        { _, _ -> }, { _, _ -> null },
        share = if (withShare) shareBridge::receive else null,
        shareHeartbeat = { supported ->
            heartbeats += supported
            session.heartbeat(supported)
        },
    )

    private fun heartbeat(bridge: AndroidAppBridge, share: Boolean): JSONObject = JSONObject(bridge.receive(JSONObject()
        .put("protocol", 1).put("id", "heartbeat").put("command", "menuVisibility").put("owner", "menu").put("visible", true)
        .apply { if (share) put("share", 1) }.toString()))

    @Test fun `outgoing link shares require a supported web URL`() {
        val shared = mutableListOf<String>()
        val bridge = AndroidAppBridge({ JSONObject() }, { _, _ -> }, { _, _ -> null }, shareLink = { shared.add(it) })
        val state = JSONObject(bridge.receive("""{"protocol":1,"id":"state","command":"getState"}"""))
        assertEquals(1, state.getJSONObject("state").getJSONObject("capabilities").getInt("shareLink"))

        fun shareLink(url: String): Boolean {
            val request = JSONObject().put("protocol", 1).put("id", "share").put("command", "link.share").put("url", url)
            return JSONObject(bridge.receive(request.toString())).getBoolean("ok")
        }

        val url = "https://example.com/a?x=1&y=2"
        assertTrue(shareLink(url))
        assertFalse(shareLink("file:///data/example"))
        assertFalse(shareLink("https://user:password@example.com"))
        assertEquals(listOf(url), shared)
    }

    @Test fun `text returns the combined text`() {
        pending(text = "Subject\nBody")
        val reply = shareBridge.receive("share.text", request("share-a"))
        assertNull(reply.error)
        assertEquals("Subject\nBody", reply.state!!.getString("text"))
        assertEquals("share-a", session.pending?.id)

        val wire = JSONObject(appBridge().receive("""{"protocol":1,"id":"t","command":"share.text","shareId":"share-a"}"""))
        assertTrue(wire.getBoolean("ok"))
        assertEquals("Subject\nBody", wire.getJSONObject("state").getString("text"))
    }

    @Test fun `text of a share without inline text is empty`() {
        pending(text = "", files = listOf(ShareFile("long.txt", 60_000)))
        assertEquals("", shareBridge.receive("share.text", request("share-a")).state!!.getString("text"))
    }

    @Test fun `text of an unknown id is an error`() {
        pending()
        for (shareId in listOf("share-b", 42, null)) {
            val reply = shareBridge.receive("share.text", request(shareId))
            assertNull(reply.state)
            assertEquals("android.share.errors.unknownShare", reply.error?.key)
        }
        val wire = JSONObject(appBridge().receive("""{"protocol":1,"id":"t","command":"share.text","shareId":"share-b"}"""))
        assertFalse(wire.getBoolean("ok"))
        assertEquals("android.share.errors.unknownShare", wire.getJSONObject("ui_message").getString("key"))
        assertEquals("share-a", session.pending?.id)
    }

    @Test fun `complete drops the matching share`() {
        pending()
        val reply = shareBridge.receive("share.complete", request("share-a"))
        assertNull(reply.error)
        assertNull(session.pending)
        assertEquals(listOf("share-a" to ShareEnd.COMPLETED), ends)
        assertTrue("share-a" in session.endedIds)
    }

    @Test fun `complete of an unknown id is ok`() {
        pending()
        for (shareId in listOf("share-b", 42, null)) assertNull(shareBridge.receive("share.complete", request(shareId)).error)
        assertEquals("share-a", session.pending?.id)
        assertTrue(ends.isEmpty())

        session.end("share-a", ShareEnd.COMPLETED)
        val wire = JSONObject(appBridge().receive("""{"protocol":1,"id":"c","command":"share.complete","shareId":"share-a"}"""))
        assertTrue(wire.getBoolean("ok"))
        assertFalse(wire.has("ui_message"))
    }

    @Test fun `cancel ends as cancelled`() {
        pending()
        assertNull(shareBridge.receive("share.cancel", request("share-b")).error)
        assertEquals("share-a", session.pending?.id)
        val wire = JSONObject(appBridge().receive("""{"protocol":1,"id":"c","command":"share.cancel","shareId":"share-a"}"""))
        assertTrue(wire.getBoolean("ok"))
        assertNull(session.pending)
        assertEquals(listOf("share-a" to ShareEnd.CANCELLED), ends)
    }

    @Test fun `state lists files with null metadata`() {
        assertNull(shareBridge.state())
        pending(text = "", files = listOf(ShareFile("photo.jpg", 1234, "image/jpeg"), ShareFile(null, null)))
        val state = shareBridge.state()!!
        assertEquals(setOf("id", "files", "hasText"), state.keys().asSequence().toSet())
        assertEquals("share-a", state.getString("id"))
        assertFalse(state.getBoolean("hasText"))
        val files = state.getJSONArray("files")
        assertEquals(2, files.length())
        assertEquals(setOf("name", "size", "mimeType"), files.getJSONObject(0).keys().asSequence().toSet())
        assertEquals("photo.jpg", files.getJSONObject(0).getString("name"))
        assertEquals(1234L, files.getJSONObject(0).getLong("size"))
        assertEquals("image/jpeg", files.getJSONObject(0).getString("mimeType"))
        assertTrue(files.getJSONObject(1).has("name"))
        assertTrue(files.getJSONObject(1).isNull("name"))
        assertTrue(files.getJSONObject(1).has("size"))
        assertTrue(files.getJSONObject(1).isNull("size"))
        assertTrue(files.getJSONObject(1).has("mimeType"))
        assertTrue(files.getJSONObject(1).isNull("mimeType"))
        // No URI and no text reach the page through the state.
        assertFalse(state.toString().contains("content://"))

        session.end("share-a", ShareEnd.COMPLETED)
        pending(id = "share-b", text = "Hi")
        assertTrue(shareBridge.state()!!.getBoolean("hasText"))
        assertFalse(shareBridge.state().toString().contains("Hi\""))
    }

    private val imageShare = listOf(
        ShareFile("photo.jpg", 1234, "image/jpeg"),
        ShareFile("notes.pdf", 99, "application/pdf"),
        ShareFile("scan.png", 77, "image/png"),
        ShareFile("unknown", null, null),
    )

    private fun preview(shareId: Any?, index: Any?): ShareReply =
        shareBridge.receive("share.preview", request(shareId).apply { if (index != null) put("index", index) })

    private fun ShareReply.status(): String = state!!.getString("status")

    @Test fun `preview returns a ready data url`() {
        pending(text = "", files = imageShare)
        previews["share-a" to 0] = SharePreview.Ready("data:image/jpeg;base64,AAAA")
        val reply = preview("share-a", 0)
        assertNull(reply.error)
        assertEquals(setOf("status", "dataUrl"), reply.state!!.keys().asSequence().toSet())
        assertEquals("ready", reply.status())
        assertEquals("data:image/jpeg;base64,AAAA", reply.state!!.getString("dataUrl"))
        assertEquals(listOf("share-a" to 0), previewLookups)

        val wire = JSONObject(appBridge().receive(
            """{"protocol":1,"id":"p","command":"share.preview","shareId":"share-a","index":0}"""))
        assertTrue(wire.getBoolean("ok"))
        assertEquals("ready", wire.getJSONObject("state").getString("status"))
        assertEquals("data:image/jpeg;base64,AAAA", wire.getJSONObject("state").getString("dataUrl"))
        assertEquals("share-a", session.pending?.id)
    }

    @Test fun `preview is pending while the job runs`() {
        pending(text = "", files = imageShare)
        val reply = preview("share-a", 2)
        assertNull(reply.error)
        assertEquals("pending", reply.status())
        assertEquals(setOf("status"), reply.state!!.keys().asSequence().toSet())
        assertEquals(listOf("share-a" to 2), previewLookups)
    }

    @Test fun `preview of a failed decode is none`() {
        pending(text = "", files = imageShare)
        previews["share-a" to 0] = SharePreview.None
        assertEquals("none", preview("share-a", 0).status())
        assertEquals(setOf("status"), preview("share-a", 0).state!!.keys().asSequence().toSet())
    }

    @Test fun `preview of a non image or a bad index is none without a lookup`() {
        pending(text = "", files = imageShare)
        for (index in listOf(1, 3, 4, -1, 99, "0", 0.5, null)) {
            val reply = preview("share-a", index)
            assertNull(reply.error)
            assertEquals(index.toString(), "none", reply.status())
        }
        assertTrue(previewLookups.isEmpty())
    }

    @Test fun `preview of an unknown share is an error`() {
        pending(text = "", files = imageShare)
        for (shareId in listOf("share-b", 42, null)) {
            val reply = preview(shareId, 0)
            assertNull(reply.state)
            assertEquals("android.share.errors.unknownShare", reply.error?.key)
        }
        session.end("share-a", ShareEnd.COMPLETED)
        assertEquals("android.share.errors.unknownShare", preview("share-a", 0).error?.key)
        assertTrue(previewLookups.isEmpty())
        val wire = JSONObject(appBridge().receive(
            """{"protocol":1,"id":"p","command":"share.preview","shareId":"share-a","index":0}"""))
        assertFalse(wire.getBoolean("ok"))
        assertEquals("android.share.errors.unknownShare", wire.getJSONObject("ui_message").getString("key"))
    }

    @Test fun `default preview lookup answers none`() {
        val bridge = ShareBridge(session, { _, _ -> })
        pending(text = "", files = imageShare)
        assertEquals("none", bridge.receive("share.preview", request("share-a").put("index", 0)).state!!.getString("status"))
    }

    @Test fun `bridge without share answers update app`() {
        val bridge = appBridge(withShare = false)
        for (command in listOf("share.text", "share.complete", "share.cancel", "share.preview")) {
            val reply = JSONObject(bridge.receive(JSONObject().put("protocol", 1).put("id", "s")
                .put("command", command).put("shareId", "share-a").toString()))
            assertFalse(reply.getBoolean("ok"))
            assertEquals("android.share.errors.updateApp", reply.getJSONObject("ui_message").getString("key"))
        }
        val unknown = JSONObject(bridge.receive("""{"protocol":1,"id":"s","command":"share.unknown"}"""))
        assertEquals("common.android.errors.actionFailed", unknown.getJSONObject("ui_message").getString("key"))
    }

    @Test fun `heartbeat reply carries only the share id`() {
        val heartbeats = mutableListOf<Boolean>()
        val bridge = appBridge(heartbeats)
        assertFalse(heartbeat(bridge, share = true).getJSONObject("state").has("share"))
        pending(files = listOf(ShareFile("photo.jpg", 1234)))
        val reply = heartbeat(bridge, share = true)
        assertTrue(reply.getBoolean("ok"))
        val share = reply.getJSONObject("state").getJSONObject("share")
        assertEquals(setOf("id"), share.keys().asSequence().toSet())
        assertEquals("share-a", share.getString("id"))
        assertEquals("share-a", session.pending?.id)
        assertEquals(listOf(true, true), heartbeats)
    }

    @Test fun `heartbeat without the share flag reports false before the reply is built`() {
        val heartbeats = mutableListOf<Boolean>()
        val bridge = appBridge(heartbeats)
        pending()
        val reply = heartbeat(bridge, share = false)
        assertTrue(reply.getBoolean("ok"))
        assertEquals(listOf(false), heartbeats)
        assertNull(session.pending)
        assertFalse(reply.getJSONObject("state").has("share"))
        // Only the exact number 1 counts as the flag.
        pending(id = "share-b")
        bridge.receive("""{"protocol":1,"id":"h","command":"menuVisibility","owner":"menu","visible":true,"share":"1"}""")
        assertEquals(listOf(false, false), heartbeats)
        assertNull(session.pending)
    }
}
