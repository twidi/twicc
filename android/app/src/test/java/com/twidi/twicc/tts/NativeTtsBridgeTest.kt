package com.twidi.twicc.tts

import com.twidi.twicc.AndroidAppBridge
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class NativeTtsBridgeTest {
    private val owner = DocumentOwner("instance", "document", 4)
    private val commands = mutableListOf<TtsCommand>()
    private val snapshot = NativeTtsSnapshot(revision = 12, instanceId = "instance", sessionStatus = "connected",
        playback = NativePlayback(readingId = "reading", operationId = "operation", identity = mapOf("sourceKey" to null, "sourceHash" to "hash", "variant" to "summary"), source = "summary", phase = "settling"),
        listening = NativeListening("activation", "project-one", ListeningScope("project", "project-one", "One"), "2026-11-05T12:00:00.000000Z", true),
        pendingCount = 2, error = mapOf("summary_changed" to true, "saved_id" to 7), configurationAvailable = true,
        results = listOf(NativeTtsResult("operation", true, mapOf("ok" to true), mapOf("ok" to true)),
            NativeTtsResult("automatic:first:3", false, mapOf("ok" to false), mapOf("ok" to false, "error" to "Failed"), true, "first", 3)))
    private fun bridge(enabled: Boolean = true) = NativeTtsBridge({ enabled }, { owner }, { snapshot }, { "document" }) { command ->
        commands += command; Acceptance(true, (command as? TtsCommand.Manual)?.operationId)
    }
    private fun NativeTtsBridge.request(command: String, args: JSONObject) = receive(command, args.put("documentToken", "document"))
    @Test fun acknowledgementCarriesTheDocumentAndObservedRevision() {
        val bridge = bridge()
        assertTrue(bridge.request("tts.acknowledge", JSONObject().put("revision", 12)).getBoolean("accepted"))
        assertEquals(TtsCommand.Acknowledge(owner, 12), commands.single())
        assertFalse(bridge.request("tts.acknowledge", JSONObject().put("revision", -1)).getBoolean("accepted"))
        assertFalse(bridge.request("tts.acknowledge", JSONObject().put("revision", 9007199254740992L)).getBoolean("accepted"))
        assertEquals(1, commands.size)
    }
    @Test fun pausedTimelineRemainsVisibleInThePageSnapshot() {
        val paused = snapshot.copy(listening = snapshot.listening!!.copy(paused = true))
        val bridge = NativeTtsBridge({ true }, { owner }, { paused }, { "document" }) { Acceptance(true) }
        val value = bridge.request("tts.state", JSONObject()).getJSONObject("snapshot").getJSONObject("listening")
        assertTrue(value.getBoolean("paused"))
        assertEquals("activation", value.getString("activationId"))
        assertEquals("project-one", value.getString("pageId"))
    }
    @Test fun summaryAndSelectionReachTheCommonOwnerUnchanged() {
        val request = JSONObject("""{"kind":"summary","speech":{"cache":true},"summary":{"source":{"text":"selection","purpose":"selection"},"source_key":null,"source_hash":"hash","policy_key":"policy"},"identity":{"sourceKey":null,"sourceHash":"hash","variant":"summary"},"text":"","config_id":null}""")
        val result = bridge().request("tts.manual", JSONObject().put("operationId", "op").put("request", request))
        assertTrue(result.getBoolean("accepted"))
        val command = commands.single() as TtsCommand.Manual
        assertEquals(owner, command.owner); assertEquals("op", command.operationId)
        assertEquals(null, (command.request["identity"] as Map<*, *>)["sourceKey"])
        assertEquals("selection", ((command.request["summary"] as Map<*, *>)["source"] as Map<*, *>)["text"])
    }
    @Test fun listeningRestoresStableTimelinePageWithoutReplacingDocumentAuthority() {
        bridge().request("tts.listen", JSONObject("""{"pageId":"project-one","scope":{"kind":"project","id":"project-one","label":"One"},"includeMuted":true,"boundary":"2026-11-05T12:00:00.000000Z"}""").put("telemetryEpoch", "a".repeat(64)))
        val command = commands.single() as TtsCommand.Listen
        assertEquals(owner, command.owner); assertEquals("project-one", command.pageId)
        assertEquals("a".repeat(64), command.telemetryEpoch)
        val controller = TtsController("instance")
        controller.dispatch(TtsCommand.AttachDocument(owner)); controller.dispatch(command)
        assertEquals("project-one", controller.snapshot().listening!!.pageId)
    }
    @Test fun listeningKeepsTheCompactionTextAndIgnoresAnInvalidOne() {
        val args = """{"pageId":"project-one","scope":{"kind":"project","id":"project-one","label":"One"},"includeMuted":true,"boundary":"2026-11-05T12:00:00.000000Z"}"""
        bridge().request("tts.listen", JSONObject(args).put("compactionText", "Compactage terminé."))
        assertEquals("Compactage terminé.", (commands.last() as TtsCommand.Listen).compactionText)
        bridge().request("tts.listen", JSONObject(args).put("compactionText", ""))
        assertEquals(null, (commands.last() as TtsCommand.Listen).compactionText)
        bridge().request("tts.listen", JSONObject(args))
        assertEquals(null, (commands.last() as TtsCommand.Listen).compactionText)
    }
    @Test fun listeningKeepsThePeerTextsAndDropsInvalidEntries() {
        val args = """{"pageId":"project-one","scope":{"kind":"project","id":"project-one","label":"One"},"includeMuted":true,"boundary":"2026-11-05T12:00:00.000000Z"}"""
        val mixed = JSONObject().put("received", "Texte").put("bad-key", "x").put("reply", "").put("intro", 5)
            .put("long", "x".repeat(1025)).put("a".repeat(65), "Texte")
        assertTrue(bridge().request("tts.listen", JSONObject(args).put("peerTexts", mixed)).getBoolean("accepted"))
        assertEquals(mapOf("received" to "Texte"), (commands.last() as TtsCommand.Listen).peerTexts)
        val invalid = JSONObject().put("bad-key", "x").put("reply", "").put("intro", 5)
        assertTrue(bridge().request("tts.listen", JSONObject(args).put("peerTexts", invalid)).getBoolean("accepted"))
        assertEquals(null, (commands.last() as TtsCommand.Listen).peerTexts)
        assertTrue(bridge().request("tts.listen", JSONObject(args).put("peerTexts", "Texte")).getBoolean("accepted"))
        assertEquals(null, (commands.last() as TtsCommand.Listen).peerTexts)
        bridge().request("tts.listen", JSONObject(args))
        assertEquals(null, (commands.last() as TtsCommand.Listen).peerTexts)
        val many = JSONObject().apply { for (index in 0 until 70) put("key" + ('a' + index / 26) + ('a' + index % 26), "Texte") }
        bridge().request("tts.listen", JSONObject(args).put("peerTexts", many))
        assertEquals(64, (commands.last() as TtsCommand.Listen).peerTexts!!.size)
    }
    @Test fun listeningKeepsTheWaitTextsAndDropsInvalidEntries() {
        val args = """{"pageId":"project-one","scope":{"kind":"project","id":"project-one","label":"One"},"includeMuted":true,"boundary":"2026-11-05T12:00:00.000000Z"}"""
        val mixed = JSONObject().put("question", "Une question vous attend.").put("bad-key", "x").put("form", "").put("link", 5)
            .put("command", "x".repeat(1025)).put("a".repeat(65), "Texte")
        assertTrue(bridge().request("tts.listen", JSONObject(args).put("waitTexts", mixed)).getBoolean("accepted"))
        assertEquals(mapOf("question" to "Une question vous attend."), (commands.last() as TtsCommand.Listen).waitTexts)
        assertEquals(null, (commands.last() as TtsCommand.Listen).peerTexts)
        val invalid = JSONObject().put("bad-key", "x").put("form", "").put("link", 5)
        assertTrue(bridge().request("tts.listen", JSONObject(args).put("waitTexts", invalid)).getBoolean("accepted"))
        assertEquals(null, (commands.last() as TtsCommand.Listen).waitTexts)
        assertTrue(bridge().request("tts.listen", JSONObject(args).put("waitTexts", "Texte")).getBoolean("accepted"))
        assertEquals(null, (commands.last() as TtsCommand.Listen).waitTexts)
        bridge().request("tts.listen", JSONObject(args))
        assertEquals(null, (commands.last() as TtsCommand.Listen).waitTexts)
        val many = JSONObject().apply { for (index in 0 until 70) put("key" + ('a' + index / 26) + ('a' + index % 26), "Texte") }
        bridge().request("tts.listen", JSONObject(args).put("waitTexts", many))
        assertEquals(64, (commands.last() as TtsCommand.Listen).waitTexts!!.size)
    }
    @Test fun snapshotIsSafeAndIncludesTerminalResultsAndMutedScope() {
        val result = bridge().request("tts.state", JSONObject()).getJSONObject("snapshot")
        assertEquals("settling", result.getJSONObject("playback").getString("phase"))
        assertEquals("project-one", result.getJSONObject("listening").getString("pageId"))
        assertTrue(result.getJSONObject("listening").getBoolean("includeMuted"))
        assertEquals("operation", result.getJSONArray("results").getJSONObject(0).getString("operationId"))
        assertFalse(result.getJSONArray("results").getJSONObject(0).getBoolean("automatic"))
        assertTrue(result.getJSONArray("results").getJSONObject(0).has("readingId"))
        assertEquals(0L, result.getJSONArray("results").getJSONObject(0).getLong("generation"))
        val automatic = result.getJSONArray("results").getJSONObject(1)
        assertTrue(automatic.getBoolean("automatic")); assertEquals("first", automatic.getString("readingId"))
        assertEquals(3L, automatic.getLong("generation")); assertEquals("Failed", automatic.getJSONObject("ended").getString("error"))
        assertFalse(result.toString().contains("resume_secret"))
        assertEquals(0, commands.size)
    }
    @Test fun unsupportedBuildRejectsActivationAndReadingStopRetainsIdentity() {
        assertFalse(bridge(false).request("tts.attach", JSONObject()).getBoolean("accepted"))
        bridge().request("tts.skip", JSONObject("""{"readingId":"reading","identity":{"sourceKey":null,"sourceHash":"hash","variant":"summary"}}"""))
        val command = commands.single() as TtsCommand.StopReading
        assertEquals("reading", command.readingId); assertEquals(snapshot.playback.identity, command.identity)
        assertFalse(bridge().request("tts.skip", JSONObject().put("operationId", "stale-operation")).getBoolean("accepted"))
        assertEquals(1, commands.size)
        assertTrue(bridge().request("tts.skip", JSONObject().put("operationId", "operation")).getBoolean("accepted"))
        assertEquals(command, commands.last())
    }
    @Test fun commonAndEngineGuardUsesUtf8AndKeepsOnlyTtsAtTwelveMiB() {
        val bridge = AndroidAppBridge({ JSONObject() }, { _, _ -> }, { _, _ -> null }, { command, args -> this.bridge().request(command, args) })
        val selection = JSONObject().put("protocol", 1).put("id", "large").put("command", "tts.manual").put("operationId", "op")
            .put("request", JSONObject().put("kind", "text").put("text", "é".repeat(20000)).put("source", "selection").put("speech", JSONObject()))
        assertTrue(JSONObject(bridge.receive(selection.toString())).getBoolean("ok"))
        val menu = selection.put("command", "menuVisibility").toString()
        assertNotNull(AndroidAppBridge.frameError(menu)); assertFalse(JSONObject(bridge.receive(menu)).getBoolean("ok"))
        val huge = selection.put("command", "tts.manual").put("padding", "é".repeat(6 * 1024 * 1024)).toString()
        val error = JSONObject(AndroidAppBridge.frameError(huge)!!)
        assertEquals("large", error.getString("id")); assertTrue(error.getString("error").contains("too much data"))
        assertEquals(1, commands.size)
    }
    @Test fun oldDocumentCannotAttachOrControlAfterSameOriginReload() {
        var current = owner
        var token = "first-document"
        val bridge = NativeTtsBridge({ true }, { current }, { snapshot }, { token }) { command -> commands += command; Acceptance(true) }
        assertTrue(bridge.receive("tts.attach", JSONObject().put("documentToken", token)).getBoolean("accepted"))
        current = owner.copy(pageId = "replacement-document", generation = 5)
        token = "second-document"
        for (command in listOf("tts.attach", "tts.state", "tts.acknowledge", "tts.stop_all")) {
            val rejected = bridge.receive(command, JSONObject().put("documentToken", "first-document"))
            assertFalse(rejected.getBoolean("accepted"))
            assertFalse(rejected.has("snapshot"))
            assertFalse(rejected.toString().contains("second-document"))
        }
        assertEquals(1, commands.size)
        assertTrue(bridge.receive("tts.attach", JSONObject().put("documentToken", token)).getBoolean("accepted"))
        assertEquals(current, (commands.last() as TtsCommand.AttachDocument).owner)
    }
    @Test fun lateCommitAndRegistrationCannotReplaceTheCurrentDocumentToken() {
        val lease = TtsDocumentLease()
        val first = lease.begin()
        assertTrue(lease.commit(first, "first-document"))
        val second = lease.begin()
        assertFalse(lease.commit(first, "first-document"))
        assertFalse(lease.matches("first-document"))
        assertTrue(lease.commit(second, "second-document"))
        assertFalse(lease.commit(second, "first-document"))
        assertTrue(lease.matches("second-document"))
    }

    @Test fun rejectedBackendErrorKeepsPresentationMetadata() {
        val metadata = mapOf("key" to "backend.tts.failed", "params" to emptyMap<String, Any>())
        val bridge = NativeTtsBridge({ true }, { owner }, { snapshot }, { "document" }) {
            Acceptance(false, error = TtsActionError("unreachable", "Speech failed", uiMessage = metadata))
        }
        val result = bridge.request("tts.attach", JSONObject()).getJSONObject("error")
        assertEquals("unreachable", result.getString("code"))
        assertEquals("Speech failed", result.getString("message"))
        assertEquals("backend.tts.failed", result.getJSONObject("ui_message").getString("key"))
        assertEquals(0, result.getJSONObject("ui_message").getJSONObject("params").length())
    }

    @Test fun allOwnedTtsRejectionsCarryDescriptors() {
        val initializing = NativeTtsBridge({ true }, { owner }, { snapshot }, { null }) { Acceptance(true) }
        val cases = listOf(
            bridge(false).receive("tts.attach", JSONObject()) to "android.speech.errors.updateRequired",
            initializing.receive("tts.attach", JSONObject()) to "common.android.errors.speechPreparing",
            bridge().receive("tts.attach", JSONObject().put("documentToken", "old")) to "android.speech.errors.staleDocument",
            bridge().request("tts.manual", JSONObject()) to "session.speech.errors.startFailed",
        )
        for ((reply, key) in cases) {
            assertFalse(reply.getBoolean("accepted"))
            assertEquals(key, reply.getJSONObject("error").getJSONObject("ui_message").getString("key"))
        }
    }

    @Test fun preferencesReadAndWriteTheNativeValue() {
        var stored = false
        val written = mutableListOf<Boolean>()
        val bridge = NativeTtsBridge({ true }, { owner }, { snapshot }, { "document" }, fullDownload = { stored },
            setFullDownload = { written += it; stored = it }) { command -> commands += command; Acceptance(true) }
        val read = bridge.request("tts.preferences", JSONObject())
        assertFalse(read.getJSONObject("preferences").getBoolean("fullDownload"))
        val write = bridge.request("tts.set_preferences", JSONObject().put("fullDownload", true))
        assertEquals(listOf(true), written)
        assertTrue(write.getJSONObject("preferences").getBoolean("fullDownload"))
        assertTrue(bridge.request("tts.preferences", JSONObject()).getJSONObject("preferences").getBoolean("fullDownload"))
        for (invalid in listOf(JSONObject(), JSONObject().put("fullDownload", "true"), JSONObject().put("fullDownload", 1))) {
            val rejected = bridge.request("tts.set_preferences", invalid)
            assertFalse(rejected.getBoolean("accepted"))
            assertEquals("invalid_request", rejected.getJSONObject("error").getString("code"))
        }
        assertEquals(listOf(true), written)
        for (command in listOf("tts.preferences", "tts.set_preferences")) {
            val stale = bridge.receive(command, JSONObject().put("documentToken", "old").put("fullDownload", false))
            assertFalse(stale.getBoolean("accepted"))
            assertEquals("stale_document", stale.getJSONObject("error").getString("code"))
            assertFalse(stale.has("preferences"))
        }
        assertEquals(listOf(true), written)
        assertEquals(0, commands.size)
    }

    @Test fun preferenceCommandsAreTtsCommands() {
        assertTrue("tts.preferences" in AndroidAppBridge.TTS_COMMANDS)
        assertTrue("tts.set_preferences" in AndroidAppBridge.TTS_COMMANDS)
    }

    @Test fun topLevelBridgeFallbacksCarryDescriptors() {
        val bridge = AndroidAppBridge({ throw IllegalStateException("raw internal diagnostic") }, { _, _ -> }, { _, _ -> null })
        for ((command, key) in listOf("getState" to "common.android.errors.actionFailed",
            "tts.attach" to "android.speech.errors.updateRequired", "push.state" to "android.push.errors.updateApp",
            "unknown" to "common.android.errors.actionFailed")) {
            val result = JSONObject(bridge.receive(JSONObject().put("protocol", 1).put("id", "test").put("command", command).toString()))
            assertFalse(result.getBoolean("ok"))
            assertEquals(key, result.getJSONObject("ui_message").getString("key"))
        }
        val oversized = JSONObject(AndroidAppBridge.frameError("x".repeat(AndroidAppBridge.MENU_MAX_BYTES + 1))!!)
        assertEquals("common.android.errors.tooLarge", oversized.getJSONObject("ui_message").getString("key"))
    }

}
