package com.twidi.twicc.share

import android.content.ContentResolver
import android.content.Context
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.net.Uri
import android.os.CancellationSignal
import android.os.Process
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileNotFoundException
import java.util.Base64
import java.util.concurrent.Callable
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CountDownLatch
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

/**
 * Previews of the shared images (spec 6.11), written as `cacheDir/share-previews/<shareId>/<index>.dataurl`:
 * the whole `data:image/…;base64,…` URL, ready for the bridge reply.
 *
 * The page cannot read the shared `content://` URIs: only this side holds the read grant. Each share
 * gets its own background thread, which decodes its images once, downscaled, encodes them and builds
 * their data URLs. `share.preview` runs on the activity thread: it only reads a ready string.
 *
 * Lifetime: [end] at every end of the share (and for ids recorded without being pending) cancels its
 * job (and a provider open still running) and deletes its directory. A job never writes after [end]:
 * the check and the write share the job lock. Orphans of a dead process go once per process
 * ([cleanOncePerProcess]); every job waits for that cleanup before its first write.
 */
object SharePreviews {
    private const val DIRECTORY = "share-previews"
    private const val SUFFIX = ".dataurl"
    private val SHARE_ID = Regex("[0-9a-f-]{1,64}")

    // Process-wide: the first BrowserActivity of a process removes the previews of a dead process.
    private val cleaned = AtomicBoolean(false)
    private val cleanedUp = CountDownLatch(1)
    private val jobs = ConcurrentHashMap<String, Job>()

    private class Job(val directory: File, val targets: List<Int>) {
        // Guarded by this job: set by end(), read before each write.
        @Volatile var cancelled = false
        // Cancels a provider open still running when the share ends.
        val signal = CancellationSignal()
        val ready = ConcurrentHashMap<Int, File>()
        val failed: MutableSet<Int> = ConcurrentHashMap.newKeySet()
    }

    /**
     * Starts the preview job of [share] on its own thread: a provider that blocks holds only this
     * share's previews, never the next share's.
     */
    fun start(context: Context, share: PendingShare<Uri>) {
        if (!SHARE_ID.matches(share.id)) return
        val targets = share.files.indices.filter { isPreviewableMimeType(share.files[it].mimeType) }
        if (targets.isEmpty()) return
        cleanOncePerProcess(context)
        val job = Job(File(root(context), share.id), targets)
        if (jobs.putIfAbsent(share.id, job) != null) return
        val resolver = context.applicationContext.contentResolver
        thread(name = "twicc-share-preview-${share.id}", isDaemon = true) {
            Process.setThreadPriority(Process.THREAD_PRIORITY_BACKGROUND)
            awaitCleanup()
            for (index in targets) {
                if (job.cancelled) return@thread
                val dataUrl = try {
                    render(resolver, share.uris[index], job)
                } catch (error: Exception) {
                    // Unreadable URI, cancelled open, unsupported format, revoked grant: no preview for this file only.
                    null
                } catch (error: OutOfMemoryError) {
                    null
                }
                if (dataUrl == null || !write(job, index, dataUrl)) job.failed.add(index)
            }
        }
    }

    /** The preview of image [index] of [shareId]: ready (a data URL), pending, or none. Only reads. */
    fun status(shareId: String, index: Int): SharePreview {
        val job = jobs[shareId] ?: return SharePreview.None
        if (index !in job.targets) return SharePreview.None
        job.ready[index]?.let { file ->
            return try {
                SharePreview.Ready(file.readText(Charsets.US_ASCII))
            } catch (error: Exception) {
                // Deleted meanwhile (the share ended), or unreadable.
                SharePreview.None
            }
        }
        return if (index in job.failed) SharePreview.None else SharePreview.Pending
    }

