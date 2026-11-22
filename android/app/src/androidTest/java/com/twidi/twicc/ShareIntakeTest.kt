package com.twidi.twicc

import android.app.Activity
import android.app.AlertDialog
import android.app.Instrumentation
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
import android.provider.OpenableColumns
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.runner.lifecycle.ActivityLifecycleMonitorRegistry
import androidx.test.runner.lifecycle.Stage
import com.twidi.twicc.share.ShareActivity
import com.twidi.twicc.share.ShareIntents
import com.twidi.twicc.share.SharedTextFiles
import java.io.File
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The exported share entry point, up to the forwarded intent. No browser activity starts. */
class ShareIntakeTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context get() = instrumentation.targetContext

    /** Blocks only the hand-off targets, so the test's own share launch still runs. */
    private class Forwarded : Instrumentation.ActivityMonitor() {
        val latch = CountDownLatch(1)
        @Volatile var intent: Intent? = null

        override fun onStartActivity(intent: Intent): Instrumentation.ActivityResult? {
            val target = intent.component?.className
            if (target != BrowserActivity::class.java.name && target != MainActivity::class.java.name) return null
            this.intent = Intent(intent)
            latch.countDown()
            return Instrumentation.ActivityResult(Activity.RESULT_OK, null)
        }

        fun await(): Intent {
            assertTrue("No forwarded intent", latch.await(20, TimeUnit.SECONDS))
            return checkNotNull(intent)
        }
    }

    private fun withInstances(names: List<String>, block: (List<Instance>, Forwarded) -> Unit) {
        val preferences = context.getSharedPreferences("instances", Context.MODE_PRIVATE)
        val backup = preferences.all.toMap()
        val forwarded = Forwarded()
        instrumentation.addMonitor(forwarded)
        try {
            preferences.edit().clear().commit()
            val store = InstanceStore(context)
            val instances = names.mapIndexed { index, name -> store.save(null, name, "https://share-fixture-$index.example") }
            block(instances, forwarded)
        } finally {
            instrumentation.removeMonitor(forwarded)
            preferences.edit().clear().apply {
                backup.forEach { (key, value) -> when (value) {
                    is String -> putString(key, value)
                    is Set<*> -> putStringSet(key, value.filterIsInstance<String>().toSet())
                } }
            }.commit()
        }
    }

    private fun share(action: String = Intent.ACTION_SEND): Intent = Intent(action)
        .setClassName(context, ShareActivity::class.java.name)
        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)

    private fun textShare(text: String, subject: String? = null): Intent = share().setType("text/plain")
        .putExtra(Intent.EXTRA_TEXT, text)
        .apply { subject?.let { putExtra(Intent.EXTRA_SUBJECT, it) } }

    @Test fun textShareIsForwardedWithTheCombinedText() = withInstances(listOf("Only")) { instances, forwarded ->
        context.startActivity(textShare("Body of the shared page", "Page title"))
        val intent = forwarded.await()
        assertEquals(BrowserActivity::class.java.name, intent.component?.className)
        assertEquals(instances.single().id, intent.getStringExtra("instance"))
        val flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
        assertEquals(flags, intent.flags and flags)
        val share = checkNotNull(ShareIntents.read(intent))
        assertEquals("Page title\nBody of the shared page", share.text)
        assertFalse(share.hasTextFile)
        assertTrue(share.uris.isEmpty())
        assertTrue(Regex("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}").matches(share.id))
    }

    @Test fun largeTextBecomesAProviderFile() = withInstances(listOf("Only")) { _, forwarded ->
        val content = "a".repeat(60_000)
        context.startActivity(textShare(content))
        val share = ShareIntents.read(forwarded.await())!!
        try {
            assertTrue(share.hasTextFile)
            assertEquals("", share.text)
            val uri = share.uris.single()
            assertEquals("content", uri.scheme)
            assertEquals("${context.packageName}.shared-text", uri.authority)
            assertEquals("shared-text.txt", share.files.single().name)
            assertEquals(60_000L, share.files.single().size)
            assertEquals("text/plain", context.contentResolver.getType(uri))
            val read = context.contentResolver.openInputStream(uri)!!.use { it.readBytes().toString(Charsets.UTF_8) }
            assertEquals(content, read)
            context.contentResolver.query(uri, null, null, null, null)!!.use { cursor ->
                assertTrue(cursor.moveToFirst())
                assertEquals("shared-text.txt", cursor.getString(cursor.getColumnIndexOrThrow(OpenableColumns.DISPLAY_NAME)))
                assertEquals(60_000L, cursor.getLong(cursor.getColumnIndexOrThrow(OpenableColumns.SIZE)))
            }
        } finally {
            SharedTextFiles.delete(context, share.id)
        }
    }

    @Test fun intakeRecordsTheMimeTypeOfEachFile() = withInstances(listOf("Only")) { _, forwarded ->
        val photo = Uri.parse("content://${instrumentation.context.packageName}.share-image/photo.jpg")
        context.startActivity(share().setType("image/jpeg")
            .putExtra(Intent.EXTRA_STREAM, photo)
            .putExtra(Intent.EXTRA_TEXT, "a".repeat(60_000))
            .apply { clipData = ClipData.newRawUri(null, photo) }
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        val share = ShareIntents.read(forwarded.await())!!
        try {
            assertTrue(share.hasTextFile)
            assertEquals(listOf("photo.jpg", "shared-text.txt"), share.files.map { it.name })
            // The provider's getType for the image, the text file's own type for the large text.
            assertEquals(listOf("image/jpeg", "text/plain"), share.files.map { it.mimeType })
        } finally {
            SharedTextFiles.delete(context, share.id)
        }
    }

    @Test fun ownProviderUriIsRejected() = withInstances(listOf("Only")) { _, forwarded ->
        val sound = Uri.parse("content://${context.packageName}.notification-sounds/beep")
        val text = Uri.parse("content://${context.packageName}.shared-text/00000000-0000-0000-0000-000000000000/x.txt")
        val clip = ClipData.newRawUri(null, sound).apply { addItem(ClipData.Item(text)) }
        context.startActivity(share(Intent.ACTION_SEND_MULTIPLE).setType("*/*")
            .putParcelableArrayListExtra(Intent.EXTRA_STREAM, arrayListOf(sound, text))
            .putExtra(Intent.EXTRA_TEXT, "kept")
            .apply { clipData = clip }
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
        val share = ShareIntents.read(forwarded.await())!!
        assertTrue(share.uris.isEmpty())
        assertTrue(share.files.isEmpty())
        assertEquals("kept", share.text)
    }

    @Test fun chooserPreselectsTheLastInstanceAndCancelForwardsNothing() =
        withInstances(listOf("First", "Second")) { instances, forwarded ->
            val store = InstanceStore(context)
            store.select(instances[1])
            val monitor = instrumentation.addMonitor(ShareActivity::class.java.name, null, false)
            var activity: ShareActivity? = null
            try {
                context.startActivity(textShare("chooser"))
                activity = instrumentation.waitForMonitorWithTimeout(monitor, 15_000) as ShareActivity
                var dialog: AlertDialog? = null
                waitFor {
                    instrumentation.runOnMainSync { dialog = chooser(activity)?.takeIf { it.isShowing } }
                    dialog != null
                }
                var checked = -1
                instrumentation.runOnMainSync { checked = dialog!!.listView.checkedItemPosition }
                assertEquals(store.all().indexOfFirst { it.id == store.last()?.id }, checked)
                assertEquals(instances[1].id, store.all()[checked].id)
                instrumentation.runOnMainSync { dialog!!.getButton(AlertDialog.BUTTON_NEGATIVE).performClick() }
                waitFor { activity.isDestroyed }
                assertNull(forwarded.intent)
                assertEquals(1L, forwarded.latch.count)
            } finally {
                instrumentation.removeMonitor(monitor)
                activity?.let { instrumentation.runOnMainSync { if (!it.isDestroyed) it.finish() } }
            }
        }

    @Test fun orphanTextFilesAreCleanedAtTheFirstIntakeOfAProcess() = withInstances(listOf("Only")) { _, forwarded ->
        SharedTextFiles.resetCleanFlagForTests()
        val stale = File(context.cacheDir, "shared-text/x").apply { mkdirs() }
        File(stale, "stale.txt").writeText("stale")
        context.startActivity(textShare("cleanup"))
        forwarded.await()
        assertFalse(stale.exists())
    }

    @Test fun backDuringASlowIntakeHandsNothingOff() = withInstances(listOf("Only")) { _, forwarded ->
        slowIntake(forwarded) { activity, worker ->
            instrumentation.runOnMainSync {
                // What Back does. The finish schedules a destroy; the intake result is posted before it runs.
                activity.finish()
                slow(SlowShareProvider.RELEASE)
                worker.join(10_000)
            }
        }
    }

    @Test fun homeDuringASlowIntakeHandsNothingOff() = withInstances(listOf("Only")) { _, forwarded ->
        slowIntake(forwarded) { activity, worker ->
            context.startActivity(Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            waitFor { stage(activity).let { it == Stage.STOPPED || it == Stage.DESTROYED } }
            instrumentation.runOnMainSync {
                slow(SlowShareProvider.RELEASE)
                worker.join(10_000)
            }
        }
    }

    @Test fun screenOffDuringASlowIntakeDefersTheHandOffUntilVisible() = withInstances(listOf("Only")) { _, forwarded ->
        val uri = Uri.parse("content://$slowAuthority/slow.txt")
        slow(SlowShareProvider.ARM)
        val monitor = instrumentation.addMonitor(ShareActivity::class.java.name, null, false)
        var activity: ShareActivity? = null
        try {
            context.startActivity(share().setType("text/plain").putExtra(Intent.EXTRA_STREAM, uri)
                .apply { clipData = ClipData.newRawUri(null, uri) }
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
            activity = instrumentation.waitForMonitorWithTimeout(monitor, 15_000) as ShareActivity
            waitFor { slow(SlowShareProvider.QUERIES)?.getInt(SlowShareProvider.QUERIES) == 1 }
            val worker = Thread.getAllStackTraces().keys.single { it.name == "twicc-share-intake" && it.isAlive }
            // Sleep stops a noHistory activity without finishing it.
            shell("input keyevent KEYCODE_SLEEP")
            waitFor { stage(activity) == Stage.STOPPED }
            slow(SlowShareProvider.RELEASE)
            worker.join(10_000)
            instrumentation.waitForIdleSync()
            assertNull("No hand-off from an invisible activity", forwarded.intent)
            shell("input keyevent KEYCODE_WAKEUP")
            shell("wm dismiss-keyguard")
            val share = ShareIntents.read(forwarded.await())!!
            assertEquals(listOf(uri), share.uris)
        } finally {
            slow(SlowShareProvider.RELEASE)
            shell("input keyevent KEYCODE_WAKEUP")
            shell("wm dismiss-keyguard")
            instrumentation.removeMonitor(monitor)
            activity?.let { instrumentation.runOnMainSync { if (!it.isDestroyed) it.finish() } }
        }
    }

    private fun stage(activity: ShareActivity): Stage? {
        var stage: Stage? = null
        instrumentation.runOnMainSync { stage = ActivityLifecycleMonitorRegistry.getInstance().getLifecycleStageOf(activity) }
        return stage
    }

    private fun shell(command: String) {
        instrumentation.uiAutomation.executeShellCommand(command).use { descriptor ->
            android.os.ParcelFileDescriptor.AutoCloseInputStream(descriptor).use { it.readBytes() }
        }
    }

    /**
     * Starts a share whose file query blocks in [SlowShareProvider] and whose large text needs a file, runs
     * [leave] while the intake waits, then checks that nothing was handed off and no text file is left.
     */
    private fun slowIntake(forwarded: Forwarded, leave: (ShareActivity, Thread) -> Unit) {
        val textRoot = File(context.cacheDir, "shared-text")
        val before = textRoot.list()?.toSet().orEmpty()
        val uri = Uri.parse("content://$slowAuthority/slow.txt")
        slow(SlowShareProvider.ARM)
        val monitor = instrumentation.addMonitor(ShareActivity::class.java.name, null, false)
        var activity: ShareActivity? = null
        try {
            context.startActivity(share().setType("text/plain")
                .putExtra(Intent.EXTRA_STREAM, uri)
                .putExtra(Intent.EXTRA_TEXT, "a".repeat(60_000))
                .apply { clipData = ClipData.newRawUri(null, uri) }
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
            activity = instrumentation.waitForMonitorWithTimeout(monitor, 15_000) as ShareActivity
            waitFor { slow(SlowShareProvider.QUERIES)?.getInt(SlowShareProvider.QUERIES) == 1 }
            val worker = Thread.getAllStackTraces().keys.single { it.name == "twicc-share-intake" && it.isAlive }
            leave(activity, worker)
            waitFor { activity.isDestroyed }
            // A result posted after the destroy still runs: let it finish before checking the files.
            instrumentation.waitForIdleSync()
            assertNull(forwarded.intent)
            assertEquals(1L, forwarded.latch.count)
            assertEquals(before, textRoot.list()?.toSet().orEmpty())
        } finally {
            slow(SlowShareProvider.RELEASE)
            instrumentation.removeMonitor(monitor)
            activity?.let { instrumentation.runOnMainSync { if (!it.isDestroyed) it.finish() } }
        }
    }

    private val slowAuthority get() = "${instrumentation.context.packageName}.slow-share"

    private fun slow(method: String): Bundle? =
        context.contentResolver.call(Uri.parse("content://$slowAuthority"), method, null, null)

    private fun chooser(activity: ShareActivity): AlertDialog? = ShareActivity::class.java.getDeclaredField("chooser")
        .apply { isAccessible = true }.get(activity) as AlertDialog?

    private fun waitFor(check: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + 20_000
        while (!check()) {
            assertTrue("Share intake timed out", SystemClock.elapsedRealtime() < deadline)
            SystemClock.sleep(100)
        }
    }
}
