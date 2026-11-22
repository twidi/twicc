package com.twidi.twicc

import android.accessibilityservice.AccessibilityService
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import android.view.MotionEvent
import androidx.test.platform.app.InstrumentationRegistry
import com.twidi.twicc.browser.BrowserSession
import com.twidi.twicc.share.PendingShare
import com.twidi.twicc.share.ShareFile
import com.twidi.twicc.share.ShareIntents
import com.twidi.twicc.share.ShareSession
import com.twidi.twicc.share.SharedTextFiles
import com.twidi.twicc.share.shareToken
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.UUID
import java.util.concurrent.CopyOnWriteArrayList

/** The share token file prompt (spec 6.4): answered natively, never through the system picker. */
class ShareFilePromptTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context get() = instrumentation.targetContext
    private val shareId = UUID.randomUUID().toString()
    private val otherId = UUID.randomUUID().toString()
    private val firstContent = "a".repeat(3000)
    private val secondContent = "hello"

    /** Page buttons, by CSS top offset: each one clicks its input in a real tap handler. */
    private enum class Input(val top: Int) { TOKEN(20), SINGLE(110), OTHER(200), NORMAL(290) }

    private inner class Site : AutoCloseable {
        val server = MockWebServer()
        val events = CopyOnWriteArrayList<String>()
        init {
            val assets = instrumentation.context.assets
            val certificate = HeldCertificate.decode(assets.open("tts-cert.pem").bufferedReader().readText() +
                assets.open("tts-server-key.fixture").bufferedReader().readText())
            server.useHttps(HandshakeCertificates.Builder().heldCertificate(certificate).build().sslSocketFactory(), false)
            server.dispatcher = object : Dispatcher() {
                override fun dispatch(request: RecordedRequest): MockResponse {
                    if (request.requestUrl!!.encodedPath == "/event") {
                        events += request.requestUrl!!.queryParameter("value")!!
                        return MockResponse()
                    }
                    // No app bridge: a page without `share: 1` heartbeats would drop the pending share.
                    return MockResponse().setHeader("Content-Type", "text/html").setBody("""<!doctype html>
                        <meta name=viewport content="width=device-width,initial-scale=1">
                        <style>button{position:absolute;left:20px;width:250px;height:64px;font-size:20px}
                        input{display:none}</style>
                        <input id=token type=file multiple accept="${shareToken(shareId)}">
                        <input id=single type=file accept="${shareToken(shareId)}">
                        <input id=other type=file multiple accept="${shareToken(otherId)}">
                        <input id=normal type=file multiple>
                        <button style="top:${Input.TOKEN.top}px" onclick="document.getElementById('token').click()">Token</button>
                        <button style="top:${Input.SINGLE.top}px" onclick="document.getElementById('single').click()">Single</button>
                        <button style="top:${Input.OTHER.top}px" onclick="document.getElementById('other').click()">Other</button>
                        <button style="top:${Input.NORMAL.top}px" onclick="document.getElementById('normal').click()">Normal</button>
                        <script>
                        function report(value){fetch('/event?value='+encodeURIComponent(value))}
                        for(const input of document.querySelectorAll('input')){
                            input.addEventListener('change',()=>{
                                report(input.id+':change:'+[...input.files].map(f=>f.name+'/'+f.size).join(','));
                                input.value='';
                            });
                            input.addEventListener('cancel',()=>report(input.id+':cancel'));
                        }
                        report('ready');
                        </script>
                    """)
                }
            }
            server.start()
        }
        override fun close() = server.shutdown()
    }

    private class Fixture(val site: Site, val activity: BrowserActivity)

    private fun withPage(block: Fixture.() -> Unit) {
        prepareBrowserTestProfile()
        val backups = listOf("instances", "share").associateWith { name ->
            context.getSharedPreferences(name, Context.MODE_PRIVATE).let { it to it.all.toMap() }
        }
        val monitor = instrumentation.addMonitor(BrowserActivity::class.java.name, null, false)
        var activity: BrowserActivity? = null
        try {
            backups.values.forEach { (preferences, _) -> preferences.edit().clear().commit() }
            // Set the process-wide cleanup flag first: the activity must not delete the files below.
            SharedTextFiles.cleanOncePerProcess(context)
            val uris = listOf(
                SharedTextFiles.write(context, shareId, "first-shared.txt", firstContent),
                SharedTextFiles.write(context, shareId, "second-shared.txt", secondContent),
            )
            val share = PendingShare(
                id = shareId,
                uris = uris,
                files = listOf(ShareFile("first-shared.txt", 3000L), ShareFile("second-shared.txt", 5L)),
                text = "",
                hasTextFile = true,
            )
            Site().use { site ->
                val instance = InstanceStore(context).save(null, "Share prompt", site.server.url("/").toString())
                val intent = Intent(context, BrowserActivity::class.java).putExtra("instance", instance.id)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                context.startActivity(ShareIntents.putShare(intent, share))
                val started = instrumentation.waitForMonitorWithTimeout(monitor, 15_000) as BrowserActivity?
                assertTrue("No browser activity started", started != null)
                activity = started
                waitFor { "ready" in site.events }
                assertEquals(shareId, pendingId(started!!))
                Fixture(site, started).block()
            }
        } finally {
            // A failed run can leave the system picker on top of the next test.
            for (attempt in 1..5) {
                if (!pickerShown()) break
                instrumentation.uiAutomation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
                SystemClock.sleep(500)
            }
            instrumentation.runOnMainSync { activity?.let { if (!it.isDestroyed) it.finish() } }
            val deadline = SystemClock.elapsedRealtime() + 10_000
            while (activity?.isDestroyed == false && SystemClock.elapsedRealtime() < deadline) SystemClock.sleep(100)
            instrumentation.removeMonitor(monitor)
            SharedTextFiles.delete(context, shareId)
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

    private fun browser(activity: BrowserActivity): BrowserSession = BrowserActivity::class.java.getDeclaredField("browser")
        .apply { isAccessible = true }.get(activity) as BrowserSession

    @Suppress("UNCHECKED_CAST")
    private fun pendingId(activity: BrowserActivity): String? {
        var id: String? = null
        instrumentation.runOnMainSync {
            val shares = BrowserActivity::class.java.getDeclaredField("shares").apply { isAccessible = true }
                .get(activity) as ShareSession<Uri>
            id = shares.pending?.id
        }
        return id
    }

    /** A real tap: `input.click()` without a user gesture never reaches the native file prompt. */
    private fun Fixture.tap(input: Input) {
        var x = 0f; var y = 0f
        instrumentation.runOnMainSync {
            val view = browser(activity).view
            val location = IntArray(2); view.getLocationOnScreen(location)
            val density = context.resources.displayMetrics.density
            x = location[0] + 120 * density; y = location[1] + (input.top + 32) * density
        }
        val now = SystemClock.uptimeMillis()
        instrumentation.sendPointerSync(MotionEvent.obtain(now, now, MotionEvent.ACTION_DOWN, x, y, 0))
        instrumentation.sendPointerSync(MotionEvent.obtain(now, now + 60, MotionEvent.ACTION_UP, x, y, 0))
    }

    private fun pickerShown(): Boolean =
        instrumentation.uiAutomation.rootInActiveWindow?.packageName?.toString()?.contains("documentsui") == true

    private fun Fixture.awaitEvent(prefix: String): String {
        var event: String? = null
        waitFor {
            assertTrue("The system picker opened for a token prompt", !pickerShown() || prefix.startsWith("normal"))
            event = site.events.firstOrNull { it.startsWith(prefix) }
            event != null
        }
        site.events.remove(event)
        return event!!
    }

    @Test fun tokenInputReceivesTheSharedFilesWithoutTheSystemPicker() = withPage {
        val expected = "token:change:first-shared.txt/3000,second-shared.txt/5"
        tap(Input.TOKEN)
        assertEquals(expected, awaitEvent("token:"))
        // The share stays pending: a retry after a rollback gets the same files again.
        assertEquals(shareId, pendingId(activity))
        tap(Input.TOKEN)
        assertEquals(expected, awaitEvent("token:"))
        assertTrue(!pickerShown())
    }

    @Test fun singleTokenInputReceivesOnlyTheFirstFile() = withPage {
        tap(Input.SINGLE)
        assertEquals("single:change:first-shared.txt/3000", awaitEvent("single:"))
    }

    @Test fun tokenOfAnotherIdGetsCancel() = withPage {
        tap(Input.OTHER)
        assertEquals("other:cancel", awaitEvent("other:"))
        assertTrue(!pickerShown())
        assertEquals("A token of another share leaves the pending share alone", shareId, pendingId(activity))
    }

    @Test fun normalInputStillOpensTheSystemPicker() = withPage {
        tap(Input.NORMAL)
        waitFor { pickerShown() }
        instrumentation.uiAutomation.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
        assertEquals("normal:cancel", awaitEvent("normal:"))
        assertNotEquals(true, pickerShown())
        assertEquals(shareId, pendingId(activity))
    }

    private fun waitFor(check: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + 20_000
        while (!check()) {
            assertTrue("Share file prompt timed out", SystemClock.elapsedRealtime() < deadline)
            SystemClock.sleep(100)
        }
    }
}
