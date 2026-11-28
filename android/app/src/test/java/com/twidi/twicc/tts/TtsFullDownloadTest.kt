package com.twidi.twicc.tts

import androidx.media3.common.C
import androidx.media3.common.util.UnstableApi
import java.io.File
import java.io.IOException
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import okio.Buffer
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

@androidx.annotation.OptIn(UnstableApi::class)
class TtsFullDownloadTest {
    @get:Rule val folder = TemporaryFolder()
    private val resource = AudioResource("instance", "session", "secret", "reading", 1, "audio", "audio/mpeg")
    private val audio = ByteArray(200_000) { (it % 251).toByte() }
    private fun fixture(test: (MockWebServer, TtsConnection) -> Unit) {
        val certificate = HeldCertificate.Builder().addSubjectAlternativeName("localhost").build()
        val server = MockWebServer()
        server.useHttps(HandshakeCertificates.Builder().heldCertificate(certificate).build().sslSocketFactory(), false)
        server.start()
        val trust = HandshakeCertificates.Builder().addTrustedCertificate(certificate.certificate).build()
        val credentials = TtsCredentials("instance", server.url("/").toString(),
            listOf(TtsCookie("sessionid", "value", "localhost", "/", true, true, true, null)))
        val connection = TtsConnection(credentials, random = { 0.5 }) { sslSocketFactory(trust.sslSocketFactory(), trust.trustManager) }
        try { test(server, connection) } finally { connection.close(); server.shutdown() }
    }
    private fun response(unpaced: Boolean, body: ByteArray = audio) = MockResponse().setBody(Buffer().write(body))
        .addHeader("Content-Type", "audio/mpeg").apply { if (unpaced) addHeader("X-TwiCC-TTS-Unpaced", "1") }
        .throttleBody(16 * 1024, 10, TimeUnit.MILLISECONDS)
    private fun source(connection: TtsConnection, downloads: File, cancelled: AtomicBoolean = AtomicBoolean()) =
        TtsAudioDataSource(connection, resource, AtomicBoolean(), cancelled, buffered = true, downloads = downloads)
    private fun TtsAudioDataSource.readAll(): ByteArray {
        val output = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(7000)
        while (true) {
            val count = read(buffer, 0, buffer.size)
            if (count == C.RESULT_END_OF_INPUT) return output.toByteArray()
            output.write(buffer, 0, count)
        }
    }

    @Test fun headeredResponseIsDownloadedWholeBeforeOpenReturns() = fixture { server, connection ->
        val downloads = folder.newFolder("downloads")
        server.enqueue(response(unpaced = true))
        val source = source(connection, downloads)
        assertEquals(audio.size.toLong(), source.openBody())
        assertEquals("/api/tts/native/session/audio/audio/?buffered=1", server.takeRequest().path)
        assertEquals(1, downloads.listFiles()!!.size)
        assertEquals(mapOf("Content-Type" to listOf("audio/mpeg")), source.responseHeaders)
        assertArrayEquals(audio, source.readAll())
        assertEquals(C.RESULT_END_OF_INPUT, source.read(ByteArray(16), 0, 16))
        source.close()
        assertEquals(0, downloads.listFiles()!!.size)
    }

    @Test fun clearedDownloadsDirectoryIsCreatedAgain() = fixture { server, connection ->
        // Android can clear the app cache while the player lives: the next download recreates the directory.
        val downloads = folder.newFolder("downloads")
        assertTrue(downloads.delete())
        server.enqueue(response(unpaced = true))
        val source = source(connection, downloads)
        assertEquals(audio.size.toLong(), source.openBody())
        assertArrayEquals(audio, source.readAll())
        source.close()
        assertEquals(0, downloads.listFiles()!!.size)
    }

    @Test fun unheaderedResponseStaysProgressive() = fixture { server, connection ->
        val downloads = folder.newFolder("downloads")
        server.enqueue(response(unpaced = false))
        val source = source(connection, downloads)
        assertEquals(C.LENGTH_UNSET.toLong(), source.openBody())
        assertEquals(0, downloads.listFiles()!!.size)
        assertArrayEquals(audio, source.readAll())
        assertEquals(0, downloads.listFiles()!!.size)
        source.close()
    }

