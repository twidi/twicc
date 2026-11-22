package com.twidi.twicc.share

import com.twidi.twicc.i18n.UiMessage
import org.json.JSONArray
import org.json.JSONObject

/** The answer of a `share.*` command: a `state` on success, or a localized [error]. */
data class ShareReply(val state: JSONObject? = null, val error: UiMessage? = null)

/** Where the preview of one shared image stands (spec 6.11). */
sealed interface SharePreview {
    /** The preview file exists: a `data:image/jpeg` or `data:image/png` URL. */
    data class Ready(val dataUrl: String) : SharePreview

    /** The background job has not reached this image yet. */
    data object Pending : SharePreview

    /** No preview: no job for the share, a failed decode, or an unreadable preview file. */
    data object None : SharePreview
}

/**
 * The page side of the pending share (spec 6.3): the `share.*` commands and the `getState` value.
 * [end] ends the pending share in the owner, which persists the end and cleans its text file.
 * [preview] looks up the preview of an image file of the pending share, by share id and file index.
 * It only reads: the previews are generated off the activity thread (spec 6.11).
 */
class ShareBridge<U>(
    private val session: ShareSession<U>,
    private val end: (String, ShareEnd) -> Unit,
    private val preview: (String, Int) -> SharePreview = { _, _ -> SharePreview.None },
) {
    fun receive(command: String, request: JSONObject): ShareReply {
        val shareId = request.opt("shareId") as? String
        val pending = session.pending?.takeIf { shareId != null && it.id == shareId }
        return when (command) {
            "share.text" -> pending?.let { ShareReply(state = JSONObject().put("text", it.text)) }
                ?: ShareReply(error = UiMessage("android.share.errors.unknownShare"))
            "share.preview" -> pending?.let { ShareReply(state = previewState(it, request.opt("index"))) }
                ?: ShareReply(error = UiMessage("android.share.errors.unknownShare"))
            // Always ok: an unknown id (already ended, or never seen) has nothing to drop.
            "share.complete" -> ShareReply().also { pending?.let { end(it.id, ShareEnd.COMPLETED) } }
            "share.cancel" -> ShareReply().also { pending?.let { end(it.id, ShareEnd.CANCELLED) } }
            else -> throw IllegalArgumentException("Unknown share command")
        }
    }

    /** The pending share for `getState`, file metadata only (no URI, no text), or `null`. */
    fun state(): JSONObject? = session.pending?.let { share ->
        JSONObject()
            .put("id", share.id)
            .put("files", JSONArray().apply {
                share.files.forEach { file ->
                    put(JSONObject().put("name", file.name ?: JSONObject.NULL).put("size", file.size ?: JSONObject.NULL)
                        .put("mimeType", file.mimeType ?: JSONObject.NULL))
                }
            })
            .put("hasText", share.text.isNotEmpty())
    }

    /** `none` without a lookup for an index that is not an integer in range, or a file that is not an image. */
    private fun previewState(share: PendingShare<U>, index: Any?): JSONObject {
        val position = index as? Int
        val file = position?.let(share.files::getOrNull)
        val status = if (position == null || file == null || !isPreviewableMimeType(file.mimeType)) SharePreview.None
            else preview(share.id, position)
        return when (status) {
            is SharePreview.Ready -> JSONObject().put("status", "ready").put("dataUrl", status.dataUrl)
            SharePreview.Pending -> JSONObject().put("status", "pending")
            SharePreview.None -> JSONObject().put("status", "none")
        }
    }
}