    /** Cancels the job of [shareId] and deletes its previews. Safe for an id without a job. */
    fun end(context: Context, shareId: String) {
        if (!SHARE_ID.matches(shareId)) return
        val directory = File(root(context), shareId)
        val job = jobs.remove(shareId)
        if (job == null) {
            directory.deleteRecursively()
            return
        }
        synchronized(job) {
            job.cancelled = true
            directory.deleteRecursively()
        }
        // Outside the lock: a cancel can call into the provider process.
        job.signal.cancel()
    }

    /** Deletes everything under `cacheDir/share-previews/`, once per process, off the main thread. */
    fun cleanOncePerProcess(context: Context) {
        if (!cleaned.compareAndSet(false, true)) return
        val root = root(context)
        thread(name = "twicc-share-preview-cleanup", isDaemon = true) {
            try {
                root.deleteRecursively()
            } finally {
                cleanedUp.countDown()
            }
        }
    }

    private fun awaitCleanup() {
        while (true) {
            try {
                cleanedUp.await()
                return
            } catch (error: InterruptedException) {
                // Nothing interrupts this thread on purpose: keep waiting, the cleanup always ends.
            }
        }
    }

    /** The data URL of the downscaled image, or `null` when the share ended meanwhile. EXIF orientation applies. */
    private fun render(resolver: ContentResolver, uri: Uri, job: Job): String? {
        val descriptor = resolver.openAssetFileDescriptor(uri, "r", job.signal)
            ?: throw FileNotFoundException("No preview source")
        val decoded = descriptor.use { source ->
            ImageDecoder.decodeBitmap(ImageDecoder.createSource(Callable { source })) { decoder, info, _ ->
                val target = previewTargetSize(info.size.width, info.size.height)
                decoder.setTargetSize(target.width, target.height)
                // A software bitmap: compress() and getPixels() read its pixels.
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
            }
        }
        // `hasAlpha()` is true for any RGBA image: only a real transparent pixel needs a PNG.
        val png = decoded.hasAlpha() && hasTransparentPixel(decoded)
        val type = if (png) "image/png" else "image/jpeg"
        var bitmap = decoded
        try {
            while (true) {
                if (job.cancelled) return null
                val bytes = ByteArrayOutputStream()
                val format = if (png) Bitmap.CompressFormat.PNG else Bitmap.CompressFormat.JPEG
                check(bitmap.compress(format, if (png) 100 else PREVIEW_JPEG_QUALITY, bytes)) { "Preview encoding failed" }
                if (bytes.size() <= PREVIEW_MAX_BYTES) {
                    return "data:$type;base64," + Base64.getEncoder().encodeToString(bytes.toByteArray())
                }
                // Too large for the bridge reply: halve it and encode again.
                val next = halvedPreviewSize(PreviewSize(bitmap.width, bitmap.height)) ?: error("Preview too large")
                val scaled = Bitmap.createScaledBitmap(bitmap, next.width, next.height, true)
                if (bitmap !== decoded) bitmap.recycle()
                bitmap = scaled
            }
        } finally {
            if (bitmap !== decoded) bitmap.recycle()
            decoded.recycle()
        }
    }

    private fun hasTransparentPixel(bitmap: Bitmap): Boolean {
        val row = IntArray(bitmap.width)
        for (y in 0 until bitmap.height) {
            bitmap.getPixels(row, 0, bitmap.width, 0, y, bitmap.width, 1)
            if (hasTransparentPixel(row)) return true
        }
        return false
    }

    /** Writes the preview unless the share ended. Returns false on a write failure. */
    private fun write(job: Job, index: Int, dataUrl: String): Boolean = synchronized(job) {
        if (job.cancelled) return true
        val file = File(job.directory, "$index$SUFFIX")
        try {
            if (!job.directory.isDirectory && !job.directory.mkdirs()) return false
            file.writeText(dataUrl, Charsets.US_ASCII)
        } catch (error: Exception) {
            file.delete()
            return false
        }
        job.ready[index] = file
        true
    }

    private fun root(context: Context): File = File(context.cacheDir, DIRECTORY)
}