    @Test fun cancelledDownloadStopsAndLeavesNoFile() = fixture { server, connection ->
        val downloads = folder.newFolder("downloads")
        // About five seconds of throttled body: the cancellation lands in the middle of the download.
        server.enqueue(MockResponse().setBody(Buffer().write(ByteArray(1_000_000))).addHeader("Content-Type", "audio/mpeg")
            .addHeader("X-TwiCC-TTS-Unpaced", "1").throttleBody(8 * 1024, 40, TimeUnit.MILLISECONDS))
        val cancelled = AtomicBoolean()
        val source = source(connection, downloads, cancelled)
        val outcome = LinkedBlockingQueue<Throwable>()
        val worker = Thread { try { source.openBody(); outcome.offer(AssertionError("The download finished")) } catch (error: Throwable) { outcome.offer(error) } }
        worker.start()
        assertNotNull(server.takeRequest(5, TimeUnit.SECONDS))
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5)
        while ((downloads.listFiles()!!.firstOrNull()?.length() ?: 0L) == 0L && System.nanoTime() < deadline) Thread.sleep(10)
        assertTrue(downloads.listFiles()!!.single().length() > 0)
        cancelled.set(true); connection.cancelAudio(resource)
        val error = outcome.poll(5, TimeUnit.SECONDS)
        worker.join(1000); assertFalse(worker.isAlive)
        assertTrue(error is IOException)
        assertFalse((error as? TtsUiException)?.uiMessage?.get("key") == "android.speech.errors.audioStorage")
        assertEquals(0, downloads.listFiles()!!.size)
    }

    @Test fun storageFailureIsALocalError() = fixture { server, connection ->
        // A regular file is never a directory: the temporary file cannot be created, even as root.
        val downloads = folder.newFile("downloads")
        server.enqueue(response(unpaced = true))
        val failure = assertThrows(TtsUiException::class.java) { source(connection, downloads).openBody() }
        assertEquals("android.speech.errors.audioStorage", failure.uiMessage["key"])
        assertEquals(listOf(downloads), folder.root.listFiles()!!.toList())
    }

    @Test fun sweepRemovesLeftoverDownloads() {
        val downloads = folder.newFolder("downloads")
        File(downloads, "speech1.audio").writeBytes(audio)
        File(downloads, "speech-0123abcd-2.audio").writeBytes(audio)
        TtsPlayer.sweepDownloads(downloads)
        assertEquals(0, downloads.listFiles()!!.size)
        TtsPlayer.sweepDownloads(File(folder.root, "missing"))
    }

    @Test fun sweepKeepsTheDownloadsOfThisProcess() = fixture { server, connection ->
        // The sweep runs on a worker thread: a download that already runs must survive it.
        val downloads = folder.newFolder("downloads")
        File(downloads, "speech1.audio").writeBytes(audio)
        server.enqueue(response(unpaced = true))
        val source = source(connection, downloads)
        source.openBody()
        TtsPlayer.sweepDownloads(downloads)
        assertTrue(downloads.listFiles()!!.single().name.startsWith(TtsPlayer.DOWNLOAD_PREFIX))
        assertArrayEquals(audio, source.readAll())
        source.close()
        assertEquals(0, downloads.listFiles()!!.size)
    }

    @Test fun fullDownloadStartsThePlayerOnlyAtReady() {
        // With playWhenReady set during a long download, Media3 fails the reading as a stuck buffering.
        assertEquals(PlayMoment.READY, playAt(fullDownload = true, ready = false))
        assertEquals(PlayMoment.IMMEDIATE, playAt(fullDownload = true, ready = true))
    }

    @Test fun progressiveReadingStartsThePlayerAtOnce() {
        assertEquals(PlayMoment.IMMEDIATE, playAt(fullDownload = false, ready = false))
        assertEquals(PlayMoment.IMMEDIATE, playAt(fullDownload = false, ready = true))
    }
}
