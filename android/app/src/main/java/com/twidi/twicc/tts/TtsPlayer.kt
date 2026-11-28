package com.twidi.twicc.tts

import android.content.Context
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.Timeline
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.BaseDataSource
import androidx.media3.datasource.DataSource
import androidx.media3.datasource.DataSpec
import androidx.media3.exoplayer.DefaultLoadControl
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.RenderersFactory
import androidx.media3.exoplayer.analytics.AnalyticsListener
import androidx.media3.exoplayer.source.ProgressiveMediaSource
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import androidx.media3.exoplayer.upstream.LoadErrorHandlingPolicy
import androidx.media3.extractor.Extractor
import androidx.media3.extractor.ExtractorsFactory
import androidx.media3.extractor.mp3.Mp3Extractor
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.IOException
import java.io.InterruptedIOException
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/** Mirrors speechOutcome.js. A decoder/network error cannot become success after generation completes. */
@Suppress("UNCHECKED_CAST")
internal fun speechEndResult(drained: Boolean, started: Boolean, refused: Boolean, backend: TtsFrame?, nativeUiMessage: TtsFrame? = null): PlayerSignal.Ended {
    val state = backend?.get("state")
    if (state == "failed") return PlayerSignal.Ended(false, backend["error"] as? String ?: "Speech generation failed",
        backend["ui_message"] as? TtsFrame ?: if (backend["error"] !is String) ttsUiMessage("android.speech.errors.generationFailed") else null)
    if (drained) return if (state == "running") PlayerSignal.Ended(false, "The audio stopped before the end", ttsUiMessage("session.speech.errors.cut")) else PlayerSignal.Ended(true)
    if (refused) return PlayerSignal.Ended(false, if (started) "Audio playback was interrupted." else "Audio playback could not start.",
        ttsUiMessage(if (started) "android.speech.errors.interrupted" else "android.speech.errors.playbackFailed"))
    if (backend == null) return PlayerSignal.Ended(false, "Could not reach TwiCC", nativeUiMessage ?: ttsUiMessage("session.speech.errors.unreachable"))
    if (state != "complete" && state != "running") return PlayerSignal.Ended(false, "The audio is no longer available", nativeUiMessage ?: ttsUiMessage("session.speech.errors.gone"))
    return PlayerSignal.Ended(false, if (started) "The audio stopped before the end" else "Could not reach TwiCC",
        nativeUiMessage ?: ttsUiMessage(if (started) "session.speech.errors.cut" else "session.speech.errors.unreachable"))
}

/** One response, one forward read. Media3 cannot reopen a partially consumed resource or issue a Range request.
 * A buffered reading that the server delivers unpaced is first downloaded whole into [downloads], then read from there. */
@UnstableApi
internal class TtsAudioDataSource(private val connection: TtsConnection, private val resource: AudioResource,
    private val opened: AtomicBoolean, private val cancelled: AtomicBoolean,
    private val buffered: Boolean, private val downloads: File) : BaseDataSource(true) {
    private companion object {
        const val DOWNLOAD_CHUNK_BYTES = 64 * 1024
    }
    private var stream: TtsAudioStream? = null
    private var file: File? = null
    private var download: FileInputStream? = null
    private var uri: Uri? = null
    private var headers: Map<String, List<String>> = emptyMap()
    override fun open(dataSpec: DataSpec): Long {
        if (dataSpec.position != 0L || !opened.compareAndSet(false, true)) throw IOException("Speech cannot seek, retry or replay")
        transferInitializing(dataSpec)
        val length = openBody()
        uri = dataSpec.uri
        transferStarted(dataSpec)
        return length
    }
    /** Everything of [open] that needs no [DataSpec]: a progressive body has no length, a downloaded one has its file length. */
    internal fun openBody(): Long {
        val response = connection.openAudio(resource, buffered) { cancelled.get() }
        val contentType = response.contentType ?: run {
            response.close(); throw IOException("Speech response has no Content-Type")
        }
        headers = mapOf("Content-Type" to listOf(contentType))
        if (!buffered || !response.unpaced) { stream = response; return C.LENGTH_UNSET.toLong() }
        try {
            // Android can clear the cache directory at any time: create it again before each download.
            val target = stored { downloads.mkdirs(); File.createTempFile(TtsPlayer.DOWNLOAD_PREFIX, ".audio", downloads) }.also { file = it }
            val output = stored { FileOutputStream(target) }
            try { copy(response, output) } catch (error: Throwable) { runCatching { output.close() }; throw error }
            stored { output.close() }
            download = stored { FileInputStream(target) }
            return target.length()
        } catch (error: Throwable) { discard(); throw error }
        finally { response.close() }
    }
    /** A network failure stays as it is: only the local file side becomes a storage error. */
    private fun copy(response: TtsAudioStream, output: FileOutputStream) {
        val buffer = ByteArray(DOWNLOAD_CHUNK_BYTES)
        while (true) {
            if (cancelled.get()) throw InterruptedIOException("Speech audio download cancelled")
            val count = response.input.read(buffer)
            if (count < 0) return
            stored { output.write(buffer, 0, count) }
        }
    }
    private inline fun <T> stored(block: () -> T): T = try { block() } catch (error: IOException) {
        throw TtsUiException("Could not store the speech audio on this device", ttsUiMessage("android.speech.errors.audioStorage"))
            .apply { initCause(error) }
    }
    private fun discard() {
        download?.let { runCatching { it.close() } }; download = null
        file?.delete(); file = null
    }
    override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
        if (length == 0) return 0
        val count = download?.read(buffer, offset, length)
            ?: (stream ?: throw IOException("Speech response is closed")).input.read(buffer, offset, length)
        if (count > 0) bytesTransferred(count)
        return if (count < 0) C.RESULT_END_OF_INPUT else count
    }
    override fun getUri() = uri
    override fun getResponseHeaders() = headers
    override fun close() {
        val current = stream; stream = null
        val downloaded = file != null
        discard()
        current?.close()
        if (current != null || downloaded) transferEnded()
        uri = null
    }
}

