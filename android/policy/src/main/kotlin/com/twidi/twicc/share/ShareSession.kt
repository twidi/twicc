package com.twidi.twicc.share

/**
 * A share waiting for the page. [text] is the combined inline text, or `""` when the text went to a
 * file. That text file is then one of the [uris], and [hasTextFile] is `true`.
 */
data class PendingShare<U>(
    val id: String,
    val uris: List<U>,
    val files: List<ShareFile>,
    val text: String,
    val hasTextFile: Boolean,
)

/** Why a pending share ended. Every end joins the replay guard. */
enum class ShareEnd { COMPLETED, CANCELLED, REPLACED, DROPPED, INTERRUPTED }

/**
 * A share that just ended. [deleteTextFileNow] is `true` when the share has a text file that no
 * token prompt delivered: nothing can read it any more.
 */
data class EndedShare<U>(val share: PendingShare<U>, val reason: ShareEnd, val deleteTextFileNow: Boolean)

/**
 * At most one pending share for a browser activity, held in memory only (spec 6.3).
 *
 * A text file that a token prompt delivered stays on disk while its share is pending (a retry after a
 * rollback reads it again). Once the share ends, the file waits for the close of the browser session,
 * because the page reads the delivered `File` lazily, long after `share.complete`. A session close
 * makes a still pending share undelivered: its text file then follows the share.
 */
class ShareSession<U>(private val ended: EndedShareIds) {
    var pending: PendingShare<U>? = null
        private set

    private var pendingDelivered = false
    private val textFilesAwaitingClose = LinkedHashSet<String>()

    val endedIds: EndedShareIds get() = ended

    /** Makes [share] pending. Returns the share it replaces, or `null`. An ended or already pending id changes nothing. */
    fun receive(share: PendingShare<U>): EndedShare<U>? {
        if (share.id in ended || share.id == pending?.id) return null
        val replaced = pending?.let { endPending(it, ShareEnd.REPLACED) }
        pending = share
        return replaced
    }

    /** Ends the pending share when its id is [id]. Returns `null` when [id] is not pending. */
    fun end(id: String, reason: ShareEnd): EndedShare<U>? {
        val current = pending?.takeIf { it.id == id } ?: return null
        return endPending(current, reason)
    }

    /**
     * Records an id that never became pending (missing instance, interruption in another activity).
     * Only for such ids: end the pending share with [end].
     */
    fun record(id: String) {
        require(id != pending?.id) { "use end() for the pending share" }
        ended.add(id)
    }

    /** Returns the pending URIs when [id] is the pending share, and marks the share delivered. */
    fun urisForToken(id: String): List<U>? {
        val current = pending?.takeIf { it.id == id } ?: return null
        pendingDelivered = true
        return current.uris
    }

    /** Drops the pending share when the page reports that it does not support shares. */
    fun heartbeat(pageSupportsShare: Boolean): EndedShare<U>? {
        if (pageSupportsShare) return null
        val current = pending ?: return null
        return endPending(current, ShareEnd.DROPPED)
    }

    /**
     * Returns, once each, the ids of the delivered text files whose share is no longer pending.
     * A pending share becomes undelivered again: no live page holds its `File` any more, so its text
     * file then follows the share.
     */
    fun onBrowserSessionClosed(): List<String> {
        pendingDelivered = false
        val ids = textFilesAwaitingClose.toList()
        textFilesAwaitingClose.clear()
        return ids
    }

    private fun endPending(share: PendingShare<U>, reason: ShareEnd): EndedShare<U> {
        val delivered = pendingDelivered
        pending = null
        pendingDelivered = false
        ended.add(share.id)
        if (share.hasTextFile && delivered) textFilesAwaitingClose.add(share.id)
        return EndedShare(share, reason, deleteTextFileNow = share.hasTextFile && !delivered)
    }
}
