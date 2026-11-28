package com.twidi.twicc.tts

import android.content.Context
import android.content.SharedPreferences

/** Device-local speech choices. The service runs in the activity's process, so both read the same value. */
class TtsPreferences(private val preferences: SharedPreferences) {
    /** Download the whole audio of a reading before it plays. */
    var fullDownload: Boolean
        get() = preferences.getBoolean(FULL_DOWNLOAD, false)
        set(value) { preferences.edit().putBoolean(FULL_DOWNLOAD, value).apply() }

    companion object {
        private const val FULL_DOWNLOAD = "full_download"
        fun of(context: Context) = TtsPreferences(context.getSharedPreferences("tts_platform", Context.MODE_PRIVATE))
    }
}
