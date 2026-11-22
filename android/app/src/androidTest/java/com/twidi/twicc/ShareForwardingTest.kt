package com.twidi.twicc

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import androidx.test.platform.app.InstrumentationRegistry
import com.twidi.twicc.share.PendingShare
import com.twidi.twicc.share.ShareFile
import com.twidi.twicc.share.ShareIntents
import com.twidi.twicc.share.ShareSession
import com.twidi.twicc.share.ShareStore
import com.twidi.twicc.share.SharedTextFiles
import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** The pending share of `BrowserActivity`: intake, forward to another instance, replay guard, drop, interruption. */
class ShareForwardingTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private val context get() = instrumentation.targetContext

    private class Fixture(val instances: List<Instance>) {
        val opened = mutableListOf<BrowserActivity>()
    }

    private fun withInstances(count: Int, block: Fixture.() -> Unit) {
        prepareBrowserTestProfile()
        val backups = listOf("instances", "share").associateWith { name ->
            context.getSharedPreferences(name, Context.MODE_PRIVATE).let { it to it.all.toMap() }
        }
        var fixture: Fixture? = null
        try {
            backups.values.forEach { (preferences, _) -> preferences.edit().clear().commit() }
            val store = InstanceStore(context)
            fixture = Fixture((0 until count).map { store.save(null, "Share $it", "https://share-forward-$it.example") })
            fixture.block()
        } finally {
            fixture?.let { opened -> instrumentation.runOnMainSync { opened.opened.forEach { if (!it.isDestroyed) it.finish() } } }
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

    private fun share(id: String = UUID.randomUUID().toString(), textFile: Uri? = null) = PendingShare(
        id = id,
        uris = listOfNotNull(textFile),
        files = listOfNotNull(textFile?.let { ShareFile("shared-text.txt", 4L) }),
        text = if (textFile == null) "shared text" else "",
        hasTextFile = textFile != null,
    )

    /** A standard launch, as `switchInstance` does: a new activity, `onCreate` reads the share. */
    private fun launch(instanceId: String, share: PendingShare<Uri>? = null) {
        val intent = Intent(context, BrowserActivity::class.java).putExtra("instance", instanceId)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (share != null) ShareIntents.putShare(intent, share)
        context.startActivity(intent)
    }

    private fun Fixture.await(block: () -> Unit): BrowserActivity {
        val monitor = instrumentation.addMonitor(BrowserActivity::class.java.name, null, false)
        try {
            block()
            val activity = instrumentation.waitForMonitorWithTimeout(monitor, 15_000) as BrowserActivity?
            assertTrue("No browser activity started", activity != null)
            opened += activity!!
            return activity
        } finally {
            instrumentation.removeMonitor(monitor)
        }
    }

    @Suppress("UNCHECKED_CAST")
    private fun shares(activity: BrowserActivity): ShareSession<Uri> {
        var value: ShareSession<Uri>? = null
        instrumentation.runOnMainSync {
            value = BrowserActivity::class.java.getDeclaredField("shares").apply { isAccessible = true }
                .get(activity) as ShareSession<Uri>
        }
        return checkNotNull(value)
    }

    private fun pendingId(activity: BrowserActivity): String? {
        var id: String? = null
        val session = shares(activity)
        instrumentation.runOnMainSync { id = session.pending?.id }
        return id
    }

    private fun ended(id: String): Boolean = id in ShareStore(context).load()

    @Test fun shareForAnotherInstanceIsForwarded() = withInstances(2) {
        val own = share()
        val first = await { launch(instances[0].id, own) }
        waitFor { pendingId(first) == own.id }
        val forwarded = share()
        // What ShareActivity sends: it reaches the activity on top through onNewIntent.
        val second = await { context.startActivity(ShareIntents.forward(context, instances[1].id, forwarded)) }
        assertTrue(second !== first)
        waitFor { first.isDestroyed }
        waitFor { pendingId(second) == forwarded.id }
        assertEquals(instances[1].id, InstanceStore(context).last()?.id)
        assertTrue("The replaced share joins the replay guard", ended(own.id))
        assertFalse("A forward is not an end", ended(forwarded.id))
    }

    @Test fun replayedShareIdIsIgnored() = withInstances(1) {
        val old = share()
        ShareStore(context).record(listOf(old.id))
        val activity = await { launch(instances[0].id, old) }
        instrumentation.waitForIdleSync()
        assertNull(pendingId(activity))
        val current = share()
        context.startActivity(ShareIntents.forward(context, instances[0].id, current))
        waitFor { pendingId(activity) == current.id }
        // The intent of an ended share again, now through onNewIntent: the current share stays.
        context.startActivity(ShareIntents.forward(context, instances[0].id, old))
        instrumentation.waitForIdleSync()
        SystemClock.sleep(500)
        assertEquals(current.id, pendingId(activity))
        assertFalse(activity.isFinishing)
    }

    @Test fun missingInstanceDropsTheShare() = withInstances(1) {
        // Set the process-wide cleanup flag first: the activity must delete this file itself.
        SharedTextFiles.cleanOncePerProcess(context)
        val id = UUID.randomUUID().toString()
        val uri = SharedTextFiles.write(context, id, "shared-text.txt", "text")
        val file = checkNotNull(SharedTextFiles.file(context, id, "shared-text.txt"))
        val dropped = share(id, uri)
        val activity = await { launch("missing-instance", dropped) }
        waitFor { activity.isDestroyed }
        assertTrue(ended(id))
        assertFalse(file.exists())
        // The same drop through onNewIntent, on a live activity of an existing instance.
        val live = await { launch(instances[0].id) }
        instrumentation.waitForIdleSync()
        val other = share()
        context.startActivity(ShareIntents.forward(context, "missing-instance", other))
        waitFor { ended(other.id) }
        assertNull(pendingId(live))
        assertFalse(live.isFinishing)
    }

    @Test fun recreationReportsTheShareAsInterrupted() = withInstances(1) {
        val interrupted = share()
        val activity = await { launch(instances[0].id, interrupted) }
        waitFor { pendingId(activity) == interrupted.id }
        val recreated = await { instrumentation.runOnMainSync { activity.recreate() } }
        assertTrue(recreated !== activity)
        waitFor { activity.isDestroyed }
        instrumentation.waitForIdleSync()
        assertNull(pendingId(recreated))
        assertTrue(ended(interrupted.id))
    }

    private fun waitFor(check: () -> Boolean) {
        val deadline = SystemClock.elapsedRealtime() + 20_000
        while (!check()) {
            assertTrue("Share forwarding timed out", SystemClock.elapsedRealtime() < deadline)
            SystemClock.sleep(100)
        }
    }
}