internal enum class PlayMoment { IMMEDIATE, READY }
/** When play() starts the player. A full download starts it only at READY (the download is complete): with
 * playWhenReady set during a long download, Media3 would fail the reading as a stuck buffering.
 * The focus follows the player start, except a held focus: play() keeps it through the download. */
internal fun playAt(fullDownload: Boolean, ready: Boolean): PlayMoment =
    if (fullDownload && !ready) PlayMoment.READY else PlayMoment.IMMEDIATE

/** One common output for both browser engines. The service owns all backend resource releases. */
@UnstableApi
class TtsPlayer(context: Context, renderersFactory: RenderersFactory = DefaultRenderersFactory(context),
    private val fullDownload: () -> Boolean = { TtsPreferences.of(context).fullDownload }) : TtsPlaybackOutput {
    internal companion object {
        /** Consecutive readings keep focus across this gap, so other media does not resume between two messages. */
        const val FOCUS_RELEASE_DELAY_MS = 2000L
        /** Media3's own ducking level. */
        const val DUCKED_VOLUME = 0.2f
        /** The download file names of this process: a sweep never removes a download that runs now. */
        val DOWNLOAD_PREFIX = "speech-${java.lang.Long.toHexString(kotlin.random.Random.nextLong())}-"
        /** Fully downloaded readings live here until their data source closes. Disk I/O: never on the main looper. */
        fun downloadsDir(context: Context) = File(context.cacheDir, "speech-downloads")
        /** Removes the files a process death left behind. Disk I/O: never on the main looper. */
        fun sweepDownloads(dir: File) { dir.listFiles()?.forEach { if (!it.name.startsWith(DOWNLOAD_PREFIX)) it.delete() } }
    }
    private val appContext = context.applicationContext
    /** Resolved on Media3's playback thread, where the data source factory runs: no disk I/O on the main looper. */
    private val downloads by lazy { downloadsDir(appContext) }
    private val handler = Handler(Looper.getMainLooper())
    private val audioManager = context.applicationContext.getSystemService(AudioManager::class.java)
    private val workers = Executors.newCachedThreadPool { runnable -> Thread(runnable, "twicc-tts-ending").apply { isDaemon = true } }
    private val player = ExoPlayer.Builder(context.applicationContext, renderersFactory).setLooper(Looper.getMainLooper())
        .setLoadControl(DefaultLoadControl.Builder().setBufferDurationsMs(1000, 10000, 100, 100).build()).build().apply {
        // Focus is owned below: Media3 requests permanent focus for USAGE_MEDIA, and other media never resumes after it.
        setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_SPEECH).build(), false)
        setHandleAudioBecomingNoisy(true)
        repeatMode = Player.REPEAT_MODE_OFF
    }
    /** Transient focus pauses other media until it is abandoned. It outlives one reading by FOCUS_RELEASE_DELAY_MS. */
    private var focus: AudioFocusRequest? = null
    private val releaseFocus = Runnable { abandonFocus() }
    private class Reading(val resource: AudioResource, val connection: TtsConnection, val feedback: (PlayerSignal) -> Unit,
        val fullDownload: Boolean) {
        val mediaId = "${resource.readingId}/${resource.generation}"
        val cancelled = AtomicBoolean()
        /** A full download: play() came before READY, and READY starts the player. */
        var playOnReady = false
        var started = false
        var settling = false
        lateinit var listener: Player.Listener
        lateinit var analytics: AnalyticsListener
    }
    private var current: Reading? = null
    private var closed = false
    private fun checkOwner() = check(Looper.myLooper() == Looper.getMainLooper()) { "Speech output requires the service main looper" }
    private fun active(reading: Reading) = !closed && current === reading && !reading.settling
    override fun prepare(resource: AudioResource, connection: TtsTransport, feedback: (PlayerSignal) -> Unit) {
        checkOwner(); check(!closed)
        current?.let { cancel(it.resource.readingId, it.resource.generation) }
        val http = connection.connection ?: run { feedback(PlayerSignal.Ended(false, "Could not reach TwiCC. Start playback again.", ttsUiMessage("android.speech.errors.retryPlayback"))); return }
        val reading = Reading(resource, http, feedback, fullDownload()); current = reading
        reading.listener = object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                if (!active(reading) || player.currentMediaItem?.mediaId != reading.mediaId || playbackState != player.playbackState) return
                when (playbackState) {
                    Player.STATE_BUFFERING -> feedback(PlayerSignal.Buffering)
                    Player.STATE_READY -> if (reading.playOnReady) {
                        reading.playOnReady = false
                        // A focus kept through the download is still held; otherwise it is requested now.
                        if (holdFocus()) player.play() else settle(reading, drained = false, refused = true)
                    }
                    Player.STATE_ENDED -> settle(reading, drained = true)
                }
            }
            override fun onPlayerError(error: PlaybackException) {
                if (!active(reading)) return
                if (generateSequence<Throwable>(error) { it.cause }.any { it is TtsAuthorizationException }) authorizationLost(reading)
                else settle(reading, drained = false, nativeUiMessage = generateSequence<Throwable>(error) { it.cause }
                    .filterIsInstance<TtsUiException>().firstOrNull()?.uiMessage)
            }
            override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
                if (active(reading) && !playWhenReady && reason == Player.PLAY_WHEN_READY_CHANGE_REASON_AUDIO_BECOMING_NOISY) {
                    feedback(PlayerSignal.Buffering)
                    settle(reading, drained = false, refused = true)
                }
            }
            override fun onIsPlayingChanged(isPlaying: Boolean) {
                if (active(reading) && reading.started && isPlaying) feedback(PlayerSignal.Resumed)
            }
            override fun onPlaybackSuppressionReasonChanged(playbackSuppressionReason: Int) {
                if (!active(reading) || playbackSuppressionReason == Player.PLAYBACK_SUPPRESSION_REASON_NONE) return
                feedback(PlayerSignal.Buffering)
                settle(reading, drained = false, refused = true)
            }
        }
        reading.analytics = object : AnalyticsListener {
            override fun onAudioPositionAdvancing(eventTime: AnalyticsListener.EventTime, playoutStartSystemTimeMs: Long) {
                if (!active(reading) || reading.started || player.playbackSuppressionReason != Player.PLAYBACK_SUPPRESSION_REASON_NONE) return
                if (eventTime.timeline.isEmpty || eventTime.timeline.getWindow(eventTime.windowIndex, Timeline.Window()).mediaItem.mediaId != reading.mediaId) return
                reading.started = true
                feedback(PlayerSignal.Started)
            }
        }
        player.addListener(reading.listener); player.addAnalyticsListener(reading.analytics)
        val once = AtomicBoolean()
        val extractors = object : ExtractorsFactory {
            override fun createExtractors(): Array<Extractor> = throw IllegalStateException("Speech extraction requires response headers")
            override fun createExtractors(uri: Uri, responseHeaders: Map<String, List<String>>): Array<Extractor> {
                val contentType = responseHeaders.entries.firstOrNull { it.key.equals("Content-Type", true) }?.value?.firstOrNull()
                    ?: throw IOException("Speech response has no Content-Type")
                return when (contentType.substringBefore(';').trim().lowercase()) {
                    "audio/pcm" -> arrayOf(PcmExtractor(PcmFormat.parse(contentType)))
                    "audio/mpeg", "audio/mp3" -> arrayOf(Mp3Extractor().apply { disableSeeking() })
                    else -> throw TtsUiException("Unsupported speech audio format", ttsUiMessage("android.speech.errors.audioFormat"))
                }
            }
        }
        val source = ProgressiveMediaSource.Factory(DataSource.Factory { TtsAudioDataSource(http, resource, once, reading.cancelled, reading.fullDownload, downloads) }, extractors)
            .setLoadErrorHandlingPolicy(object : DefaultLoadErrorHandlingPolicy(0) {
                override fun getRetryDelayMsFor(loadErrorInfo: LoadErrorHandlingPolicy.LoadErrorInfo) = C.TIME_UNSET
            })
            .createMediaSource(MediaItem.Builder().setUri("https://tts.invalid/audio").setMediaId(reading.mediaId).build())
        player.setMediaSource(source)
        player.prepare()
    }
    override fun play(readingId: String, generation: Long) {
        checkOwner()
        current?.takeIf { it.resource.readingId == readingId && it.resource.generation == generation && active(it) }?.let { reading ->
            if (playAt(reading.fullDownload, player.playbackState == Player.STATE_READY) == PlayMoment.READY) {
                // A focus still held from the previous reading stays held through the download; none is requested yet.
                handler.removeCallbacks(releaseFocus)
                reading.playOnReady = true
            } else if (holdFocus()) player.play() else settle(reading, drained = false, refused = true)
        }
    }
    private fun holdFocus(): Boolean {
        handler.removeCallbacks(releaseFocus)
        if (focus != null) return true
        lateinit var request: AudioFocusRequest
        request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(android.media.AudioAttributes.Builder()
                .setUsage(android.media.AudioAttributes.USAGE_MEDIA)
                .setContentType(android.media.AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setOnAudioFocusChangeListener({ change -> if (!closed && focus === request) focusChanged(change) }, handler)
            .build()
        val granted = try { audioManager.requestAudioFocus(request) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED }
            catch (_: SecurityException) { false }
        if (granted) { focus = request; player.volume = 1f }
        return granted
    }
    private fun focusChanged(change: Int) {
        when (change) {
            AudioManager.AUDIOFOCUS_GAIN -> player.volume = 1f
            // Android never auto-ducks a speech player: it calls back instead. A notification sound only lowers speech.
            AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> player.volume = DUCKED_VOLUME
            else -> {
                // A call or another player takes the output: never speak over it, and let it keep the focus.
                abandonFocus()
                current?.takeIf { active(it) }?.let { settle(it, drained = false, refused = true) }
            }
        }
    }
    private fun abandonFocus() {
        handler.removeCallbacks(releaseFocus)
        focus?.let { request -> focus = null; audioManager.abandonAudioFocusRequest(request) }
    }
    private fun detach(reading: Reading) {
        reading.cancelled.set(true)
        reading.connection.cancelAudio(reading.resource)
        player.removeListener(reading.listener); player.removeAnalyticsListener(reading.analytics)
        player.stop(); player.clearMediaItems()
        handler.removeCallbacks(releaseFocus)
        if (focus != null) handler.postDelayed(releaseFocus, FOCUS_RELEASE_DELAY_MS)
    }
    private fun authorizationLost(reading: Reading) {
        if (!active(reading)) return
        reading.settling = true; detach(reading); current = null
        reading.feedback(PlayerSignal.AuthorizationLost)
    }
    private fun settle(reading: Reading, drained: Boolean, refused: Boolean = false, nativeUiMessage: TtsFrame? = null) {
        if (!active(reading)) return
        reading.settling = true
        detach(reading)
        reading.feedback(PlayerSignal.Settling)
        workers.execute {
            val result = try {
                speechEndResult(drained, reading.started, refused, reading.connection.readEnding(reading.resource), nativeUiMessage)
            } catch (_: TtsAuthorizationException) { PlayerSignal.AuthorizationLost }
              catch (error: Exception) { speechEndResult(drained, reading.started, refused, null,
                  nativeUiMessage ?: (error as? TtsUiException)?.uiMessage) }
            handler.post {
                if (!closed && current === reading) { current = null; reading.feedback(result) }
            }
        }
    }
    override fun cancel(readingId: String, generation: Long) {
        checkOwner()
        val reading = current?.takeIf { it.resource.readingId == readingId && it.resource.generation == generation } ?: return
        current = null
        reading.connection.cancelAudio(reading.resource)
        detach(reading)
    }
    override fun close() {
        checkOwner()
        if (closed) return
        current?.let { cancel(it.resource.readingId, it.resource.generation) }
        abandonFocus()
        closed = true; player.release(); workers.shutdownNow()
    }
}
