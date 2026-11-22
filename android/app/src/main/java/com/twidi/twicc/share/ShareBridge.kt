package com.twidi.twicc.share

import com.twidi.twicc.i18n.UiMessage
import org.json.JSONArray
import org.json.JSONObject

/** The answer of a `share.*` command: a `state` on success, or a localized [error]. */
data class ShareReply(val state: JSONObject? = null, val error: UiMessage? = null)

/**
 * The page side of the pending share (spec 6.3): the `share.*` commands and the `getState` value.
 * [end] ends the pending share in the owner, which persists the end and cleans its text file.
 */
class ShareBridge<U>(private val session: ShareSession<U>, private val end: (String, ShareEnd) -> Unit) {
    fun receive(command: String, request: JSONObject): ShareReply {
        val shareId = request.opt("shareId") as? String
        val pending = session.pending?.takeIf { shareId != null && it.id == shareId }
        return when (command) {
            "share.text" -> pending?.let { ShareReply(state = JSONObject().put("text", it.text)) }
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
                    put(JSONObject().put("name", file.name ?: JSONObject.NULL).put("size", file.size ?: JSONObject.NULL))
                }
            })
            .put("hasText", share.text.isNotEmpty())
    }
}
