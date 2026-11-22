package com.twidi.twicc.share

import com.twidi.twicc.FileNames
import com.twidi.twicc.i18n.UiMessage

/** Accept-type marker that binds a page file chooser to one pending share. */
const val SHARE_TOKEN_PREFIX = ".twicc-share-"

/** Combined shared text above this UTF-8 size becomes a `.txt` file instead of inline text. */
const val INLINE_TEXT_MAX_BYTES = 51_200

/** Number of ended share ids kept by the replay guard and the page handled set. */
const val ENDED_SHARE_CAPACITY = 20

private const val TEXT_FALLBACK_NAME = "shared-text"
private val SHARE_ID = Regex("[0-9a-f-]{1,64}")

fun shareToken(shareId: String): String = SHARE_TOKEN_PREFIX + shareId

/** The share id carried by the first marker in [accept], or `null` when absent or malformed. */
fun shareIdFromAccept(accept: List<String>): String? {
    val marker = accept.map(String::trim).firstOrNull { it.startsWith(SHARE_TOKEN_PREFIX) } ?: return null
    return marker.removePrefix(SHARE_TOKEN_PREFIX).takeIf(SHARE_ID::matches)
}

/**
 * An incoming URI is readable only through the grant of the incoming intent, never through TwiCC's own
 * providers. A `null` provider package is accepted: the metadata query decides whether the URI is readable.
 */
fun acceptsSharedUri(scheme: String?, providerPackage: String?, ownPackage: String, inGrantedClipData: Boolean): Boolean =
    scheme == "content" && inGrantedClipData && providerPackage != ownPackage

/** Optional `OpenableColumns` metadata of a shared URI, and its `ContentResolver.getType` MIME type. */
data class ShareFile(val name: String?, val size: Long?, val mimeType: String? = null)

data class CollectedUris<U>(val accepted: List<Pair<U, ShareFile>>, val rejected: Int)

/** Dedupes [candidates], then rejects a URI when [accepts] is false or [describe] throws. */
fun <U> collectShareUris(candidates: List<U>, accepts: (U) -> Boolean, describe: (U) -> ShareFile): CollectedUris<U> {
    val accepted = mutableListOf<Pair<U, ShareFile>>()
    var rejected = 0
    for (uri in candidates.distinct()) {
        val file = if (accepts(uri)) {
            try {
                describe(uri)
            } catch (error: Exception) {
                // An unreadable provider (revoked grant, crash, missing file) rejects only this URI.
                null
            }
        } else {
            null
        }
        if (file == null) rejected++ else accepted += uri to file
    }
    return CollectedUris(accepted, rejected)
}

/** The combined shared text, whether it stays inline, and the file name used above the inline limit. */
data class SharedText(val content: String, val inline: Boolean, val fileName: String)

/** Combines shared texts and subject (spec 6.8), or returns `null` when nothing is left. */
fun planSharedText(texts: List<String>, subject: String?): SharedText? {
    val joined = texts.filter(String::isNotBlank).joinToString("\n\n")
    val title = subject?.takeIf(String::isNotBlank)
    val content = when {
        title == null -> joined
        joined.isEmpty() -> title
        joined.contains(title) -> joined
        else -> title + "\n" + joined
    }
    if (content.isEmpty()) return null
    val safeName = title?.let(FileNames::safe)?.takeUnless { it == "download" } ?: TEXT_FALLBACK_NAME
    return SharedText(
        content = content,
        inline = content.toByteArray(Charsets.UTF_8).size <= INLINE_TEXT_MAX_BYTES,
        fileName = "$safeName.txt",
    )
}

/** The one intake toast, by priority (spec 6.2), or `null` when the intake needs none. */
fun shareIntakeMessage(accepted: Int, rejected: Int, textKept: Boolean, textFileFailed: Boolean): UiMessage? = when {
    accepted == 0 && !textKept -> UiMessage("android.share.nothingToShare")
    rejected > 0 -> UiMessage("android.share.filesRejected", mapOf("count" to rejected), rejected.toDouble())
    textFileFailed -> UiMessage("android.share.textFailed")
    else -> null
}
