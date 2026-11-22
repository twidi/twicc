package com.twidi.twicc.share

import android.content.Context
import org.json.JSONArray
import org.json.JSONException

/**
 * The persisted replay guard: the last ended share ids, oldest first (spec 6.3). A task relaunch can
 * deliver a share intent again, even after a process death.
 */
class ShareStore(context: Context) {
    private val preferences = context.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE)

    fun load(): EndedShareIds = synchronized(LOCK) { read() }

    /** Adds [ids] to the stored set in one read and one write, so two overlapping activities never lose an id. */
    fun record(ids: List<String>) {
        if (ids.isEmpty()) return
        synchronized(LOCK) {
            val ended = read()
            ids.forEach(ended::add)
            preferences.edit().putString(KEY_ENDED, JSONArray(ended.toList()).toString()).apply()
        }
    }

    private fun read(): EndedShareIds {
        val stored = preferences.getString(KEY_ENDED, null) ?: return EndedShareIds()
        val ids = try {
            val array = JSONArray(stored)
            (0 until array.length()).mapNotNull { array.optString(it).takeIf(String::isNotEmpty) }
        } catch (error: JSONException) {
            emptyList()
        }
        return EndedShareIds(initial = ids)
    }

    private companion object {
        const val PREFERENCES = "share"
        const val KEY_ENDED = "ended"

        // Process-wide: every activity builds its own store on the same preferences file.
        val LOCK = Any()
    }
}
