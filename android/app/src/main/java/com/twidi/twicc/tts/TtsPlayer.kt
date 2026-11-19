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
import java.io.IOException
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

/** One response, one forward read. Media3 cannot reopen a partially consumed resource or issue a Range request. */
@UnstableApi
internal class TtsAudioDataSource(private val connection: TtsConnection, private val resource: AudioResource,
    private val opened: AtomicBoolean, private val cancelled: AtomicBoolean) : BaseDataSource(true) {
    private var stream: TtsAudioStream? = null
    private var uri: Uri? = null
    private var headers: Map<String, List<String>> = emptyMap()
    override fun open(dataSpec: DataSpec): Long {
        if (dataSpec.position != 0L || !opened.compareAndSet(false, true)) throw IOException("Speech cannot seek, retry or replay")
        transferInitializing(dataSpec)
        val response = connection.openAudio(resource) { cancelled.get() }
        stream = response; uri = dataSpec.uri
        val contentType = response.contentType ?: run {
            stream = null; response.close(); throw IOException("Speech response has no Content-Type")
        }
        headers = mapOf("Content-Type" to listOf(contentType))
        transferStarted(dataSpec)
        return C.LENGTH_UNSET.toLong()
    }
    override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
        if (length == 0) return 0
        val count = (stream ?: throw IOException("Speech response is closed")).input.read(buffer, offset, length)
        if (count > 0) bytesTransferred(count)
        return count
    }
    override fun getUri() = uri
    override fun getResponseHeaders() = headers
    override fun close() {
        val current = stream; stream = null
        if (current != null) { current.close(); transferEnded() }
        uri = null
    }
}

/** One common output for both browser engines. The service owns all backend resource releases. */
@UnstableApi
class TtsPlayer(context: Context, renderersFactory: RenderersFactory = DefaultRenderersFactory(context)) : TtsPlaybackOutput {
    internal companion object {
        /** Consecutive readings keep focus across this gap, so other media does not resume between two messages. */
        const val FOCUS_RELEASE_DELAY_MS = 2000L
        /** Media3's own ducking level. */
        const val DUCKED_VOLUME = 0.2f
    }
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
    private class Reading(val resource: AudioResource, val connection: TtsConnection, val feedback: (PlayerSignal) -> Unit) {
        val mediaId = "${resource.readingId}/${resource.generation}"
        val cancelled = AtomicBoolean()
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
        val reading = Reading(resource, http, feedback); current = reading
        reading.listener = object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                if (!active(reading) || player.currentMediaItem?.mediaId != reading.mediaId || playbackState != player.playbackState) return
                when (playbackState) {
                    Player.STATE_BUFFERING -> feedback(PlayerSignal.Buffering)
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
        val source = ProgressiveMediaSource.Factory(DataSource.Factory { TtsAudioDataSource(http, resource, once, reading.cancelled) }, extractors)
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
            if (holdFocus()) player.play() else settle(reading, drained = false, refused = true)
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
