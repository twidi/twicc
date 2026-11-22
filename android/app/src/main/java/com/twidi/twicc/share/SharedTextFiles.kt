package com.twidi.twicc.share

import android.content.Context
import android.net.Uri
import java.io.File
import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Large shared texts, written as `cacheDir/shared-text/<shareId>/<name>` and read through
 * [SharedTextProvider] (spec 6.2, 6.3). Every path comes from a share id and a plain file name,
 * never from a caller path.
 */
object SharedTextFiles {
    private const val DIRECTORY = "shared-text"

    /** The type of every shared text file, as for a `.txt` picked through Attach. */
    const val MIME_TYPE = "text/plain"
    private val SHARE_ID = Regex("[0-9a-f-]{1,64}")

    // Process-wide: the first ShareActivity or BrowserActivity of a process removes orphans of a dead process.
    private val cleaned = AtomicBoolean(false)

    fun authority(context: Context): String = "${context.packageName}.shared-text"

    /** Writes [content] as UTF-8 and returns its provider URI. Throws on an invalid name or a write failure. */
    fun write(context: Context, shareId: String, fileName: String, content: String): Uri {
        val file = file(context, shareId, fileName) ?: throw IOException("Invalid shared text name")
        val directory = checkNotNull(file.parentFile)
        if (!directory.isDirectory && !directory.mkdirs()) throw IOException("Cannot create the shared text directory")
        file.writeText(content, Charsets.UTF_8)
        return Uri.Builder().scheme("content").authority(authority(context))
            .appendPath(shareId).appendPath(fileName).build()
    }

    /** Deletes the text file of [shareId], if any. */
    fun delete(context: Context, shareId: String) {
        if (!SHARE_ID.matches(shareId)) return
        File(root(context), shareId).deleteRecursively()
    }

    /** Deletes everything under `cacheDir/shared-text/`, once per process. */
    fun cleanOncePerProcess(context: Context) {
        if (cleaned.compareAndSet(false, true)) root(context).deleteRecursively()
    }

    /** For tests only (`androidx.annotation` is not on the compile classpath, so no `@VisibleForTesting`). */
    fun resetCleanFlagForTests() {
        cleaned.set(false)
    }

    /** The file of [shareId] and [fileName], or `null` when either would leave its share directory. */
    fun file(context: Context, shareId: String, fileName: String): File? {
        if (!SHARE_ID.matches(shareId)) return null
        if (fileName.isEmpty() || fileName == "." || fileName == ".." || '/' in fileName || '\u0000' in fileName) return null
        return File(File(root(context), shareId), fileName)
    }

    private fun root(context: Context): File = File(context.cacheDir, DIRECTORY)
}
