package com.twidi.twicc.share

import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.net.Uri
import com.twidi.twicc.BrowserActivity

/**
 * The share hand-off between TwiCC activities (spec 6.2, 6.3). These extras exist only on intents that
 * TwiCC builds itself: [ShareActivity] never reads them from the incoming intent.
 */
object ShareIntents {
    const val ACTION_SHARE = "com.twidi.twicc.action.SHARE"
    const val EXTRA_SHARE_ID = "shareId"

    /** The combined inline text. Never the platform `Intent.EXTRA_TEXT`, which an outside app controls. */
    const val EXTRA_INLINE_TEXT = "shareInlineText"
    const val EXTRA_HAS_TEXT_FILE = "shareHasTextFile"

    /** `ArrayList<String?>`, one entry per URI, `null` when the name is unknown. */
    const val EXTRA_FILE_NAMES = "shareFileNames"

    /** `LongArray`, one entry per URI, `-1` when the size is unknown. */
    const val EXTRA_FILE_SIZES = "shareFileSizes"

    /** `ArrayList<String?>`, one entry per URI, `null` when the MIME type is unknown. */
    const val EXTRA_FILE_MIME_TYPES = "shareFileMimeTypes"

    private const val EXTRA_INSTANCE = "instance"
    private const val UNKNOWN_SIZE = -1L

    /** Puts [share] on [intent]: action, extras, URIs in `ClipData` with a read grant. Adds no launch flag. */
    fun putShare(intent: Intent, share: PendingShare<Uri>): Intent {
        require(share.uris.size == share.files.size) { "One file entry per URI" }
        intent.action = ACTION_SHARE
        intent.putExtra(EXTRA_SHARE_ID, share.id)
        intent.putExtra(EXTRA_INLINE_TEXT, share.text)
        intent.putExtra(EXTRA_HAS_TEXT_FILE, share.hasTextFile)
        intent.putStringArrayListExtra(EXTRA_FILE_NAMES, ArrayList(share.files.map { it.name }))
        intent.putExtra(EXTRA_FILE_SIZES, share.files.map { it.size ?: UNKNOWN_SIZE }.toLongArray())
        intent.putStringArrayListExtra(EXTRA_FILE_MIME_TYPES, ArrayList(share.files.map { it.mimeType }))
        intent.clipData = share.uris.firstOrNull()?.let { first ->
            ClipData.newRawUri(null, first).apply { share.uris.drop(1).forEach { addItem(ClipData.Item(it)) } }
        }
        if (share.uris.isNotEmpty()) intent.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        return intent
    }

    /** The `ShareActivity` hand-off: TwiCC's own task, reusing a `BrowserActivity` already on top. */
    fun forward(context: Context, instanceId: String, share: PendingShare<Uri>): Intent =
        putShare(Intent(context, BrowserActivity::class.java).putExtra(EXTRA_INSTANCE, instanceId), share)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)

    /** The share carried by [intent], or `null` when it carries none or an inconsistent one. */
    fun read(intent: Intent): PendingShare<Uri>? {
        if (intent.action != ACTION_SHARE) return null
        val id = intent.getStringExtra(EXTRA_SHARE_ID)?.takeIf(String::isNotEmpty) ?: return null
        val clip = intent.clipData
        val uris = (0 until (clip?.itemCount ?: 0)).map { clip!!.getItemAt(it).uri ?: return null }
        val names = intent.getStringArrayListExtra(EXTRA_FILE_NAMES) ?: arrayListOf()
        val sizes = intent.getLongArrayExtra(EXTRA_FILE_SIZES) ?: LongArray(0)
        if (names.size != uris.size || sizes.size != uris.size) return null
        // Optional metadata (spec 6.11): a missing or inconsistent list loses the previews, never the share.
        val mimeTypes = intent.getStringArrayListExtra(EXTRA_FILE_MIME_TYPES)?.takeIf { it.size == uris.size }
        val files = uris.indices.map { ShareFile(names[it], sizes[it].takeIf { size -> size >= 0 }, mimeTypes?.get(it)) }
        return PendingShare(
            id = id,
            uris = uris,
            files = files,
            text = intent.getStringExtra(EXTRA_INLINE_TEXT).orEmpty(),
            hasTextFile = intent.getBooleanExtra(EXTRA_HAS_TEXT_FILE, false),
        )
    }

    /** Removes the share from [intent], so a recreation or a task relaunch does not read it again. */
    fun clear(intent: Intent) {
        if (intent.action == ACTION_SHARE) intent.action = null
        listOf(EXTRA_SHARE_ID, EXTRA_INLINE_TEXT, EXTRA_HAS_TEXT_FILE, EXTRA_FILE_NAMES, EXTRA_FILE_SIZES, EXTRA_FILE_MIME_TYPES)
            .forEach(intent::removeExtra)
        intent.clipData = null
    }
}
