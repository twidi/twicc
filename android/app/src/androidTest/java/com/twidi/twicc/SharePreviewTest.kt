package com.twidi.twicc

import android.content.Context
import android.content.Intent
import android.graphics.BitmapFactory
import android.net.Uri
import android.os.SystemClock
import androidx.test.platform.app.InstrumentationRegistry
import com.twidi.twicc.share.PendingShare
import com.twidi.twicc.share.ShareBridge
import com.twidi.twicc.share.ShareFile
import com.twidi.twicc.share.ShareIntents
import com.twidi.twicc.share.PREVIEW_MAX_BYTES
import com.twidi.twicc.share.ShareReply
import java.io.File
import java.util.Base64
import java.util.UUID
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Image previews of a pending share (spec 6.11): generated off the activity thread, read by `share.preview`. */
class SharePreviewTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context get() = instrumentation.targetContext
    private val authority get() = "${instrumentation.context.packageName}.share-image"

    private fun uri(name: String): Uri = Uri.parse("content://$authority/$name")

    private fun share(vararg entries: Pair<String, String?>, id: String = UUID.randomUUID().toString()) = PendingShare(
        id = id,
        uris = entries.map { uri(it.first) },
        files = entries.map { ShareFile(it.first, null, it.second) },
        text = "",
        hasTextFile = false,
    )

    private fun previewDirectory(id: String) = File(context.cacheDir, "share-previews/$id")

    private fun withActivity(share: PendingShare<Uri>, block: (BrowserActivity) -> Unit) {
        prepareBrowserTestProfile()
        val backups = listOf("instances", "share").associateWith { name ->
            context.getSharedPreferences(name, Context.MODE_PRIVATE).let { it to it.all.toMap() }
        }
        val monitor = instrumentation.addMonitor(BrowserActivity::class.java.name, null, false)
        var activity: BrowserActivity? = null
        try {
            backups.values.forEach { (preferences, _) -> preferences.edit().clear().commit() }
            // No server: the loading error panel sends no heartbeat, so the share stays pending.
            val instance = InstanceStore(context).save(null, "Share preview", "https://share-preview.example")
            val intent = Intent(context, BrowserActivity::class.java).putExtra("instance", instance.id)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            context.startActivity(ShareIntents.putShare(intent, share))
            activity = instrumentation.waitForMonitorWithTimeout(monitor, 15_000) as BrowserActivity?
            assertNotNull("No browser activity started", activity)
            waitFor { pendingState(activity!!)?.getString("id") == share.id }
            block(activity!!)
        } finally {
            instrumentation.runOnMainSync { activity?.let { if (!it.isDestroyed) it.finish() } }
            val deadline = SystemClock.elapsedRealtime() + 10_000
            while (activity?.isDestroyed == false && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(100)
            instrumentation.removeMonitor(monitor)
            backups.values.forEach { (preferences, backup) ->
                preferences.edit().clear().apply {
                    backup.forEach { (key, value) -> when (value) {
                        is String -> putString(key, value)
                        is Set<*> -> putStringSet(key, value.filterIsInstance<String>().toSet())
                    } }
                }.commit()
            }
        }
    }

    @Suppress("UNCHECKED_CAST")
    private fun bridge(activity: BrowserActivity): ShareBridge<Uri> = BrowserActivity::class.java
        .getDeclaredField("shareBridge").apply { isAccessible = true }.get(activity) as ShareBridge<Uri>

    private fun pendingState(activity: BrowserActivity): JSONObject? {
        var state: JSONObject? = null
        instrumentation.runOnMainSync { state = bridge(activity).state() }
        return state
    }

    /** `share.preview` on the activity thread, as the engines call it. */
    private fun preview(activity: BrowserActivity, shareId: String, index: Int): ShareReply {
        var reply: ShareReply? = null
        instrumentation.runOnMainSync {
            reply = bridge(activity).receive("share.preview", JSONObject().put("shareId", shareId).put("index", index))
        }
        return checkNotNull(reply)
    }

    private fun settled(activity: BrowserActivity, shareId: String, index: Int): JSONObject {
        var state: JSONObject? = null
        // Long enough for the large PNG fixture: encoded, halved and encoded again on the emulator.
        waitFor(60_000) {
            state = preview(activity, shareId, index).state
            state?.getString("status") != "pending"
        }
        return checkNotNull(state)
    }

    private fun bytes(dataUrl: String, type: String): ByteArray {
        val prefix = "data:$type;base64,"
        assertTrue(dataUrl.take(40), dataUrl.startsWith(prefix))
        return Base64.getDecoder().decode(dataUrl.removePrefix(prefix))
    }

    private fun decode(dataUrl: String, type: String): android.graphics.Bitmap {
        val bytes = bytes(dataUrl, type)
        return checkNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size)) { "Undecodable preview" }
    }

    /** The preview thread of [shareId], while it runs. */
    private fun previewThread(shareId: String): Thread =
        Thread.getAllStackTraces().keys.single { it.name == "twicc-share-preview-$shareId" }

    private val gate get() = Uri.parse("content://$authority")

    private fun gate(method: String) = context.contentResolver.call(gate, method, null, null)

    private fun awaitBlockedOpen() = waitFor {
        gate(ShareImageProvider.SLOW_OPENS)?.getInt(ShareImageProvider.SLOW_OPENS) == 1
    }

    private fun cancel(activity: BrowserActivity, shareId: String) = instrumentation.runOnMainSync {
        assertNull(bridge(activity).receive("share.cancel", JSONObject().put("shareId", shareId)).error)
    }

    @Test fun mimeTypesCrossTheShareIntent() {
        val sent = share("photo.jpg" to "image/jpeg", "notes.txt" to null)
        val read = checkNotNull(ShareIntents.read(ShareIntents.putShare(Intent(), sent)))
        assertEquals(sent.files, read.files)
        assertEquals(listOf("image/jpeg", null), read.files.map { it.mimeType })
        // Optional metadata: a missing or inconsistent list keeps the share, without types.
        for (mimeTypes in listOf(null, arrayListOf("image/jpeg"))) {
            val intent = ShareIntents.putShare(Intent(), sent)
            if (mimeTypes == null) intent.removeExtra(ShareIntents.EXTRA_FILE_MIME_TYPES)
            else intent.putStringArrayListExtra(ShareIntents.EXTRA_FILE_MIME_TYPES, mimeTypes)
            val kept = checkNotNull(ShareIntents.read(intent)) { "Share dropped for $mimeTypes" }
            assertEquals(sent.uris, kept.uris)
            assertEquals(listOf(null, null), kept.files.map { it.mimeType })
        }
    }

    @Test fun imagesGetDownscaledPreviews() {
        val shared = share(
            "photo.jpg" to "image/jpeg",
            "logo.png" to "image/png",
            "broken.jpg" to "image/jpeg",
            "notes.txt" to "text/plain",
            "screenshot.png" to "image/png",
            "noise.png" to "image/png",
        )
        withActivity(shared) { activity ->
            val files = pendingState(activity)!!.getJSONArray("files")
            assertEquals("image/jpeg", files.getJSONObject(0).getString("mimeType"))
            assertEquals("text/plain", files.getJSONObject(3).getString("mimeType"))

            // 3000x1200 with EXIF "rotate 90": displayed 1200x3000, long edge down to 2048.
            val photo = settled(activity, shared.id, 0)
            assertEquals("ready", photo.getString("status"))
            val bitmap = decode(photo.getString("dataUrl"), "image/jpeg")
            assertEquals(2048, bitmap.height)
            assertEquals(819, bitmap.width)

            // Within the limit: never upscaled. Alpha: a PNG.
            val logo = settled(activity, shared.id, 1)
            assertEquals("ready", logo.getString("status"))
            val png = decode(logo.getString("dataUrl"), "image/png")
            assertEquals(300, png.width)
            assertEquals(200, png.height)
            assertTrue(png.hasAlpha())

            assertEquals("none", settled(activity, shared.id, 2).getString("status"))
            assertEquals("none", settled(activity, shared.id, 3).getString("status"))

            // An RGBA PNG without a transparent pixel: a JPEG.
            val screenshot = settled(activity, shared.id, 4)
            assertEquals("ready", screenshot.getString("status"))
            val opaque = decode(screenshot.getString("dataUrl"), "image/jpeg")
            assertEquals(400, opaque.width)
            assertEquals(300, opaque.height)

            // Above the budget: halved until it fits, still a PNG (it has transparent pixels).
            val noise = settled(activity, shared.id, 5)
            assertEquals("ready", noise.getString("status"))
            val encoded = bytes(noise.getString("dataUrl"), "image/png")
            assertTrue("${encoded.size} bytes", encoded.size <= PREVIEW_MAX_BYTES)
            val halved = checkNotNull(BitmapFactory.decodeByteArray(encoded, 0, encoded.size))
            assertEquals(600, halved.width)
            assertEquals(600, halved.height)

            assertEquals(setOf("0.dataurl", "1.dataurl", "4.dataurl", "5.dataurl"), previewDirectory(shared.id).list()?.toSet())

            // The end of the share deletes its previews; the id is no longer the pending share.
            var cancel: ShareReply? = null
            instrumentation.runOnMainSync {
                cancel = bridge(activity).receive("share.cancel", JSONObject().put("shareId", shared.id))
            }
            assertNull(cancel?.error)
            assertFalse(previewDirectory(shared.id).exists())
            assertEquals("android.share.errors.unknownShare", preview(activity, shared.id, 0).error?.key)
        }
    }

    @Test fun aStuckShareDoesNotBlockTheNextOneAndLeavesNoPreview() {
        val stuck = share("stuck.jpg" to "image/jpeg", "photo.jpg" to "image/jpeg")
        gate(ShareImageProvider.ARM)
        try {
            withActivity(stuck) { activity ->
                awaitBlockedOpen()
                val worker = previewThread(stuck.id)
                // A new share replaces the stuck one: its previews come while the stuck open still blocks.
                val next = share("photo.jpg" to "image/jpeg")
                context.startActivity(ShareIntents.forward(context, InstanceStore(context).last()!!.id, next))
                waitFor { pendingState(activity)?.getString("id") == next.id }
                assertEquals("ready", settled(activity, next.id, 0).getString("status"))
                assertTrue("The stuck open ignores the cancel", worker.isAlive)
                gate(ShareImageProvider.RELEASE)
                worker.join(20_000)
                assertFalse(worker.isAlive)
                assertFalse("The ended share left a preview", previewDirectory(stuck.id).exists())
            }
        } finally {
            gate(ShareImageProvider.RELEASE)
        }
    }

    @Test fun anEndCancelsABlockedProviderOpen() {
        val slow = share("slow.jpg" to "image/jpeg", "photo.jpg" to "image/jpeg")
        gate(ShareImageProvider.ARM)
        try {
            withActivity(slow) { activity ->
                awaitBlockedOpen()
                val worker = previewThread(slow.id)
                assertEquals("pending", preview(activity, slow.id, 0).state?.getString("status"))
                cancel(activity, slow.id)
                // No release: only the cancel of the open lets the job end.
                worker.join(10_000)
                assertFalse("The cancel did not reach the provider open", worker.isAlive)
                assertFalse(previewDirectory(slow.id).exists())
            }
        } finally {
            gate(ShareImageProvider.RELEASE)
        }
    }

    @Test fun aRecreationEndsThePreviewsOfTheInterruptedShare() {
        val shared = share("photo.jpg" to "image/jpeg")
        withActivity(shared) { activity ->
            assertEquals("ready", settled(activity, shared.id, 0).getString("status"))
            assertTrue(previewDirectory(shared.id).isDirectory)
            val monitor = instrumentation.addMonitor(BrowserActivity::class.java.name, null, false)
            try {
                instrumentation.runOnMainSync { activity.recreate() }
                val recreated = instrumentation.waitForMonitorWithTimeout(monitor, 15_000) as BrowserActivity?
                assertNotNull("No recreated activity", recreated)
                try {
                    waitFor { !previewDirectory(shared.id).exists() }
                    assertNull(pendingState(recreated!!))
                } finally {
                    instrumentation.runOnMainSync { if (recreated?.isDestroyed == false) recreated.finish() }
                }
            } finally {
                instrumentation.removeMonitor(monitor)
            }
        }
    }

    private fun waitFor(timeoutMs: Long = 20_000, check: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        while (!check()) {
            assertTrue("Share preview timed out", SystemClock.elapsedRealtime() < deadline)
            SystemClock.sleep(100)
        }
    }
}
